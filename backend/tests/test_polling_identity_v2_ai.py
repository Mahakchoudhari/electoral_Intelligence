"""Offline tests for the separate Polling Identity V2 AI interface."""
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.root_admin.services.polling_identity.ai_batch import V2BatchInterpreter
from app.root_admin.services.polling_identity.ai_batch import BudgetExceeded, ProviderPaused
from app.root_admin.services.polling_identity.ai_context import build_context
from app.root_admin.services.polling_identity.ai_contract import (
    V2BatchOutput, V2IdentityResult, V2_PROMPT_VERSION, V2_SYSTEM_PROMPT, v2_user_prompt,
)
from app.root_admin.services.gis_integrity.ai_providers import AiCallResult, AiConfig, AiProviderFactory, estimate_cost_usd


def context(count=30):
    return build_context(
        ac_no=10, ac_name="Shamli",
        village_catalogue=[{"village_id": 7, "name": "Tidauli"}],
        stations=[{"ps_id": i, "original_name": f"School Tidauli Room {i}",
                   "village_id": 7, "village_name": "Tidauli",
                   "booths": [{"booth_id": 1000 + i, "booth_no": str(i),
                               "original_name": f"Room {i}", "village_id": 7,
                               "village_name": "Tidauli"}]} for i in range(1, count + 1)],
    )


def result(i, *, village=7, booth_id=None):
    return {"ps_id": i, "station_name": "School Tidauli", "locality_name": "Tidauli",
            "locality_type": "village", "matched_village_id": village, "confidence": .9,
            "booths": [{"booth_id": booth_id or 1000 + i, "booth_name": f"ROOM {i}"}]}


class ContractTests(unittest.TestCase):
    def test_compact_catalogue_retains_all_rows_types_and_four_batch_sizes(self):
        for village_count in (50, 150, 300, 500):
            villages = [{"village_id": i, "name": f"VILLAGE {i:04d}", "locality_type": "village"}
                        for i in range(1, village_count + 1)]
            for station_count in (30, 15, 8, 5):
                stations = [{"ps_id": i, "original_name": f"SCHOOL {i}", "village_id": i,
                             "village_name": f"VILLAGE {i:04d}",
                             "booths": [{"booth_id": i * 10 + j, "booth_no": str(i * 10 + j),
                                         "original_name": f"ROOM {j}", "village_id": i,
                                         "village_name": f"VILLAGE {i:04d}"} for j in (1, 2)]}
                            for i in range(1, station_count + 1)]
                data = build_context(ac_no=10, ac_name="Shamli", stations=stations,
                                     village_catalogue=villages)
                prompt = v2_user_prompt(data)
                encoded = json.loads(prompt)
                self.assertEqual(len(encoded["village_catalogue"]), village_count)
                self.assertEqual(encoded["village_catalogue"][-1],
                                 [village_count, f"VILLAGE {village_count:04d}", "village"])
                self.assertEqual(len(encoded["stations"]), station_count)
                self.assertLess(len(prompt), V2BatchInterpreter.V2_PROMPT_CHAR_CEILING)

    def test_context_preserves_all_booths_and_catalogue(self):
        data = context(1)
        data["stations"][0]["booths"].append({"booth_id": 2001, "eci_booth_number": "2",
            "original_name": "Other room", "existing_village_id": None, "existing_village_name": None})
        self.assertEqual(len(data["stations"][0]["booths"]), 2)
        self.assertEqual(data["village_catalogue"], [{"village_id": 7, "name": "Tidauli", "locality_type": None}])
        with self.assertRaises(ValueError):
            context(31)

    def test_raw_hindi_and_legacy_font_names_reach_prompt_unchanged(self):
        data = build_context(ac_no=10, ac_name="शामली",
            stations=[{"ps_id": 1, "original_name": "प्राथमिक विद्यालय कमरा १",
                       "village_id": None, "village_name": None,
                       "booths": [{"booth_id": 9, "booth_no": "91",
                                   "original_name": "izkFkfed fo|ky;", "village_id": None,
                                   "village_name": None}]}], village_catalogue=[])
        self.assertEqual(data["stations"][0]["original_name"], "प्राथमिक विद्यालय कमरा १")
        self.assertEqual(data["stations"][0]["booths"][0]["original_name"], "izkFkfed fo|ky;")

    def test_strict_contract_and_correlation(self):
        self.assertIn(V2_PROMPT_VERSION, V2_SYSTEM_PROMPT)
        self.assertNotIn("rationale", V2IdentityResult.model_fields)
        with self.assertRaises(ValueError):
            V2IdentityResult.model_validate({**result(1), "rationale": "invented"})
        with self.assertRaises(ValueError):
            V2IdentityResult.model_validate({**result(1), "ps_id": "1"})
        batch = V2BatchOutput.model_validate({"results": [result(1), result(2, village=99), result(3, booth_id=999)]})
        accepted, missing = batch.recover(context(3))
        self.assertEqual(list(accepted), [1])
        self.assertEqual(missing, [2, 3])
        duplicated = V2BatchOutput.model_validate({"results": [result(1), result(1)]})
        self.assertEqual(duplicated.recover(context(1)), ({}, [1]))


class BatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_provider_explicit_ceiling_does_not_truncate_and_uses_same_reservation(self):
        config = replace(AiConfig.from_env(), enabled=True, default_provider="openai",
                         openai_model="gpt-6-luna", max_prompt_chars=20, fallback_enabled=False)
        factory = AiProviderFactory(config)
        adapter = AsyncMock()
        adapter.generate_structured.return_value = AiCallResult(
            provider="openai", model="gpt-6-luna", ok=True)
        guard = AsyncMock(return_value={"tokens": 1234, "cost_usd": .001})
        release = AsyncMock()
        with patch("app.root_admin.services.gis_integrity.ai_providers._get_provider_keys",
                   return_value=["offline-key"]), patch.object(factory, "create", return_value=adapter):
            response = await factory.invoke_with_retry("sys", "X" * 200, provider="openai",
                model="gpt-6-luna", max_retries=0, max_output_tokens=100,
                prompt_char_limit=300, input_token_reservation=1234,
                request_guard=guard, release_guard=release)
        self.assertTrue(response.ok)
        self.assertEqual(len(adapter.generate_structured.await_args.args[1]), 200)
        self.assertEqual(guard.await_args.args[2:], (1234, 100))
        release.assert_awaited_once()
        rejected = await factory.invoke_with_retry("sys", "X" * 200, provider="openai",
            model="gpt-6-luna", prompt_char_limit=100)
        self.assertEqual(rejected.failure_kind, "prompt_too_large")
        self.assertEqual(adapter.generate_structured.await_count, 1)
        await factory.close()

    async def test_complete_catalogue_over_legacy_cap_reaches_provider(self):
        data = build_context(ac_no=10, ac_name="Shamli",
            village_catalogue=[{"village_id": i, "name": f"VILLAGE {i:04d}",
                                "locality_type": "village"} for i in range(1, 501)],
            stations=[{"ps_id": i, "original_name": f"School {i}", "village_id": i,
                       "village_name": f"VILLAGE {i:04d}", "booths": []}
                      for i in range(1, 31)])
        seen = []

        async def invoke(system, user, **kwargs):
            seen.append((len(json.loads(user)["village_catalogue"]), kwargs["prompt_char_limit"],
                         kwargs["input_token_reservation"]))
            return AiCallResult(provider="openai", model="gpt-6-luna", ok=True,
                parsed=V2BatchOutput.model_validate({"results": [{**result(i), "booths": []}
                                                                 for i in range(1, 31)]}))

        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                  gemini_model="unused", max_prompt_chars=18000), invoke_with_retry=invoke)
        self.assertEqual(set(await V2BatchInterpreter(factory).interpret(data)), set(range(1, 31)))
        self.assertEqual(seen[0][0], 500)
        self.assertEqual(seen[0][1], 48000)
        self.assertGreater(len(v2_user_prompt(data)), 18000)
        self.assertGreater(seen[0][2], len(v2_user_prompt(data)))

    async def test_complete_catalogue_that_cannot_fit_fails_explicitly(self):
        data = build_context(ac_no=10, ac_name="Shamli",
            village_catalogue=[{"village_id": 1, "name": "X" * 60000,
                                "locality_type": "village"}],
            stations=[{"ps_id": 1, "original_name": "School", "village_id": 1,
                       "village_name": "X", "booths": []}])

        async def invoke(system, user, **kwargs):
            self.fail("Oversized complete catalogue must not reach provider")

        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                  gemini_model="unused", max_prompt_chars=18000), invoke_with_retry=invoke)
        engine = V2BatchInterpreter(factory)
        self.assertEqual(await engine.interpret(data), {})
        self.assertEqual(engine.failed_ps_ids, [1])
        self.assertIn("complete AC catalogue", engine.failure_reasons[1])
        self.assertEqual(engine.metrics["api_requests"], 0)

    async def test_transient_provider_failures_pause_without_failing_stations(self):
        cases = [("read_timeout", None, True), ("connect_timeout", None, True),
                 ("server_error", 503, True), ("rate_limit", 429, True),
                 ("quota_exhausted", 429, True)]
        for failure_kind, status, retryable in cases:
            async def invoke(system, user, **kwargs):
                return AiCallResult(provider="openai", model="gpt-6-luna", ok=False,
                    failure_kind=failure_kind, status_code=status, retryable=retryable,
                    error=failure_kind, retry_after_seconds=9)

            factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                      gemini_model="unused", max_prompt_chars=18000), invoke_with_retry=invoke)
            engine = V2BatchInterpreter(factory)
            with self.subTest(failure_kind=failure_kind), self.assertRaises(ProviderPaused) as caught:
                await engine.interpret(context(1))
            self.assertEqual(caught.exception.delay, 9)
            self.assertEqual(engine.failed_ps_ids, [])
            self.assertEqual(engine.metrics["schema_failures"], 0)

    async def test_partial_success_is_checkpointed_before_transient_pause(self):
        saved = []

        async def invoke(system, user, **kwargs):
            ids = [s["ps_id"] for s in json.loads(user)["stations"]]
            if len(ids) == 8:
                return AiCallResult(provider="openai", model="gpt-6-luna", ok=False,
                    failure_kind="schema_error", error="schema rejected")
            if len(ids) == 3:
                return AiCallResult(provider="openai", model="gpt-6-luna", ok=False,
                    failure_kind="read_timeout", retryable=True, error="timeout")
            return AiCallResult(provider="openai", model="gpt-6-luna", ok=True,
                parsed=V2BatchOutput.model_validate({"results": [result(i) for i in ids]}))

        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                  gemini_model="unused", max_prompt_chars=18000), invoke_with_retry=invoke)
        engine = V2BatchInterpreter(factory)

        async def persist(accepted):
            saved.extend(accepted)

        engine.persist_results = persist
        with self.assertRaises(ProviderPaused):
            await engine.interpret(context(8))
        self.assertEqual(saved, [1, 2, 3, 4, 5])
        self.assertEqual(engine.failed_ps_ids, [])

    async def test_provider_retry_counts_usage_and_releases_reservations(self):
        async def invoke(system, user, **kwargs):
            for ok in (False, True):
                reservation = await kwargs["request_guard"]("openai", "gpt-6-luna", 100, 50)
                await kwargs["release_guard"](reservation)
                response = AiCallResult(provider="openai", model="gpt-6-luna", ok=ok,
                    prompt_tokens=100, completion_tokens=50, total_tokens=150,
                    parsed=V2BatchOutput.model_validate({"results": [result(1)]}) if ok else None)
                await kwargs["on_attempt_result"](response)
            return response

        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                  gemini_model="unused", max_prompt_chars=100000), invoke_with_retry=invoke)
        engine = V2BatchInterpreter(factory)
        self.assertEqual(set(await engine.interpret(context(1))), {1})
        self.assertEqual(engine.metrics["provider_requests"], 2)
        self.assertEqual(engine.metrics["total_tokens"], 300)
        self.assertEqual(engine.metrics["reserved_tokens"], 0)
        self.assertEqual(engine.metrics["reserved_cost_usd"], 0)

    async def test_cancel_during_batch_releases_reservation(self):
        import asyncio

        async def invoke(system, user, **kwargs):
            reservation = await kwargs["request_guard"]("openai", "gpt-6-luna", 100, 50)
            try:
                await asyncio.sleep(2)
            finally:
                await kwargs["release_guard"](reservation)

        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                  gemini_model="unused", max_prompt_chars=100000), invoke_with_retry=invoke)
        engine = V2BatchInterpreter(factory)
        checks = 0

        def cancel():
            nonlocal checks
            checks += 1
            if checks >= 3:
                raise RuntimeError("cancelled")

        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            await engine.interpret(context(1), cancel_check=cancel)
        self.assertEqual(engine.metrics["reserved_tokens"], 0)
        self.assertEqual(engine.metrics["reserved_cost_usd"], 0)

    async def test_budget_exhaustion_prevents_paid_call(self):
        async def invoke(system, user, **kwargs):
            self.fail("Provider must not be called")

        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                  gemini_model="unused", max_prompt_chars=100000), invoke_with_retry=invoke)
        with self.assertRaises(BudgetExceeded):
            await V2BatchInterpreter(factory, max_cost_usd=.000001).interpret(context(1))

    async def test_adaptive_30_15_8_5_and_usage(self):
        calls = []

        async def invoke(system, user, **kwargs):
            records = json.loads(user)["stations"]
            calls.append(len(records))
            # Fail whole batches until the five-record size succeeds.
            output = None if len(records) > 5 else V2BatchOutput.model_validate(
                {"results": [result(r["ps_id"]) for r in records]})
            return AiCallResult(provider="openai", model="gpt-6-luna", ok=output is not None,
                                parsed=output, prompt_tokens=100, completion_tokens=50,
                                total_tokens=150, error="schema rejected" if output is None else None)

        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                  gemini_model="unused", max_prompt_chars=100000), invoke_with_retry=invoke)
        engine = V2BatchInterpreter(factory, max_cost_usd=1)
        actual = await engine.interpret(context())
        self.assertEqual(len(actual), 30)
        self.assertEqual(calls, [30, 15, 8, 5, 3, 7, 5, 2, 15, 8, 5, 3, 7, 5, 2])
        self.assertEqual(engine.metrics["total_tokens"], 150 * len(calls))
        self.assertEqual(engine.metrics["usage_cost_usd"], round(
            estimate_cost_usd("gpt-6-luna", 100, 50) * len(calls), 6))
        self.assertEqual(engine.failed_ps_ids, [])

    async def test_partial_recovery_retries_only_missing(self):
        calls = []

        async def invoke(system, user, **kwargs):
            records = json.loads(user)["stations"]
            calls.append([r["ps_id"] for r in records])
            ids = [r["ps_id"] for r in records]
            if len(ids) == 8:
                ids = ids[:-1]
            return AiCallResult(provider="openai", model="gpt-6-luna", ok=True,
                parsed=V2BatchOutput.model_validate({"results": [result(i) for i in ids]}))

        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                  gemini_model="unused", max_prompt_chars=100000), invoke_with_retry=invoke)
        engine = V2BatchInterpreter(factory)
        actual = await engine.interpret(context(8))
        self.assertEqual(len(actual), 8)
        self.assertEqual(calls, [list(range(1, 9)), [8]])
        self.assertEqual(engine.failed_ps_ids, [])

    async def test_schema_rejected_json_salvages_valid_row(self):
        calls = []

        async def invoke(system, user, **kwargs):
            ids = [r["ps_id"] for r in json.loads(user)["stations"]]
            calls.append(ids)
            if len(ids) == 2:
                return AiCallResult(provider="openai", model="gpt-6-luna", ok=False,
                    raw_text=json.dumps({"results": [result(1), {**result(2), "rationale": "invalid"}]}),
                    error="schema rejected")
            return AiCallResult(provider="openai", model="gpt-6-luna", ok=True,
                parsed=V2BatchOutput.model_validate({"results": [result(ids[0])]}))

        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                  gemini_model="unused", max_prompt_chars=100000), invoke_with_retry=invoke)
        engine = V2BatchInterpreter(factory)
        self.assertEqual(set(await engine.interpret(context(2))), {1, 2})
        self.assertEqual(calls, [[1, 2], [2]])

    async def test_gemini_schema_compatibility_and_v2_ceiling(self):
        from google.genai._transformers import t_schema
        from app.root_admin.services.gis_integrity.ai_providers import _gemini_compatible_schema

        gemini_schema = _gemini_compatible_schema(V2BatchOutput)
        compiled = t_schema(None, gemini_schema)
        self.assertIsNotNone(compiled)

        villages = [{"village_id": i, "name": f"VILLAGE {i:04d}", "locality_type": "village"} for i in range(1, 501)]
        stations = [{"ps_id": i, "original_name": f"School {i}", "village_id": i,
                     "village_name": f"VILLAGE {i:04d}", "booths": []} for i in range(1, 31)]
        data = build_context(ac_no=10, ac_name="Shamli", village_catalogue=villages, stations=stations)
        seen = []

        async def invoke(system, user, **kwargs):
            seen.append((kwargs["provider"], kwargs["model"], kwargs["prompt_char_limit"]))
            return AiCallResult(provider="gemini", model="gemini-2.5-flash", ok=True,
                parsed=V2BatchOutput.model_validate({"results": [{**result(i), "booths": []} for i in range(1, 31)]}))

        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai", openai_model="gpt-6-luna",
                                  gemini_model="gemini-2.5-flash", max_prompt_chars=18000), invoke_with_retry=invoke)
        engine = V2BatchInterpreter(factory, provider="gemini")
        self.assertEqual(set(await engine.interpret(data)), set(range(1, 31)))
        self.assertEqual(seen, [("gemini", "gemini-2.5-flash", 48000)])

    async def test_gemini_validation_error_preserves_usage_and_raw_text(self):
        from app.root_admin.services.gis_integrity.ai_providers import GeminiProviderAdapter

        fake_resp = SimpleNamespace(
            text=json.dumps({"results": [result(1), {"ps_id": 2}]}),
            parsed=None,
            usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=40, total_token_count=240),
        )
        fake_client = SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(generate_content=AsyncMock(return_value=fake_resp)),
                aclose=AsyncMock(),
            )
        )
        adapter = GeminiProviderAdapter("gemini-2.5-flash", timeout_seconds=10.0, api_key="offline-key")
        adapter._client = fake_client
        adapter._pooled = True
        outcome = await adapter.generate_structured("sys", "user", response_model=V2BatchOutput)
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.failure_kind, "schema_error")
        self.assertEqual(outcome.total_tokens, 240)
        self.assertIsNotNone(outcome.estimated_cost_usd)
        self.assertEqual(outcome.raw_text, fake_resp.text)
