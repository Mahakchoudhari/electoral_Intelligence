"""Offline refresh integration: approved archive -> fresh local restore -> verify/adopt.
Reuses existing refresh archive/checksum/staging conventions; never invokes live dumping.
Run from repository root with PYTHONPATH=packages/electoral_db/src.
"""
import argparse,hashlib,json,subprocess,tempfile
from pathlib import Path
import sqlalchemy as sa
from electoral_db.baseline import engine,identity,verify,adopt,DATABASES
CONTAINER='electoral-legacy-baseline-20261210'

def main():
 p=argparse.ArgumentParser();p.add_argument('--source-dump',type=Path,required=True);p.add_argument('--database',choices=sorted(DATABASES),required=True);p.add_argument('--adopt',action='store_true');a=p.parse_args()
 if a.database=='legacy_rebuild_01':raise RuntimeError('Reconstruction uses empty schema upgrade, not restore')
 if a.adopt and a.database=='legacy_source_01':raise RuntimeError('Source inventory database cannot be adopted')
 source=a.source_dump.resolve(strict=True)
 def docker(*args,**kw):return subprocess.run(['docker','exec',*args],check=True,**kw)
 with source.open('rb') as stream:
  toc=docker('-i',CONTAINER,'pg_restore','--list',stdin=stream,capture_output=True).stdout.decode()
 allowed='\n'.join(l for l in toc.splitlines() if not ('SCHEMA - public ' in l or 'COMMENT - SCHEMA public ' in l or 'TABLE DATA public spatial_ref_sys ' in l))+'\n'
 # createdb fails closed if destination exists; never restore over an existing clone.
 docker(CONTAINER,'createdb','-U','postgres',a.database)
 e=engine(a.database)
 with e.begin() as c:
  if c.scalar(sa.text('select current_database()'))!=a.database:raise RuntimeError('Restore identity mismatch')
  c.exec_driver_sql('CREATE EXTENSION IF NOT EXISTS postgis')
 with e.connect() as c:identity(c)
 with tempfile.TemporaryDirectory(prefix='legacy-restore-') as temp:
  f=Path(temp)/'restore.list';f.write_text(allowed)
  subprocess.run(['docker','cp',str(f),CONTAINER+':/tmp/legacy-refresh.list'],check=True)
  with source.open('rb') as stream:docker('-i',CONTAINER,'pg_restore','--no-owner','--no-privileges','--exit-on-error','--use-list=/tmp/legacy-refresh.list','-U','postgres','-d',a.database,stdin=stream)
 with e.begin() as c:
  if a.adopt:adopt(c)
  else:c.exec_driver_sql('SET TRANSACTION READ ONLY');verify(c)
 print(json.dumps({'status':'PASS','dump_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'database':a.database,'action':'verified adoption' if a.adopt else 'verified restore'}))
 e.dispose()
if __name__=='__main__':main()
