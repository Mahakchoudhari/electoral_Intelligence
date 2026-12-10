"""Explicit local-only legacy incremental migration command."""
import argparse
from alembic import command
from electoral_db.baseline import engine,identity,config
DATABASES={'legacy_p2_migrate','legacy_p2_empty','legacy_p2_api','legacy_p2_replay'}

def main():
 p=argparse.ArgumentParser();p.add_argument('action',choices=['upgrade','downgrade','current','check']);p.add_argument('--database',choices=sorted(DATABASES),required=True);p.add_argument('--revision',default='head');a=p.parse_args()
 e=engine(a.database)
 with e.begin() as c:
  write=a.action in {'upgrade','downgrade'}
  if not write:c.exec_driver_sql('SET TRANSACTION READ ONLY')
  identity(c,write=write);cfg=config(c,a.action)
  if write:getattr(command,a.action)(cfg,a.revision)
  else:getattr(command,a.action)(cfg)
 e.dispose();print(a.action+' PASS: '+a.database)
if __name__=='__main__':main()
