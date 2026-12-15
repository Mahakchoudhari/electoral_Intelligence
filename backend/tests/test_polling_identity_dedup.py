"""Idempotent proposal generation — disposable PostGIS @ 127.0.0.1:55434 only."""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy.engine import make_url

URL = os.getenv(
    "POLLING_IDENTITY_TEST_DATABASE_URL",
    os.getenv("GIS_INTEGRITY_TEST_DATABASE_URL", ""),
)
ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@unittest.skipUnless(URL, "Requires POLLING_IDENTITY_TEST_DATABASE_URL")
class PollingIdentityDedupTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from electoral_db.auth import hash_password_with_new_salt

        target = make_url(URL)
        if (target.host, target.port, target.database) != (
            "127.0.0.1",
            55434,
            "legacy_gis_integrity",
        ):
            raise RuntimeError("Refusing non-disposable integration-test target")
        os.environ["DATABASE_URL"] = URL
        hashed, salt = hash_password_with_new_salt("Polling-identity-local-2026!")
        with psycopg.connect(URL) as c:
            c.execute(
                """
                INSERT INTO root_admins(root_admin_id, username, hashed_password, salt)
                VALUES (-120001, 'polling_identity_admin', %s, %s)
                ON CONFLICT (username) DO UPDATE
                SET hashed_password = excluded.hashed_password, salt = excluded.salt
                """,
                (hashed, salt),
            )
            c.commit()

    @staticmethod
    async def _seed_job(session, job_id: UUID) -> None:
        from sqlalchemy import text

        await session.execute(
            text(
                """
                INSERT INTO polling_identity_jobs (
                  job_id, correlation_id, scope_type, ac_no, status,
                  requested_by, idempotency_key
                ) VALUES (
                  :jid, :cid, 'ac', 1, 'completed', -120001, :idem
                )
                ON CONFLICT (job_id) DO NOTHING
                """
            ),
            {"jid": job_id, "cid": uuid4(), "idem": f"test-{job_id}"},
        )

    async def test_repeat_insert_reuses_active_proposal(self) -> None:
        from electoral_db.session import create_runtime, DatabaseSettings
        from app.root_admin.services.polling_identity.corrections import insert_draft_proposal

        settings = DatabaseSettings.from_environment()
        runtime = create_runtime(settings)
        job_a, job_b = uuid4(), uuid4()
        token = uuid4().hex[:8]
        preview = {
            "before_locality_type": "unknown",
            "after_locality_type": f"village_{token}",
            "village_name": "SAIDPURA",
        }
        async with runtime.transaction() as session:
            await self._seed_job(session, job_a)
            await self._seed_job(session, job_b)
            village = await session.scalar(
                __import__("sqlalchemy").text(
                    "SELECT village_id FROM villages WHERE ac_no = 1 LIMIT 1"
                )
            )
            self.assertIsNotNone(village)
            first = await insert_draft_proposal(
                session,
                job_id=job_a,
                ac_no=1,
                kind="set_locality_type",
                created_by=-120001,
                confidence=0.9,
                source="deterministic",
                evidence={},
                preview=preview,
                reason="test",
                village_id=int(village),
            )
            second = await insert_draft_proposal(
                session,
                job_id=job_b,
                ac_no=1,
                kind="set_locality_type",
                created_by=-120001,
                confidence=0.9,
                source="deterministic",
                evidence={},
                preview=preview,
                reason="test",
                village_id=int(village),
            )
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            self.assertEqual(first["proposal_id"], second["proposal_id"])
        await runtime.dispose()

    async def test_sequential_second_scan_reuses_without_new_row(self) -> None:
        from electoral_db.session import create_runtime, DatabaseSettings
        from sqlalchemy import text
        from app.root_admin.services.polling_identity.corrections import insert_draft_proposal

        settings = DatabaseSettings.from_environment()
        runtime = create_runtime(settings)
        token = uuid4().hex[:8]
        preview = {
            "before_booth_name": None,
            "after_booth_name": f"ROOM NO {token}",
            "booth_no": "9",
        }
        job_one, job_two = uuid4(), uuid4()
        async with runtime.transaction() as session:
            await self._seed_job(session, job_one)
            await self._seed_job(session, job_two)
            row = (
                await session.execute(
                    text(
                        "SELECT booth_id, ps_id FROM election_booths "
                        "WHERE ac_no = 1 AND ps_id IS NOT NULL LIMIT 1"
                    )
                )
            ).one()
            booth_id, ps_id = int(row[0]), int(row[1])
            before = await session.scalar(
                text("SELECT count(*) FROM polling_identity_proposals WHERE ac_no = 1")
            )
            a = await insert_draft_proposal(
                session,
                job_id=job_one,
                ac_no=1,
                kind="set_booth_name",
                created_by=-120001,
                confidence=0.92,
                source="deterministic",
                evidence={},
                preview=preview,
                reason="test",
                booth_id=booth_id,
                ps_id=ps_id,
            )
            b = await insert_draft_proposal(
                session,
                job_id=job_two,
                ac_no=1,
                kind="set_booth_name",
                created_by=-120001,
                confidence=0.92,
                source="deterministic",
                evidence={},
                preview=preview,
                reason="test",
                booth_id=booth_id,
                ps_id=ps_id,
            )
            after = await session.scalar(
                text("SELECT count(*) FROM polling_identity_proposals WHERE ac_no = 1")
            )
        self.assertIsNotNone(a)
        self.assertEqual(a["proposal_id"], b["proposal_id"])
        # First scan may insert one row; repeat scan must not add another.
        self.assertEqual(before + 1, after)
        await runtime.dispose()

    async def test_concurrent_inserts_share_one_active_row(self) -> None:
        from electoral_db.session import create_runtime, DatabaseSettings
        from sqlalchemy import text
        from app.root_admin.services.polling_identity.corrections import insert_draft_proposal

        settings = DatabaseSettings.from_environment()
        runtime = create_runtime(settings)
        token = uuid4().hex[:8]
        preview = {
            "before_locality_type": "unknown",
            "after_locality_type": f"concurrent_{token}",
        }
        job_a, job_b = uuid4(), uuid4()

        async def _once(job_id: UUID):
            rt = create_runtime(settings)
            async with rt.transaction() as session:
                await self._seed_job(session, job_id)
                village = await session.scalar(
                    text("SELECT village_id FROM villages WHERE ac_no = 1 LIMIT 1")
                )
                return await insert_draft_proposal(
                    session,
                    job_id=job_id,
                    ac_no=1,
                    kind="set_locality_type",
                    created_by=-120001,
                    confidence=0.9,
                    source="deterministic",
                    evidence={},
                    preview=preview,
                    reason="concurrent-test",
                    village_id=int(village),
                )
            await rt.dispose()

        await self._seed_job_standalone(job_a)
        await self._seed_job_standalone(job_b)
        left, right = await asyncio.gather(_once(job_a), _once(job_b))
        self.assertIsNotNone(left)
        self.assertIsNotNone(right)
        self.assertEqual(left["proposal_id"], right["proposal_id"])
        async with runtime.transaction() as session:
            active = await session.scalar(
                text(
                    """
                    SELECT count(*) FROM polling_identity_proposals
                    WHERE ac_no = 1 AND kind = 'set_locality_type'
                      AND status IN ('draft', 'approved')
                      AND preview->>'after_locality_type' = :after
                    """
                ),
                {"after": preview["after_locality_type"]},
            )
        self.assertEqual(int(active), 1)
        await runtime.dispose()

    @staticmethod
    async def _seed_job_standalone(job_id: UUID) -> None:
        import psycopg

        with psycopg.connect(URL) as c:
            c.execute(
                """
                INSERT INTO polling_identity_jobs (
                  job_id, correlation_id, scope_type, ac_no, status,
                  requested_by, idempotency_key
                ) VALUES (%s, %s, 'ac', 1, 'completed', -120001, %s)
                ON CONFLICT (job_id) DO NOTHING
                """,
                (job_id, uuid4(), f"test-{job_id}"),
            )
            c.commit()

    async def test_reuse_preserves_approved_job_and_status(self) -> None:
        from electoral_db.session import create_runtime, DatabaseSettings
        from sqlalchemy import text
        from app.root_admin.services.polling_identity.corrections import insert_draft_proposal

        settings = DatabaseSettings.from_environment()
        runtime = create_runtime(settings)
        job_orig, job_scan = uuid4(), uuid4()
        token = uuid4().hex[:8]
        preview = {
            "before_locality_type": "unknown",
            "after_locality_type": f"approved_{token}",
        }
        async with runtime.transaction() as session:
            await self._seed_job(session, job_orig)
            await self._seed_job(session, job_scan)
            village = await session.scalar(
                text("SELECT village_id FROM villages WHERE ac_no = 1 LIMIT 1")
            )
            created = await insert_draft_proposal(
                session,
                job_id=job_orig,
                ac_no=1,
                kind="set_locality_type",
                created_by=-120001,
                confidence=0.9,
                source="deterministic",
                evidence={"script_repair": {"encoding_type": "readable_english"}},
                preview=preview,
                reason="orig",
                village_id=int(village),
            )
            pid = created["proposal_id"]
            await session.execute(
                text(
                    """
                    UPDATE polling_identity_proposals
                    SET status = 'approved', approved_by = -120001, approved_at = now()
                    WHERE proposal_id = :pid
                    """
                ),
                {"pid": pid},
            )
        async with runtime.transaction() as session:
            village_id = await session.scalar(
                text("SELECT village_id FROM villages WHERE ac_no = 1 LIMIT 1")
            )
            reused = await insert_draft_proposal(
                session,
                job_id=job_scan,
                ac_no=1,
                kind="set_locality_type",
                created_by=-120001,
                confidence=0.9,
                source="deterministic",
                evidence={},
                preview=preview,
                reason="scan",
                village_id=int(village_id),
            )
            row = (
                await session.execute(
                    text(
                        "SELECT job_id::text, status, approved_by FROM polling_identity_proposals "
                        "WHERE proposal_id = :pid"
                    ),
                    {"pid": pid},
                )
            ).one()
        self.assertEqual(reused["proposal_id"], pid)
        self.assertEqual(str(row[0]), str(job_orig))
        self.assertEqual(row[1], "approved")
        self.assertEqual(int(row[2]), -120001)
        await runtime.dispose()


if __name__ == "__main__":
    unittest.main()