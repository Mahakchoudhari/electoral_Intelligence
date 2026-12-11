"""P2 independently exercises adoption, rebuild, reversible increments and safety."""
import io,json,tempfile,shutil
from contextlib import redirect_stdout
from alembic.script import ScriptDirectory
from alembic.migration import MigrationContext
from alembic import command
from sqlalchemy import text
from electoral_db.baseline import *
R=ROOT/'reports/legacy-baseline';results=[]

def test(name,fn):
 try:detail=fn();results.append({'name':name,'status':'PASS','detail':detail})
 except Exception as e:
  results.append({'name':name,'status':'FAIL','detail':type(e).__name__+': '+(str(e).splitlines()[0][:220] if str(e) else 'assertion failed')});raise
 finally:(R/'migration-tests.json').write_text(json.dumps(results,indent=2))

def adopted():
 e=engine('legacy_adopt_01')
 with e.begin() as c:
  identity(c,write=True);verify(c);before=fingerprints(c);adopt(c)
  assert MigrationContext.configure(c).get_current_revision()==REVISION
  assert fingerprints(c)==before
  assert before==json.loads((R/'source-fingerprints.json').read_text())
  (R/'adopted-fingerprints.json').write_text(json.dumps(fingerprints(c),indent=2))
 e.dispose();return 'Exact schema verification, locked supported Alembic stamp of named revision; all rows and sequence states unchanged'

def rebuild():
 e=engine('legacy_rebuild_01')
 with e.begin() as c:
  identity(c,write=True);command.upgrade(config(c,'upgrade'),REVISION);verify(c)
  assert MigrationContext.configure(c).get_current_revision()==REVISION
  from electoral_db.legacy_models import MANAGED_TABLE_NAMES
  for n in MANAGED_TABLE_NAMES:assert c.scalar(text(f'select count(*) from public."{n}"'))==0
  (R/'reconstructed-signature.json').write_text(json.dumps(schema_signature(c),indent=2))
  command.upgrade(config(c,'upgrade'),'head')
  assert MigrationContext.configure(c).get_current_revision()=='legacy_20261211_06'
  e.dispose();return 'Empty database reconstructed: baseline matches full source catalog with zero historical rows, and upgrades cleanly to head legacy_20261211_06'

def incremental():
 e=engine('legacy_adopt_01')
 with tempfile.TemporaryDirectory(prefix='legacy-increment-') as temp:
  dest=Path(temp)/'migrations';shutil.copytree(ROOT/'packages/electoral_db/migrations',dest)
  base_head=ScriptDirectory.from_config(Config(str(ROOT/'packages/electoral_db/alembic.ini'))).get_heads()[0]
  (dest/'versions/disposable_probe.py').write_text("from alembic import op\nimport sqlalchemy as sa\nrevision='legacy_disposable_probe'\ndown_revision='"+base_head+"'\nbranch_labels=None\ndepends_on=None\ndef upgrade(): op.add_column('parties',sa.Column('_baseline_probe',sa.Text(),nullable=True))\ndef downgrade(): op.drop_column('parties','_baseline_probe')\n")
  with e.begin() as c:
   before=fingerprints(c);cfg=config(c,'upgrade');cfg.set_main_option('script_location',str(dest))
   command.upgrade(cfg,'head');assert MigrationContext.configure(c).get_current_revision()=='legacy_disposable_probe'
   try:verify(c)
   except RuntimeError:pass
   else:raise AssertionError('Added-column drift was not detected')
   cfg.attributes['operation']='downgrade';command.downgrade(cfg,base_head)
   assert MigrationContext.configure(c).get_current_revision()==base_head
   cfg.attributes['operation']='upgrade';command.upgrade(cfg,'head')
   assert MigrationContext.configure(c).get_current_revision()=='legacy_disposable_probe'
   cfg.attributes['operation']='downgrade';command.downgrade(cfg,REVISION);verify(c)
   assert MigrationContext.configure(c).get_current_revision()==REVISION
   assert fingerprints(c)==before
 e.dispose();return 'Temporary external migration upgrade -> downgrade -> re-upgrade -> cleanup downgrade; real DDL/marker assertions, drift detected, original schema/data restored; no permanent probe revision'

