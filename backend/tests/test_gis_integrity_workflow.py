"""Real Budhana pre-correction clone tests. Never accept a remote database target."""
import concurrent.futures
import json
import os
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from uuid import uuid4

from sqlalchemy.engine import make_url

URL = os.getenv("GIS_INTEGRITY_TEST_DATABASE_URL", "")
if URL:
    import psycopg  # Existing electoral-db migration/test extra, not a runtime dependency.
else:
    psycopg = None


@unittest.skipUnless(URL, "Requires explicitly selected isolated Budhana clone")
class GisIntegrityWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = make_url(URL)
        if (target.host,target.port,target.database)!=("127.0.0.1",55434,"legacy_gis_integrity"):
            raise RuntimeError("Refusing non-disposable integration-test target")
        os.environ.update(DATABASE_URL=URL,AUTH_JWT_SECRET="gis-integrity-local-regular-secret-20261214",
                          ROOT_ADMIN_JWT_SECRET="gis-integrity-local-root-secret-20261214")
        from electoral_db.auth import hash_password_with_new_salt
        hashed,salt = hash_password_with_new_salt("Gis-integrity-local-2026!")
        with psycopg.connect(URL) as c:
            c.execute("INSERT INTO root_admins(root_admin_id,username,hashed_password,salt) VALUES(-110001,'gis_integrity_admin',%s,%s) ON CONFLICT(username) DO UPDATE SET hashed_password=excluded.hashed_password,salt=excluded.salt",(hashed,salt))
        from fastapi.testclient import TestClient
        from app.main import app
        cls.client = TestClient(app)
        cls.client.__enter__()
        login = cls.client.post("/api/root-admin/login",json={"username":"gis_integrity_admin","password":"Gis-integrity-local-2026!"})
        assert login.status_code==200,login.text
        cls.headers={"Authorization":"Bearer "+login.json()["access_token"]}
        cls.prefix="/api/root-admin/gis-integrity"
        cls.out=Path("audits/gis-integrity-module");cls.out.mkdir(parents=True,exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None,None,None)

    def api(self,path,body=None,expected=200):
        r = self.client.get(self.prefix+path,headers=self.headers) if body is None else self.client.post(self.prefix+path,headers=self.headers,json=body)
        self.assertEqual(r.status_code,expected,r.text[:2000])
        return r.json()

    def audit(self):
        audit = self.api("/audits",{"ac_no":11},202)
        for _ in range(600):
            audit=self.api("/audits/"+audit["audit_id"])
            if audit["status"] in ("completed","failed"):break
            time.sleep(.1)
        self.assertEqual(audit["status"],"completed",audit)
        return audit

    def preview(self,audit,**extra):
        return self.api("/plans/preview",dict(ac_no=11,audit_id=audit["audit_id"],all_verified=True,
            reason="Isolated Budhana reference: independently verified redundant source copies",**extra),201)

    def approve(self,p):
        return self.api(f"/plans/{p['plan_id']}/approve",dict(ac_no=11,expected_version=p["version"],
            digest=p["digest"],confirmation="APPLY AC 11",reason="Reviewed original source identity and all dependencies"))

    def apply(self,p,expected=200):
        return self.api(f"/plans/{p['plan_id']}/apply",dict(ac_no=11,expected_version=p["version"],reason="Execute isolated correction validation"),expected)

    def rollback(self,p):
        return self.api(f"/plans/{p['plan_id']}/rollback",dict(ac_no=11,expected_version=p["version"],
            confirmation="ROLLBACK AC 11",reason="Restore the exact pre-correction local fixture"))

    def source_hashes(self):
        with psycopg.connect(URL) as c:
            names=[r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename NOT LIKE 'gis_%' AND tablename NOT IN ('ac_boundary_versions','root_admin_audit_logs','root_admins','spatial_ref_sys') ORDER BY 1")]
            return {n:c.execute(f'SELECT count(*),md5(COALESCE(string_agg(h,\'\' ORDER BY h),\'\')) FROM (SELECT md5(row_to_json(r)::text) h FROM public."{n}" r) h').fetchone() for n in names}

    def test_01_read_only_detection_and_complete_correction_rollback(self):
        before=self.source_hashes()
        a=self.audit()
        self.assertEqual(before,self.source_hashes())
        self.assertEqual(a["summary"]["verified_redundant_copies"],91)
        self.assertEqual(a["summary"]["cross_ac_duplicate"],74)
        self.assertEqual(a["summary"]["same_ac_duplicate"],17)
        self.assertEqual(a["summary"]["missing_village_links"],193)
        self.assertEqual(a["summary"]["missing_booth_villages"],138)
        p=self.preview(a)
        self.assertEqual(p["preview"]["boundaries_before"],215)
        self.assertEqual(p["preview"]["boundaries_after"],124)
        self.assertEqual(p["preview"]["cross_ac_copies"],74)
        self.assertEqual(p["preview"]["same_ac_copies"],17)
        snapshot=self.api(f"/plans/{p['plan_id']}/snapshot")
        self.assertEqual(len(snapshot["snapshot"]["rows"]),91)
        self.api(f"/plans/{p['plan_id']}/apply",dict(ac_no=11,expected_version=1,reason="Unapproved correction must be refused"),409)
        p=self.apply(self.approve(p))
        try:
            check=self.api(f"/plans/{p['plan_id']}/validate",{"ac_no":11})
            self.assertTrue(check["matches_committed_state"])
            self.assertTrue(check["historical_results_unchanged"])
            self.assertEqual([(x["election_year"],x["booths"],x["results"],x["votes_polled"]) for x in check["elections"]],[(2017,350,350,"240598"),(2022,404,404,"253080")])
            self.assertTrue(self.apply(p)["idempotent"])
        finally:
            p=self.rollback(p)
        self.assertEqual(before,self.source_hashes())
        self.assertTrue(self.api(f"/plans/{p['plan_id']}/validate",{"ac_no":11})["matches_committed_state"])
        self.out.joinpath("complete-workflow.json").write_text(json.dumps({"audit":a,"plan":p},indent=2)+"\n")

    def test_02_stale_plan_and_cross_ac_refused(self):
        a=self.audit();p=self.preview(a);p=self.approve(p)
        self.api(f"/plans/{p['plan_id']}/apply",dict(ac_no=12,expected_version=p["version"],reason="Cross AC scope must fail"),409)
        with psycopg.connect(URL) as c:
            original=c.execute("SELECT sentiment FROM villages WHERE village_id=3463").fetchone()[0]
            c.execute("UPDATE villages SET sentiment='__integrity_stale_fixture__' WHERE village_id=3463")
        try:self.apply(p,409)
        finally:
            with psycopg.connect(URL) as c:c.execute("UPDATE villages SET sentiment=%s WHERE village_id=3463",(original,))

    def test_03_new_dependency_prevents_cascade(self):
        a=self.audit();p=self.approve(self.preview(a))
        with psycopg.connect(URL) as c:
            c.execute("CREATE TABLE public.__gis_integrity_dependency(objectid bigint REFERENCES village_boundaries(objectid) ON DELETE CASCADE)")
            c.execute("INSERT INTO public.__gis_integrity_dependency VALUES(588432)")
        try:
            self.apply(p,409)
            with psycopg.connect(URL) as c:self.assertEqual(c.execute("SELECT count(*) FROM village_boundaries WHERE ac_no=11 AND name ~ '^Locality [0-9]+$'").fetchone()[0],91)
        finally:
            with psycopg.connect(URL) as c:c.execute("DROP TABLE public.__gis_integrity_dependency")

    def test_04_concurrent_apply_is_single_effect(self):
        before=self.source_hashes();p=self.approve(self.preview(self.audit()))
        body=dict(ac_no=11,expected_version=p["version"],reason="Concurrent local correction protection")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(lambda _:self.client.post(self.prefix+f"/plans/{p['plan_id']}/apply",headers=self.headers,json=body),range(2)))
        self.assertIn(200,[r.status_code for r in result])
        self.assertTrue(all(r.status_code in (200,409) for r in result))
        p=self.api(f"/plans/{p['plan_id']}")
        self.rollback(p)
        self.assertEqual(before,self.source_hashes())

    def test_05_manual_existing_relationship_with_rollback(self):
        before=self.source_hashes();a=self.audit()
        issue=self.api(f"/audits/{a['audit_id']}/issues?category=village_without_boundary&page_size=100")["items"]
        target=next(i for i in issue if i["entity_id"]==3463)
        p=self.api("/plans/preview",dict(ac_no=11,audit_id=a["audit_id"],kind="boundary_village_link",
            issue_ids=[target["issue_id"]],entity_id=25486,village_id=3463,
            reason="ISOLATED TEST FIXTURE ONLY: explicit reviewed existing-identity association; do not apply remotely"),201)
        p=self.apply(self.approve(p));self.rollback(p)
        self.assertEqual(before,self.source_hashes())

    def test_06_authorization_and_audit_scope(self):
        self.assertIn(self.client.get(self.prefix+"/audits?ac_no=11").status_code,(401,403))
        self.api("/plans/preview",dict(ac_no=11,audit_id=str(uuid4()),all_verified=True,reason="Unknown audit must not create any correction"),404)
        a=self.audit()
        self.api("/plans/preview",dict(ac_no=12,audit_id=a["audit_id"],all_verified=True,reason="Other AC scope must never be inferred from this audit"),409)

    def test_07_post_validation_failure_rolls_back_complete_transaction(self):
        before=self.source_hashes();p=self.approve(self.preview(self.audit()))
        with patch("app.root_admin.services.gis_integrity.corrections.preserved",return_value=False):
            self.apply(p,409)
        self.assertEqual(before,self.source_hashes())
        self.assertEqual(self.api(f"/plans/{p['plan_id']}")["status"],"approved")

    def test_08_review_veto_and_wrong_confirmation(self):
        a=self.audit();p=self.preview(a)
        self.api(f"/plans/{p['plan_id']}/approve",dict(ac_no=11,expected_version=p["version"],digest=p["digest"],
            confirmation="APPLY AC 12",reason="Wrong confirmation cannot approve selected AC"),422)
        p=self.approve(p)
        issue=self.api(f"/audits/{a['audit_id']}/issues?eligible=true")["items"][0]
        self.api(f"/audits/{a['audit_id']}/issues/{issue['issue_id']}/review",dict(ac_no=11,disposition="needs_evidence",evidence="Local test: administrator defers this identity pending an authoritative record"))
        self.apply(p,409)

    def test_09_manual_booth_relationship_and_stale_rollback(self):
        before=self.source_hashes();a=self.audit()
        issue=self.api(f"/audits/{a['audit_id']}/issues?category=booth_without_village")["items"][0]
        p=self.api("/plans/preview",dict(ac_no=11,audit_id=a["audit_id"],kind="booth_village_link",issue_ids=[issue["issue_id"]],
            entity_id=issue["entity_id"],village_id=3463,reason="ISOLATED TEST ONLY: explicitly selected existing village fixture; no remote mapping"),201)
        p=self.apply(self.approve(p))
        with psycopg.connect(URL) as c:
            old=c.execute("SELECT sentiment FROM villages WHERE village_id=3463").fetchone()[0]
            c.execute("UPDATE villages SET sentiment='__rollback_stale_fixture__' WHERE village_id=3463")
        try:
            self.api(f"/plans/{p['plan_id']}/rollback",dict(ac_no=11,expected_version=p["version"],confirmation="ROLLBACK AC 11",reason="Later data change must block rollback"),409)
        finally:
            with psycopg.connect(URL) as c:c.execute("UPDATE villages SET sentiment=%s WHERE village_id=3463",(old,))
            self.rollback(p)
        self.assertEqual(before,self.source_hashes())

    def test_10_abandoned_worker_lease_is_recovered(self):
        before=self.source_hashes();audit_id=uuid4()
        with psycopg.connect(URL) as c:
            c.execute("INSERT INTO gis_integrity_audits(audit_id,ac_no,requested_by,status,progress,phase,lease_id,heartbeat_at) VALUES(%s,11,-110001,'running',20,'Abandoned test worker',%s,now()-interval '120 seconds')",(audit_id,uuid4()))
        for _ in range(600):
            a=self.api('/audits/'+str(audit_id))
            if a['status'] in ('completed','failed'):break
            time.sleep(.1)
        self.assertEqual(a['status'],'completed',a)
        self.assertEqual(before,self.source_hashes())
