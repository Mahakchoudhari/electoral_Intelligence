"""Bounded AI interpretation using the existing provider manager and queue checkpoints."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict
from uuid import UUID

from .ai_contract import IdentityBatchOutput, IdentityResult, PROMPT_VERSION, SYSTEM_PROMPT, context_for, user_prompt
from ..gis_integrity.ai_providers import estimate_cost_usd
from . import defaults as correction_defaults

logger = logging.getLogger("electoral_intelligence.polling_identity_ai_batch")


class ProviderPaused(RuntimeError):
    def __init__(self, delay: float):
        super().__init__("AI providers unavailable; scan paused with saved progress")
        self.delay = max(1, min(86400, delay))


class BudgetExceeded(RuntimeError):
    pass


class BatchInterpreter:
    """Per-job accounting; provider health/concurrency remain worker-scoped."""

    def __init__(self, factory, *, provider=None, model=None, batch_size=correction_defaults.MAX_BATCH_SIZE,
                 max_tokens=correction_defaults.MAX_TOKENS, max_cost_usd=correction_defaults.MAX_COST_USD,
                 deadline_seconds=correction_defaults.DEADLINE_SECONDS, cache=None,
                 job_id: UUID | str | None = None):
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
        if self.metrics["reserved_tokens"] + input_tokens + output_tokens > self.max_tokens:
            raise BudgetExceeded("Job token limit reached")
        if self.metrics["reserved_cost_usd"] + price > self.max_cost:
            raise BudgetExceeded("Job spending budget limit reached")
        self.metrics["reserved_tokens"] += input_tokens + output_tokens
        self.metrics["reserved_cost_usd"] += price
        self.metrics["provider_requests"] += 1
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
        output_limit = min(16000, 600 * len(missing))
        reservation = (len(SYSTEM_PROMPT) + len(prompt) + 1)//2 + output_limit
        if self.metrics["tokens"] + reservation > self.max_tokens:
            raise BudgetExceeded("Job token limit reached")
        if self.metrics["estimated_cost_usd"] >= self.max_cost:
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
        call = asyncio.create_task(self.factory.invoke_with_retry(SYSTEM_PROMPT, prompt,
            provider=self.provider, model=self.model, response_model=IdentityBatchOutput,
            max_output_tokens=output_limit, max_retries=correction_defaults.MAX_TRANSIENT_RETRIES,
            allow_fallback=self.max_cost > 0,
            request_guard=self.reserve_request))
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
            schema_status = "schema_rejected" if "schema" in retry_reason.lower() else "provider_error"
            self._log_batch(
                batch_number=batch_number,
                actual_batch_size=len(missing),
                response_record_count=0,
                schema_validation_status=schema_status,
                retry_reason=retry_reason,
                duration_ms=duration_ms,
                input_tokens=response.prompt_tokens or 0,
                output_tokens=response.completion_tokens or 0,
                verification=verification,
                provider=response.provider,
                model=response.model,
                status_code=response.status_code,
                retryable=response.retryable,
            )
            if response.retryable or response.status_code == 429:
                raise ProviderPaused(response.retry_after_seconds or 60)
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