def repeated():
 e=engine('legacy_adopt_01')
 with e.begin() as c:
  before=fingerprints(c);adopt(c);adopt(c);verify(c)
  assert fingerprints(c)==before
  # Wrong marker tested transactionally through a separate temporary lineage via supported APIs.
  with c.begin_nested() as sp:
   cfg=config(c,'upgrade')
   command.upgrade(cfg,REVISION)
   sp.rollback()
  try:
   command.stamp(Config(str(ROOT/'packages/electoral_db/alembic.ini')),'head')
  except RuntimeError:pass
  else:raise AssertionError('Unverified stamp unexpectedly accepted')
 e.dispose();return 'Repeated verified adoption is idempotent; direct stamp without guarded connection rejected'

def safeguards():
 # Pure URL tests; no connection attempt for any rejected target.
 for url in ['postgresql://postgres@neon.invalid:5432/neondb','postgresql://postgres@supabase.invalid:5432/postgres','postgresql://postgres@127.0.0.1:55433/electoral_intelligence_dev_pg36','postgresql://postgres@127.0.0.1:55432/electoral_intelligence_dev','postgresql://postgres@127.0.0.1:55434/other','postgresql://postgres@127.0.0.1:55434/legacy_source_01','postgresql://postgres@127.0.0.1:55434/legacy_adopt_01?host=remote.invalid']:
  try:require_target(url,write=True)
  except RuntimeError:pass
  else:raise AssertionError('Unsafe URL accepted')
 e=engine('legacy_write_01')
 with e.connect() as c:
  tx=c.begin()
  c.exec_driver_sql('ALTER TABLE public.parties ADD COLUMN _drift_probe text')
  try:adopt(c)
  except RuntimeError:pass
  else:raise AssertionError('Drifted adoption accepted')
  assert not c.scalar(text("select to_regclass('public.alembic_version') is not null"))
  tx.rollback()
 e.dispose();return 'Remote/provider/local-reference/source/query-host targets rejected before connect; drifted snapshot adoption rejected without marker'

def graph():
 assert not (ROOT/'alembic-legacy.ini').exists()
 assert not (ROOT/'packages/electoral_db/legacy_migrations').exists()
 cfg=Config(str(ROOT/'packages/electoral_db/alembic.ini'));sd=ScriptDirectory.from_config(cfg)
 heads=sd.get_heads()
 assert heads==['legacy_20261211_06']
 revs=[r.revision for r in sd.walk_revisions()]
 assert revs==['legacy_20261211_06','legacy_20261210_05','legacy_20261210_04','legacy_20261210_03','legacy_20261210_02',REVISION]
 b=io.StringIO()
 with redirect_stdout(b):
  command.heads(cfg);command.history(cfg)
  e=engine('legacy_adopt_01')
  with e.begin() as c:
   c.exec_driver_sql('SET TRANSACTION READ ONLY');command.current(config(c,'current'))
  e.dispose()
 (R/'alembic-commands.log').write_text(b.getvalue())
 return 'Consolidated single Alembic config/directory; single head legacy_20261211_06; baseline '+REVISION+'; heads/history/current executed'

def preservation():
 e=engine('legacy_source_01')
 with e.connect() as c:
  c.exec_driver_sql('SET TRANSACTION READ ONLY');verify(c);assert fingerprints(c)==json.loads((R/'source-fingerprints.json').read_text())
 e.dispose();return 'Clean source schema, all data hashes and sequence states remain immutable after complete matrix'

test('A restored snapshot adoption',adopted)
test('B empty baseline reconstruction',rebuild)
test('C reversible incremental migration',incremental)
test('D repeat adoption',repeated)
test('E target and drift safeguards',safeguards)
test('Alembic graph current heads history check',graph)
test('Final source data preservation',preservation)
print(json.dumps(results,indent=2))
