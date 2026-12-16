"""Opt-in integration tests. Hard-gated to one disposable local Docker clone."""
import asyncio
import json
import os
import subprocess
import unittest
from dataclasses import replace
from uuid import uuid4
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

ENABLED = os.getenv("POLLING_AI_LOCAL_CLONE_TEST") == "1"


def clone_url():
    return URL.create("postgresql+psycopg", username="polling_ai_clone_runner",
        password="isolated-polling-test-only", host="127.0.0.1", port=55433, database="polling_ai_upgrade_test")


def prepare_clone():
    """Verify the separately prepared clone; tests never bootstrap or migrate schemas."""
    engine = create_engine(clone_url(), hide_parameters=True)
    with engine.connect() as c:
        assert c.scalar(text("SELECT current_database()")) == "polling_ai_upgrade_test"
        for table in ("polling_identity_jobs", "polling_identity_proposals"):
            if not c.scalar(text("SELECT to_regclass(:name)"), {"name": table}):
                raise RuntimeError("Disposable clone is not prepared; no automatic schema changes")
    engine.dispose()


@unittest.skipUnless(ENABLED, "Opt-in disposable local clone only")
class CloneWorkflowTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        prepare_clone()

    async def asyncSetUp(self):
        from electoral_db import DatabaseSettings, create_runtime
        self.runtime = create_runtime(DatabaseSettings(database_url=clone_url().set(drivername="postgresql").render_as_string(hide_password=False)))

    async def asyncTearDown(self):
        await self.runtime.dispose()

    async def test_scan_checkpoint_restart_apply_and_rollback(self):
        from app.root_admin.services.polling_identity.queue import PostgresIdentityQueue
        from app.root_admin.services.polling_identity.job_runner import execute_claimed_job
        from app.root_admin.services.polling_identity import corrections
        from app.root_admin.services.gis_integrity.ai_providers import AiConfig, AiCallResult, AiProviderFactory, GeminiProviderAdapter
        from app.root_admin.services.polling_identity.ai_contract import IdentityBatchOutput
        from backend.tests.test_polling_ai_batch import result
        from app.root_admin.services.polling_identity.common import rows
        async with self.runtime.transaction() as s:
            admin = (await rows(s, "SELECT root_admin_id,username FROM root_admins LIMIT 1"))[0]
            ac_no = int(await s.scalar(text("SELECT ac_no FROM polling_stations GROUP BY ac_no ORDER BY count(*) LIMIT 1")))
            original = "QA PRIMARY SCHOOL " + uuid4().hex[:10]
            station = await s.scalar(text("INSERT INTO polling_stations(ac_no,name) VALUES (:ac,:name) RETURNING ps_id"), {"ac": ac_no, "name": original})
            queue = PostgresIdentityQueue()
            job = await queue.enqueue(s, requested_by=admin["root_admin_id"], scope_type="ac", ac_no=ac_no,
                ai_mode="full_ai", payload={"processing_mode": "ai_first", "batch_size": 20})
        async with self.runtime.transaction() as s:
            claimed = await queue.claim(s, worker_id="isolated-test")
        self.assertEqual(str(claimed["job_id"]), str(job["job_id"]))
        factory = AiProviderFactory(replace(AiConfig.from_env(), enabled=True, default_provider="gemini", fallback_enabled=False))
        calls = 0
        interrupted = False
        seen_records = []
        async def interpret(adapter, system, user, **kwargs):
            nonlocal calls, interrupted
            calls += 1
            # Assert HTTP occurs with no DB sessions checked out by this test worker.
            self.assertEqual(self.runtime.engine.pool.checkedout(), 0)
            if calls == 2 and not interrupted:
                interrupted = True
                return AiCallResult(provider="gemini", model=factory.config.gemini_model,
                    ok=False, status_code=429, retryable=True, retry_after_seconds=1, error="429 rate limit")
            out = []
            for item in json.loads(user)["records"]:
                seen_records.append(item["record_id"])
                value = result(item["record_id"])
                if item["record_id"] == f"{ac_no}:{station}":
                    value["station_name"] = {"action": "set", "value": original + " VERIFIED", "confidence": .98}
                out.append(value)
            return AiCallResult(provider="gemini", model=factory.config.gemini_model, ok=True,
                parsed=IdentityBatchOutput.model_validate({"results": out}), total_tokens=100)
        with patch.dict(os.environ, {"GEMINI_API_KEYS": "offline-test-key", "GEMINI_API_KEY": "", "GEMINI_RPM": "10000", "GEMINI_TPM": "10000000"}), patch.object(GeminiProviderAdapter, "generate_structured", interpret):
            await execute_claimed_job(self.runtime, claimed, queue=queue, ai_factory=factory)
            async with self.runtime.transaction() as s:
                waiting = (await rows(s, "SELECT status,payload FROM polling_identity_jobs WHERE job_id=:jid", jid=claimed["job_id"]))[0]
                self.assertEqual(waiting["status"], "queued")
                self.assertGreater(len(waiting["payload"]["ai_checkpoints"]), 0)
                await s.execute(text("UPDATE polling_identity_jobs SET next_run_at=now() WHERE job_id=:jid"), {"jid": claimed["job_id"]})
            await factory.close()
            # New process-equivalent provider instance; queue checkpoints survive it.
            factory = AiProviderFactory(replace(AiConfig.from_env(), enabled=True, fallback_enabled=False))
            async with self.runtime.transaction() as s:
                resumed = await queue.claim(s, worker_id="isolated-test-restarted")
            await execute_claimed_job(self.runtime, resumed, queue=queue, ai_factory=factory)
            self.assertEqual(len(seen_records), len(set(seen_records)), "Successful records were sent to AI twice")
        async with self.runtime.transaction() as s:
            final = (await rows(s, "SELECT * FROM polling_identity_jobs WHERE job_id=:jid", jid=claimed["job_id"]))[0]
            self.assertEqual(final["status"], "completed", final.get("error"))
            self.assertGreater(calls, 0)
            proposals = await rows(s, "SELECT * FROM polling_identity_proposals WHERE job_id=:jid AND ps_id=:ps", jid=claimed["job_id"], ps=station)
            self.assertEqual(len(proposals), 1)
            prop = proposals[0]
            self.assertEqual(await s.scalar(text("SELECT name FROM polling_stations WHERE ps_id=:ps"), {"ps": station}), original)
            actor = {**admin, "role": "root_admin"}
            await corrections.approve(s, actor=actor, proposal_ids=[prop["proposal_id"]], ac_no=ac_no, confirmation=f"APPLY AC {ac_no}", reason="Isolated integration test approval")
            await corrections.apply(s, actor=actor, proposal_ids=[prop["proposal_id"]], ac_no=ac_no, confirmation=f"APPLY AC {ac_no}", reason="Isolated integration test application")
            self.assertEqual(await s.scalar(text("SELECT name FROM polling_stations WHERE ps_id=:ps"), {"ps": station}), original + " VERIFIED")
            await corrections.rollback(s, actor=actor, proposal_ids=[prop["proposal_id"]], ac_no=ac_no, confirmation=f"ROLLBACK AC {ac_no}", reason="Isolated integration test rollback")
            self.assertEqual(await s.scalar(text("SELECT name FROM polling_stations WHERE ps_id=:ps"), {"ps": station}), original)
        await factory.close()
