"""End-to-end isolated clone integration tests for Shamli AC-10 Option A, Dedicated GIS Worker, Queue & Exceptions."""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
WORKER_PKG = ROOT / "workers/gis_worker"
for p in (BACKEND, WORKER_PKG):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

URL = os.getenv("GIS_INTEGRITY_TEST_DATABASE_URL", "")
if URL:
    import psycopg
else:
    psycopg = None


def _source_hashes(dsn: str) -> dict[str, str]:
    queries = {
        "ac": "SELECT ac_no,district_code,name,geojson_name,encode(ST_AsEWKB(gis_boundary),'hex') FROM public.ac ORDER BY ac_no",
        "districts": "SELECT district_code,district_lgd,name,encode(ST_AsEWKB(gis_boundary),'hex') FROM public.districts ORDER BY district_code",
        "vb": "SELECT objectid,ac_no,district_code,name,village_id,vil_lgd,encode(ST_AsEWKB(gis_object),'hex') FROM public.village_boundaries ORDER BY objectid",
        "links": "SELECT boundary_objectid,village_id,match_method FROM public.village_boundary_village_links ORDER BY boundary_objectid,village_id",
        "villages": "SELECT village_id,ac_no,name FROM public.villages ORDER BY village_id",
        "eb": "SELECT booth_id,ac_no,election_id,ps_id,village_id,booth_no FROM public.election_booths ORDER BY booth_id",
        "br": "SELECT booth_id,electors,votes_polled,valid_votes,votes_bjp,votes_rld,votes_samajwadi,votes_bsp,votes_inc FROM public.booth_results ORDER BY booth_id",
    }
    out: dict[str, str] = {}
    with psycopg.connect(dsn) as conn:
        for key, sql in queries.items():
            h = hashlib.sha256()
            for row in conn.execute(sql):
                h.update(repr(row).encode())
            out[key] = h.hexdigest()
    return out


