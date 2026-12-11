"""Validate on a pristine NEW_PRE_PROD restore in legacy_village_clone and an empty legacy_village_empty; loopback:55434 only.
Run from repository root with the electoral-db migration environment.
"""
import json,hashlib
from pathlib import Path
import sqlalchemy as sa
from alembic import command
from alembic.migration import MigrationContext
from electoral_db.baseline import engine,config,schema_signature
from electoral_db.schema_check import _compare
from electoral_db.models import Base
P=Path('reports/village-consolidation/evidence')
e=engine('legacy_village_clone')
checks=[]
def record(name,ok,detail=None):
 checks.append({'name':name,'passed':bool(ok),'detail':detail});(P/'migration-validation.json').write_text(json.dumps(checks,indent=2,default=str)+'\n');print(name, 'PASS' if ok else 'FAIL',flush=True)
 if not ok:raise AssertionError(name)
def fingerprint(c):
 result={}
 names=[r[0] for r in c.exec_driver_sql("select tablename from pg_tables where schemaname='public' and tablename not in ('spatial_ref_sys','alembic_version','urban_wards') order by 1")]
 for n in names:
  row=c.exec_driver_sql(f'''select count(*) as rows, encode(sha256(convert_to(coalesce(string_agg(h,'' order by h),''),'UTF8')),'hex') as sha256 from (select encode(sha256(convert_to(row_to_json(t)::text,'UTF8')),'hex') as h from public."{n}" t) hashes''').one()
  result[n]={'rows':row[0],'sha256':row[1]}
 seq={r[0]:list(c.exec_driver_sql('select last_value,is_called from public."'+r[0]+'"').one()) for r in c.exec_driver_sql("select sequencename from pg_sequences where schemaname='public' and sequencename<>'urban_wards_ward_id_seq' order by 1")}
 return {'tables':result,'sequences':seq}
def signature(c,without_ward=False):
 s=schema_signature(c)
 if without_ward:
  for k in ['relations','columns','constraints','indexes','sequences','triggers','policies']:
   s[k]=[r for r in s[k] if r[0] not in ('urban_wards','urban_wards_ward_id_seq')]
 return s
with e.begin() as c:
 before=fingerprint(c);schema_before=signature(c);remaining_before=signature(c,True)
 record('clone starts at verified old revision',MigrationContext.configure(c).get_current_revision()=='legacy_20261210_05')
 record('clone row counts match remote snapshot',{k:v['rows'] for k,v in before['tables'].items()}=={k:v for k,v in json.loads((P/'remote-before.json').read_text())['row_counts'].items() if k!='urban_wards'})
(P/'clone-before-fingerprints.json').write_text(json.dumps(before,indent=2,default=str)+'\n')
with e.begin() as c:command.upgrade(config(c,'upgrade'),'head')
with e.begin() as c:
 record('ward table absent',c.scalar(sa.text("select to_regclass('public.urban_wards')")) is None)
 record('26 application tables',len(Base.metadata.tables)==26 and c.scalar(sa.text("select count(*) from pg_tables where schemaname='public' and tablename not in ('spatial_ref_sys','alembic_version')"))==26)
 record('new revision',MigrationContext.configure(c).get_current_revision()=='legacy_20261211_06')
 after=fingerprint(c);record('all retained rows and sequences unchanged',before==after)
 record('remaining schema unchanged',remaining_before==signature(c,True))
 diffs=_compare(c);record('ORM drift zero',not diffs,[str(x) for x in diffs])
(P/'clone-after-fingerprints.json').write_text(json.dumps(after,indent=2,default=str)+'\n')
with e.begin() as c:command.downgrade(config(c,'downgrade'),'legacy_20261210_05')
with e.begin() as c:
 record('downgrade restores exact full schema',schema_before==signature(c))
 record('downgrade preserves retained data',before==fingerprint(c))
# Each negative case runs inside a rolled-back transaction, retaining old revision.
def refused(name,setup,expected):
 c=e.connect();tx=c.begin()
 try:
  c.exec_driver_sql(setup)
  try:command.upgrade(config(c,'upgrade'),'head')
  except Exception as ex:record(name,expected in str(ex),str(ex).splitlines()[0])
  else:record(name,False)
 finally:tx.rollback();c.close()
refused('nonempty table blocks migration',"insert into urban_wards(district_code,ward_name) select district_code,'__migration_guard__' from districts limit 1",'table contains data')
refused('dependent view blocks migration','create view public.__ward_dependency as select ward_id from urban_wards','depend')
refused('incoming FK blocks migration','create table public.__ward_fk (ward_id bigint references urban_wards(ward_id))','incoming foreign keys')
refused('untracked SQL function blocks migration',"create function public.__ward_function() returns bigint language plpgsql as $$ begin return (select count(*) from public.urban_wards); end $$",'function reference')
refused('custom policy blocks migration',"create policy __ward_policy on urban_wards using (true)",'custom triggers or policies')
# Competing writer remains blocked while ACCESS EXCLUSIVE is held.
with e.connect() as lock:
 tx=lock.begin();lock.exec_driver_sql('LOCK TABLE public.urban_wards IN ACCESS EXCLUSIVE MODE')
 c=e.connect();t=c.begin()
 try:
  c.exec_driver_sql("set local lock_timeout='200ms'")
  try:c.exec_driver_sql("insert into urban_wards(district_code,ward_name) select district_code,'__concurrent__' from districts limit 1")
  except Exception as ex:record('concurrent insert blocked by table lock','lock timeout' in str(ex))
  else:record('concurrent insert blocked by table lock',False)
 finally:t.rollback();c.close();tx.rollback()
with e.begin() as c:command.upgrade(config(c,'upgrade'),'head')
# Empty database full lineage; no create_all and no stamp.
ee=engine('legacy_village_empty')
with ee.begin() as c:command.upgrade(config(c,'upgrade'),'head')
with ee.begin() as c:
 c.exec_driver_sql('SET LOCAL search_path=public,pg_catalog')
 record('fresh full migration lineage',MigrationContext.configure(c).get_current_revision()=='legacy_20261211_06' and not _compare(c))
(P/'migration-validation.json').write_text(json.dumps(checks,indent=2,default=str)+'\n')
print('TOTAL',len(checks),'PASS',flush=True)
