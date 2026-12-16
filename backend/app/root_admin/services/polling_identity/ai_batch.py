"""Bounded AI interpretation using the existing provider manager and queue checkpoints."""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import OrderedDict

from .ai_contract import IdentityBatchOutput, IdentityResult, PROMPT_VERSION, SYSTEM_PROMPT, context_for, user_prompt
from ..gis_integrity.ai_providers import estimate_cost_usd


class ProviderPaused(RuntimeError):
    def __init__(self, delay: float):
        super().__init__("AI providers unavailable; scan paused with saved progress")
        self.delay = max(1, min(86400, delay))


class BudgetExceeded(RuntimeError):
    pass


class BatchInterpreter:
    """Per-job accounting; provider health/concurrency remain worker-scoped."""

    def __init__(self, factory, *, provider=None, model=None, batch_size=20,
                 max_tokens=1000000, max_cost_usd=5.0, deadline_seconds=3600, cache=None):
        self.factory, self.provider, self.model = factory, provider, model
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

    async def reserve_request(self, provider, model, input_tokens, output_tokens):
        price = estimate_cost_usd(model, input_tokens, output_tokens)
        if price is None:
            raise BudgetExceeded("Model has no configured cost estimate; cannot enforce spending limit")
        if self.metrics["reserved_tokens"] + input_tokens + output_tokens > self.max_tokens or self.metrics["reserved_cost_usd"] + price > self.max_cost:
            raise BudgetExceeded("Job token or spending reservation limit reached")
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
        if self.metrics["tokens"] + reservation > self.max_tokens or self.metrics["estimated_cost_usd"] >= self.max_cost:
            raise BudgetExceeded("Job token or spending limit reached")
        if len(prompt) > self.factory.config.max_prompt_chars:
            if len(findings) == 1:
                self.metrics["failed_records"] += 1
                return results
            return await self._split(findings, cancel_check, verification)
        self.metrics["api_requests"] += 1
        call = asyncio.create_task(self.factory.invoke_with_retry(SYSTEM_PROMPT, prompt,
            provider=self.provider, model=self.model, response_model=IdentityBatchOutput,
            max_output_tokens=output_limit, max_retries=2, allow_fallback=self.max_cost > 0,
            request_guard=self.reserve_request))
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
        self.metrics["tokens"] += response.total_tokens
        self.metrics["estimated_cost_usd"] += response.estimated_cost_usd or 0
        if not response.ok:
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
            except (ValueError, TypeError):
                pass
        self.metrics["schema_failures"] += 1
        if len(findings) > 1:
            return await self._split(findings, cancel_check, verification)
        self.metrics["failed_records"] += 1
        return results

    async def _split(self, findings, cancel_check, verification):
        mid = len(findings)//2
        left = await self.interpret(findings[:mid], cancel_check=cancel_check, verification=verification)
        right = await self.interpret(findings[mid:], cancel_check=cancel_check, verification=verification)
        return {**left, **right}
