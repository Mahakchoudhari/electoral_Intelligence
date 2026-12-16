"""Offline contract, batching and shared provider health regression tests."""
import asyncio
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.root_admin.services.polling_identity.ai_contract import IdentityBatchOutput, IdentityResult, context_for
from app.root_admin.services.polling_identity.ai_batch import BatchInterpreter, BudgetExceeded, ProviderPaused
from app.root_admin.services.gis_integrity.ai_providers import AiConfig, AiCallResult, AiProviderFactory, OpenAIProviderAdapter, estimate_cost_usd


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
        engine = BatchInterpreter(factory)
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
