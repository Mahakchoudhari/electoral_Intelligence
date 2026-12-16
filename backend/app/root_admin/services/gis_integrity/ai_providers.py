"""AI provider abstraction (Google Gemini & OpenAI official SDKs) with bounded concurrency, retries & secret redaction."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .contracts import (
    AI_PROPOSED_ACTIONS,
    EXCEPTION_TYPES,
    ISSUE_CLASSIFICATIONS,
    ExceptionType,
    IssueClassification,
)

logger = logging.getLogger("electoral_intelligence.gis_ai")

AiProviderName = Literal["gemini", "openai"]
AiModeName = Literal["deterministic", "hybrid", "full_ai"]

AiProposedAction = Literal[
    "transfer_territory",
    "retire_duplicate",
    "repair_blank_name",
    "fix_district_assignment",
    "relink_village",
    "register_cross_district_exception",
    "manual_verification",
    "no_action",
    "geometry_make_valid",
    "normalize_srid",
    "fix_orphan_link",
    "correct_lgd_association",
    "replace_village_boundary",
    "propose_typed_batch",
]

ALLOWED_CLASSIFICATIONS = ISSUE_CLASSIFICATIONS
ALLOWED_ACTION_TYPES = AI_PROPOSED_ACTIONS
ALLOWED_EXCEPTION_TYPES = EXCEPTION_TYPES

# Transparent per-1M-token USD estimates (advisory only; null if model unknown).
_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-1.5-flash": (0.075, 0.30),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
}

_SENSITIVE_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-[0-9A-Za-z\-_]{16,}"),
    re.compile(r"Bearer\s+[0-9A-Za-z\.\-_]{16,}", re.I),
)


class AiReasoningOutput(BaseModel):
    """Strictly validated schema for GIS discrepancy AI interpretation."""

    model_config = ConfigDict(extra="forbid")

    finding_id: str = Field(min_length=1, max_length=128)
    proposed_classification: IssueClassification
    referenced_evidence_ids: list[str] = Field(min_length=1, max_length=50)
    reasoning_summary: str = Field(min_length=10, max_length=2000)
    proposed_action_type: AiProposedAction
    unresolved_evidence: list[str] = Field(default_factory=list, max_length=30)
    requires_manual_verification: bool
    potential_exception_type: ExceptionType | None = Field(default=None)


class ClusterAiReasoningOutput(AiReasoningOutput):
    """Structured AI interpretation for a cluster-level batch evidence pack."""

    cluster_id: str | None = Field(default=None, max_length=128)
    affected_issue_ids: list[str] = Field(default_factory=list, max_length=500)
    potential_exceptions: list[ExceptionType] = Field(default_factory=list, max_length=20)
    proposed_plan_kind: str | None = Field(default=None, max_length=64)


def _openai_strict_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    schema = model_cls.model_json_schema()
    schema["additionalProperties"] = False
    props = schema.get("properties")
    if isinstance(props, dict):
        schema["required"] = list(props.keys())
    return schema


_GEMINI_UNSUPPORTED_SCHEMA_KEYS = frozenset(
    {"additionalProperties", "minLength", "maxLength", "minItems", "maxItems"}
)


def _gemini_compatible_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    """Strip JSON Schema bounds rejected by Gemini response_schema while preserving local Pydantic checks."""

    def _strip(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: _strip(v) for k, v in node.items() if k not in _GEMINI_UNSUPPORTED_SCHEMA_KEYS}
        if isinstance(node, list):
            return [_strip(item) for item in node]
        return node

    return _strip(model_cls.model_json_schema())


def _parse_api_keys(*env_names: str) -> list[str]:
    """Parse one or more env vars containing single or comma/newline-separated API keys."""
    keys: list[str] = []
    seen: set[str] = set()
    for env_name in env_names:
        raw = os.getenv(env_name, "")
        if not raw:
            continue
        for part in re.split(r"[,\n]+", raw):
            cleaned = part.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                keys.append(cleaned)
    return keys


def _get_provider_keys(provider: AiProviderName) -> list[str]:
    if provider == "gemini":
        return _parse_api_keys("GEMINI_API_KEYS", "GEMINI_API_KEY")
    if provider == "openai":
        return _parse_api_keys("OPENAI_API_KEYS", "OPENAI_API_KEY")
    return []


@dataclass(frozen=True)
class AiConfig:
    enabled: bool
    mode: AiModeName
    default_provider: AiProviderName
    gemini_model: str
    openai_model: str
    timeout_seconds: float
    max_concurrency: int
    fallback_enabled: bool
    gemini_configured: bool
    openai_configured: bool
    max_output_tokens: int = 1200
    max_prompt_chars: int = 18000

    @classmethod
    def from_env(cls) -> "AiConfig":
        raw_mode = os.getenv("GIS_AI_MODE", "hybrid").strip().lower()
        mode: AiModeName = raw_mode if raw_mode in ("deterministic", "hybrid", "full_ai") else "hybrid"
        raw_provider = os.getenv("GIS_AI_PROVIDER", "gemini").strip().lower()
        provider: AiProviderName = raw_provider if raw_provider in ("gemini", "openai") else "gemini"
        enabled = os.getenv("GIS_AI_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
        fallback = os.getenv("GIS_AI_FALLBACK_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
        timeout = max(3.0, min(120.0, float(os.getenv("GIS_AI_TIMEOUT_SECONDS", "25") or "25")))
        concurrency = max(1, min(16, int(os.getenv("GIS_AI_MAX_CONCURRENCY", "3") or "3")))
        max_out_tokens = max(256, min(8192, int(os.getenv("GIS_AI_MAX_OUTPUT_TOKENS", "1200") or "1200")))
        max_prompt_chars = max(2000, min(60000, int(os.getenv("GIS_AI_MAX_PROMPT_CHARS", "18000") or "18000")))
        return cls(
            enabled=enabled,
            mode=mode,
            default_provider=provider,
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
            openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini",
            timeout_seconds=timeout,
            max_concurrency=concurrency,
            fallback_enabled=fallback,
            gemini_configured=bool(_get_provider_keys("gemini")),
            openai_configured=bool(_get_provider_keys("openai")),
            max_output_tokens=max_out_tokens,
            max_prompt_chars=max_prompt_chars,
        )

    def public_summary(self) -> dict[str, Any]:
        """Return safe configuration metadata — NEVER exposes API keys."""
        gemini_keys = _get_provider_keys("gemini")
        openai_keys = _get_provider_keys("openai")
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "default_provider": self.default_provider,
            "timeout_seconds": self.timeout_seconds,
            "max_concurrency": self.max_concurrency,
            "fallback_enabled": self.fallback_enabled,
            "providers": {
                "gemini": {
                    "configured": self.gemini_configured,
                    "key_count": len(gemini_keys),
                    "model": self.gemini_model,
                    "available": self.enabled and self.gemini_configured,
                },
                "openai": {
                    "configured": self.openai_configured,
                    "key_count": len(openai_keys),
                    "model": self.openai_model,
                    "available": self.enabled and self.openai_configured,
                },
            },
        }


def redact_secrets(text: str | None) -> str:
    if not text:
        return ""
    cleaned = str(text)
    for secret in _parse_api_keys("GEMINI_API_KEYS", "GEMINI_API_KEY", "OPENAI_API_KEYS", "OPENAI_API_KEY"):
        if secret and secret in cleaned:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    for pat in _SENSITIVE_PATTERNS:
        cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned[:1200]


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float | None:
    rates = _PRICING_PER_1M.get(model)
    if not rates:
        for known, pair in _PRICING_PER_1M.items():
            if model.startswith(known):
                rates = pair
                break
    if not rates:
        return None
    in_rate, out_rate = rates
    return round((prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0, 6)


@dataclass
class AiCallResult:
    provider: AiProviderName
    model: str
    ok: bool
    raw_text: str | None = None
    parsed: AiReasoningOutput | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float | None = None
    latency_ms: int = 0
    error: str | None = None
    retryable: bool = False


class BaseAiProvider(ABC):
    provider_name: AiProviderName

    def __init__(self, model: str, timeout_seconds: float, api_key: str | None = None):
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._explicit_api_key = api_key.strip() if api_key else None

    @abstractmethod
    def is_configured(self) -> bool:
        ...

    @abstractmethod
    async def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        response_model: type[AiReasoningOutput] = AiReasoningOutput,
        max_output_tokens: int | None = None,
    ) -> AiCallResult:
        ...

    @abstractmethod
    async def test_connection(self) -> dict[str, Any]:
        ...


def _is_quota_exhausted_message(msg: str) -> bool:
    """Return True when a 429/error reflects hard daily or billing quota exhaustion (not transient RPM)."""
    low = (msg or "").lower()
    if any(
        tok in low
        for tok in (
            "exceeded your current quota",
            "insufficient_quota",
            "generaterequestsperday",
            "free_tier_requests",
            "quota exceeded",
            "billing details",
        )
    ):
        return True
    return bool(re.search(r"retry in\s+\d+\s*(?:h|hr|hours?|d|days?)\b", low))


def _is_retryable_exception(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if _is_quota_exhausted_message(msg):
        return False
    if any(k in name for k in ("ratelimit", "timeout", "apiconnection", "internalserver", "serviceunavailable")):
        return True
    return any(tok in msg for tok in ("429", "503", "502", "504", "rate limit", "timed out", "temporarily unavailable"))


class GeminiProviderAdapter(BaseAiProvider):
    provider_name: AiProviderName = "gemini"

    def _api_key(self) -> str:
        if self._explicit_api_key:
            return self._explicit_api_key
        keys = _get_provider_keys("gemini")
        return keys[0] if keys else ""

    def is_configured(self) -> bool:
        return bool(self._api_key())

    async def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        response_model: type[AiReasoningOutput] = AiReasoningOutput,
        max_output_tokens: int | None = None,
    ) -> AiCallResult:
        api_key = self._api_key()
        if not api_key:
            return AiCallResult(provider="gemini", model=self.model, ok=False, error="GEMINI_API_KEY not configured")
        from google import genai
        from google.genai import types

        t0 = time.monotonic()
        client = genai.Client(api_key=api_key)
        try:
            cfg_kwargs: dict[str, Any] = dict(
                system_instruction=system_prompt,
                temperature=0.1,
                response_mime_type="application/json",
                response_schema=_gemini_compatible_schema(response_model),
            )
            if max_output_tokens is not None:
                cfg_kwargs["max_output_tokens"] = int(max_output_tokens)
            config = types.GenerateContentConfig(**cfg_kwargs)
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=self.model,
                    contents=user_prompt,
                    config=config,
                ),
                timeout=self.timeout_seconds,
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            raw = getattr(resp, "text", None) or ""
            usage = getattr(resp, "usage_metadata", None)
            p_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
            c_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
            t_tok = int(getattr(usage, "total_token_count", 0) or (p_tok + c_tok))
            parsed_obj = getattr(resp, "parsed", None)
            if isinstance(parsed_obj, response_model):
                parsed = parsed_obj
            elif isinstance(parsed_obj, dict):
                parsed = response_model.model_validate(parsed_obj)
            else:
                parsed = response_model.model_validate_json(raw)
            return AiCallResult(
                provider="gemini",
                model=self.model,
                ok=True,
                raw_text=raw,
                parsed=parsed,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                estimated_cost_usd=estimate_cost_usd(self.model, p_tok, c_tok),
                latency_ms=latency_ms,
            )
        except ValidationError as exc:
            return AiCallResult(
                provider="gemini",
                model=self.model,
                ok=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=f"Schema validation failed: {redact_secrets(str(exc))}",
                retryable=False,
            )
        except Exception as exc:
            return AiCallResult(
                provider="gemini",
                model=self.model,
                ok=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=redact_secrets(f"{type(exc).__name__}: {exc}"),
                retryable=_is_retryable_exception(exc),
            )
        finally:
            try:
                await client.aio.aclose()
            except Exception:
                pass

    async def test_connection(self) -> dict[str, Any]:
        api_key = self._api_key()
        if not api_key:
            return {"ok": False, "provider": "gemini", "model": self.model, "latency_ms": 0, "error": "GEMINI_API_KEY is not configured"}
        from google import genai
        from google.genai import types

        t0 = time.monotonic()
        client = genai.Client(api_key=api_key)
        try:
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=self.model,
                    contents='Reply with JSON {"status":"ok"} only.',
                    config=types.GenerateContentConfig(temperature=0.0, response_mime_type="application/json"),
                ),
                timeout=self.timeout_seconds,
            )
            return {
                "ok": bool(getattr(resp, "text", None)),
                "provider": "gemini",
                "model": self.model,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "error": None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "provider": "gemini",
                "model": self.model,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "error": redact_secrets(f"{type(exc).__name__}: {exc}"),
            }
        finally:
            try:
                await client.aio.aclose()
            except Exception:
                pass


class OpenAIProviderAdapter(BaseAiProvider):
    provider_name: AiProviderName = "openai"

    def _api_key(self) -> str:
        if self._explicit_api_key:
            return self._explicit_api_key
        keys = _get_provider_keys("openai")
        return keys[0] if keys else ""

    def is_configured(self) -> bool:
        return bool(self._api_key())

    async def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        response_model: type[AiReasoningOutput] = AiReasoningOutput,
        max_output_tokens: int | None = None,
    ) -> AiCallResult:
        api_key = self._api_key()
        if not api_key:
            return AiCallResult(provider="openai", model=self.model, ok=False, error="OPENAI_API_KEY not configured")
        from openai import AsyncOpenAI

        t0 = time.monotonic()
        client = AsyncOpenAI(api_key=api_key, timeout=self.timeout_seconds, max_retries=0)
        try:
            schema = _openai_strict_schema(response_model)
            create_kwargs: dict[str, Any] = dict(
                model=self.model,
                temperature=0.1,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "gis_reasoning_output", "strict": True, "schema": schema},
                },
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
            if max_output_tokens is not None:
                create_kwargs["max_tokens"] = int(max_output_tokens)
            resp = await asyncio.wait_for(
                client.chat.completions.create(**create_kwargs),
                timeout=self.timeout_seconds,
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            choice = resp.choices[0] if resp.choices else None
            raw = (choice.message.content if choice and choice.message else "") or ""
            usage = getattr(resp, "usage", None)
            p_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
            c_tok = int(getattr(usage, "completion_tokens", 0) or 0)
            t_tok = int(getattr(usage, "total_tokens", 0) or (p_tok + c_tok))
            parsed = response_model.model_validate_json(raw)
            return AiCallResult(
                provider="openai",
                model=self.model,
                ok=True,
                raw_text=raw,
                parsed=parsed,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                estimated_cost_usd=estimate_cost_usd(self.model, p_tok, c_tok),
                latency_ms=latency_ms,
            )
        except ValidationError as exc:
            return AiCallResult(
                provider="openai",
                model=self.model,
                ok=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=f"Schema validation failed: {redact_secrets(str(exc))}",
                retryable=False,
            )
        except Exception as exc:
            return AiCallResult(
                provider="openai",
                model=self.model,
                ok=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=redact_secrets(f"{type(exc).__name__}: {exc}"),
                retryable=_is_retryable_exception(exc),
            )
        finally:
            await client.close()

    async def test_connection(self) -> dict[str, Any]:
        api_key = self._api_key()
        if not api_key:
            return {"ok": False, "provider": "openai", "model": self.model, "latency_ms": 0, "error": "OPENAI_API_KEY is not configured"}
        from openai import AsyncOpenAI

        t0 = time.monotonic()
        client = AsyncOpenAI(api_key=api_key, timeout=self.timeout_seconds, max_retries=0)
        try:
            resp = await asyncio.wait_for(
                client.chat.completions.create(
                    model=self.model,
                    temperature=0.0,
                    max_tokens=16,
                    response_format={"type": "json_object"},
                    messages=[{"role": "user", "content": 'Reply with JSON {"status":"ok"} only.'}],
                ),
                timeout=self.timeout_seconds,
            )
            content = resp.choices[0].message.content if resp.choices else ""
            return {
                "ok": bool(content),
                "provider": "openai",
                "model": self.model,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "error": None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "provider": "openai",
                "model": self.model,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "error": redact_secrets(f"{type(exc).__name__}: {exc}"),
            }
        finally:
            await client.close()


class AiProviderFactory:
    """Factory managing official SDK adapters, bounded concurrency, multi-key shuffling, retries, and optional fallback."""

    def __init__(self, config: AiConfig | None = None):
        self.config = config or AiConfig.from_env()
        self._semaphore = asyncio.Semaphore(self.config.max_concurrency)
        self._exhausted_keys: set[tuple[str, str]] = set()

    def create(
        self,
        provider: AiProviderName | None = None,
        model: str | None = None,
        api_key: str | None = None,
    ) -> BaseAiProvider:
        target = (provider or self.config.default_provider).lower()
        if target == "gemini":
            return GeminiProviderAdapter(model or self.config.gemini_model, self.config.timeout_seconds, api_key=api_key)
        if target == "openai":
            return OpenAIProviderAdapter(model or self.config.openai_model, self.config.timeout_seconds, api_key=api_key)
        raise ValueError(f"Unsupported AI provider: {provider}")

    def _ordered_keys(self, provider: AiProviderName) -> list[str]:
        all_keys = _get_provider_keys(provider)
        available = [k for k in all_keys if (provider, k) not in self._exhausted_keys]
        random.shuffle(available)
        return available

    async def invoke_with_retry(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        provider: AiProviderName | None = None,
        model: str | None = None,
        max_retries: int = 2,
        response_model: type[AiReasoningOutput] = AiReasoningOutput,
        max_output_tokens: int | None = None,
        timeout_seconds: float | None = None,
    ) -> AiCallResult:
        if not self.config.enabled:
            chosen = provider or self.config.default_provider
            return AiCallResult(
                provider=chosen,
                model=model or (self.config.gemini_model if chosen == "gemini" else self.config.openai_model),
                ok=False,
                error="AI reasoning is disabled via GIS_AI_ENABLED=false",
            )

        primary_name: AiProviderName = (provider or self.config.default_provider).lower()  # type: ignore[assignment]
        provider_specs: list[tuple[AiProviderName, str | None]] = [(primary_name, model)]
        if self.config.fallback_enabled:
            alt_name: AiProviderName = "openai" if primary_name == "gemini" else "gemini"
            if _get_provider_keys(alt_name):
                provider_specs.append((alt_name, None))

        bounded_prompt = user_prompt[: self.config.max_prompt_chars] if self.config.max_prompt_chars else user_prompt
        last_result: AiCallResult | None = None
        async with self._semaphore:
            for prov_name, prov_model in provider_specs:
                keys = self._ordered_keys(prov_name)
                if not keys:
                    # Either no keys configured at all, or all keys were exhausted.
                    adapter = self.create(prov_name, prov_model)
                    if timeout_seconds is not None:
                        adapter.timeout_seconds = max(1.0, float(timeout_seconds))
                    if not adapter.is_configured():
                        last_result = await adapter.generate_structured(system_prompt, bounded_prompt)
                    else:
                        last_result = AiCallResult(
                            provider=prov_name,
                            model=adapter.model,
                            ok=False,
                            error=f"All configured API keys for {prov_name} have exhausted their quota/rate limit",
                            retryable=False,
                        )
                    continue

                for key in keys:
                    adapter = self.create(prov_name, prov_model, api_key=key)
                    if timeout_seconds is not None:
                        adapter.timeout_seconds = max(1.0, float(timeout_seconds))
                    abort_provider = False
                    for attempt in range(max_retries + 1):
                        if response_model is AiReasoningOutput and max_output_tokens is None:
                            result = await adapter.generate_structured(system_prompt, bounded_prompt)
                        else:
                            result = await adapter.generate_structured(
                                system_prompt,
                                bounded_prompt,
                                response_model=response_model,
                                max_output_tokens=max_output_tokens,
                            )
                        last_result = result
                        if result.ok:
                            return result
                        if _is_quota_exhausted_message(result.error or ""):
                            self._exhausted_keys.add((prov_name, key))
                            logger.warning("API key for %s hit quota limit; shuffling to next key", prov_name)
                            break
                        if not result.retryable:
                            abort_provider = True
                            break
                        if attempt >= max_retries:
                            self._exhausted_keys.add((prov_name, key))
                            logger.warning("API key for %s failed after retries; shuffling to next key", prov_name)
                            break
                        await asyncio.sleep(min(4.0, 0.5 * (2**attempt)))
                    if abort_provider:
                        break
        assert last_result is not None
        return last_result
