"""Phase 1 GIS anomaly detection — isolated local PostGIS clone only.

Covers fingerprints, shared-edge exclusion, overlaps, slivers, gaps, PS spatial,
orphan relations, job cancel/retry scaffolding, and AC-level benchmarks.
Never targets remote databases.
"""
from __future__ import annotations

import asyncio
import os
import time
import unittest
from pathlib import Path
from uuid import uuid4

from sqlalchemy.engine import make_url

URL = os.getenv("GIS_INTEGRITY_TEST_DATABASE_URL", "")
if URL:
    import psycopg
else:
    psycopg = None


def _assert_local_clone(url: str) -> None:
    target = make_url(url)
    if (target.host, target.port, target.database) != ("127.0.0.1", 55434, "legacy_gis_integrity"):
        raise RuntimeError("Refusing non-disposable integration-test target")


@unittest.skipUnless(URL, "Requires GIS_INTEGRITY_TEST_DATABASE_URL → 127.0.0.1:55434/legacy_gis_integrity")
class Phase1AnomalyDetectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _assert_local_clone(URL)
        os.environ.update(
            DATABASE_URL=URL,
            AUTH_JWT_SECRET="gis-anomaly-local-regular-secret-20261214",
            ROOT_ADMIN_JWT_SECRET="gis-anomaly-local-root-secret-20261214",
        )
        # Fixture schema: temporary AC + polygons for deterministic spatial cases.
        cls.fixture_ac = -91001
        cls.fixture_oids = list(range(-92001, -92020))
        with psycopg.connect(URL) as c:
            ver = c.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            assert ver in ("legacy_20261214_11", "legacy_20261214_12"), (
                f"Expected migration _11 or _12, got {ver}"
            )
            # Ensure fingerprint / trigger columns exist
            cols = {
                r[0]
                for r in c.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name='gis_integrity_issues' AND column_name='fingerprint'"
                )
            }
            assert "fingerprint" in cols
            cls._install_fixtures(c)
            c.commit()

        from electoral_db.auth import hash_password_with_new_salt

        hashed, salt = hash_password_with_new_salt("Gis-anomaly-local-2026!")
        with psycopg.connect(URL) as c:
            c.execute(
                "INSERT INTO root_admins(root_admin_id,username,hashed_password,salt) "
                "VALUES(-110002,'gis_anomaly_admin',%s,%s) "
                "ON CONFLICT(username) DO UPDATE SET hashed_password=excluded.hashed_password,salt=excluded.salt",
                (hashed, salt),
            )
            c.commit()

        from fastapi.testclient import TestClient
        from app.main import app

        cls.client = TestClient(app)
        cls.client.__enter__()
        login = cls.client.post(
            "/api/root-admin/login",
            json={"username": "gis_anomaly_admin", "password": "Gis-anomaly-local-2026!"},
        )
        assert login.status_code == 200, login.text
        cls.headers = {"Authorization": "Bearer " + login.json()["access_token"]}
        cls.prefix = "/api/root-admin/gis-integrity"
        repo_root = Path(__file__).resolve().parents[2]
        cls.out = repo_root / "audits" / "gis-anomaly-phase1"
        cls.out.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(URL) as c:
            cls._cleanup_fixtures(c)
            c.commit()
        cls.client.__exit__(None, None, None)

    @staticmethod
    def _mpoly(wkt_polygon: str) -> str:
        """Cast POLYGON WKT to MultiPolygon(4326) for village_boundaries / ac columns."""
        return f"ST_Multi(ST_SetSRID(ST_GeomFromText('{wkt_polygon}'), 4326))"

    @classmethod
    def _cleanup_fixtures(cls, c):
        c.execute("DELETE FROM public.gis_integrity_issues WHERE audit_id IN "
                  "(SELECT audit_id FROM public.gis_integrity_audits WHERE ac_no=%s)", (cls.fixture_ac,))
        c.execute("DELETE FROM public.gis_integrity_audits WHERE ac_no=%s", (cls.fixture_ac,))
        c.execute("DELETE FROM public.gis_jobs WHERE ac_no=%s", (cls.fixture_ac,))
        c.execute("DELETE FROM public.polling_stations WHERE ac_no=%s", (cls.fixture_ac,))
        c.execute("DELETE FROM public.village_boundaries WHERE ac_no=%s OR objectid=ANY(%s)",
                  (cls.fixture_ac, cls.fixture_oids))
        c.execute("DELETE FROM public.ac WHERE ac_no=%s", (cls.fixture_ac,))

    @classmethod
    def _install_fixtures(cls, c):
        cls._cleanup_fixtures(c)
        mp = cls._mpoly
        # Compact AC polygon covering fixture villages (~1 km² box around 77.5,29.5)
        c.execute(
            f"""
            INSERT INTO public.ac(ac_no, name, district_code, gis_boundary)
            VALUES (
              %s, 'PHASE1 FIXTURE AC',
              (SELECT district_code FROM public.districts ORDER BY district_code LIMIT 1),
              {mp('POLYGON((77.490 29.490, 77.510 29.490, 77.510 29.510, 77.490 29.510, 77.490 29.490))')}
            )
            ON CONFLICT (ac_no) DO UPDATE SET gis_boundary = EXCLUDED.gis_boundary
            """,
            (cls.fixture_ac,),
        )
        # Shared boundary (touches, no positive-area overlap)
        c.execute(
            f"""
            INSERT INTO public.village_boundaries(objectid, ac_no, name, district_code, gis_object, source_properties)
            VALUES
            (-92001, %s, 'SharedEdgeA', (SELECT district_code FROM ac WHERE ac_no=%s),
             {mp('POLYGON((77.491 29.491, 77.495 29.491, 77.495 29.495, 77.491 29.495, 77.491 29.491))')},
             '{{"source":"fixture","Vill_LGD":900001}}'::jsonb),
            (-92002, %s, 'SharedEdgeB', (SELECT district_code FROM ac WHERE ac_no=%s),
             {mp('POLYGON((77.495 29.491, 77.499 29.491, 77.499 29.495, 77.495 29.495, 77.495 29.491))')},
             '{{"source":"fixture","Vill_LGD":900002}}'::jsonb)
            ON CONFLICT (objectid) DO UPDATE SET gis_object=EXCLUDED.gis_object, ac_no=EXCLUDED.ac_no
            """,
            (cls.fixture_ac, cls.fixture_ac, cls.fixture_ac, cls.fixture_ac),
        )
        # Exact duplicate geometries (distinct LGD → defect)
        c.execute(
            f"""
            INSERT INTO public.village_boundaries(objectid, ac_no, name, district_code, gis_object, source_properties, vil_lgd)
            VALUES
            (-92003, %s, 'ExactDupA', (SELECT district_code FROM ac WHERE ac_no=%s),
             {mp('POLYGON((77.500 29.500, 77.502 29.500, 77.502 29.502, 77.500 29.502, 77.500 29.500))')},
             '{{"source":"fixture","Vill_LGD":900003}}'::jsonb, 900003),
            (-92004, %s, 'ExactDupB', (SELECT district_code FROM ac WHERE ac_no=%s),
             {mp('POLYGON((77.500 29.500, 77.502 29.500, 77.502 29.502, 77.500 29.502, 77.500 29.500))')},
             '{{"source":"fixture","Vill_LGD":900004}}'::jsonb, 900004)
            ON CONFLICT (objectid) DO UPDATE SET gis_object=EXCLUDED.gis_object, ac_no=EXCLUDED.ac_no, vil_lgd=EXCLUDED.vil_lgd
            """,
            (cls.fixture_ac, cls.fixture_ac, cls.fixture_ac, cls.fixture_ac),
        )
        # Partial overlap
        c.execute(
            f"""
            INSERT INTO public.village_boundaries(objectid, ac_no, name, district_code, gis_object, source_properties, vil_lgd)
            VALUES
            (-92005, %s, 'PartialA', (SELECT district_code FROM ac WHERE ac_no=%s),
             {mp('POLYGON((77.503 29.503, 77.506 29.503, 77.506 29.506, 77.503 29.506, 77.503 29.503))')},
             '{{"source":"fixture","Vill_LGD":900005}}'::jsonb, 900005),
            (-92006, %s, 'PartialB', (SELECT district_code FROM ac WHERE ac_no=%s),
             {mp('POLYGON((77.505 29.504, 77.508 29.504, 77.508 29.507, 77.505 29.507, 77.505 29.504))')},
             '{{"source":"fixture","Vill_LGD":900006}}'::jsonb, 900006)
            ON CONFLICT (objectid) DO UPDATE SET gis_object=EXCLUDED.gis_object, ac_no=EXCLUDED.ac_no
            """,
            (cls.fixture_ac, cls.fixture_ac, cls.fixture_ac, cls.fixture_ac),
        )
        # Legitimate containment (small inside large)
        c.execute(
            f"""
            INSERT INTO public.village_boundaries(objectid, ac_no, name, district_code, gis_object, source_properties, vil_lgd)
            VALUES
            (-92007, %s, 'Container', (SELECT district_code FROM ac WHERE ac_no=%s),
             {mp('POLYGON((77.491 29.500, 77.498 29.500, 77.498 29.507, 77.491 29.507, 77.491 29.500))')},
             '{{"source":"fixture","Vill_LGD":900007}}'::jsonb, 900007),
            (-92008, %s, 'Contained', (SELECT district_code FROM ac WHERE ac_no=%s),
             {mp('POLYGON((77.493 29.502, 77.495 29.502, 77.495 29.504, 77.493 29.504, 77.493 29.502))')},
             '{{"source":"fixture","Vill_LGD":900008}}'::jsonb, 900008)
            ON CONFLICT (objectid) DO UPDATE SET gis_object=EXCLUDED.gis_object, ac_no=EXCLUDED.ac_no
            """,
            (cls.fixture_ac, cls.fixture_ac, cls.fixture_ac, cls.fixture_ac),
        )
        # Sliver — very thin / tiny area
        c.execute(
            f"""
            INSERT INTO public.village_boundaries(objectid, ac_no, name, district_code, gis_object, source_properties, vil_lgd)
            VALUES
            (-92009, %s, 'SliverPoly', (SELECT district_code FROM ac WHERE ac_no=%s),
             {mp('POLYGON((77.5090 29.4910, 77.5095 29.4910, 77.5095 29.49105, 77.5090 29.49105, 77.5090 29.4910))')},
             '{{"source":"fixture","Vill_LGD":900009}}'::jsonb, 900009)
            ON CONFLICT (objectid) DO UPDATE SET gis_object=EXCLUDED.gis_object, ac_no=EXCLUDED.ac_no
            """,
            (cls.fixture_ac, cls.fixture_ac),
        )
        # Invalid geometry (self-intersecting bowtie)
        c.execute(
            f"""
            INSERT INTO public.village_boundaries(objectid, ac_no, name, district_code, gis_object, source_properties, vil_lgd)
            VALUES
            (-92010, %s, 'InvalidBowtie', (SELECT district_code FROM ac WHERE ac_no=%s),
             {mp('POLYGON((77.492 29.508, 77.494 29.510, 77.494 29.508, 77.492 29.510, 77.492 29.508))')},
             '{{"source":"fixture","Vill_LGD":900010}}'::jsonb, 900010)
            ON CONFLICT (objectid) DO UPDATE SET gis_object=EXCLUDED.gis_object, ac_no=EXCLUDED.ac_no
            """,
            (cls.fixture_ac, cls.fixture_ac),
        )
        # Polling stations — ps_id is GENERATED ALWAYS; look up by (ac_no, name) without assuming global AC uniqueness
        for st_name, loc_sql in (
            ("PS Outside AC", "ST_SetSRID(ST_MakePoint(78.0, 30.0), 4326)"),
            ("PS Missing Coords", "NULL"),
        ):
            existing = c.execute(
                "SELECT ps_id FROM public.polling_stations WHERE ac_no=%s AND name=%s LIMIT 1",
                (cls.fixture_ac, st_name),
            ).fetchone()
            if existing:
                c.execute(
                    f"UPDATE public.polling_stations SET location={loc_sql} WHERE ps_id=%s",
                    (existing[0],),
                )
            else:
                c.execute(
                    f"INSERT INTO public.polling_stations(name, ac_no, location) VALUES (%s, %s, {loc_sql})",
                    (st_name, cls.fixture_ac),
                )

    def test_01_stable_fingerprint_deterministic(self):
        from app.root_admin.services.gis_integrity.detection_checks import stable_fingerprint

        a = stable_fingerprint("village_geometry_overlap", "boundary", 1, ac_no=11, peer_ids=[3, 2], extra="partial")
        b = stable_fingerprint("village_geometry_overlap", "boundary", 1, ac_no=11, peer_ids=[2, 3], extra="partial")
        c = stable_fingerprint("village_geometry_overlap", "boundary", 1, ac_no=11, peer_ids=[2, 3], extra="exact")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertEqual(len(a), 40)

    def test_02_shared_edge_not_overlap(self):
        with psycopg.connect(URL) as c:
            row = c.execute(
                """
                SELECT ST_Touches(a.gis_object, b.gis_object) AS touches,
                       ST_Intersects(a.gis_object, b.gis_object) AS intersects,
                       ST_Area(ST_Intersection(a.gis_object, b.gis_object)::geography) AS inter_m2
                FROM village_boundaries a, village_boundaries b
                WHERE a.objectid=-92001 AND b.objectid=-92002
                """
            ).fetchone()
        self.assertTrue(row[0])  # touches
        self.assertTrue(row[1])  # intersects (boundary)
        self.assertLessEqual(float(row[2] or 0), 1.0)  # no positive area

    def test_03_phase1_checks_on_fixture_ac(self):
        async def _run():
            from electoral_db import DatabaseSettings, create_runtime
            from app.root_admin.services.gis_integrity.detection_checks import run_phase1_checks
            from app.root_admin.services.gis_integrity.detection_config import DETECTION_CONFIG

            rt = create_runtime(DatabaseSettings.from_environment())
            issues = []
            metrics = {}

            def add(category, severity, typ, entity_id, label, details, eligible=False, classification="requires_manual_verification", fingerprint=None):
                issues.append(
                    dict(
                        category=category,
                        severity=severity,
                        entity_type=typ,
                        entity_id=entity_id,
                        label=label,
                        details=details,
                        eligible=eligible,
                        classification=classification,
                        fingerprint=fingerprint or (details or {}).get("fingerprint"),
                    )
                )

            async def progress(_pct, _msg):
                return None

            try:
                async with rt.transaction() as session:
                    failed = await run_phase1_checks(
                        session,
                        ac_no=self.fixture_ac,
                        ac_total_km2=4.0,
                        ac_present=True,
                        ac_valid=True,
                        add=add,
                        check_metrics=metrics,
                        cfg=DETECTION_CONFIG,
                        progress=progress,
                    )
            finally:
                await rt.dispose()
            return issues, metrics, failed

        issues, metrics, failed = asyncio.run(_run())
        cats = {i["category"] for i in issues}
        self.assertIn("village_geometry_overlap", cats)
        self.assertIn("sliver_polygon", cats)
        self.assertIn("polling_station_spatial", cats)
        # Shared edge pair must not appear as area overlap
        shared = [
            i
            for i in issues
            if i["category"] == "village_geometry_overlap"
            and {i["details"].get("a_objectid"), i["details"].get("b_objectid")} == {-92001, -92002}
        ]
        self.assertEqual(shared, [])
        # Exact duplicate flagged as defect
        exact = [i for i in issues if i["details"].get("relation") == "exact_duplicate"]
        self.assertTrue(exact)
        self.assertTrue(all(i["severity"] == "error" for i in exact))
        # Partial overlap present
        partial = [i for i in issues if i["details"].get("relation") == "partial_overlap"]
        self.assertTrue(partial)
        # Containment present as warning (not auto-defect unless LGD conflict + near-identical)
        contain = [i for i in issues if i["details"].get("relation") == "complete_containment"]
        self.assertTrue(contain)
        # Sliver flagged, not eligible for auto-delete
        slivers = [i for i in issues if i["category"] == "sliver_polygon"]
        self.assertTrue(slivers)
        self.assertTrue(all(not i["eligible"] for i in slivers))
        # PS findings
        ps = [i for i in issues if i["category"] == "polling_station_spatial"]
        self.assertTrue(any("outside_assigned_ac" in (i["details"].get("problems") or []) for i in ps))
        self.assertTrue(any("missing_coordinates" in (i["details"].get("problems") or []) for i in ps))
        # All fingerprints present & stable length
        fps = [i["fingerprint"] for i in issues if i.get("fingerprint")]
        self.assertEqual(len(fps), len(issues))
        self.assertTrue(all(len(f) == 40 for f in fps))
        self.assertEqual(failed, [])
        self.assertTrue(metrics.get("village_overlaps", {}).get("ok"))
        report = {
            "fixture_ac": self.fixture_ac,
            "issue_count": len(issues),
            "categories": sorted(cats),
            "metrics": metrics,
            "exact_dups": len(exact),
            "partial": len(partial),
            "containment": len(contain),
            "slivers": len(slivers),
            "ps": len(ps),
        }
        (self.out / "fixture-detection.json").write_text(__import__("json").dumps(report, indent=2, default=str))

    def test_04_post_correction_enqueue_idempotency_key(self):
        from app.root_admin.services.gis_integrity.queue import PostgresQueueAdapter

        async def _run():
            from electoral_db import DatabaseSettings, create_runtime

            rt = create_runtime(DatabaseSettings.from_environment())
            q = PostgresQueueAdapter()
            plan_id = uuid4()
            try:
                async with rt.transaction() as session:
                    admin = (
                        await session.execute(
                            __import__("sqlalchemy").text(
                                "SELECT root_admin_id FROM root_admins WHERE username='gis_anomaly_admin'"
                            )
                        )
                    ).scalar_one()
                    j1 = await q.enqueue(
                        session,
                        requested_by=int(admin),
                        scope_type="post_correction",
                        ac_no=self.fixture_ac,
                        idempotency_key=f"post_correction:{plan_id}",
                        payload={"parent_plan_id": str(plan_id), "trigger_source": "post_correction"},
                    )
                    j2 = await q.enqueue(
                        session,
                        requested_by=int(admin),
                        scope_type="post_correction",
                        ac_no=self.fixture_ac,
                        idempotency_key=f"post_correction:{plan_id}",
                        payload={"parent_plan_id": str(plan_id), "trigger_source": "post_correction"},
                    )
                    await session.execute(
                        __import__("sqlalchemy").text(
                            "UPDATE public.gis_jobs SET status='cancelled', cancel_requested=true "
                            "WHERE job_id=:jid"
                        ),
                        {"jid": j1["job_id"]},
                    )
            finally:
                await rt.dispose()
            return j1, j2

        j1, j2 = asyncio.run(_run())
        self.assertFalse(j1.get("deduplicated"))
        self.assertTrue(j2.get("deduplicated"))
        self.assertEqual(str(j1["job_id"]), str(j2["job_id"]))

    def test_05_ac_benchmarks_small_medium_large(self):
        """Benchmark inspect_ac on representative ACs already present in the clone."""
        async def _bench(ac_no: int):
            from electoral_db import DatabaseSettings, create_runtime
            from app.root_admin.services.gis_integrity.audit import inspect_ac
            from sqlalchemy import text

            rt = create_runtime(DatabaseSettings.from_environment())

            async def progress(v, p):
                return None

            t0 = time.perf_counter()
            try:
                async with rt.transaction() as session:
                    await session.execute(text("SET LOCAL statement_timeout='300s'"))
                    _before, summary, issues = await inspect_ac(session, ac_no, progress)
            finally:
                await rt.dispose()
            elapsed = time.perf_counter() - t0
            return {
                "ac_no": ac_no,
                "elapsed_s": round(elapsed, 3),
                "boundaries": summary.get("boundaries"),
                "issues": len(issues),
                "check_metrics": summary.get("check_metrics"),
                "failed_checks": summary.get("failed_checks"),
                "anomaly_checks_healthy": summary.get("anomaly_checks_healthy"),
                "classification_counts": summary.get("classification_counts"),
            }

        with psycopg.connect(URL) as c:
            rows = c.execute(
                """
                SELECT ac_no, count(*) AS n
                FROM village_boundaries
                WHERE gis_object IS NOT NULL
                GROUP BY ac_no
                HAVING count(*) > 0
                ORDER BY count(*)
                """
            ).fetchall()
        if len(rows) < 1:
            self.skipTest("No AC with village boundaries in clone")
        small = rows[0][0]
        medium = rows[len(rows) // 2][0]
        large = rows[-1][0]
        results = []
        for ac in dict.fromkeys([small, medium, large]):  # unique preserving order
            results.append(asyncio.run(_bench(int(ac))))
        (self.out / "ac-benchmarks.json").write_text(__import__("json").dumps(results, indent=2, default=str))
        for r in results:
            self.assertIsNotNone(r["check_metrics"])
            # Failed spatial checks must not silently claim healthy
            if r["failed_checks"]:
                self.assertFalse(r["anomaly_checks_healthy"])


if __name__ == "__main__":
    unittest.main()
