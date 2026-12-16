"""Focused offline tests of V2 worker routing and checkpoint drafting."""
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.root_admin.services.polling_identity import job_runner
from app.root_admin.services.polling_identity.ai_batch import V2BatchInterpreter
from app.root_admin.services.polling_identity.ai_context import build_context
from app.root_admin.services.polling_identity.ai_contract import (
    V2IdentityResult, V2_PROMPT_VERSION, V2_LEGACY_PROMPT_VERSION,
)
from app.root_admin.routes import polling_identity as identity_routes


def finding(ps_id, village_id, booth_ids):
    return {"ac_no": 10, "ps_id": ps_id, "station_name": "PRIMARY SCHOOL",
            "village_id": village_id, "village_name": f"VILLAGE {village_id}",
            "booths": [{"booth_id": bid, "booth_no": str(bid), "booth_name": f"KAMRA {bid}",
                        "village_id": village_id, "village_name": f"VILLAGE {village_id}"}
                       for bid in booth_ids]}


def output(row):
    return V2IdentityResult.model_validate({
        "ps_id": row["ps_id"], "station_name": "PRIMARY SCHOOL",
        "locality_name": row["village_name"], "locality_type": "village",
        "matched_village_id": row["village_id"], "confidence": .9,
        "booths": [{"booth_id": b["booth_id"], "booth_name": f"ROOM {b['booth_id']}"}
                   for b in row["booths"]],
    })


class _Session:
    def __init__(self):
        self.sql = []
        self.params = []

    async def scalar(self, statement, params):
        return 3 if "polling_stations" in str(statement) else 3

    async def execute(self, statement, params):
        self.sql.append(str(statement))
        self.params.append(params)
        return SimpleNamespace(rowcount=1)


class _Queue:
    def __init__(self):
        self.result = None

    async def complete(self, session, **kwargs):
        self.result = kwargs["result"]
        return True


