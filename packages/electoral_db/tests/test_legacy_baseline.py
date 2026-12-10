"""Legacy schema contracts and pre-connection safeguards (no database access)."""
import unittest
from geoalchemy2 import Geometry
from electoral_db.baseline import (
 AUTHORIZED_REMOTE_APPROVAL,
 AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL,
 AUTHORIZED_REMOTE_FINAL_PROD_DB,
 AUTHORIZED_REMOTE_FINAL_PROD_HOST,
 AUTHORIZED_REMOTE_PREPROD_DB,
 AUTHORIZED_REMOTE_PREPROD_HOST,
 authorize_remote_final_prod,
 authorize_remote_preprod,
 remote_final_prod_authorization,
 remote_preprod_authorization,
 require_target,
)
from electoral_db import legacy_models as models
from electoral_db import models as current_models

class LegacyBaselineTests(unittest.TestCase):
 def test_remote_and_reference_targets_rejected_before_connect(self):
  for host,port,db in [('remote.invalid',5432,'neondb'),('127.0.0.1',55433,'electoral_intelligence_dev_pg36'),('127.0.0.1',55432,'electoral_intelligence_dev'),('127.0.0.1',55434,'unregistered')]:
   with self.subTest(db=db),self.assertRaises(RuntimeError):require_target(f'postgresql://postgres@{host}:{port}/{db}',write=True)
 def test_source_is_read_only_and_query_overrides_are_rejected(self):
  u='postgresql://postgres@127.0.0.1:55434/legacy_source_01'
  self.assertEqual(require_target(u),'legacy_source_01')
  with self.assertRaises(RuntimeError):require_target(u,write=True)
  with self.assertRaises(RuntimeError):require_target(u+'?host=remote.invalid')
 def test_authorized_remote_preprod_allowlist_is_fail_closed(self):
  authorized=f'postgresql://neondb_owner@{AUTHORIZED_REMOTE_PREPROD_HOST}:5432/{AUTHORIZED_REMOTE_PREPROD_DB}?sslmode=require'
  with self.assertRaises(RuntimeError):
   require_target(authorized,write=True)
  with remote_preprod_authorization(host=AUTHORIZED_REMOTE_PREPROD_HOST,database=AUTHORIZED_REMOTE_PREPROD_DB,approval=AUTHORIZED_REMOTE_APPROVAL):
   self.assertEqual(require_target(authorized,write=True),AUTHORIZED_REMOTE_PREPROD_DB)
   with self.assertRaises(RuntimeError):
    require_target(f'postgresql://neondb_owner@ep-tiny-rice-biag0wpz.c-5.ap-southeast-1.aws.neon.tech:5432/{AUTHORIZED_REMOTE_PREPROD_DB}?sslmode=require',write=True)
   with self.assertRaises(RuntimeError):
    require_target(f'postgresql://neondb_owner@{AUTHORIZED_REMOTE_FINAL_PROD_HOST}:5432/{AUTHORIZED_REMOTE_FINAL_PROD_DB}?sslmode=require',write=True)
  with self.assertRaises(RuntimeError):
   require_target(authorized,write=True)
 def test_authorized_remote_final_prod_allowlist_is_fail_closed(self):
  authorized=f'postgresql://neondb_owner@{AUTHORIZED_REMOTE_FINAL_PROD_HOST}:5432/{AUTHORIZED_REMOTE_FINAL_PROD_DB}?sslmode=require'
  with self.assertRaises(RuntimeError):
   require_target(authorized,write=True)
  with remote_final_prod_authorization(host=AUTHORIZED_REMOTE_FINAL_PROD_HOST,database=AUTHORIZED_REMOTE_FINAL_PROD_DB,approval=AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL):
   self.assertEqual(require_target(authorized,write=True),AUTHORIZED_REMOTE_FINAL_PROD_DB)
   with self.assertRaises(RuntimeError):
    require_target(f'postgresql://neondb_owner@{AUTHORIZED_REMOTE_PREPROD_HOST}:5432/{AUTHORIZED_REMOTE_PREPROD_DB}?sslmode=require',write=True)
   with self.assertRaises(RuntimeError):
    require_target(f'postgresql://neondb_owner@ep-tiny-rice-biag0wpz.c-5.ap-southeast-1.aws.neon.tech:5432/neondb?sslmode=require',write=True)
   with self.assertRaises(RuntimeError):
    require_target(f'postgresql://neondb_owner@ep-red-feather-biy9axgx.c-5.ap-southeast-1.aws.neon.tech:5432/neondb?sslmode=require',write=True)
  with self.assertRaises(RuntimeError):
   require_target(authorized,write=True)
 def test_final_prod_and_preprod_approvals_are_not_interchangeable(self):
  with self.assertRaises(RuntimeError):
   authorize_remote_final_prod(host=AUTHORIZED_REMOTE_FINAL_PROD_HOST,database=AUTHORIZED_REMOTE_FINAL_PROD_DB,approval=AUTHORIZED_REMOTE_APPROVAL)
  with self.assertRaises(RuntimeError):
   authorize_remote_preprod(host=AUTHORIZED_REMOTE_PREPROD_HOST,database=AUTHORIZED_REMOTE_PREPROD_DB,approval=AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL)
  with self.assertRaises(RuntimeError):
   authorize_remote_final_prod(host=AUTHORIZED_REMOTE_PREPROD_HOST,database=AUTHORIZED_REMOTE_FINAL_PROD_DB,approval=AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL)
  with self.assertRaises(RuntimeError):
   authorize_remote_preprod(host=AUTHORIZED_REMOTE_FINAL_PROD_HOST,database=AUTHORIZED_REMOTE_PREPROD_DB,approval=AUTHORIZED_REMOTE_APPROVAL)
  with self.assertRaises(RuntimeError):
   authorize_remote_final_prod(host=AUTHORIZED_REMOTE_FINAL_PROD_HOST,database='postgres',approval=AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL)
  with self.assertRaises(RuntimeError):
   authorize_remote_final_prod(host=AUTHORIZED_REMOTE_FINAL_PROD_HOST+'-pooler.c-5.ap-southeast-1.aws.neon.tech',database=AUTHORIZED_REMOTE_FINAL_PROD_DB,approval=AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL)
 def test_deferred_models_do_not_register_as_legacy_tables(self):
  for cls in [current_models.AuthRoles,current_models.UserRoleAssignments,current_models.RootAdmins,current_models.RootAdminAuditLogs]:
   self.assertNotIn(cls.__table__.name,models.Base.metadata.tables)
   self.assertIsNot(cls.metadata,models.Base.metadata)
  for deferred in ('states','urban_wards','booth_votes','booth_history'):
   self.assertNotIn(deferred,current_models.Base.metadata.tables)
   self.assertNotIn(deferred,models.Base.metadata.tables)
  self.assertFalse(hasattr(current_models,'preserved_improved'))
 def test_historical_identity_and_nullable_station_contract(self):
  self.assertEqual(str(models.ElectionBooths.booth_no.type),'TEXT')
  self.assertTrue(models.ElectionBooths.ps_id.nullable)
  self.assertTrue(models.ElectionBooths.booth_id.identity.always)
  self.assertFalse(models.Call.cid.identity.always)
  self.assertEqual(list(models.CallCentreUser.__table__.c.keys()),['pid','username','hashed_password','salt','role'])
 def test_geometry_preserves_specific_type_and_srid(self):
  self.assertIsInstance(models.Ac.gis_boundary.type,Geometry)
  self.assertEqual(models.Ac.gis_boundary.type.geometry_type,'MULTIPOLYGON')
  self.assertEqual(models.Ac.gis_boundary.type.srid,4326)
  self.assertEqual(models.Call.location.type.geometry_type,'POINT')
