"""Phase 2 contracts independent of provider connectivity."""
import unittest
import subprocess,sys
from unittest.mock import AsyncMock
from electoral_db import models
from electoral_db.legacy_models import Base as LegacyBase
from electoral_db.database_compatibility import (
  clear_compatibility_caches,
  detect_party_vote_mode,
  project_application_sql,
)

class CurrentLegacyModelsTests(unittest.TestCase):
 def test_current_catalog_import_before_public_models(self):
  result=subprocess.run([sys.executable,'-c','import electoral_db.application_models; from electoral_db.models import Base, CallCentreUser, AuthRoles; assert len(Base.metadata.tables)==26'],capture_output=True)
  self.assertEqual(result.returncode,0,result.stderr.decode())
 def test_active_metadata_expands_auth_without_mutating_baseline(self):
  self.assertEqual(len(models.Base.metadata.tables),26)
  self.assertEqual(len(LegacyBase.metadata.tables),19)
  self.assertNotIn('is_active',LegacyBase.metadata.tables['call_centre_user'].c)
  self.assertIn('is_active',models.CallCentreUser.__table__.c)
  self.assertTrue(models.CallCentreUser.pid.identity.always)
  self.assertNotIn('ac_no',models.UserRoleAssignments.__table__.c)
 def test_native_geography_and_wide_vote_queries_pass_through(self):
  sql='WITH b AS (SELECT $1::bigint AS id) SELECT d.state_name,vb.vil_lgd,br.votes_bjp FROM districts d JOIN village_boundaries vb ON true JOIN booth_results br ON true'
  actual,needs=project_application_sql(sql,party_mode='legacy',schema_mode='legacy')
  self.assertEqual(actual,sql);self.assertTrue(needs)

class SafeOptionalTableDetectionTests(unittest.IsolatedAsyncioTestCase):
 def setUp(self):
  clear_compatibility_caches()
 def tearDown(self):
  clear_compatibility_caches()
 async def test_absent_normalized_table_is_not_queried(self):
  class Catalog:
   def mappings(self):return self
   def one(self):return {'has_nf':False,'has_legacy_col':True}
  class Present:
   def scalar(self):return True
  connection=AsyncMock();connection.exec_driver_sql.side_effect=[Catalog(),Present()]
  self.assertEqual(await detect_party_vote_mode(connection),'legacy')
  statements=[args.args[0] for args in connection.exec_driver_sql.call_args_list]
  self.assertFalse(any('FROM public.booth_votes' in q for q in statements))
 async def test_absent_both_sources_is_truthfully_unavailable(self):
  class Catalog:
   def mappings(self):return self
   def one(self):return {'has_nf':False,'has_legacy_col':False}
  connection=AsyncMock();connection.exec_driver_sql.return_value=Catalog()
  self.assertEqual(await detect_party_vote_mode(connection),'none')
  self.assertEqual(connection.exec_driver_sql.await_count,1)
 async def test_party_vote_mode_is_cached_for_process(self):
  class Catalog:
   def mappings(self):return self
   def one(self):return {'has_nf':False,'has_legacy_col':False}
  connection=AsyncMock();connection.exec_driver_sql.return_value=Catalog()
  self.assertEqual(await detect_party_vote_mode(connection),'none')
  self.assertEqual(await detect_party_vote_mode(connection),'none')
  self.assertEqual(connection.exec_driver_sql.await_count,1)