class V2WorkerTests(IsolatedAsyncioTestCase):
    async def test_new_adaptive_job_is_marked_v2_and_targets_30(self):
        enqueue = AsyncMock(return_value={"job_id": str(uuid4())})
        session = SimpleNamespace(commit=AsyncMock())
        with patch.object(identity_routes, "ensure_schema", AsyncMock()), \
             patch.object(identity_routes, "actor_id", return_value=1), \
             patch.object(identity_routes, "notify_outbox_relay"), \
             patch.object(identity_routes._queue, "enqueue", enqueue):
            await identity_routes.create_job(identity_routes.JobCreateRequest(ac_no=10),
                                             actor={}, session=session)
        sent = enqueue.await_args.kwargs
        self.assertEqual(sent["payload"]["interpretation_contract"], "v2")
        self.assertEqual(sent["payload"]["prompt_version"], V2_PROMPT_VERSION)
        self.assertEqual(sent["payload"]["batch_size"], 30)
        self.assertEqual(sent["payload"]["max_cost_usd"], .5)
        with patch.object(identity_routes, "ensure_schema", AsyncMock()), \
             patch.object(identity_routes, "actor_id", return_value=1), \
             patch.object(identity_routes, "notify_outbox_relay"), \
             patch.object(identity_routes._queue, "enqueue", enqueue):
            await identity_routes.create_job(identity_routes.JobCreateRequest(ac_no=10, ai_mode="hybrid"),
                                             actor={}, session=session)
        legacy_payload = enqueue.await_args.kwargs["payload"]
        self.assertNotIn("interpretation_contract", legacy_payload)
        self.assertEqual(legacy_payload["batch_size"], 10)

    async def test_v1_jobs_do_not_switch_contract_on_resume(self):
        self.assertFalse(job_runner._uses_v2_contract({"processing_mode": "adaptive_ai"}))
        self.assertFalse(job_runner._uses_v2_contract({"processing_mode": "deep_ai"}))
        self.assertTrue(job_runner._uses_v2_contract({"processing_mode": "adaptive_ai",
                                                     "interpretation_contract": "v2"}))

    async def test_v2_checkpoint_resume_preserves_ids_and_drafts_each_station(self):
        records = [finding(1, 7, [101, 102]), finding(2, 7, [201]), finding(3, 8, [301])]
        villages = [{"village_id": 7, "ac_no": 10, "name": "VILLAGE 7", "locality_type": "village"},
                    {"village_id": 8, "ac_no": 10, "name": "VILLAGE 8", "locality_type": "village"}]
        context = build_context(ac_no=10, ac_name="AC TEN", village_catalogue=villages,
            stations=[{"ps_id": f["ps_id"], "original_name": f["station_name"],
                       "village_id": f["village_id"], "village_name": f["village_name"],
                       "booths": [{"booth_id": b["booth_id"], "booth_no": b["booth_no"],
                                   "original_name": b["booth_name"], "village_id": b["village_id"],
                                   "village_name": b["village_name"]} for b in f["booths"]]}
                      for f in records])
        station = context["stations"][0]
        checkpoint = {"contract": "v2", "prompt_version": V2_PROMPT_VERSION, "ac_no": 10,
            "ps_id": 1, "key": job_runner._v2_source_key(context, station, "openai", "gpt-6-luna"),
            "provider": "openai", "model": "gpt-6-luna", "status": "resolved",
            "result": output(records[0]).model_dump()}
        payload = {"processing_mode": "adaptive_ai", "interpretation_contract": "v2",
                   "prompt_version": V2_PROMPT_VERSION, "batch_size": 30,
                   "ai_v2_checkpoints": {"10:1": checkpoint}}
        calls = []

        async def interpret(self, ctx, *, cancel_check):
            calls.append([s["ps_id"] for s in ctx["stations"]])
            self.failed_ps_ids = []
            accepted = {s["ps_id"]: output(records[s["ps_id"] - 1]) for s in ctx["stations"]}
            await self.persist_results(accepted)
            return accepted

        session = _Session()

        @asynccontextmanager
        async def db_session(runtime, sem):
            yield session

        async def rows(_session, sql, **kwargs):
            if "FROM public.polling_stations WHERE ac_no" in sql:
                return [{"ps_id": f["ps_id"], "name": f["station_name"],
                         "village_id": f["village_id"]} for f in records]
            if "FROM public.election_booths" in sql:
                return [{"ps_id": f["ps_id"], "booth_id": b["booth_id"],
                         "booth_no": b["booth_no"], "booth_name": b["booth_name"]}
                        for f in records for b in f["booths"]]
            return villages

        async def one(_session, sql, **kwargs):
            return {"name": "AC TEN"} if "FROM public.ac " in sql else {"job_id": kwargs["jid"]}

        async def scan(_session, *, after_ps_id, **kwargs):
            return records if after_ps_id == 0 else []

        drafted = []
        draft_versions = []

        async def draft(_session, **kwargs):
            drafted.append((kwargs["finding"]["ps_id"], [b.booth_id for b in kwargs["output"].booths]))
            draft_versions.append(kwargs["prompt_version"])
            return [{"proposal_id": uuid4()}]

        queue = _Queue()
        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna"),
                                  diagnostics=lambda: {})
        engine = V2BatchInterpreter(factory)
        with patch.object(job_runner, "_identity_db_session", db_session), \
             patch.object(job_runner, "rows", rows), patch.object(job_runner, "one", one), \
             patch.object(job_runner, "scan_ac", scan), patch.object(job_runner, "draft_v2_ai_proposals", draft), \
             patch.object(V2BatchInterpreter, "interpret", interpret), \
             patch.object(job_runner, "get_job_infra_settings", lambda: SimpleNamespace(redis_enabled=False)):
            await job_runner._run_v2_scan(None, job={}, payload=payload, ac_targets=[10],
                interpreter=engine, ai_factory=factory, queue=queue, job_id=uuid4(), lease_id=uuid4(),
                fencing=1, lease_seconds=90, created_by=1, db_sem=None,
                check_cancel=lambda: None, progress_cb=lambda *_: None)
        self.assertEqual(calls, [[2, 3]])
        self.assertEqual(drafted, [(1, [101, 102]), (2, [201]), (3, [301])])
        self.assertEqual(queue.result["processed_records"], 3)
        self.assertEqual(queue.result["failed_records"], 0)
        self.assertEqual(queue.result["unlinked_booth_count"], 3)
        self.assertTrue(all("polling_identity_jobs" in sql for sql in session.sql))
        self.assertTrue(any("heartbeat_at=now()" in sql and "lease_expires_at=" in sql
                            for sql in session.sql))

        async def partial_interpret(self, ctx, *, cancel_check):
            self.failed_ps_ids = [3]
            self.failure_reasons = {3: "AI response missing or invalid after adaptive retries"}
            accepted = {2: output(records[1])}
            await self.persist_results(accepted)
            return {**accepted, 3: None}

        drafted.clear()
        queue2 = _Queue()
        with patch.object(job_runner, "_identity_db_session", db_session), \
             patch.object(job_runner, "rows", rows), patch.object(job_runner, "one", one), \
             patch.object(job_runner, "scan_ac", scan), patch.object(job_runner, "draft_v2_ai_proposals", draft), \
             patch.object(V2BatchInterpreter, "interpret", partial_interpret), \
             patch.object(job_runner, "get_job_infra_settings", lambda: SimpleNamespace(redis_enabled=False)):
            await job_runner._run_v2_scan(None, job={}, payload=payload, ac_targets=[10],
                interpreter=V2BatchInterpreter(factory), ai_factory=factory, queue=queue2,
                job_id=uuid4(), lease_id=uuid4(), fencing=1, lease_seconds=90,
                created_by=1, db_sem=None, check_cancel=lambda: None,
                progress_cb=lambda *_: None)
        self.assertEqual(drafted, [(1, [101, 102]), (2, [201])])
        self.assertEqual(queue2.result["failed_records"], 1)
        self.assertEqual(queue2.result["unresolved_records"], 1)
        self.assertTrue(any('"10:3"' in str(params.get("state", "")) and
                            '"status": "failed"' in str(params.get("state", ""))
                            for params in session.params))

        old_checkpoint = {**checkpoint, "prompt_version": V2_LEGACY_PROMPT_VERSION,
                          "key": job_runner._v2_source_key(
                              context, station, "openai", "gpt-6-luna",
                              prompt_version=V2_LEGACY_PROMPT_VERSION)}
        old_payload = {**payload, "prompt_version": V2_LEGACY_PROMPT_VERSION,
                       "ai_v2_checkpoints": {"10:1": old_checkpoint}}
        drafted.clear()
        draft_versions.clear()
        calls.clear()
        queue3 = _Queue()
        with patch.object(job_runner, "_identity_db_session", db_session), \
             patch.object(job_runner, "rows", rows), patch.object(job_runner, "one", one), \
             patch.object(job_runner, "scan_ac", scan), patch.object(job_runner, "draft_v2_ai_proposals", draft), \
             patch.object(V2BatchInterpreter, "interpret", interpret), \
             patch.object(job_runner, "get_job_infra_settings", lambda: SimpleNamespace(redis_enabled=False)):
            await job_runner._run_v2_scan(None, job={}, payload=old_payload, ac_targets=[10],
                interpreter=V2BatchInterpreter(factory, prompt_version=V2_LEGACY_PROMPT_VERSION),
                ai_factory=factory, queue=queue3, job_id=uuid4(), lease_id=uuid4(),
                fencing=1, lease_seconds=90, created_by=1, db_sem=None,
                check_cancel=lambda: None, progress_cb=lambda *_: None)
        self.assertEqual(calls, [[2, 3]])
        self.assertEqual(draft_versions, [V2_LEGACY_PROMPT_VERSION] * 3)
        self.assertEqual(queue3.result["prompt_version"], V2_LEGACY_PROMPT_VERSION)
