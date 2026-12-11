"""Run AC41 CSV import experiments on fresh migrated legacy_village_empty only.
Run from repository root; --fixture must name the original AC41 2022 CSV.
"""
import argparse
import asyncio,csv,json,os,secrets,hashlib
from pathlib import Path
from decimal import Decimal
import sqlalchemy as sa
from electoral_db import DatabaseSettings,create_runtime
from electoral_db.auth import hash_password_with_new_salt
from electoral_db.models import RootAdmins,Base
from app.root_admin.services.imports import create_import_batch,validate_import_batch,commit_import_batch

OUT=Path('reports/village-consolidation/evidence/import-experiment.json')
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--fixture',type=Path,required=True)
FIXTURE=parser.parse_args().fixture
os.environ['DATABASE_URL']='postgresql://postgres:postgres@127.0.0.1:55434/legacy_village_empty'
checks=[]
def check(name,condition,detail=None):
 checks.append({'name':name,'passed':bool(condition),'detail':detail});print(name, 'PASS' if condition else 'FAIL',flush=True)
 if not condition:raise AssertionError(name)
async def main():
 rt=create_runtime(DatabaseSettings.from_environment())
 try:
  async with rt.session() as s:
   assert (await s.execute(sa.text('select version_num from alembic_version'))).scalar_one()=='legacy_20261211_06'
   assert (await s.execute(sa.text('select count(*) from election_booths'))).scalar_one()==0
   await s.execute(sa.text("insert into districts(district_code,name,gis_boundary,source_properties) values (999001,'Disposable import test',ST_Multi(ST_GeomFromText('POLYGON((78 28,79 28,79 29,78 29,78 28))',4326)),'{}')"))
   await s.execute(sa.text("insert into ac(ac_no,name,district_code) values (41,'Amroha fixture',999001),(42,'AC isolation fixture',999001)"))
   election=(await s.execute(sa.text("insert into elections(election_year,election_type,election_name) values (2022,'assembly','Disposable AC41 experiment') returning election_id"))).scalar_one()
   hashed,salt=hash_password_with_new_salt(secrets.token_urlsafe(24))
   admin=RootAdmins(username='__village_import_experiment__',hashed_password=hashed,salt=salt);s.add(admin);await s.flush();actor={'root_admin_id':admin.root_admin_id,'username':admin.username};await s.commit()
  raw=list(csv.DictReader(FIXTURE.open()))
  rows=[{'ac_no':r['ac_no'],'ac_name':r['ac_name'],'booth_no':r['booth_no'],'village':r['village'],'station_name_raw':r['booth_name'],'electors':r['electors'],'votes_polled':r['votes_polled'],'valid_votes':r['valid_votes'],'votes_bjp':r['votes_BJP'],'share_bjp':None,'votes_other_nota':r['votes_other_nota'],'source_line':i+2,'source_metadata':r} for i,r in enumerate(raw)]
  async def batch(payload,name):
   async with rt.session() as s:
    result=await create_import_batch(s,acting_root_admin=actor,election_id=election,source_file=name,rows=payload)
    bid=result['batch']['batch_id'] if 'batch' in result else result['batch_id']
    validation=await validate_import_batch(s,bid,acting_root_admin=actor)
    check(name+' validates without geographic classification',validation['summary']['failed']==0,validation['summary'])
    return bid
  async def commit(bid):
   async with rt.session() as s:return await commit_import_batch(s,bid,acting_root_admin=actor,reason='Disposable village consolidation test',confirm=True)
  bid=await batch(rows,'ac41-amroha-2022.csv');result=await commit(bid)
  check('all AC41 booths promoted',result['summary']['booths_created']==366,result['summary'])
  async with rt.session() as s:
   village_names=set((await s.execute(sa.text('select name from villages where ac_no=41'))).scalars())
   check('112 exact names retained',village_names=={r['village'] for r in raw})
   check('every imported booth has same-AC village',(await s.execute(sa.text('select count(*) from election_booths b join villages v on v.village_id=b.village_id where v.ac_no=b.ac_no'))).scalar_one()==366)
   totals=(await s.execute(sa.text('select sum(votes_polled),sum(valid_votes),sum(votes_bjp),sum(votes_samajwadi),sum(votes_bsp),sum(votes_inc),sum(votes_aap),sum(votes_asp),sum(votes_nota) from booth_results'))).one()
   expected=[sum(int(r[k] or 0) for r in raw) for k in ['votes_polled','valid_votes','votes_BJP','votes_SP','votes_BSP','votes_INC','votes_AAP','votes_ASP','votes_NOTA']]
   check('supported vote totals equal original CSV',[int(x or 0) for x in totals]==expected,dict(zip(['polled','valid','bjp','sp','bsp','inc','aap','asp','nota'],expected)))
   preserved=(await s.execute(sa.text("select updated_value->'source_rows' from root_admin_audit_logs where entity_type='import_batch' and entity_id=:bid and action='IMPORT_BATCH_UPLOAD'"),{'bid':str(bid)})).scalar_one()
   check('all original CSV columns and identifiers retained in upload audit',[r['source_metadata'] for r in preserved]==raw)
   old_ids=(await s.execute(sa.text('select booth_id,village_id,source_line from election_booths order by booth_id'))).all()
  again=await commit(bid);check('same batch commit idempotent',again['summary']['idempotent'])
  bid2=await batch(rows,'ac41-repeat.csv');await commit(bid2)
  async with rt.session() as s:
   new_ids=(await s.execute(sa.text('select booth_id,village_id,source_line from election_booths order by booth_id'))).all()
   check('repeat upload preserves booth and village IDs/provenance',new_ids==old_ids)
   check('repeat upload creates no duplicate villages',(await s.execute(sa.text('select count(*) from villages'))).scalar_one()==112)
  altered=[{**rows[0],'votes_bjp':str(int(rows[0]['votes_bjp'])+1)}]
  bad=await batch(altered,'conflicting-results.csv')
  try:await commit(bad)
  except ValueError as ex:check('historical result overwrite refused','historical election results' in str(ex))
  else:check('historical result overwrite refused',False)
  badmap=await batch([{**rows[0],'village':'__different_mapping__'}],'conflicting-mapping.csv')
  try:await commit(badmap)
  except ValueError as ex:check('existing village reassignment refused','existing village mapping' in str(ex))
  else:check('existing village reassignment refused',False)
  names=['QURESHI','DANISHMANDAN','WARD NO. 12','RAMPUR MANIHARAN NAGAR PANCHAYAT','QURESHI EAST','']
  samples=[{'ac_no':'42','booth_no':str(i+1),'village':name or None,'source_line':i+2,'source_metadata':{'original_name':name}} for i,name in enumerate(names)]
  sample_id=await batch(samples,'village-name-examples.csv');await commit(sample_id)
  # Exact same name in another AC must remain a different Village identifier.
  same=await batch([{'ac_no':'41','booth_no':'9001','village':'QURESHI','source_line':2}],'same-name-other-ac.csv');await commit(same)
  async with rt.session() as s:
   check('administrative names and similar names stay separate',(await s.execute(sa.text("select count(*) from villages where ac_no=42"))).scalar_one()==5)
   check('same name isolated per AC',(await s.execute(sa.text("select count(distinct village_id) from villages where name='QURESHI'"))).scalar_one()==2)
   unresolved=(await s.execute(sa.text('select warning_rows,error_summary from import_batches where batch_id=:bid'),{'bid':sample_id})).one()
   check('blank name preserved unmapped for review',unresolved.warning_rows==1 and len(unresolved.error_summary['unmapped_villages'])==1)
   check('no invented codes or geometries',(await s.execute(sa.text('select count(*) from villages where gis_object is not null or location is not null or village_code is not null'))).scalar_one()==0)
   check('failed mapping import rolls back newly created village',(await s.execute(sa.text("select count(*) from villages where name='__different_mapping__'"))).scalar_one()==0)
  OUT.write_text(json.dumps({'fixture':str(FIXTURE),'fixture_sha256':hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),'source_rows':len(raw),'distinct_names':len({r['village'] for r in raw}),'checks':checks},indent=2,default=str)+'\n')
 finally:await rt.dispose()
asyncio.run(main())
