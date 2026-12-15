"""Polling Identity apply/rollback/API tests on disposable PostGIS only."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from uuid import uuid4

from sqlalchemy.engine import make_url

URL = os.getenv(
    "POLLING_IDENTITY_TEST_DATABASE_URL",
    os.getenv("GIS_INTEGRITY_TEST_DATABASE_URL", ""),
)
if URL:
    import psycopg
else:
    psycopg = None

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
WORKER_PKG = ROOT / "workers/gis_worker"
for p in (BACKEND, WORKER_PKG):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


@unittest.skipUnless(URL, "Requires POLLING_IDENTITY_TEST_DATABASE_URL or GIS_INTEGRITY_TEST_DATABASE_URL")
class PollingIdentityWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = make_url(URL)
        if (target.host, target.port, target.database) != (
            "127.0.0.1",
            55434,
            "legacy_gis_integrity",
        ):
            raise RuntimeError("Refusing non-disposable integration-test target")
        os.environ.update(
            DATABASE_URL=URL,
            AUTH_JWT_SECRET="polling-identity-local-regular-secret-20261215",
            ROOT_ADMIN_JWT_SECRET="polling-identity-local-root-secret-20261215",
        )
        from electoral_db.auth import hash_password_with_new_salt

        hashed, salt = hash_password_with_new_salt("Polling-identity-local-2026!")
        with psycopg.connect(URL) as c:
            ver = c.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            assert ver == "legacy_20261215_01", ver
            c.execute(
                """
                INSERT INTO root_admins(root_admin_id, username, hashed_password, salt)
                VALUES (-120001, 'polling_identity_admin', %s, %s)
                ON CONFLICT (username) DO UPDATE
                SET hashed_password = excluded.hashed_password, salt = excluded.salt
                """,
                (hashed, salt),
            )
            # Seed a Saidpura-like fixture on AC 1 if needed for apply tests
            ac = c.execute("SELECT ac_no FROM ac WHERE ac_no = 1").fetchone()
            assert ac, "AC 1 required in disposable fixture"
            village = c.execute(
                """
                SELECT village_id, name, locality_type FROM villages
                WHERE ac_no = 1 AND upper(name) = 'SAIDPURA'
                LIMIT 1
                """
            ).fetchone()
            if not village:
                village = c.execute(
                    """
                    INSERT INTO villages (ac_no, name, locality_type)
                    VALUES (1, 'SAIDPURA', 'unknown')
                    RETURNING village_id, name, locality_type
                    """
                ).fetchone()
            cls.village_id = int(village[0])
            station = c.execute(
                """
                SELECT ps_id, name FROM polling_stations
                WHERE ac_no = 1 AND name = 'PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA'
                LIMIT 1
                """
            ).fetchone()
            if not station:
                station = c.execute(
                    """
                    INSERT INTO polling_stations (ac_no, name, village_id)
                    VALUES (1, 'PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA', %s)
                    RETURNING ps_id, name
                    """,
                    (cls.village_id,),
                ).fetchone()
            cls.ps_id = int(station[0])
            election = c.execute(
                "SELECT election_id FROM elections ORDER BY election_id LIMIT 1"
            ).fetchone()
            assert election, "elections row required"
            cls.election_id = int(election[0])
            booth = c.execute(
                """
                SELECT booth_id, booth_no, booth_name FROM election_booths
                WHERE election_id = %s AND ac_no = 1 AND ps_id = %s
                LIMIT 1
                """,
                (cls.election_id, cls.ps_id),
            ).fetchone()
            if not booth:
                booth = c.execute(
                    """
                    INSERT INTO election_booths (election_id, ac_no, booth_no, ps_id, village_id, booth_name)
                    VALUES (%s, 1, '121', %s, %s, NULL)
                    RETURNING booth_id, booth_no, booth_name
                    """,
                    (cls.election_id, cls.ps_id, cls.village_id),
                ).fetchone()
            cls.booth_id = int(booth[0])
            cls.booth_no = str(booth[1])
            # Reset mutable fields for deterministic apply
            c.execute(
                "UPDATE polling_stations SET name = %s, village_id = %s WHERE ps_id = %s",
                ("PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA", cls.village_id, cls.ps_id),
            )
            # Drop leftover collision rows from prior test runs so apply can succeed
            c.execute(
                """
                DELETE FROM polling_stations
                WHERE ac_no = 1 AND name = 'PRATHMIK VIDHALAYA' AND ps_id <> %s
                """,
                (cls.ps_id,),
            )
            c.execute(
                "UPDATE election_booths SET booth_name = NULL WHERE booth_id = %s",
                (cls.booth_id,),
            )
            c.execute(
                "UPDATE villages SET locality_type = 'unknown' WHERE village_id = %s",
                (cls.village_id,),
            )
            c.commit()

        from fastapi.testclient import TestClient
        from app.main import app

        cls.client = TestClient(app)
        cls.client.__enter__()
        login = cls.client.post(
            "/api/root-admin/login",
            json={
                "username": "polling_identity_admin",
                "password": "Polling-identity-local-2026!",
            },
        )
        assert login.status_code == 200, login.text
        cls.headers = {"Authorization": "Bearer " + login.json()["access_token"]}
        cls.prefix = "/api/root-admin/polling-identity"

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def api(self, method, path, body=None, expected=200):
        url = self.prefix + path
        if method == "GET":
            r = self.client.get(url, headers=self.headers)
        else:
            r = self.client.request(method, url, headers=self.headers, json=body)
        self.assertEqual(r.status_code, expected, r.text[:2000])
        return r.json() if r.content else None

    def test_01_config_and_auth_gate(self):
        anon = self.client.get(self.prefix + "/config")
        self.assertIn(anon.status_code, (401, 403))
        cfg = self.api("GET", "/config")
        self.assertIn("set_booth_name", cfg["proposal_kinds"])
        self.assertEqual(cfg["confirmation"]["apply"], "APPLY AC {ac_no}")
        self.assertEqual(cfg["confirmation"]["rollback"], "ROLLBACK AC {ac_no}")

    def test_02_scan_preview_contract(self):
        scan = self.api("GET", "/scan/1")
        self.assertEqual(scan["ac_no"], 1)
        self.assertIn("count", scan)
        self.assertIn("findings", scan)
        self.assertIsInstance(scan["findings"], list)

    def test_03_parser_apply_rollback_without_touching_booth_no(self):
        from app.root_admin.services.polling_identity.parser import parse_compound_name

        parsed = parse_compound_name(
            station_name="PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA",
            village_name="SAIDPURA",
        )
        self.assertEqual(parsed.station_name, "PRATHMIK VIDHALAYA")
        self.assertEqual(parsed.booth_name, "ROOM NO 1")

        # Create a job (queue row) then insert draft proposals via SQL + API approve/apply
        job_id = str(uuid4())
        with psycopg.connect(URL) as c:
            c.execute(
                """
                DELETE FROM polling_stations
                WHERE ac_no = 1 AND name = 'PRATHMIK VIDHALAYA' AND ps_id <> %s
                """,
                (self.ps_id,),
            )
            c.execute(
                "UPDATE polling_stations SET name = %s WHERE ps_id = %s",
                ("PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA", self.ps_id),
            )
            c.execute(
                "UPDATE election_booths SET booth_name = NULL WHERE booth_id = %s",
                (self.booth_id,),
            )
            c.execute(
                "UPDATE villages SET locality_type = 'unknown' WHERE village_id = %s",
                (self.village_id,),
            )
            c.execute(
                """
                INSERT INTO polling_identity_jobs (
                    job_id, correlation_id, scope_type, ac_no, status, priority, requested_by,
                    ai_mode, attempt, max_attempts, fencing_token, progress, payload
                ) VALUES (
                    %s::uuid, %s::uuid, 'ac', 1, 'completed', 100, -120001,
                    'deterministic', 0, 3, 0, 100, '{}'::jsonb
                )
                """,
                (job_id, str(uuid4())),
            )
            rename_id = str(uuid4())
            booth_prop_id = str(uuid4())
            locality_id = str(uuid4())
            c.execute(
                """
                INSERT INTO polling_identity_proposals (
                    proposal_id, job_id, ac_no, kind, status, ps_id, booth_id, village_id,
                    confidence, source, evidence, preview, snapshot, reason, created_by
                ) VALUES
                (
                    %s::uuid, %s::uuid, 1, 'normalize_station_name', 'draft', %s, NULL, NULL,
                    0.92, 'deterministic', '{}'::jsonb,
                    %s::jsonb, '{}'::jsonb, 'Saidpura station rename', -120001
                ),
                (
                    %s::uuid, %s::uuid, 1, 'set_booth_name', 'draft', NULL, %s, NULL,
                    0.92, 'deterministic', '{}'::jsonb,
                    %s::jsonb, '{}'::jsonb, 'Saidpura booth_name', -120001
                ),
                (
                    %s::uuid, %s::uuid, 1, 'set_locality_type', 'draft', NULL, NULL, %s,
                    0.9, 'deterministic', '{}'::jsonb,
                    %s::jsonb, '{}'::jsonb, 'Saidpura locality_type', -120001
                )
                """,
                (
                    rename_id,
                    job_id,
                    self.ps_id,
                    psycopg.types.json.Json(
                        {
                            "before_station_name": "PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA",
                            "after_station_name": "PRATHMIK VIDHALAYA",
                        }
                    ),
                    booth_prop_id,
                    job_id,
                    self.booth_id,
                    psycopg.types.json.Json(
                        {
                            "before_booth_name": None,
                            "after_booth_name": "ROOM NO 1",
                            "booth_no": self.booth_no,
                        }
                    ),
                    locality_id,
                    job_id,
                    self.village_id,
                    psycopg.types.json.Json(
                        {
                            "before_locality_type": "unknown",
                            "after_locality_type": "village",
                        }
                    ),
                ),
            )
            c.commit()

        ids = [rename_id, booth_prop_id, locality_id]
        self.api(
            "POST",
            "/proposals/approve",
            {
                "ac_no": 1,
                "proposal_ids": ids,
                "reason": "Reviewed Saidpura identity split against CSV",
                "confirmation": "APPLY AC 1",
            },
        )
        applied = self.api(
            "POST",
            "/proposals/apply",
            {
                "ac_no": 1,
                "proposal_ids": ids,
                "reason": "Apply Saidpura identity split",
                "confirmation": "APPLY AC 1",
            },
        )
        self.assertEqual(len(applied["results"]), 3)

        with psycopg.connect(URL) as c:
            st = c.execute(
                "SELECT name, village_id FROM polling_stations WHERE ps_id = %s",
                (self.ps_id,),
            ).fetchone()
            booth = c.execute(
                "SELECT booth_no, booth_name FROM election_booths WHERE booth_id = %s",
                (self.booth_id,),
            ).fetchone()
            vil = c.execute(
                "SELECT locality_type FROM villages WHERE village_id = %s",
                (self.village_id,),
            ).fetchone()
            self.assertEqual(st[0], "PRATHMIK VIDHALAYA")
            self.assertEqual(int(st[1]), self.village_id)
            self.assertEqual(str(booth[0]), self.booth_no)  # never rewritten
            self.assertEqual(booth[1], "ROOM NO 1")
            self.assertEqual(vil[0], "village")

        rolled = self.api(
            "POST",
            "/proposals/rollback",
            {
                "ac_no": 1,
                "proposal_ids": ids,
                "reason": "Restore Saidpura pre-identity fixture values",
                "confirmation": "ROLLBACK AC 1",
            },
        )
        self.assertEqual(len(rolled["results"]), 3)

        with psycopg.connect(URL) as c:
            st = c.execute(
                "SELECT name FROM polling_stations WHERE ps_id = %s",
                (self.ps_id,),
            ).fetchone()
            booth = c.execute(
                "SELECT booth_no, booth_name FROM election_booths WHERE booth_id = %s",
                (self.booth_id,),
            ).fetchone()
            vil = c.execute(
                "SELECT locality_type FROM villages WHERE village_id = %s",
                (self.village_id,),
            ).fetchone()
            self.assertEqual(st[0], "PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA")
            self.assertEqual(str(booth[0]), self.booth_no)
            self.assertIsNone(booth[1])
            self.assertEqual(vil[0], "unknown")

    def test_04_uniqueness_collision_blocks_rename(self):
        job_id = str(uuid4())
        with psycopg.connect(URL) as c:
            # Ensure a colliding target name exists on AC 1
            clash = c.execute(
                """
                SELECT ps_id FROM polling_stations
                WHERE ac_no = 1 AND name = 'PRATHMIK VIDHALAYA'
                AND ps_id <> %s
                LIMIT 1
                """,
                (self.ps_id,),
            ).fetchone()
            if not clash:
                c.execute(
                    """
                    INSERT INTO polling_stations (ac_no, name, village_id)
                    VALUES (1, 'PRATHMIK VIDHALAYA', %s)
                    """,
                    (self.village_id,),
                )
            c.execute(
                "UPDATE polling_stations SET name = %s WHERE ps_id = %s",
                ("PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA", self.ps_id),
            )
            prop_id = str(uuid4())
            c.execute(
                """
                INSERT INTO polling_identity_jobs (
                    job_id, correlation_id, scope_type, ac_no, status, priority, requested_by,
                    ai_mode, attempt, max_attempts, fencing_token, progress, payload
                ) VALUES (
                    %s::uuid, %s::uuid, 'ac', 1, 'completed', 100, -120001,
                    'deterministic', 0, 3, 0, 100, '{}'::jsonb
                )
                """,
                (job_id, str(uuid4())),
            )
            c.execute(
                """
                INSERT INTO polling_identity_proposals (
                    proposal_id, job_id, ac_no, kind, status, ps_id,
                    confidence, source, evidence, preview, snapshot, reason, created_by
                ) VALUES (
                    %s::uuid, %s::uuid, 1, 'normalize_station_name', 'draft', %s,
                    0.9, 'deterministic', '{}'::jsonb,
                    '{"before_station_name":"PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA","after_station_name":"PRATHMIK VIDHALAYA"}'::jsonb,
                    '{}'::jsonb, 'Collision rename attempt', -120001
                )
                """,
                (prop_id, job_id, self.ps_id),
            )
            c.commit()

        self.api(
            "POST",
            "/proposals/approve",
            {
                "ac_no": 1,
                "proposal_ids": [prop_id],
                "reason": "Approve collision rename to exercise uniqueness guard",
                "confirmation": "APPLY AC 1",
            },
        )
        self.api(
            "POST",
            "/proposals/apply",
            {
                "ac_no": 1,
                "proposal_ids": [prop_id],
                "reason": "Expect uniqueness collision on station rename",
                "confirmation": "APPLY AC 1",
            },
            expected=409,
        )

    def test_05_worker_domain_dispatcher_never_calls_geometry(self):
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch

        from gis_worker.orchestrator import GisWorkerOrchestrator

        orch = GisWorkerOrchestrator.__new__(GisWorkerOrchestrator)
        orch.runtime = MagicMock()
        orch.identity_queue = MagicMock()
        with patch(
            "gis_worker.orchestrator.execute_identity_job",
            new_callable=AsyncMock,
        ) as exec_id:
            asyncio.run(
                orch.dispatch_job("polling_identity", {"job_id": str(uuid4())})
            )
            exec_id.assert_awaited_once()
            self.assertEqual(exec_id.await_args.args[0], orch.runtime)
            self.assertEqual(exec_id.await_args.kwargs.get("queue"), orch.identity_queue)


if __name__ == "__main__":
    unittest.main()
