"""AI provider abstraction (Google Gemini & OpenAI official SDKs) with bounded concurrency, retries & secret redaction."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import random
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from collections import defaultdict, deque
from email.utils import parsedate_to_datetime
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from ..polling_identity import defaults as correction_defaults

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
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash": (0.15, 0.60),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-1.5-flash": (0.075, 0.30),
    # Standard text pricing; cached input is conservatively charged at full input rate.
    "gpt-6-luna": (0.10, 0.50),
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
    def strict(node):
        if isinstance(node, dict):
            if isinstance(node.get("properties"), dict):
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            for value in node.values():
                strict(value)
        elif isinstance(node, list):
            for value in node:
                strict(value)
    strict(schema)
    return schema


_GEMINI_UNSUPPORTED_SCHEMA_KEYS = frozenset(
    {
        "additionalProperties",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "exclusiveMinimum",
        "exclusiveMaximum",
    }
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
    openai_stream: bool = False

    @classmethod
    def from_env(cls) -> "AiConfig":
        raw_mode = os.getenv("GIS_AI_MODE", "hybrid").strip().lower()
        mode: AiModeName = raw_mode if raw_mode in ("deterministic", "hybrid", "full_ai") else "hybrid"
        raw_provider = os.getenv("GIS_AI_PROVIDER", "gemini").strip().lower()
        provider: AiProviderName = raw_provider if raw_provider in ("gemini", "openai") else "gemini"
        enabled = os.getenv("GIS_AI_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
        fallback = os.getenv("GIS_AI_FALLBACK_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
        openai_stream = os.getenv("GIS_AI_OPENAI_STREAM", "false").strip().lower() in ("1", "true", "yes", "on")
        timeout = max(3.0, min(120.0, float(os.getenv("GIS_AI_TIMEOUT_SECONDS", "25") or "25")))
        concurrency = max(1, min(16, int(os.getenv("GIS_AI_MAX_CONCURRENCY", str(correction_defaults.MAX_CONCURRENCY)) or correction_defaults.MAX_CONCURRENCY)))
        max_out_tokens = max(256, min(8192, int(os.getenv("GIS_AI_MAX_OUTPUT_TOKENS", "1200") or "1200")))
        max_prompt_chars = max(2000, min(60000, int(os.getenv("GIS_AI_MAX_PROMPT_CHARS", str(correction_defaults.MAX_PROMPT_CHARS)) or correction_defaults.MAX_PROMPT_CHARS)))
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
            openai_stream=openai_stream,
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
            "max_prompt_chars": self.max_prompt_chars,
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
    parsed: BaseModel | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float | None = None
    latency_ms: int = 0
    error: str | None = None
    retryable: bool = False
    status_code: int | None = None
    retry_after_seconds: float | None = None
    exception_type: str | None = None
    failure_kind: str | None = None
    completion_status: str | None = None
    retry_count: int = 0
    backoff_seconds: float = 0.0


def exception_metadata(exc: Exception) -> dict:
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or getattr(exc, "headers", {}) or {}
    value = headers.get("retry-after")
    delay = None
    if value:
        try:
            delay = max(0.0, float(value))
        except (ValueError, TypeError):
            try:
                delay = max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
            except (ValueError, TypeError, OverflowError):
                pass
    if delay is None:
        match = re.search(r"retry (?:in|after)\s+([0-9.]+)s", str(exc), re.I)
        if match:
            delay = float(match.group(1))
    return {"status_code": int(status) if str(status).isdigit() else None, "retry_after_seconds": delay}


class BaseAiProvider(ABC):
    provider_name: AiProviderName

    def __init__(self, model: str, timeout_seconds: float, api_key: str | None = None):
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._explicit_api_key = api_key.strip() if api_key else None
        self._client = None
        self._pooled = False

    async def close(self):
        if self._client is not None:
            if self.provider_name == "gemini":
                await self._client.aio.aclose()
                closer = getattr(self._client, "close", None)
                if closer:
                    closer()
            else:
                await self._client.close()
            self._client = None

    @abstractmethod
    def is_configured(self) -> bool:
        ...

    @abstractmethod
    async def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        response_model: type[BaseModel] = AiReasoningOutput,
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


def _classify_exception(exc: Exception, status_code: int | None = None) -> tuple[str, bool]:
    """Distinguish 429/quota, 5xx, connect timeout, read timeout, connection, and auth errors."""
    name = type(exc).__name__.lower()
    cause_name = type(getattr(exc, "__cause__", None)).__name__.lower()
    msg = str(exc).lower()
    if _is_quota_exhausted_message(msg):
        return "quota_exhausted", False
    if status_code == 429 or "ratelimit" in name or "429" in msg or "rate limit" in msg:
        return "rate_limit", True
    if status_code in (401, 403) or any(
        tok in msg for tok in ("api key not valid", "invalid api key", "authentication", "permission_denied")
    ):
        return "auth_error", False
    if (status_code is not None and 500 <= status_code < 600) or any(
        k in name for k in ("internalserver", "serviceunavailable")
    ) or any(tok in msg for tok in ("502", "503", "504", "temporarily unavailable")):
        return "server_error", True
    if "connecttimeout" in name or "connecttimeout" in cause_name or (
        ("timeout" in name or "timed out" in msg) and "connect" in msg
    ):
        return "connect_timeout", True
    if "readtimeout" in name or "readtimeout" in cause_name or "timeout" in name or "timed out" in msg:
        return "read_timeout", True
    if "apiconnection" in name or "connection" in name:
        return "connection_error", True
    if status_code is not None and 400 <= status_code < 500:
        return "client_error", False
    return "provider_error", False


def _is_retryable_exception(exc: Exception) -> bool:
    meta = exception_metadata(exc)
    _, retryable = _classify_exception(exc, meta.get("status_code"))
    return retryable


def _openai_http_timeout(timeout_seconds: float):
    """Separate fast connect/pool timeouts from longer structured-output read timeout."""
    read_t = max(1.0, float(timeout_seconds))
    try:
        from openai import Timeout as OpenAITimeout

        return OpenAITimeout(
            timeout=read_t,
            connect=min(10.0, read_t),
            read=read_t,
            write=min(15.0, read_t),
            pool=min(10.0, read_t),
        )
    except ImportError:
        return read_t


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
        response_model: type[BaseModel] = AiReasoningOutput,
        max_output_tokens: int | None = None,
    ) -> AiCallResult:
        api_key = self._api_key()
        if not api_key:
            return AiCallResult(provider="gemini", model=self.model, ok=False, error="GEMINI_API_KEY not configured")
        from google import genai
        from google.genai import types

        t0 = time.monotonic()
        raw = ""
        p_tok = c_tok = t_tok = 0
        client = self._client or genai.Client(api_key=api_key)
        if self._pooled:
            self._client = client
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
                completion_status="completed",
            )
        except ValidationError as exc:
            return AiCallResult(
                provider="gemini",
                model=self.model,
                ok=False,
                raw_text=raw or None,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                estimated_cost_usd=estimate_cost_usd(self.model, p_tok, c_tok) if (p_tok or c_tok) else None,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=f"Schema validation failed: {redact_secrets(str(exc))}",
                retryable=False,
                exception_type=type(exc).__name__,
                failure_kind="schema_error",
                completion_status="schema_invalid",
            )
        except Exception as exc:
            meta = exception_metadata(exc)
            failure_kind, retryable = _classify_exception(exc, meta.get("status_code"))
            return AiCallResult(
                provider="gemini",
                model=self.model,
                ok=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=redact_secrets(f"{type(exc).__name__}: {exc}"),
                retryable=retryable,
                exception_type=type(exc).__name__,
                failure_kind=failure_kind,
                completion_status="timeout" if "timeout" in failure_kind else "error",
                **meta,
            )
        finally:
            if not self._pooled:
                await client.aio.aclose()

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
        response_model: type[BaseModel] = AiReasoningOutput,
        max_output_tokens: int | None = None,
        stream: bool | None = None,
    ) -> AiCallResult:
        api_key = self._api_key()
        if not api_key:
            return AiCallResult(provider="openai", model=self.model, ok=False, error="OPENAI_API_KEY not configured", failure_kind="auth_error")
        from openai import AsyncOpenAI

        t0 = time.monotonic()
        raw = ""
        p_tok = c_tok = t_tok = 0
        client = self._client or AsyncOpenAI(
            api_key=api_key,
            timeout=_openai_http_timeout(self.timeout_seconds),
            max_retries=0,
        )
        if self._pooled:
            self._client = client
        use_stream = bool(stream) if stream is not None else bool(getattr(self, "stream_responses", False))
        try:
            schema = _openai_strict_schema(response_model)
            create_kwargs: dict[str, Any] = dict(
                model=self.model,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": getattr(response_model, "__name__", "gis_reasoning_output"),
                        "strict": True,
                        "schema": schema,
                    },
                },
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
            if self.model.startswith("gpt-6-luna"):
                # Luna supports reasoning; temperature is not needed for structured output.
                if max_output_tokens is not None:
                    create_kwargs["max_completion_tokens"] = int(max_output_tokens)
            else:
                create_kwargs["temperature"] = 0.1
                if max_output_tokens is not None:
                    create_kwargs["max_tokens"] = int(max_output_tokens)
            if use_stream:
                create_kwargs["stream"] = True
                create_kwargs["stream_options"] = {"include_usage": True}

            async def _invoke_and_read():
                resp = await client.chat.completions.create(**create_kwargs)
                if hasattr(resp, "__aiter__"):
                    parts: list[str] = []
                    finish_reason = None
                    stream_usage = None
                    async for chunk in resp:
                        if getattr(chunk, "usage", None) is not None:
                            stream_usage = chunk.usage
                        choices = getattr(chunk, "choices", None) or []
                        if choices:
                            delta = getattr(choices[0], "delta", None)
                            content = getattr(delta, "content", None) if delta else None
                            if content:
                                parts.append(content)
                            fr = getattr(choices[0], "finish_reason", None)
                            if fr:
                                finish_reason = fr
                    return "".join(parts), stream_usage, finish_reason
                choice = resp.choices[0] if resp.choices else None
                raw_content = (choice.message.content if choice and choice.message else "") or ""
                finish_reason = getattr(choice, "finish_reason", None) if choice else None
                return raw_content, getattr(resp, "usage", None), finish_reason

            raw, usage, finish_reason = await asyncio.wait_for(
                _invoke_and_read(),
                timeout=self.timeout_seconds,
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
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
                completion_status=f"completed:{finish_reason}" if finish_reason else "completed",
            )
        except ValidationError as exc:
            return AiCallResult(
                provider="openai",
                model=self.model,
                ok=False,
                raw_text=raw or None,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                estimated_cost_usd=estimate_cost_usd(self.model, p_tok, c_tok) if (p_tok or c_tok) else None,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=f"Schema validation failed: {redact_secrets(str(exc))}",
                retryable=False,
                exception_type=type(exc).__name__,
                failure_kind="schema_error",
                completion_status="schema_invalid",
            )
        except Exception as exc:
            meta = exception_metadata(exc)
            failure_kind, retryable = _classify_exception(exc, meta.get("status_code"))
            return AiCallResult(
                provider="openai",
                model=self.model,
                ok=False,
                latency_ms=int((time.monotonic() - t0) * 1000),
                error=redact_secrets(f"{type(exc).__name__}: {exc}"),
                retryable=retryable,
                exception_type=type(exc).__name__,
                failure_kind=failure_kind,
                completion_status="timeout" if "timeout" in failure_kind else "error",
                **meta,
            )
        finally:
            if not self._pooled:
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
        self._health: dict[tuple[str, str], dict] = {}
        self._provider_until: dict[tuple[str, str], float] = {}
        self._adapters: dict[tuple, BaseAiProvider] = {}
        self._schedule_lock = asyncio.Lock()
        self._windows = defaultdict(deque)
        self.metrics = defaultdict(int)
        self._closed = False
        self._owner_loop = None

    def diagnostics(self) -> dict:
        now = time.monotonic()
        return {"metrics": dict(self.metrics), "providers": {
            name: {"available_credentials": sum(
                1 for k in _get_provider_keys(name) if (name, k) not in self._exhausted_keys
                and self._health.get((name, k), {}).get("until", 0) <= now),
                "credentials_in_cooldown": sum(1 for (p, _), h in self._health.items() if p == name and h.get("until", 0) > now),
                "active_requests": sum(h.get("active", 0) for (p, _), h in self._health.items() if p == name),
                "authentication_failures": sum(bool(h.get("authentication_failed")) for (p, _), h in self._health.items() if p == name),
                "consecutive_failures": sum(h.get("failures", 0) for (p, _), h in self._health.items() if p == name),
                "last_successful_request": max([0] + [h.get("last_success", 0) for (p, _), h in self._health.items() if p == name]),
                "next_eligible_retry_seconds": max([0] + [until-now for (p, _), until in self._provider_until.items() if p == name])}
            for name in ("gemini", "openai")}}

    async def close(self):
        self._closed = True
        await asyncio.gather(*(a.close() for a in self._adapters.values()), return_exceptions=True)
        self._adapters.clear()

    async def _pace(self, provider: str, model: str, tokens: int):
        # Conservative provider/model scope: keys are NOT assumed to have independent quotas.
        rpm = max(1, int(os.getenv(f"{provider.upper()}_RPM", "60")))
        tpm = max(1, int(os.getenv(f"{provider.upper()}_TPM", "100000")))
        if tokens > tpm:
            raise ValueError("Request token reservation exceeds configured provider TPM")
        while True:
            async with self._schedule_lock:
                now = time.monotonic()
                window = self._windows[(provider, model)]
                while window and window[0][0] <= now - 60:
                    window.popleft()
                if len(window) < rpm and sum(t for _, t in window) + tokens <= tpm:
                    window.append((now, tokens))
                    return
                delay = max(.05, 60 - (now - window[0][0]))
            self.metrics["rate_limit_waits"] += 1
            await asyncio.sleep(delay)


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
            adapter = OpenAIProviderAdapter(model or self.config.openai_model, self.config.timeout_seconds, api_key=api_key)
            adapter.stream_responses = self.config.openai_stream
            return adapter
        raise ValueError(f"Unsupported AI provider: {provider}")

    def _ordered_keys(self, provider: AiProviderName) -> list[str]:
        all_keys = _get_provider_keys(provider)
        now = time.monotonic()
        available = [k for k in all_keys if (provider, k) not in self._exhausted_keys and self._health.get((provider, k), {}).get("until", 0) <= now]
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
        response_model: type[BaseModel] = AiReasoningOutput,
        max_output_tokens: int | None = None,
        timeout_seconds: float | None = None,
        allow_fallback: bool = True,
        request_guard=None,
        release_guard=None,
        on_attempt_result=None,
        prompt_char_limit: int | None = None,
        input_token_reservation: int | None = None,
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
        if self.config.fallback_enabled and allow_fallback:
            alt_name: AiProviderName = "openai" if primary_name == "gemini" else "gemini"
            if _get_provider_keys(alt_name):
                provider_specs.append((alt_name, None))

        if prompt_char_limit is not None and len(user_prompt) > prompt_char_limit:
            return AiCallResult(provider=primary_name, model=model or self.config.gemini_model,
                                ok=False, error="Prompt exceeds explicit character limit",
                                failure_kind="prompt_too_large")
        bounded_prompt = (user_prompt if prompt_char_limit is not None else
                          (user_prompt[: self.config.max_prompt_chars] if self.config.max_prompt_chars else user_prompt))
        last_result: AiCallResult | None = None
        if self._closed:
            raise RuntimeError("AI provider manager is closed")
        loop = asyncio.get_running_loop()
        if self._owner_loop is not None and self._owner_loop is not loop:
            raise RuntimeError("Provider manager must run on its worker event loop")
        self._owner_loop = loop
        retries_used = 0
        total_backoff = 0.0
        for prov_index, (prov_name, prov_model) in enumerate(provider_specs):
            selected_model = prov_model or (self.config.gemini_model if prov_name == "gemini" else self.config.openai_model)
            scope = (prov_name, selected_model)
            until = self._provider_until.get(scope, 0)
            if until > time.monotonic():
                last_result = AiCallResult(
                    provider=prov_name,
                    model=selected_model,
                    ok=False,
                    error="Provider/model quota cooldown active",
                    retryable=True,
                    status_code=429,
                    failure_kind="rate_limit",
                    retry_after_seconds=until - time.monotonic(),
                    retry_count=retries_used,
                    backoff_seconds=round(total_backoff, 3),
                )
                continue
            keys = self._ordered_keys(prov_name)
            if not keys:
                last_result = AiCallResult(
                    provider=prov_name,
                    model=selected_model,
                    ok=False,
                    error="No available configured credentials",
                    retryable=bool(_get_provider_keys(prov_name)),
                    retry_after_seconds=max([1.0] + [h.get("until", 0) - time.monotonic() for (p, _), h in self._health.items() if p == prov_name]),
                    retry_count=retries_used,
                    backoff_seconds=round(total_backoff, 3),
                )
                continue
            if prov_index:
                self.metrics["fallback_count"] += 1
            for key in keys:
                adapter_key = (prov_name, selected_model, key, timeout_seconds)
                adapter = self._adapters.get(adapter_key)
                if adapter is None:
                    if len(self._adapters) >= 32:
                        for old_key, old_adapter in list(self._adapters.items()):
                            if not self._health.get((old_key[0], old_key[2]), {}).get("active", 0):
                                await old_adapter.close()
                                del self._adapters[old_key]
                                break
                    adapter = self.create(prov_name, selected_model, api_key=key)
                    adapter._pooled = True
                    if timeout_seconds is not None:
                        adapter.timeout_seconds = max(1.0, float(timeout_seconds))
                    self._adapters[adapter_key] = adapter
                health = self._health.setdefault((prov_name, key), {"active": 0, "failures": 0})
                for attempt in range(max_retries + 1):
                    # Re-check shared cooldown after waiting; other tasks may have hit 429.
                    if self._provider_until.get(scope, 0) > time.monotonic():
                        break
                    in_tok_est = (input_token_reservation if input_token_reservation is not None else
                                  (len(system_prompt) + len(bounded_prompt) + 1) // 2)
                    out_tok_est = max_output_tokens or self.config.max_output_tokens
                    await self._pace(prov_name, selected_model, in_tok_est + out_tok_est)
                    if self._provider_until.get(scope, 0) > time.monotonic():
                        break
                    if (prov_name, key) in self._exhausted_keys or health.get("until", 0) > time.monotonic():
                        break

                    reservation = None
                    try:
                        async with self._semaphore:
                            if self._provider_until.get(scope, 0) > time.monotonic():
                                break
                            if (prov_name, key) in self._exhausted_keys or health.get("until", 0) > time.monotonic():
                                break
                            if request_guard is not None:
                                reservation = request_guard(prov_name, selected_model, in_tok_est, out_tok_est)
                                if inspect.isawaitable(reservation):
                                    reservation = await reservation
                            health["active"] += 1
                            self.metrics["request_count"] += 1
                            try:
                                if response_model is AiReasoningOutput and max_output_tokens is None:
                                    result = await adapter.generate_structured(system_prompt, bounded_prompt)
                                else:
                                    result = await adapter.generate_structured(
                                        system_prompt,
                                        bounded_prompt,
                                        response_model=response_model,
                                        max_output_tokens=max_output_tokens,
                                    )
                            finally:
                                health["active"] -= 1
                    finally:
                        if release_guard is not None and reservation is not None:
                            rel = release_guard(reservation)
                            if inspect.isawaitable(rel):
                                await rel

                    result.retry_count = retries_used
                    result.backoff_seconds = round(total_backoff, 3)
                    last_result = result
                    self.metrics["tokens"] += result.total_tokens
                    self.metrics["estimated_cost_usd"] += result.estimated_cost_usd or 0
                    if on_attempt_result is not None:
                        reported = on_attempt_result(result)
                        if inspect.isawaitable(reported):
                            await reported
                    if result.ok:
                        health.update(failures=0, last_success=time.time(), until=0)
                        return result

                    health["failures"] += 1
                    msg = (result.error or "").lower()
                    if result.status_code in (401, 403) or result.failure_kind == "auth_error" or any(
                        x in msg for x in ("api key not valid", "invalid api key", "authentication", "permission_denied")
                    ):
                        health["authentication_failed"] = True
                        self._exhausted_keys.add((prov_name, key))
                        break  # Credential failure: another credential may be valid.
                    quota = _is_quota_exhausted_message(msg)
                    if quota or result.status_code == 429 or "429" in msg or "rate limit" in msg:
                        pacific = datetime.now(ZoneInfo("America/Los_Angeles"))
                        midnight = (pacific + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                        delay = result.retry_after_seconds or ((midnight - pacific).total_seconds() if quota else 60)
                        result.status_code = 429
                        result.retryable = True
                        result.failure_kind = "quota_exhausted" if quota else "rate_limit"
                        result.retry_after_seconds = delay
                        self._provider_until[scope] = time.monotonic() + delay
                        health.update(until=time.monotonic() + delay, quota_exhausted=quota)
                        self.metrics["http_429"] += 1
                        # Stop this provider/model; do not rotate keys to bypass shared quotas.
                        break
                    if not result.retryable and not any(x in msg for x in ("503", "502", "504", "temporarily unavailable")):
                        return result  # Schema/request errors must not trigger paid fallback.
                    if attempt >= max_retries:
                        # Do not blacklist key on batch read timeouts so caller can split smaller batches immediately.
                        if result.failure_kind not in ("read_timeout", "connect_timeout"):
                            health["until"] = time.monotonic() + 30
                        break
                    retries_used += 1
                    self.metrics["retry_count"] += 1
                    base_delay = min(8.0, 0.5 * (2 ** attempt))
                    delay_s = base_delay + random.uniform(0.0, base_delay * 0.5)
                    total_backoff += delay_s
                    logger.warning(
                        "AI provider retry %s/%s (%s/%s): kind=%s status=%s exc=%s latency_ms=%s backoff_s=%.3f",
                        attempt + 1,
                        max_retries,
                        prov_name,
                        selected_model,
                        result.failure_kind,
                        result.status_code,
                        result.exception_type,
                        result.latency_ms,
                        delay_s,
                    )
                    await asyncio.sleep(delay_s)
                if self._provider_until.get(scope, 0) > time.monotonic():
                    break
        if last_result is None:
            return AiCallResult(
                provider=primary_name,
                model=model or self.config.gemini_model,
                ok=False,
                error="Provider temporarily unavailable",
                retryable=True,
                failure_kind="provider_unavailable",
                retry_after_seconds=60,
                retry_count=retries_used,
                backoff_seconds=round(total_backoff, 3),
            )
        last_result.retry_count = retries_used
        last_result.backoff_seconds = round(total_backoff, 3)
        return last_result
