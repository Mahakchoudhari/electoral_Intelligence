"""Bounded AI interpretation using the existing provider manager and queue checkpoints."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict
from uuid import UUID

from .ai_contract import (IdentityBatchOutput, IdentityResult, PROMPT_VERSION, SYSTEM_PROMPT,
                          V2BatchOutput, V2IdentityResult, V2_PROMPT_VERSION,
                          context_for, user_prompt, v2_system_prompt, v2_user_prompt)
from ..gis_integrity.ai_providers import estimate_cost_usd
from . import defaults as correction_defaults

logger = logging.getLogger("electoral_intelligence.polling_identity_ai_batch")


class ProviderPaused(RuntimeError):
    def __init__(self, delay: float, *, reason: str = "rate_limited", phase: str | None = None):
        msg = (
            "AI provider rate limited; scan paused with saved progress"
            if reason == "rate_limited"
            else "AI provider temporarily unavailable/timed out; scan paused with saved progress"
        )
        super().__init__(msg)
        self.delay = max(1, min(86400, delay))
        self.reason = reason
        self.phase = phase


class BudgetExceeded(RuntimeError):
    pass


class BatchInterpreter:
    """Per-job accounting; provider health/concurrency remain worker-scoped."""

    def __init__(self, factory, *, provider=None, model=None, batch_size=correction_defaults.LEGACY_MAX_BATCH_SIZE,
                 max_tokens=correction_defaults.MAX_TOKENS, max_cost_usd=correction_defaults.MAX_COST_USD,
                 deadline_seconds=correction_defaults.DEADLINE_SECONDS, cache=None,
                 job_id: UUID | str | None = None, request_timeout_seconds: float | None = None):
        self.factory, self.provider, self.model = factory, provider, model
        self.job_id = str(job_id) if job_id is not None else None
        self._api_batch_seq = 0
        if provider is None:
            self.provider = factory.config.default_provider
        if model is None:
            self.model = factory.config.gemini_model if self.provider == "gemini" else factory.config.openai_model
        self.batch_size = max(1, min(50, batch_size))
        self.max_tokens, self.max_cost = max_tokens, max_cost_usd
        self.deadline = time.monotonic() + deadline_seconds
        base_timeout = float(getattr(factory.config, "timeout_seconds", 25.0) or 25.0)
        self.request_timeout_seconds = float(
            request_timeout_seconds
            if request_timeout_seconds is not None
            else max(base_timeout, float(correction_defaults.BATCH_TIMEOUT_SECONDS))
        )
        self.cache = cache if cache is not None else OrderedDict()
        self.metrics = {"api_requests": 0, "tokens": 0, "estimated_cost_usd": 0.0,
                        "cache_hits": 0, "schema_failures": 0, "failed_records": 0,
                        "reserved_tokens": 0, "reserved_cost_usd": 0.0, "provider_requests": 0}
        self.persist_usage = None
        self.persist_results = None
        self.provenance = {}

    def _log_batch(self, **fields):
        payload = {
            "event": "polling_identity_ai_batch",
            "job_id": self.job_id,
            "requested_batch_size": self.batch_size,
            "prompt_char_limit": self.factory.config.max_prompt_chars,
            "verification": fields.pop("verification", False),
            **fields,
        }
        logger.info("%s", json.dumps(payload, ensure_ascii=False, default=str))

    async def reserve_request(self, provider, model, input_tokens, output_tokens):
        price = estimate_cost_usd(model, input_tokens, output_tokens)
        if price is None:
            raise BudgetExceeded("Model has no configured cost estimate; cannot enforce spending limit")
        req_tokens = int(input_tokens) + int(output_tokens)
        if self.metrics["tokens"] + self.metrics["reserved_tokens"] + req_tokens > self.max_tokens:
            raise BudgetExceeded("Job token limit reached")
        if self.metrics["estimated_cost_usd"] + self.metrics["reserved_cost_usd"] + price > self.max_cost:
            raise BudgetExceeded("Job spending budget limit reached")
        self.metrics["reserved_tokens"] += req_tokens
        self.metrics["reserved_cost_usd"] = round(self.metrics["reserved_cost_usd"] + price, 6)
        self.metrics["provider_requests"] += 1
        if self.persist_usage:
            await self.persist_usage(self.metrics)
        return {"tokens": req_tokens, "cost_usd": price}

    async def release_reservation(self, reservation):
        if not reservation:
            return
        self.metrics["reserved_tokens"] = max(0, int(self.metrics["reserved_tokens"]) - int(reservation.get("tokens") or 0))
        self.metrics["reserved_cost_usd"] = max(
            0.0,
            round(float(self.metrics["reserved_cost_usd"]) - float(reservation.get("cost_usd") or 0.0), 6),
        )
        if self.persist_usage:
            await self.persist_usage(self.metrics)

    def cache_key(self, record, verification=False):
        return hashlib.sha256(json.dumps([PROMPT_VERSION, self.provider, self.model, verification, record], sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def batches(self, findings):
        batch, chars = [], 0
        # Conservative input budget plus room for JSON output; never truncate records.
        limit = max(1000, self.factory.config.max_prompt_chars - 500)
        for f in findings:
            n = len(json.dumps(context_for(f), ensure_ascii=False))
            if batch and (len(batch) >= self.batch_size or chars+n > limit):
                yield batch
                batch, chars = [], 0
            batch.append(f)
            chars += n
        if batch:
            yield batch

    async def interpret(self, findings, *, cancel_check=lambda: None, verification=False):
        cancel_check()
        if time.monotonic() >= self.deadline:
            raise BudgetExceeded("Job deadline exceeded")
        records = [context_for(f) for f in findings]
        results, missing = {}, []
        for r in records:
            cached = self.cache.get(self.cache_key(r, verification))
            if cached is not None:
                results[r["record_id"]] = IdentityResult.model_validate(cached["result"])
                self.provenance[r["record_id"]] = cached["provenance"]
                self.metrics["cache_hits"] += 1
            else:
                missing.append(r)
        if not missing:
            return results
        prompt = user_prompt(missing, verification=verification)
        output_limit = min(8192, 400 * len(missing) + 200)
        reservation = (len(SYSTEM_PROMPT) + len(prompt) + 1) // 2 + output_limit
        if self.metrics["tokens"] + self.metrics["reserved_tokens"] + reservation > self.max_tokens:
            raise BudgetExceeded("Job token limit reached")
        if self.metrics["estimated_cost_usd"] + self.metrics["reserved_cost_usd"] >= self.max_cost:
            raise BudgetExceeded("Job spending budget limit reached")
        if len(prompt) > self.factory.config.max_prompt_chars:
            if len(findings) == 1:
                self.metrics["failed_records"] += 1
                self._log_batch(
                    batch_number=None,
                    actual_batch_size=len(missing),
                    response_record_count=0,
                    schema_validation_status="prompt_too_large",
                    retry_reason="single_record_exceeds_max_prompt_chars",
                    duration_ms=0,
                    input_tokens=0,
                    output_tokens=0,
                    verification=verification,
                )
                return results
            self._log_batch(
                batch_number=None,
                actual_batch_size=len(missing),
                response_record_count=0,
                schema_validation_status="split",
                retry_reason="prompt_exceeds_max_prompt_chars",
                duration_ms=0,
                input_tokens=0,
                output_tokens=0,
                verification=verification,
            )
            return await self._split(findings, cancel_check, verification)
        self.metrics["api_requests"] += 1
        self._api_batch_seq += 1
        batch_number = self._api_batch_seq
        started = time.monotonic()
        remaining = max(5.0, self.deadline - started)
        effective_timeout = min(self.request_timeout_seconds, remaining)
        call = asyncio.create_task(self.factory.invoke_with_retry(SYSTEM_PROMPT, prompt,
            provider=self.provider, model=self.model, response_model=IdentityBatchOutput,
            max_output_tokens=output_limit, max_retries=correction_defaults.MAX_TRANSIENT_RETRIES,
            timeout_seconds=effective_timeout,
            allow_fallback=self.max_cost > 0,
            request_guard=self.reserve_request,
            release_guard=self.release_reservation))
        try:
            while not call.done():
                cancel_check()
                if time.monotonic() >= self.deadline:
                    raise BudgetExceeded("Job deadline exceeded")
                await asyncio.wait({call}, timeout=.25)
            try:
                response = await call
            except BudgetExceeded as exc:
                if len(findings) > 1 and "spending budget limit reached" in str(exc):
                    return await self._split(findings, cancel_check, verification)
                raise
        finally:
            if not call.done():
                call.cancel()
                await asyncio.gather(call, return_exceptions=True)
        duration_ms = int((time.monotonic() - started) * 1000)
        self.metrics["tokens"] += response.total_tokens
        self.metrics["estimated_cost_usd"] += response.estimated_cost_usd or 0
        if not response.ok:
            retry_reason = (response.error or "")[:200] or f"http_{response.status_code or 'error'}"
            failure_kind = getattr(response, "failure_kind", None)
            schema_status = "schema_rejected" if "schema" in retry_reason.lower() else (failure_kind or "provider_error")
            self._log_batch(
                batch_number=batch_number,
                actual_batch_size=len(missing),
                response_record_count=0,
                schema_validation_status=schema_status,
                retry_reason=retry_reason,
                duration_ms=duration_ms,
                input_tokens=response.prompt_tokens or 0,
                output_tokens=response.completion_tokens or 0,
                actual_tokens=response.total_tokens or 0,
                reserved_tokens=reservation,
                retry_count=getattr(response, "retry_count", 0),
                backoff_seconds=getattr(response, "backoff_seconds", 0.0),
                completion_status=getattr(response, "completion_status", None) or "error",
                http_status=response.status_code,
                exception_type=getattr(response, "exception_type", None),
                failure_kind=failure_kind,
                verification=verification,
                provider=response.provider,
                model=response.model,
                status_code=response.status_code,
                retryable=response.retryable,
            )
            if response.status_code == 429 or failure_kind in ("rate_limit", "quota_exhausted"):
                raise ProviderPaused(
                    response.retry_after_seconds or 60,
                    reason="rate_limited",
                    phase="Rate limited — waiting to resume",
                )
            if response.retryable:
                if len(findings) > 1:
                    self._log_batch(
                        batch_number=batch_number,
                        actual_batch_size=len(missing),
                        response_record_count=0,
                        schema_validation_status="split",
                        retry_reason=failure_kind or "transient_split",
                        duration_ms=duration_ms,
                        input_tokens=response.prompt_tokens or 0,
                        output_tokens=response.completion_tokens or 0,
                        actual_tokens=response.total_tokens or 0,
                        reserved_tokens=reservation,
                        retry_count=getattr(response, "retry_count", 0),
                        backoff_seconds=getattr(response, "backoff_seconds", 0.0),
                        completion_status=getattr(response, "completion_status", None) or "split",
                        http_status=response.status_code,
                        exception_type=getattr(response, "exception_type", None),
                        failure_kind=failure_kind,
                        verification=verification,
                    )
                    return await self._split(findings, cancel_check, verification)
                pause_reason = failure_kind or "provider_unavailable"
                pause_phase = (
                    "Provider timeout — waiting to resume"
                    if "timeout" in pause_reason
                    else "Provider error — waiting to resume"
                )
                raise ProviderPaused(
                    response.retry_after_seconds or 30,
                    reason=pause_reason,
                    phase=pause_phase,
                )
            if "schema" not in (response.error or "").lower():
                self.metrics["failed_records"] += len(missing)
                return results
        else:
            try:
                parsed = response.parsed
                output = parsed if isinstance(parsed, IdentityBatchOutput) else IdentityBatchOutput.model_validate(parsed)
                correlated = output.correlate([r["record_id"] for r in missing])
                self._log_batch(
                    batch_number=batch_number,
                    actual_batch_size=len(missing),
                    response_record_count=len(correlated),
                    schema_validation_status="ok",
                    retry_reason=None,
                    duration_ms=duration_ms,
                    input_tokens=response.prompt_tokens or 0,
                    output_tokens=response.completion_tokens or 0,
                    actual_tokens=response.total_tokens or 0,
                    reserved_tokens=reservation,
                    retry_count=getattr(response, "retry_count", 0),
                    backoff_seconds=getattr(response, "backoff_seconds", 0.0),
                    completion_status=getattr(response, "completion_status", None) or "completed",
                    http_status=response.status_code or 200,
                    exception_type=None,
                    verification=verification,
                    provider=response.provider,
                    model=response.model,
                )
                if self.persist_results and not verification:
                    await self.persist_results(missing, correlated, {"provider": response.provider, "model": response.model})
                for r in missing:
                    value = correlated[r["record_id"]]
                    self.cache[self.cache_key(r, verification)] = {"result": value.model_dump(),
                        "provenance": {"provider": response.provider, "model": response.model}}
                    if len(self.cache) > 2000:
                        self.cache.popitem(last=False)
                    results[r["record_id"]] = value
                    self.provenance[r["record_id"]] = {"provider": response.provider, "model": response.model}
                return results
            except (ValueError, TypeError) as exc:
                self._log_batch(
                    batch_number=batch_number,
                    actual_batch_size=len(missing),
                    response_record_count=0,
                    schema_validation_status="correlation_failed",
                    retry_reason=type(exc).__name__,
                    duration_ms=duration_ms,
                    input_tokens=response.prompt_tokens or 0,
                    output_tokens=response.completion_tokens or 0,
                    verification=verification,
                    provider=response.provider,
                    model=response.model,
                )
        self.metrics["schema_failures"] += 1
        if len(findings) > 1:
            self._log_batch(
                batch_number=batch_number,
                actual_batch_size=len(missing),
                response_record_count=0,
                schema_validation_status="split",
                retry_reason="schema_or_correlation_failure",
                duration_ms=duration_ms,
                input_tokens=response.prompt_tokens or 0,
                output_tokens=response.completion_tokens or 0,
                verification=verification,
            )
            return await self._split(findings, cancel_check, verification)
        self.metrics["failed_records"] += 1
        return results

    async def _split(self, findings, cancel_check, verification):
        mid = len(findings)//2
        left = await self.interpret(findings[:mid], cancel_check=cancel_check, verification=verification)
        right = await self.interpret(findings[mid:], cancel_check=cancel_check, verification=verification)
        return {**left, **right}


class V2BatchInterpreter:
    """Standalone V2 entry point. Caller supplies complete contexts via build_context.

    `interpret(context)` returns ps_id -> V2IdentityResult. `failed_ps_ids`
    records stations exhausted at the five-record floor. No worker integration
    or database access occurs here.
    """

    BATCH_SIZES = (30, 15, 8, 5, 1)  # one-station fallback is only for prompt capacity
    V2_PROMPT_CHAR_CEILING = 48_000
    V2_CONTEXT_RESERVATION_CEILING = 128_000

    def _prompt_char_limit(self):
        # Supported OpenAI (>=128k) and Gemini (1M+) models use the 48k V2 envelope;
        # unknown models keep the configured cap.
        if self.provider == "openai" and self.model.startswith(("gpt-6-luna", "gpt-4o", "gpt-4.1")):
            return self.V2_PROMPT_CHAR_CEILING
        if self.provider == "gemini" and self.model.startswith("gemini-"):
            return self.V2_PROMPT_CHAR_CEILING
        return self.factory.config.max_prompt_chars

    @staticmethod
    def _recover_payload(payload):
        """Salvage valid rows from a partly invalid JSON response."""
        if isinstance(payload, V2BatchOutput):
            return payload
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (TypeError, ValueError):
                return None
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            return None
        valid = []
        for row in payload["results"]:
            try:
                valid.append(V2IdentityResult.model_validate(row))
            except (TypeError, ValueError):
                continue
        if not valid:
            return None
        try:
            return V2BatchOutput(results=valid)
        except (TypeError, ValueError):
            return None

    def __init__(self, factory, *, provider: str | None = None, model: str | None = None,
                 prompt_version: str = V2_PROMPT_VERSION,
                 max_tokens: int = correction_defaults.MAX_TOKENS,
                 max_cost_usd: float = correction_defaults.MAX_COST_USD,
                 deadline_seconds: float = correction_defaults.DEADLINE_SECONDS,
                 request_timeout_seconds: float = correction_defaults.BATCH_TIMEOUT_SECONDS):
        self.factory = factory
        self.provider = provider or factory.config.default_provider
        self.model = model or (factory.config.gemini_model if self.provider == "gemini" else factory.config.openai_model)
        self.prompt_version = prompt_version
        self.system_prompt = v2_system_prompt(prompt_version)
        self.max_tokens = max_tokens
        self.max_cost_usd = max_cost_usd
        self.deadline = time.monotonic() + deadline_seconds
        self.request_timeout_seconds = request_timeout_seconds
        self.metrics = {"api_requests": 0, "prompt_tokens": 0, "completion_tokens": 0,
                        "total_tokens": 0, "usage_cost_usd": 0.0, "estimated_cost_usd": 0.0,
                        "reserved_tokens": 0, "reserved_cost_usd": 0.0,
                        "provider_requests": 0, "schema_failures": 0,
                        "recovered_records": 0, "failed_records": 0}
        self.failed_ps_ids: list[int] = []
        self.failure_reasons: dict[int, str] = {}
        self.persist_usage = None
        self.persist_results = None

    async def _reserve(self, provider, model, input_tokens, output_tokens):
        cost = estimate_cost_usd(model, input_tokens, output_tokens)
        if cost is None:
            raise BudgetExceeded(f"No configured price for model {model}")
        tokens = int(input_tokens) + int(output_tokens)
        if self.metrics["total_tokens"] + self.metrics["reserved_tokens"] + tokens > self.max_tokens:
            raise BudgetExceeded("Job token limit reached")
        if self.metrics["usage_cost_usd"] + self.metrics["reserved_cost_usd"] + cost > self.max_cost_usd:
            raise BudgetExceeded("Job spending budget limit reached")
        self.metrics["reserved_tokens"] += tokens
        self.metrics["reserved_cost_usd"] = round(self.metrics["reserved_cost_usd"] + cost, 6)
        self.metrics["provider_requests"] += 1
        try:
            if self.persist_usage:
                await self.persist_usage(dict(self.metrics))
        except BaseException:
            self.metrics["reserved_tokens"] -= tokens
            self.metrics["reserved_cost_usd"] = round(self.metrics["reserved_cost_usd"] - cost, 6)
            self.metrics["provider_requests"] -= 1
            raise
        return {"tokens": tokens, "cost_usd": cost}

    async def _release(self, reservation):
        if reservation:
            self.metrics["reserved_tokens"] = max(0, self.metrics["reserved_tokens"] - reservation["tokens"])
            self.metrics["reserved_cost_usd"] = max(0.0, round(self.metrics["reserved_cost_usd"] - reservation["cost_usd"], 6))
            if self.persist_usage:
                await self.persist_usage(dict(self.metrics))

    async def _record_attempt(self, response):
        """Count each provider attempt, including retries that consumed tokens."""
        p = int(response.prompt_tokens or 0)
        c = int(response.completion_tokens or 0)
        self.metrics["prompt_tokens"] += p
        self.metrics["completion_tokens"] += c
        self.metrics["total_tokens"] += int(response.total_tokens or p + c)
        cost = estimate_cost_usd(response.model, p, c)
        if cost is None and (p or c):
            raise BudgetExceeded(f"No configured price for actual model {response.model}")
        self.metrics["usage_cost_usd"] = round(self.metrics["usage_cost_usd"] + (cost or 0.0), 6)
        self.metrics["estimated_cost_usd"] = self.metrics["usage_cost_usd"]
        if self.persist_usage:
            await self.persist_usage(dict(self.metrics))

    async def interpret(self, context: dict, *, cancel_check=lambda: None) -> dict[int, V2IdentityResult]:
        from .ai_context import build_context

        # Rebuild and validate caller data before any provider call.
        ac = context["ac"]
        validated = build_context(ac_no=ac["ac_no"], ac_name=ac.get("ac_name"),
                                  stations=context["stations"], village_catalogue=context["village_catalogue"])
        self.failed_ps_ids = []
        self.failure_reasons = {}
        results: dict[int, V2IdentityResult] = {}
        for start in range(0, len(validated["stations"]), 30):
            results.update(await self._attempt(validated, validated["stations"][start:start + 30], 0, cancel_check))
        self.metrics["failed_records"] = len(self.failed_ps_ids)
        return results

    async def _attempt(self, context, stations, level, cancel_check):
        cancel_check()
        if time.monotonic() >= self.deadline:
            raise BudgetExceeded("Job deadline exceeded")
        if not stations:
            return {}
        size = self.BATCH_SIZES[level]
        if len(stations) > size:
            combined = {}
            for start in range(0, len(stations), size):
                combined.update(await self._attempt(context, stations[start:start + size], level, cancel_check))
            return combined
        subset = {**context, "stations": stations}
        prompt = v2_user_prompt(subset, version=self.prompt_version)
        parsed = None
        output_tokens = min(8192, 180 * len(stations) + 300)
        # UTF-8 byte count is a conservative upper bound for text tokens;
        # reserve schema/protocol overhead as well as the full output cap.
        approximate_input = len((self.system_prompt + prompt).encode("utf-8")) + 1024
        prompt_too_large = (len(prompt) > self._prompt_char_limit() or
                            approximate_input + output_tokens > self.V2_CONTEXT_RESERVATION_CEILING)
        if not prompt_too_large:
            projected_cost = estimate_cost_usd(self.model, approximate_input, output_tokens)
            if projected_cost is None:
                raise BudgetExceeded(f"No configured price for model {self.model}")
            if self.metrics["total_tokens"] + self.metrics["reserved_tokens"] + approximate_input + output_tokens > self.max_tokens:
                raise BudgetExceeded("Job token limit reached")
            if self.metrics["usage_cost_usd"] + self.metrics["reserved_cost_usd"] + projected_cost > self.max_cost_usd:
                raise BudgetExceeded("Job spending budget limit reached")
            self.metrics["api_requests"] += 1
            usage_before = self.metrics["total_tokens"]
            call = asyncio.create_task(self.factory.invoke_with_retry(
                self.system_prompt, prompt, provider=self.provider, model=self.model,
                response_model=V2BatchOutput, max_output_tokens=output_tokens,
                max_retries=correction_defaults.MAX_TRANSIENT_RETRIES,
                allow_fallback=False, request_guard=self._reserve, release_guard=self._release,
                timeout_seconds=self.request_timeout_seconds,
                on_attempt_result=self._record_attempt,
                prompt_char_limit=self._prompt_char_limit(),
                input_token_reservation=approximate_input,
            ))
            try:
                while not call.done():
                    cancel_check()
                    if time.monotonic() >= self.deadline:
                        raise BudgetExceeded("Job deadline exceeded")
                    await asyncio.wait({call}, timeout=.25)
                response = await call
            finally:
                if not call.done():
                    call.cancel()
                    await asyncio.gather(call, return_exceptions=True)
            # Offline provider mocks may not invoke guards or attempt callbacks.
            if self.metrics["total_tokens"] == usage_before:
                await self._record_attempt(response)
            if not response.ok:
                failure_kind = response.failure_kind or ""
                status = response.status_code or 0
                if status == 429 or failure_kind in ("rate_limit", "quota_exhausted"):
                    raise ProviderPaused(response.retry_after_seconds or 60, reason="rate_limited",
                                         phase="Rate limited — waiting to resume")
                if (response.retryable or failure_kind in
                        ("read_timeout", "connect_timeout", "server_error", "provider_unavailable")
                        or 500 <= status <= 599):
                    phase = ("Provider timeout — waiting to resume" if "timeout" in failure_kind else
                             "Provider unavailable — waiting to resume")
                    raise ProviderPaused(response.retry_after_seconds or 30,
                                         reason=failure_kind or "provider_unavailable", phase=phase)
                if failure_kind not in ("schema_error", "prompt_too_large") and "schema" not in (response.error or "").lower():
                    raise RuntimeError(f"AI provider rejected V2 request: {(response.error or failure_kind)[:200]}")
            parsed = self._recover_payload(response.parsed) or self._recover_payload(response.raw_text)
        accepted, missing = parsed.recover(subset) if parsed else ({}, [s["ps_id"] for s in stations])
        if missing:
            if not prompt_too_large:
                self.metrics["schema_failures"] += 1
            self.metrics["recovered_records"] += len(accepted)
        if accepted and self.persist_results:
            await self.persist_results(accepted)
        if missing:
            retry_stations = [s for s in stations if s["ps_id"] in missing]
            if prompt_too_large and len(missing) <= 5 and level < len(self.BATCH_SIZES) - 1:
                next_level = len(self.BATCH_SIZES) - 1
            elif len(missing) <= 5:
                next_level = 3 if level < 3 else None
            else:
                next_level = next((i for i in range(level + 1, 4)
                                   if self.BATCH_SIZES[i] < len(stations)), None)
            if next_level is None:
                self.failed_ps_ids.extend(missing)
                for ps_id in missing:
                    self.failure_reasons[ps_id] = (
                        "Prompt exceeds provider character limit with complete AC catalogue"
                        if prompt_too_large else "AI response missing or invalid after adaptive retries"
                    )
            else:
                accepted.update(await self._attempt(context, retry_stations, next_level, cancel_check))
        return accepted
