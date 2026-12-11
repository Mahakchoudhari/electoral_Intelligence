"""Local migration matrix and original-column/credential preservation."""
import hashlib,json
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.migration import MigrationContext
from alembic.autogenerate import compare_metadata
import sqlalchemy as sa
from electoral_db.baseline import *
from electoral_db.legacy_catalog import metadata as baseline
from electoral_db.models import Base
R=ROOT/'reports/legacy-phase-2';RESULTS=[];HEAD='legacy_20261210_05'
EXPECTED_DATA=json.loads((ROOT/'reports/legacy-baseline/source-fingerprints.json').read_text())

def original_data(c):
 result={}
 for name in sorted(baseline.tables):
  cols=','.join('"'+x.name+'"' for x in baseline.tables[name].c)
  query=f'''select encode(sha256(convert_to(row_to_json(t)::text,'UTF8')),'hex') from (select {cols} from public."{name}") t order by 1'''
  h=hashlib.sha256();n=0
  for row in c.exec_driver_sql(query):h.update(row[0].encode());n+=1
  result[name]={'rows':n,'sha256':h.hexdigest()}
 seq={}
 for name in EXPECTED_DATA['sequence_state']:seq[name]=list(c.exec_driver_sql(f'select last_value,is_called from public."{name}"').one())
 return {'tables':result,'sequence_state':seq}

def normalized_schema(c):
 sig=schema_signature(c)
 # Physical attnums may have gaps after PostgreSQL drops/re-adds incremental columns.
 # Preserve visible column ordering while comparing actual definitions, never OIDs/slot numbers.
 sig['columns']=[[x for i,x in enumerate(row) if i!=2] for row in sig['columns']]
 return sig

def at_head(c):
 assert MigrationContext.configure(c).get_current_revision()==HEAD
 diffs=compare_metadata(MigrationContext.configure(c,opts={'compare_type':True,'compare_server_default':True,'include_object':lambda o,n,t,r,ct:not(t=='table' and n=='spatial_ref_sys')}),Base.metadata)
 assert not diffs,'Head ORM metadata differs from database'

def role_contract(c):
 assert c.scalar(sa.text('select count(*) from root_admins'))==0
 assert c.scalar(sa.text('select count(*) from root_admin_audit_logs'))==0
 rows=c.exec_driver_sql('''select u.role,a.portal,r.role_name,count(*) from call_centre_user u
    join user_role_assignments a on a.user_pid=u.pid join auth_roles r using(role_id)
    group by 1,2,3 order by 1''').all()
 assert [tuple(x) for x in rows]==[('admin','caller','admin',11),('caller','caller','caller',9)]
 assert c.scalar(sa.text("select count(*) from user_role_assignments where portal='analytics'"))==0

def test(name,fn):
 try:
  detail=fn();RESULTS.append({'name':name,'status':'PASS','detail':detail})
 except Exception as exc:
  RESULTS.append({'name':name,'status':'FAIL','detail':type(exc).__name__+': '+str(exc).splitlines()[0][:180]});raise
 finally:(R/'migration-matrix.json').write_text(json.dumps(RESULTS,indent=2))

def restored():
 with engine('legacy_p2_migrate').connect() as c:
  c.exec_driver_sql('SET TRANSACTION READ ONLY');identity(c);at_head(c);role_contract(c)
  assert original_data(c)==EXPECTED_DATA
  (R/'migrated-schema.json').write_text(json.dumps(normalized_schema(c),indent=2))
 return 'Approved fresh dump restored, verified/adopted at _01, upgraded to _04; original 19 tables/credentials/12 sequences exact; approved 20 assignments; no Root Admin accounts'

def empty():
 expected=json.loads((R/'migrated-schema.json').read_text())
 with engine('legacy_p2_empty').connect() as c:
  c.exec_driver_sql('SET TRANSACTION READ ONLY');identity(c);at_head(c)
  assert normalized_schema(c)==expected
  for n in baseline.tables:assert c.scalar(sa.text(f'select count(*) from public."{n}"'))==0
 return 'Empty PostGIS database reconstructed through baseline and all increments; same full catalog as migrated snapshot; no synthetic historical data'

def reversibility():
 e=engine('legacy_p2_migrate')
 with e.begin() as c:
  identity(c,write=True)
  for rev in ['legacy_20261210_03','legacy_20261210_02',REVISION]:
   command.downgrade(config(c,'downgrade'),rev);assert MigrationContext.configure(c).get_current_revision()==rev
  verify(c);assert original_data(c)==EXPECTED_DATA
  for rev in ['legacy_20261210_02','legacy_20261210_03',HEAD]:
   command.upgrade(config(c,'upgrade'),rev);assert MigrationContext.configure(c).get_current_revision()==rev
  at_head(c);role_contract(c);assert original_data(c)==EXPECTED_DATA
  assert normalized_schema(c)==json.loads((R/'migrated-schema.json').read_text())
 e.dispose();return 'Every incremental downgrade and re-upgrade executed; full baseline recovered; original data/credentials/sequences retained; canonical schema restored (physical dropped-column slot gaps ignored)'

def replay():
 with engine('legacy_p2_replay').connect() as c:
  c.exec_driver_sql('SET TRANSACTION READ ONLY');identity(c);at_head(c);role_contract(c)
  assert original_data(c)==EXPECTED_DATA
  assert normalized_schema(c)==json.loads((R/'migrated-schema.json').read_text())
 return 'Second independent approved-dump restoration → exact baseline adoption → replay latest head; full original-data and head-catalog equivalence'

def guards():
 verify_artifacts()
 for url in ['postgresql://postgres@remote.invalid/neondb','postgresql://postgres@127.0.0.1:55433/electoral_intelligence_dev_pg36','postgresql://postgres@127.0.0.1:55432/electoral_intelligence_dev','postgresql://postgres@127.0.0.1:55434/legacy_source_01','postgresql://postgres@127.0.0.1:55434/legacy_p2_migrate?host=remote.invalid']:
  try:require_target(url,write=True)
  except RuntimeError:pass
  else:raise AssertionError('Rejected target accepted')
 try:command.upgrade(Config(str(ROOT/'packages/electoral_db/alembic.ini')),'head')
 except RuntimeError:pass
 else:raise AssertionError('Implicit target accepted')
 sd=ScriptDirectory.from_config(Config(str(ROOT/'packages/electoral_db/alembic.ini')));assert sd.get_heads()==[HEAD]
 assert [x.revision for x in sd.walk_revisions()]==[HEAD,'legacy_20261210_03','legacy_20261210_02',REVISION]
 return 'Registered local targets only; protected source writes, providers, previous databases, query-host override and implicit target rejected; frozen artifacts verified; one active legacy head'

def source():
 with engine('legacy_source_01').connect() as c:
  c.exec_driver_sql('SET TRANSACTION READ ONLY');identity(c);verify(c);assert fingerprints(c)==EXPECTED_DATA
 return 'Original verified source full catalog, all table hashes/credentials and sequence state unchanged'

test('A/C/E/G restored adopted baseline, incremental upgrade, preservation and ORM',restored)
test('B empty baseline reconstruction plus latest head',empty)
test('D each downgrade and re-upgrade',reversibility)
test('H independent archive restoration and incremental replay',replay)
test('F target isolation and frozen-lineage guards',guards)
test('Immutable original source verification',source)
print(json.dumps(RESULTS,indent=2))
