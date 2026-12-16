"""Offline contract, batching and shared provider health regression tests."""
import asyncio
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.root_admin.services.polling_identity.ai_contract import IdentityBatchOutput, IdentityResult, context_for
from app.root_admin.services.polling_identity.ai_batch import BatchInterpreter, BudgetExceeded, ProviderPaused
from app.root_admin.services.gis_integrity.ai_providers import (
    AiConfig,
    AiCallResult,
    AiProviderFactory,
    OpenAIProviderAdapter,
    _classify_exception,
    estimate_cost_usd,
)


def result(rid):
    decision = {"action": "keep", "value": None, "confidence": .9}
    return {"record_id": rid, "detected_language": "english", "detected_encoding": "unicode",
        "encoding_status": "valid", "corrected_hindi": None, "roman_transliteration": None,
        "station_name": dict(decision), "booth_name": dict(decision), "locality_name": dict(decision),
        "locality_type": None, "overall_confidence": .9, "issues_detected": [],
        "requires_review": False, "rationale": "Source is already readable."}


def finding(n):
    return {"ac_no": 1, "ps_id": n, "station_name": f"SCHOOL {n}"}


class ContractTests(unittest.TestCase):
    def test_rejects_duplicate_missing_unexpected_and_unknown_fields(self):
        valid = IdentityBatchOutput(results=[IdentityResult(**result("1:1"))])
        for expected in (["1:2"], ["1:1", "1:2"], ["1:1", "1:1"]):
            with self.assertRaises(ValueError):
                valid.correlate(expected)
        with self.assertRaises(ValueError):
            IdentityResult(**{**result("1:1"), "invented_id": 3})

    def test_unknown_is_not_removal_and_confidence_is_bounded(self):
        for decision in ({"action": "set", "value": None, "confidence": .8},
                         {"action": "remove", "value": "SCHOOL", "confidence": .8},
                         {"action": "unknown", "value": None, "confidence": 1.1}):
            with self.assertRaises(ValueError):
                IdentityResult(**{**result("1:1"), "station_name": decision})


class BatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_full_ai_reports_provider_usage(self):
        from app.root_admin.services.polling_identity.job_runner import resolve_finding_with_ai
        from app.root_admin.services.polling_identity.ai import IdentityParseOutput
        provider_result = AiCallResult(provider="openai", model="gpt-6-luna", ok=True,
            parsed=IdentityParseOutput(station_name="SCHOOL", booth_name=None, locality_name=None,
                locality_type=None, confidence=.9, rationale="Source is readable."),
            prompt_tokens=1000, completion_tokens=1000, total_tokens=2000,
            estimated_cost_usd=.0006)
        factory = AsyncMock()
        factory.invoke_with_retry.return_value = provider_result
        observed = []
        with patch("app.root_admin.services.polling_identity.ai.AiConfig.from_env",
                   return_value=replace(AiConfig.from_env(), enabled=True)):
            parsed = await resolve_finding_with_ai(finding(1), ai_mode="full_ai",
                ai_provider="openai", ai_model="gpt-6-luna", factory=factory,
                on_result=observed.append)
        self.assertEqual(parsed.station_name, "SCHOOL")
        self.assertEqual(observed[0].estimated_cost_usd, .0006)
        self.assertEqual(observed[0].total_tokens, 2000)

    async def test_gpt_6_luna_structured_request_and_spending_reservation(self):
        self.assertEqual(estimate_cost_usd("gpt-6-luna", 1000, 1000), 0.0006)
        output = {"results": [result("1:1")]}
        completion = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(output)))],
            usage=SimpleNamespace(prompt_tokens=1000, completion_tokens=1000, total_tokens=2000),
        )
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=completion))))
        adapter = OpenAIProviderAdapter("gpt-6-luna", 25, api_key="test-only")
        adapter._client = client
        adapter._pooled = True
        response = await adapter.generate_structured("system", "user", response_model=IdentityBatchOutput, max_output_tokens=1200)
        self.assertTrue(response.ok, response.error)
        self.assertEqual(response.estimated_cost_usd, 0.0006)
        sent = client.chat.completions.create.await_args.kwargs
        self.assertEqual(sent["model"], "gpt-6-luna")
        self.assertEqual(sent["max_completion_tokens"], 1200)
        self.assertNotIn("max_tokens", sent)
        self.assertNotIn("temperature", sent)
        self.assertEqual(sent["response_format"]["type"], "json_schema")
        config = replace(AiConfig.from_env(), default_provider="openai", openai_model="gpt-6-luna")
        factory = AsyncMock()
        factory.config = config
        affordable = BatchInterpreter(factory, max_tokens=2100, max_cost_usd=0.001)
        await affordable.reserve_request("openai", "gpt-6-luna", 1000, 1000)
        self.assertEqual(affordable.metrics["reserved_cost_usd"], 0.0006)
        with self.assertRaises(BudgetExceeded):
            await affordable.reserve_request("openai", "gpt-6-luna", 1000, 1000)
        too_expensive = BatchInterpreter(factory, max_tokens=2100, max_cost_usd=0.0005)
        with self.assertRaises(BudgetExceeded):
            await too_expensive.reserve_request("openai", "gpt-6-luna", 1000, 1000)

    async def test_null_room_before_value_is_revalidated_under_lock(self):
        from app.root_admin.services.polling_identity import corrections
        for current, expected in ((None, True), ("ROOM 1", False)):
            query = AsyncMock(side_effect=[{"booth_id": 1}, {"booth_name": current}])
            with patch.object(corrections, "one", query):
                actual = await corrections._source_state_matches_preview(AsyncMock(), kind="set_booth_name",
                    ps_id=1, booth_id=1, village_id=None, preview={"before_booth_name": None, "after_booth_name": "ROOM 2"})
            self.assertEqual(actual, expected)
            self.assertIn("FOR UPDATE", query.call_args_list[0].args[1])

    async def test_twenty_records_one_request_and_cache(self):
        config = AiConfig.from_env()
        factory = AsyncMock()
        factory.config = config
        factory.invoke_with_retry.return_value = AiCallResult(provider="gemini", model="test", ok=True,
            parsed=IdentityBatchOutput(results=[IdentityResult(**result(f"1:{n}")) for n in range(20)]))
        engine = BatchInterpreter(factory, batch_size=20)
        records = [finding(n) for n in range(20)]
        self.assertEqual(len(await engine.interpret(records)), 20)
        self.assertEqual(len(await engine.interpret(records)), 20)
        self.assertEqual(factory.invoke_with_retry.await_count, 1)

    async def test_bad_batch_splits_to_single_record(self):
        factory = AsyncMock()
        factory.config = AiConfig.from_env()
        factory.invoke_with_retry.side_effect = [
            AiCallResult(provider="gemini", model="test", ok=False, error="Schema validation failed"),
            *[AiCallResult(provider="gemini", model="test", ok=True,
                parsed=IdentityBatchOutput(results=[IdentityResult(**result(f"1:{n}"))])) for n in (1, 2)]]
        engine = BatchInterpreter(factory)
        self.assertEqual(len(await engine.interpret([finding(1), finding(2)])), 2)
        self.assertEqual(engine.metrics["api_requests"], 3)

    async def test_provider_pause_does_not_split_or_retry_storm(self):
        factory = AsyncMock()
        factory.config = AiConfig.from_env()
        factory.invoke_with_retry.return_value = AiCallResult(provider="gemini", model="test", ok=False,
            status_code=429, retryable=True, retry_after_seconds=60)
        with self.assertRaises(ProviderPaused):
            await BatchInterpreter(factory).interpret([finding(1), finding(2)])
        self.assertEqual(factory.invoke_with_retry.await_count, 1)

    async def test_cancel_during_provider_wait_cleans_task(self):
        factory = AsyncMock()
        factory.config = AiConfig.from_env()
        async def slow(*args, **kwargs):
            await asyncio.sleep(30)
        factory.invoke_with_retry.side_effect = slow
        checks = 0
        def cancel():
            nonlocal checks
            checks += 1
            if checks > 2:
                raise asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await BatchInterpreter(factory).interpret([finding(1)], cancel_check=cancel)

    async def test_timeout_splits_batch_instead_of_pausing_as_rate_limited(self):
        factory = AsyncMock()
        factory.config = AiConfig.from_env()
        async def invoke(system, user, **kwargs):
            recs = json.loads(user)["records"]
            if len(recs) > 1:
                return AiCallResult(
                    provider="openai",
                    model="gpt-6-luna",
                    ok=False,
                    retryable=True,
                    exception_type="TimeoutError",
                    failure_kind="read_timeout",
                    completion_status="timeout",
                    retry_count=2,
                    backoff_seconds=1.8,
                    error="TimeoutError: ",
                )
            return AiCallResult(
                provider="openai",
                model="gpt-6-luna",
                ok=True,
                prompt_tokens=300,
                completion_tokens=150,
                total_tokens=450,
                estimated_cost_usd=0.000105,
                completion_status="completed:stop",
                parsed=IdentityBatchOutput(results=[IdentityResult(**result(recs[0]["record_id"]))]),
            )
        factory.invoke_with_retry.side_effect = invoke
        engine = BatchInterpreter(factory, batch_size=10)
        out = await engine.interpret([finding(1), finding(2)])
        self.assertEqual(len(out), 2)
        self.assertEqual(engine.metrics["api_requests"], 3)

    async def test_single_record_timeout_pauses_with_timeout_reason_not_rate_limited(self):
        factory = AsyncMock()
        factory.config = AiConfig.from_env()
        factory.invoke_with_retry.return_value = AiCallResult(
            provider="openai",
            model="gpt-6-luna",
            ok=False,
            retryable=True,
            exception_type="TimeoutError",
            failure_kind="read_timeout",
            completion_status="timeout",
            error="TimeoutError: ",
        )
        with self.assertRaises(ProviderPaused) as ctx:
            await BatchInterpreter(factory).interpret([finding(1)])
        self.assertEqual(ctx.exception.reason, "read_timeout")
        self.assertIn("timeout", (ctx.exception.phase or "").lower())
        self.assertNotIn("rate limited", (ctx.exception.phase or "").lower())

    async def test_reservations_released_on_timeout_and_success_and_semaphore_released_before_sleep(self):
        config = replace(AiConfig.from_env(), enabled=True, default_provider="openai", openai_model="gpt-6-luna", fallback_enabled=False)
        factory = AiProviderFactory(config)
        adapter = AsyncMock()
        semaphore_locked_during_sleep = []

        async def fake_sleep(_delay):
            semaphore_locked_during_sleep.append(factory._semaphore.locked())

        adapter.generate_structured.side_effect = [
            AiCallResult(provider="openai", model="gpt-6-luna", ok=False, retryable=True, exception_type="TimeoutError", failure_kind="read_timeout", error="TimeoutError: "),
            AiCallResult(provider="openai", model="gpt-6-luna", ok=False, retryable=True, exception_type="TimeoutError", failure_kind="read_timeout", error="TimeoutError: "),
            AiCallResult(provider="openai", model="gpt-6-luna", ok=False, retryable=True, exception_type="TimeoutError", failure_kind="read_timeout", error="TimeoutError: "),
        ]
        engine = BatchInterpreter(factory, max_cost_usd=0.50)
        with (
            patch("app.root_admin.services.gis_integrity.ai_providers._get_provider_keys", return_value=["fake-openai"]),
            patch.object(factory, "create", return_value=adapter),
            patch("app.root_admin.services.gis_integrity.ai_providers.asyncio.sleep", side_effect=fake_sleep),
        ):
            res = await factory.invoke_with_retry(
                "sys",
                "user",
                provider="openai",
                model="gpt-6-luna",
                max_retries=2,
                max_output_tokens=4200,
                request_guard=engine.reserve_request,
                release_guard=engine.release_reservation,
            )
        self.assertFalse(res.ok)
        self.assertEqual(res.retry_count, 2)
        self.assertGreater(res.backoff_seconds, 0.0)
        # Reservations must be released after failures so retries never accumulate 56,649+ tokens.
        self.assertEqual(engine.metrics["reserved_tokens"], 0)
        self.assertEqual(engine.metrics["reserved_cost_usd"], 0.0)
        self.assertEqual(semaphore_locked_during_sleep, [False, False])
        await factory.close()

    def test_exception_classification_distinguishes_429_5xx_connect_and_read_timeout(self):
        import httpx
        import openai
        from app.root_admin.services.gis_integrity.ai_providers import _openai_http_timeout

        self.assertEqual(_classify_exception(RuntimeError("429 rate limit"), 429), ("rate_limit", True))
        self.assertEqual(_classify_exception(RuntimeError("503 service unavailable"), 503), ("server_error", True))
        self.assertEqual(_classify_exception(httpx.ConnectTimeout("connect timed out"), None), ("connect_timeout", True))
        self.assertEqual(_classify_exception(httpx.ReadTimeout("read timed out"), None), ("read_timeout", True))
        self.assertEqual(_classify_exception(TimeoutError(), None), ("read_timeout", True))
        timeout_cfg = _openai_http_timeout(90.0)
        self.assertIsInstance(timeout_cfg, openai.Timeout)
        async def _build_and_close():
            client = openai.AsyncOpenAI(api_key="test-only", timeout=timeout_cfg, max_retries=0)
            await client.close()
        asyncio.run(_build_and_close())

    async def test_openai_streaming_assembles_chunks_and_usage(self):
        output = json.dumps({"results": [result("1:1")]})
        async def chunk_stream():
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=output[:40]), finish_reason=None)], usage=None)
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=output[40:]), finish_reason="stop")], usage=None)
            yield SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=200, completion_tokens=80, total_tokens=280))

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=chunk_stream()))))
        adapter = OpenAIProviderAdapter("gpt-6-luna", 90, api_key="test-only")
        adapter._client = client
        adapter._pooled = True
        response = await adapter.generate_structured("system", "user", response_model=IdentityBatchOutput, max_output_tokens=1200, stream=True)
        self.assertTrue(response.ok, response.error)
        self.assertEqual(response.total_tokens, 280)
        self.assertEqual(response.completion_status, "completed:stop")
        sent = client.chat.completions.create.await_args.kwargs
        self.assertTrue(sent["stream"])
        self.assertEqual(sent["stream_options"], {"include_usage": True})

    async def test_batch_observability_logs_all_required_fields(self):
        factory = AsyncMock()
        factory.config = AiConfig.from_env()
        factory.invoke_with_retry.return_value = AiCallResult(
            provider="openai",
            model="gpt-6-luna",
            ok=True,
            prompt_tokens=500,
            completion_tokens=220,
            total_tokens=720,
            estimated_cost_usd=0.00016,
            status_code=200,
            completion_status="completed:stop",
            retry_count=1,
            backoff_seconds=0.65,
            parsed=IdentityBatchOutput(results=[IdentityResult(**result("1:1"))]),
        )
        engine = BatchInterpreter(factory, batch_size=10)
        with self.assertLogs("electoral_intelligence.polling_identity_ai_batch", level="INFO") as logs:
            await engine.interpret([finding(1)])
        payload = json.loads(logs.output[-1].split("INFO:electoral_intelligence.polling_identity_ai_batch:")[-1])
        for key in (
            "http_status",
            "exception_type",
            "duration_ms",
            "actual_batch_size",
            "reserved_tokens",
            "actual_tokens",
            "retry_count",
            "backoff_seconds",
            "completion_status",
        ):
            self.assertIn(key, payload)
        self.assertEqual(payload["actual_batch_size"], 1)
        self.assertEqual(payload["actual_tokens"], 720)
        self.assertEqual(payload["retry_count"], 1)
        self.assertEqual(payload["backoff_seconds"], 0.65)
        self.assertEqual(payload["completion_status"], "completed:stop")


class ProviderHealthTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_credential_uses_another_key_without_losing_health(self):
        config = replace(AiConfig.from_env(), enabled=True, fallback_enabled=False)
        factory = AiProviderFactory(config)
        bad, good = AsyncMock(), AsyncMock()
        bad.generate_structured.return_value = AiCallResult(provider="gemini", model=config.gemini_model,
            ok=False, status_code=401, error="Invalid API key")
        good.generate_structured.return_value = AiCallResult(provider="gemini", model=config.gemini_model, ok=True)
        with patch("app.root_admin.services.gis_integrity.ai_providers._get_provider_keys", return_value=["bad", "good"]), patch("random.shuffle", lambda keys: None), patch.object(factory, "create", side_effect=[bad, good]):
            self.assertTrue((await factory.invoke_with_retry("s", "u")).ok)
            self.assertTrue((await factory.invoke_with_retry("s", "u")).ok)
        self.assertEqual(bad.generate_structured.await_count, 1)
        self.assertEqual(good.generate_structured.await_count, 2)
        await factory.close()

    async def test_concurrent_429s_do_not_start_subsequent_requests(self):
        factory = AiProviderFactory(replace(AiConfig.from_env(), enabled=True, fallback_enabled=False))
        adapter = AsyncMock()
        async def limited(*args, **kwargs):
            await asyncio.sleep(.01)
            return AiCallResult(provider="gemini", model=factory.config.gemini_model, ok=False,
                status_code=429, error="429 rate limit", retry_after_seconds=60)
        adapter.generate_structured.side_effect = limited
        with patch("app.root_admin.services.gis_integrity.ai_providers._get_provider_keys", return_value=["fake"]), patch.object(factory, "create", return_value=adapter):
            await asyncio.gather(*(factory.invoke_with_retry("s", "u") for _ in range(8)))
        self.assertLessEqual(adapter.generate_structured.await_count, factory.config.max_concurrency)
        await factory.close()

    async def test_shared_project_quota_blocks_next_request_without_key_rotation(self):
        config = replace(AiConfig.from_env(), enabled=True, fallback_enabled=False)
        factory = AiProviderFactory(config)
        adapter = AsyncMock()
        adapter.generate_structured.return_value = AiCallResult(provider="gemini", model=config.gemini_model,
            ok=False, status_code=429, error="quota exceeded", retry_after_seconds=60)
        with patch("app.root_admin.services.gis_integrity.ai_providers._get_provider_keys", return_value=["fake-one", "fake-two"]), patch.object(factory, "create", return_value=adapter):
            first = await factory.invoke_with_retry("system", "user")
            second = await factory.invoke_with_retry("system", "user")
        self.assertFalse(first.ok)
        self.assertEqual(second.status_code, 429)
        self.assertEqual(adapter.generate_structured.await_count, 1)
        self.assertNotIn("fake-one", str(factory.diagnostics()))
        await factory.close()

    def test_worker_status_strips_ai_checkpoints_from_active_identity_jobs(self):
        from app.root_admin.services.gis_integrity.job_maintenance import _public_active_identity

        raw = {
            "job_id": "f2e500b0-6285-40fe-a510-4ef3d7d0ddd9",
            "ac_no": 5,
            "status": "running",
            "progress": 23,
            "payload": {
                "processed_records": 90,
                "proposals_drafted": 64,
                "total_records": 502,
                "ai_metrics": {"tokens": 41559, "api_requests": 8},
                "ai_checkpoints": {"5:1": {"key": "k1", "result": {"foo": "bar"}}, "5:2": {"key": "k2"}},
            },
        }
        cleaned = _public_active_identity(raw)
        self.assertNotIn("ai_checkpoints", cleaned["payload"])
        self.assertEqual(cleaned["payload"]["processed_records"], 90)
        self.assertEqual(cleaned["payload"]["proposals_drafted"], 64)
        self.assertEqual(cleaned["payload"]["ai_metrics"]["tokens"], 41559)
        self.assertEqual(cleaned["checkpoint_records"], 2)

    async def test_job_runner_executes_ai_batches_concurrently_and_persists_per_wave(self):
        import contextlib
        import os
        from uuid import uuid4
        from app.root_admin.services.polling_identity import job_runner

        stations = [
            {
                "ac_no": 5,
                "ps_id": i + 1,
                "station_name": f"PRIMARY SCHOOL {i + 1}",
                "village_id": 100 + i,
                "booth_count": 1,
                "sample_booth_name": None,
            }
            for i in range(6)
        ]

        class _Session:
            def __init__(self, state_updates, job_row):
                self._state_updates = state_updates
                self._job_row = job_row

            async def scalar(self, stmt, params=None):
                sql = str(stmt)
                if "SELECT count(*) FROM public.polling_stations" in sql:
                    return len(stations)
                if "SELECT count(*) FROM public.polling_identity_proposals" in sql:
                    return len(stations)
                return 0

            async def execute(self, stmt, params=None):
                sql = str(stmt)
                if "UPDATE public.polling_identity_jobs" in sql and params and "state" in params:
                    patch_state = json.loads(params["state"])
                    self._job_row["payload"] = {**self._job_row["payload"], **patch_state}
                    if "prog" in params:
                        self._job_row["progress"] = params["prog"]
                        self._job_row["phase"] = params["phase"]
                    if "processed_records" in patch_state:
                        self._state_updates.append(
                            (params.get("prog"), patch_state["processed_records"], dict(patch_state.get("ai_cursor") or {}))
                        )
                return SimpleNamespace(rowcount=1)

        job_id = uuid4()
        lease_id = uuid4()
        job_row = {
            "job_id": job_id,
            "lease_id": lease_id,
            "fencing_token": 1,
            "ac_no": 5,
            "scope_type": "ac",
            "ai_mode": "full_ai",
            "requested_by": 1,
            "attempt": 1,
            "max_attempts": 3,
            "payload": {
                "processing_mode": "adaptive_ai",
                "batch_size": 1,
                "max_cost_usd": 0.5,
                "max_tokens": 100000,
                "ai_provider": "openai",
                "ai_model": "gpt-6-luna",
            },
        }
        state_updates = []

        class _Runtime:
            @contextlib.asynccontextmanager
            async def transaction(self):
                yield _Session(state_updates, job_row)

        class _Queue:
            def __init__(self):
                self.completed = None

            async def heartbeat(self, *args, **kwargs):
                return True

            async def report_progress(self, *args, **kwargs):
                return None

            async def complete(self, session, *, result, **kwargs):
                self.completed = result
                return True

            async def defer(self, *args, **kwargs):
                return None

            async def fail_or_retry(self, *args, **kwargs):
                return "failed"

        async def fake_rows(session, sql, **params):
            if "FROM public.polling_stations WHERE ac_no=:ac AND ps_id>:after" in sql:
                after = int(params["after"])
                return [{"ps_id": s["ps_id"]} for s in stations if s["ps_id"] > after][: int(params["limit"])]
            if "FROM public.villages" in sql:
                return [{"village_id": 100 + i, "name": f"VILLAGE {i + 1}"} for i in range(6)]
            return []

        async def fake_one(session, sql, **params):
            if "FROM public.polling_identity_jobs" in sql:
                return {"job_id": job_id}
            return None

        async def fake_scan_ac(session, *, ac_no, include_all=False, after_ps_id=0, page_size=100):
            return [s for s in stations if s["ps_id"] > after_ps_id][:page_size]

        async def fake_draft(session, *, job_id, finding, output, created_by, provider, model, village_catalog=None):
            return [{"proposal_id": f"prop-{finding['ps_id']}"}]

        factory = AiProviderFactory(replace(AiConfig.from_env(), enabled=True, default_provider="openai", fallback_enabled=False, max_concurrency=3))
        active_calls = 0
        peak_concurrency = 0
        adapter = AsyncMock()

        async def generate(system, user, **kwargs):
            nonlocal active_calls, peak_concurrency
            active_calls += 1
            peak_concurrency = max(peak_concurrency, active_calls)
            await asyncio.sleep(0.03)
            active_calls -= 1
            recs = json.loads(user)["records"]
            return AiCallResult(
                provider="openai",
                model="gpt-6-luna",
                ok=True,
                status_code=200,
                parsed=IdentityBatchOutput.model_validate({"results": [result(r["record_id"]) for r in recs]}),
                prompt_tokens=500,
                completion_tokens=400,
                total_tokens=900,
                estimated_cost_usd=0.0005,
            )

        adapter.generate_structured.side_effect = generate
        queue = _Queue()
        with patch.dict(os.environ, {"OPENAI_API_KEYS": "sk-test", "OPENAI_API_KEY": ""}), \
                patch.object(factory, "create", return_value=adapter), \
                patch.object(job_runner, "rows", side_effect=fake_rows), \
                patch.object(job_runner, "one", side_effect=fake_one), \
                patch.object(job_runner, "scan_ac", side_effect=fake_scan_ac), \
                patch.object(job_runner, "draft_ai_proposals", side_effect=fake_draft):
            await job_runner.execute_claimed_job(_Runtime(), job_row, queue=queue, ai_factory=factory)

        self.assertGreaterEqual(peak_concurrency, 2)
        self.assertEqual([u[1] for u in state_updates], [3, 6])
        self.assertEqual(queue.completed["processed_records"], 6)
        self.assertEqual(queue.completed["proposals_drafted"], 6)
        self.assertEqual(state_updates[-1][2], {"5": 6})
        await factory.close()