@unittest.skipUnless(URL, "Requires GIS_INTEGRITY_TEST_DATABASE_URL pointing to isolated local clone")
class ShamliAc10GisRepairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = make_url(URL)
        if (target.host, target.port, target.database) != ("127.0.0.1", 55434, "legacy_gis_integrity"):
            raise RuntimeError("Refusing non-disposable integration-test target")
        cls._prev_embedded = os.environ.get("GIS_EMBEDDED_WORKER")
        os.environ.update(
            DATABASE_URL=URL,
            AUTH_JWT_SECRET="gis-integrity-local-regular-secret-20261214",
            ROOT_ADMIN_JWT_SECRET="gis-integrity-local-root-secret-20261214",
            GIS_EMBEDDED_WORKER="false",
            DB_POOL_MIN_SIZE="2",
            DB_POOL_MAX_SIZE="6",
        )
        cls.initial_hashes = _source_hashes(URL)
        from electoral_db.auth import hash_password_with_new_salt

        hashed, salt = hash_password_with_new_salt("Gis-integrity-local-2026!")
        with psycopg.connect(URL) as c:
            c.execute(
                "INSERT INTO public.root_admins(root_admin_id,username,hashed_password,salt) "
                "VALUES(-110001,'gis_integrity_admin',%s,%s) "
                "ON CONFLICT(username) DO UPDATE SET hashed_password=excluded.hashed_password,salt=excluded.salt",
                (hashed, salt),
            )
            c.commit()

        from app.main import app

        cls.client = TestClient(app)
        cls.client.__enter__()
        login = cls.client.post(
            "/api/root-admin/login",
            json={"username": "gis_integrity_admin", "password": "Gis-integrity-local-2026!"},
        )
        assert login.status_code == 200, login.text
        cls.headers = {"Authorization": "Bearer " + login.json()["access_token"]}
        cls.prefix = "/api/root-admin/gis-integrity"

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        if cls._prev_embedded is None:
            os.environ.pop("GIS_EMBEDDED_WORKER", None)
        else:
            os.environ["GIS_EMBEDDED_WORKER"] = cls._prev_embedded

    def api(self, method: str, path: str, body=None, expected=200):
        url = self.prefix + path
        if method == "GET":
            r = self.client.get(url, headers=self.headers)
        elif method == "POST":
            r = self.client.post(url, headers=self.headers, json=body)
        else:
            raise ValueError(method)
        self.assertEqual(r.status_code, expected, f"{method} {path} -> {r.status_code}: {r.text[:1500]}")
        return r.json()

    def _run_dedicated_worker_once(self, *, ai_mode="deterministic", mock_ai=False):
        from electoral_db import DatabaseSettings, create_runtime
        from gis_worker.config import WorkerConfig
        from gis_worker.orchestrator import GisWorkerOrchestrator
        from app.root_admin.services.gis_integrity.ai_providers import AiConfig, AiProviderFactory, GeminiProviderAdapter
        from app.root_admin.services.gis_integrity.ai_providers import AiReasoningOutput

        async def _go():
            rt = create_runtime(DatabaseSettings.from_environment())
            try:
                with patch.dict(
                    os.environ,
                    {
                        "GIS_AI_MODE": ai_mode,
                        "GEMINI_API_KEY": "AIzaSyShamliTestKey00000000000000" if mock_ai else "",
                        "GIS_AI_ENABLED": "true" if mock_ai else "false",
                    },
                ):
                    factory = AiProviderFactory(AiConfig.from_env())
                    orch = GisWorkerOrchestrator(rt, config=WorkerConfig.from_env(worker_id="test-worker-shamli"), ai_factory=factory)
                    await orch.upsert_heartbeat("online")
                    if mock_ai:
                        async def fake_gen(self_adapter, sys_prompt, user_prompt):
                            # Parse finding_id & first evidence_id directly from prompt
                            import re
                            fid = re.search(r"issue_id:\s*([0-9a-f\-]+)", user_prompt).group(1)
                            eid = re.search(r'"evidence_id":\s*"([0-9a-f\-]+)"', user_prompt).group(1)
                            from app.root_admin.services.gis_integrity.ai_providers import AiCallResult

                            out = AiReasoningOutput(
                                finding_id=fid,
                                proposed_classification="requires_manual_verification",
                                referenced_evidence_ids=[eid],
                                reasoning_summary="Verified against normalized evidence pack for Shamli audit.",
                                proposed_action_type="manual_verification",
                                unresolved_evidence=[],
                                requires_manual_verification=True,
                            )
                            return AiCallResult(
                                provider="gemini",
                                model="gemini-2.5-flash",
                                ok=True,
                                parsed=out,
                                prompt_tokens=150,
                                completion_tokens=40,
                                total_tokens=190,
                                estimated_cost_usd=0.000046,
                                latency_ms=18,
                            )

                        with patch.object(GeminiProviderAdapter, "generate_structured", fake_gen):
                            ran = await orch.claim_and_run_once()
                    else:
                        ran = await orch.claim_and_run_once()
                    await orch.upsert_heartbeat("stopped")
                    orch.process_pool.stop()
                    return ran
            finally:
                await rt.dispose()

        return asyncio.run(_go())

    def test_01_shamli_baseline_matches_audit_metrics(self):
        with psycopg.connect(URL) as c:
            row = c.execute(
                """
                SELECT ROUND((ST_Area(a.gis_boundary::geography)/1e6)::numeric, 4) AS ac_km2,
                       ROUND((ST_Area(ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography)/1e6)::numeric, 4) AS ext_km2,
                       ROUND((100.0 * ST_Area(ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography)
                              / ST_Area(a.gis_boundary::geography))::numeric, 2) AS ext_pct
                FROM public.ac a JOIN public.districts d ON d.district_code=a.district_code
                WHERE a.ac_no=10
                """
            ).fetchone()
            self.assertEqual(float(row[0]), 342.4638)
            self.assertEqual(float(row[1]), 76.4163)
            self.assertEqual(float(row[2]), 22.31)

            contrib_ac10 = c.execute(
                """
                WITH ext AS (
                    SELECT ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary)) AS geom
                    FROM public.ac a JOIN public.districts d ON d.district_code=a.district_code WHERE a.ac_no=10
                )
                SELECT count(*) FROM public.village_boundaries vb, ext
                WHERE vb.ac_no=10 AND ST_Intersects(vb.gis_object, ext.geom)
                  AND ST_Area(ST_Intersection(ST_MakeValid(vb.gis_object), ext.geom)::geography)/1e6 > 0.01
                """
            ).fetchone()[0]
            self.assertEqual(int(contrib_ac10), 28)

            contrib_all = c.execute(
                """
                WITH ext AS (
                    SELECT ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary)) AS geom
                    FROM public.ac a JOIN public.districts d ON d.district_code=a.district_code WHERE a.ac_no=10
                )
                SELECT count(*) FROM public.village_boundaries vb, ext
                WHERE ST_Intersects(vb.gis_object, ext.geom)
                  AND ST_Area(ST_Intersection(ST_MakeValid(vb.gis_object), ext.geom)::geography)/1e6 > 0.01
                """
            ).fetchone()[0]
            # Pre-correction Budhana clone includes 8 extra AC-11 rows (59 total; 51 on post-Budhana Neon)
            self.assertIn(int(contrib_all), (51, 59))

            flagged = c.execute(
                """
                SELECT count(*) FROM public.ac a JOIN public.districts d ON d.district_code=a.district_code
                WHERE a.gis_boundary IS NOT NULL AND d.gis_boundary IS NOT NULL
                  AND 100.0 * ST_Area(ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography)
                      / ST_Area(a.gis_boundary::geography) >= 5.0
                """
            ).fetchone()[0]
            self.assertEqual(int(flagged), 29)

        # Verify read-only boundary-audit API endpoint
        ba = self.client.get("/api/root-admin/data-quality/ac/10/boundary-audit", headers=self.headers).json()
        self.assertAlmostEqual(ba["ac_total_km2"], 342.4638, places=3)
        self.assertAlmostEqual(ba["outside_km2"], 76.4163, places=3)
        self.assertAlmostEqual(ba["outside_pct"], 22.31, places=2)

    def test_02_queue_idempotency_cancel_retry_and_lease_recovery(self):
        ikey = f"shamli-idem-{uuid4().hex[:8]}"
        j1 = self.api("POST", "/jobs", {"scope_type": "ac", "ac_no": 10, "ai_mode": "deterministic", "idempotency_key": ikey}, expected=202)
        j2 = self.api("POST", "/jobs", {"scope_type": "ac", "ac_no": 10, "ai_mode": "deterministic", "idempotency_key": ikey}, expected=202)
        self.assertEqual(j1["job_id"], j2["job_id"])
        self.assertTrue(j2["deduplicated"])

        # Simulate expired lease recovery via fencing token increment
        with psycopg.connect(URL) as c:
            c.execute(
                "UPDATE public.gis_jobs SET status='running', attempt=1, fencing_token=1, lease_id=%s, lease_expires_at=now() - interval '30 seconds' WHERE job_id=%s",
                (uuid4(), UUID(j1["job_id"])),
            )
            c.commit()

        # Worker recovers expired lease and completes cleanly with fencing_token=2
        ran = self._run_dedicated_worker_once(ai_mode="deterministic", mock_ai=False)
        self.assertTrue(ran)
        j_done = self.api("GET", f"/jobs/{j1['job_id']}")
        self.assertEqual(j_done["status"], "completed")
        self.assertEqual(j_done["fencing_token"], 2)
        self.assertEqual(j_done["attempt"], 2)
        self.assertTrue(j_done["result"]["local_geometry_diagnostics"]["shapely_valid"])

        # Test Cancel + Retry on queued job
        jc = self.api("POST", "/jobs", {"scope_type": "ac", "ac_no": 10, "ai_mode": "deterministic"}, expected=202)
        cancelled = self.api("POST", f"/jobs/{jc['job_id']}/cancel")
        self.assertEqual(cancelled["status"], "cancelled")
        retried = self.api("POST", f"/jobs/{jc['job_id']}/retry")
        self.assertEqual(retried["status"], "queued")
        ran2 = self._run_dedicated_worker_once(ai_mode="deterministic", mock_ai=False)
        self.assertTrue(ran2)
        self.assertEqual(self.api("GET", f"/jobs/{jc['job_id']}")["status"], "completed")

    def test_03_option_a_full_lifecycle_ai_hybrid_exception_and_rollback(self):
        # 1. Submit Hybrid AI investigation job via API & execute with dedicated worker
        job = self.api(
            "POST",
            "/jobs",
            {"scope_type": "ac", "ac_no": 10, "ai_mode": "hybrid", "ai_provider": "gemini"},
            expected=202,
        )
        self.assertTrue(self._run_dedicated_worker_once(ai_mode="hybrid", mock_ai=True))
        job_res = self.api("GET", f"/jobs/{job['job_id']}")
        self.assertEqual(job_res["status"], "completed", job_res)
        audit_id = job_res["audit_id"]
        self.assertIsNotNone(audit_id)
        self.assertGreater(job_res["result"]["ai_investigation"]["completed"], 0)

        # Verify normalized evidence & AI runs persisted without leaking keys
        ai_runs = self.api("GET", f"/audits/{audit_id}/ai-runs")
        self.assertGreater(ai_runs["evidence_count"], 0)
        self.assertGreater(len(ai_runs["items"]), 0)
        ws = self.api("GET", "/workers/status")
        self.assertGreater(len(ws["workers"]), 0)

        # 2. Fetch issues & identify Option A items (transfer candidate + 7 verified blank-name items)
        all_issues = self.api("GET", f"/audits/{audit_id}/issues?page=1&page_size=100")["items"]
        transfer = [i for i in all_issues if i["category"] == "ac_territory_transfer_candidate"]
        self.assertEqual(len(transfer), 1)
        self.assertAlmostEqual(transfer[0]["outside_discrepancy_km2"], 33.2229, places=3)
        self.assertAlmostEqual(transfer[0]["transfer_area_km2"], 33.4079, places=3)

        verified_blanks = [i for i in all_issues if i["category"] == "blank_name_boundary" and i["eligible"]]
        self.assertEqual(len(verified_blanks), 7)
        unverified_blanks = [i for i in all_issues if i["category"] == "blank_name_boundary" and not i["eligible"]]
        self.assertEqual(len(unverified_blanks), 2)
        shahpur = [i for i in all_issues if i["entity_id"] == 509935]
        self.assertEqual(len(shahpur), 1)
        self.assertFalse(shahpur[0]["eligible"])

        # Test Evidence Viewer endpoint for transfer finding
        ev_detail = self.api("GET", f"/audits/{audit_id}/issues/{transfer[0]['issue_id']}")
        self.assertTrue(len(ev_detail["normalized_evidence"]) >= 1)

        # 3. Preview & test Rejection on temporary single blank-name plan
        rej_plan = self.api(
            "POST",
            "/plans/preview",
            {
                "ac_no": 10,
                "audit_id": audit_id,
                "kind": "blank_name_repair",
                "issue_ids": [verified_blanks[0]["issue_id"]],
                "reason": "Temporary plan created to verify explicit rejection workflow and ledger.",
            },
            expected=201,
        )
        rejected = self.api(
            "POST",
            f"/plans/{rej_plan['plan_id']}/reject",
            {"ac_no": 10, "expected_version": rej_plan["version"], "reason": "Holding single repair for full Option A batch."},
        )
        self.assertEqual(rejected["status"], "rejected")

        # 4. Preview full Option A (composite_ac_repair: Budhana 8 transfer + 7 blank-name repairs)
        option_a_ids = [transfer[0]["issue_id"], *[b["issue_id"] for b in verified_blanks]]
        plan = self.api(
            "POST",
            "/plans/preview",
            {
                "ac_no": 10,
                "audit_id": audit_id,
                "kind": "composite_ac_repair",
                "issue_ids": option_a_ids,
                "retire_transfer_duplicates": True,
                "reason": "Shamli AC-10 Option A: transfer verified Budhana 8 villages to AC-11 and retire 7 verified blank rows.",
            },
            expected=201,
        )
        pv = plan["preview"]
        self.assertAlmostEqual(pv["ac_area_before_km2"], 342.4638, places=3)
        self.assertAlmostEqual(pv["ac_area_after_km2"], 309.0559, places=3)
        self.assertAlmostEqual(pv["target_ac_area_before_km2"], 487.4324, places=3)
        self.assertAlmostEqual(pv["target_ac_area_after_km2"], 520.8403, places=3)
        self.assertAlmostEqual(pv["transfer_area_km2"], 33.4079, places=3)
        self.assertAlmostEqual(pv["border_sliver_km2"], 0.1849, places=3)
        self.assertEqual(pv["blank_rows_repaired"], 7)

        # Pre-approval validation & guards
        pre_val = self.api("POST", f"/plans/{plan['plan_id']}/validate", {"ac_no": 10})
        self.assertTrue(pre_val["pre_approval_valid"], pre_val)
        self.api("POST", f"/plans/{plan['plan_id']}/apply", {"ac_no": 10, "expected_version": 1, "reason": "unapproved attempt"}, expected=409)
        self.api(
            "POST",
            f"/plans/{plan['plan_id']}/approve",
            {"ac_no": 10, "expected_version": 1, "digest": plan["digest"], "reason": "wrong phrase test", "confirmation": "WRONG"},
            expected=422,
        )

        # Approve -> Apply -> Validate committed state
        approved = self.api(
            "POST",
            f"/plans/{plan['plan_id']}/approve",
            {
                "ac_no": 10,
                "expected_version": plan["version"],
                "digest": plan["digest"],
                "reason": "Approved Shamli AC-10 Option A verified repair after pre-approval validation.",
                "confirmation": "APPLY AC 10",
            },
        )
        applied = self.api(
            "POST",
            f"/plans/{plan['plan_id']}/apply",
            {"ac_no": 10, "expected_version": approved["version"], "reason": "Commit Option A atomic correction."},
        )
        self.assertEqual(applied["status"], "applied")
        self.assertTrue(applied["validation"]["historical_results_unchanged"])

        post_val = self.api("POST", f"/plans/{plan['plan_id']}/validate", {"ac_no": 10})
        self.assertTrue(post_val["matches_committed_state"])
        self.assertTrue(post_val["historical_results_unchanged"])

        # Verify historical election booths/votes unchanged AND Shahpur untouched
        with psycopg.connect(URL) as c:
            shahpur_row = c.execute("SELECT ac_no, name FROM public.village_boundaries WHERE objectid=509935").fetchone()
            self.assertEqual(shahpur_row, (10, "Shahpur"))
            hist = c.execute(
                "SELECT eb.ac_no, e.election_year, COUNT(DISTINCT eb.booth_id), COUNT(br.booth_id), COALESCE(SUM(br.votes_polled),0) "
                "FROM public.election_booths eb "
                "JOIN public.elections e USING(election_id) "
                "LEFT JOIN public.booth_results br ON br.booth_id=eb.booth_id "
                "WHERE eb.ac_no IN (10,11) GROUP BY eb.ac_no, e.election_year ORDER BY eb.ac_no, e.election_year"
            ).fetchall()
            self.assertEqual([(r[0], r[1], r[2], r[3], int(r[4])) for r in hist], [(10, 2022, 342, 342, 209615), (11, 2017, 350, 350, 240598), (11, 2022, 404, 404, 253080)])

        # 5. Verified Cross-District Exception for remaining legitimate Kandhla territory in AC-10
        exc = self.api(
            "POST",
            "/exceptions",
            {
                "ac_no": 10,
                "district_code": 704,
                "exception_type": "valid_cross_district_boundary",
                "reason": "Kandhla block (10 villages, 37 booths, 26,171 votes) legitimately spans District 133 under ECI delimitation.",
                "evidence_refs": ["audits/shamli-ac10-20261214/ac10-audit-summary.json"],
            },
            expected=201,
        )
        # Re-audit AC-10 after apply + exception -> outside Kandhla classified as valid_cross_district_boundary
        j_post = self.api("POST", "/jobs", {"scope_type": "ac", "ac_no": 10, "ai_mode": "deterministic"}, expected=202)
        self.assertTrue(self._run_dedicated_worker_once(ai_mode="deterministic", mock_ai=False))
        post_audit_id = self.api("GET", f"/jobs/{j_post['job_id']}")["audit_id"]
        post_issues = self.api("GET", f"/audits/{post_audit_id}/issues?category=ac_district_boundary_mismatch")["items"]
        self.assertEqual(len(post_issues), 1)
        self.assertEqual(post_issues[0]["classification"], "valid_cross_district_boundary")

        # Revoke exception & rollback Option A -> verify byte-for-byte initial clone state!
        self.api("POST", f"/exceptions/{exc['exception_id']}/revoke", {"reason": "Restore clean post-test baseline state."})
        rolled = self.api(
            "POST",
            f"/plans/{plan['plan_id']}/rollback",
            {
                "ac_no": 10,
                "expected_version": applied["version"],
                "reason": "Verify deterministic atomic rollback restores initial AC-10 & AC-11 state.",
                "confirmation": "ROLLBACK AC 10",
            },
        )
        self.assertEqual(rolled["status"], "rolled_back")
        hist_ledger = self.api("GET", f"/plans/{plan['plan_id']}/history")["items"]
        actions = {h["action"] for h in hist_ledger}
        self.assertTrue({"previewed", "validated", "approved", "applied", "rolled_back"} <= actions, actions)

        self.assertEqual(_source_hashes(URL), self.initial_hashes)
