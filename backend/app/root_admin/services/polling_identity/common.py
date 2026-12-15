"""Shared helpers for Polling Identity (no geometry)."""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text

from ..gis_integrity.common import actor_id, digest, one, rows, serialize


def identity_job_payload(job: dict) -> dict[str, Any]:
    """Normalize polling_identity_jobs.payload (JSONB dict; tolerate serialized str)."""
    raw = job.get("payload")
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def identity_job_op(job: dict) -> str:
    return str(identity_job_payload(job).get("op") or "").strip()


def actor_from_identity_job(job: dict) -> dict:
    """Build audit actor dict from a queued polling_identity_job row."""
    created_by = int(job["requested_by"])
    payload = identity_job_payload(job)
    username = payload.get("requested_by_username") or payload.get("acting_username")
    if not str(username or "").strip():
        username = f"root_admin:{created_by}"
    return {"root_admin_id": created_by, "username": str(username)}

_JOB_LIST_SUMMARY_KEYS = (
    "job_id",
    "status",
    "cancel_requested",
    "progress",
    "phase",
    "ac_no",
    "scope_type",
    "created_at",
    "heartbeat_at",
    "finished_at",
)


def serialize_job_summary(row: dict) -> dict:
    """Lightweight job row for UI polling (no payload/result/error/lease blobs)."""
    data = serialize(row)
    return {k: data[k] for k in _JOB_LIST_SUMMARY_KEYS if k in data}


_IDENTITY_SCAN_OPS = frozenset({"", "scan", "scan_ac"})

__all__ = [
    "_IDENTITY_SCAN_OPS",
    "actor_from_identity_job",
    "identity_job_op",
    "identity_job_payload",
    "actor_id",
    "digest",
    "one",
    "rows",
    "serialize",
    "serialize_job_summary",
    "ensure_schema",
    "utcnow",
    "CONFIRM_APPLY",
    "CONFIRM_ROLLBACK",
]

CONFIRM_APPLY = "APPLY AC {ac_no}"
CONFIRM_ROLLBACK = "ROLLBACK AC {ac_no}"

_SCHEMA_OK_UNTIL: float | None = None
_SCHEMA_CACHE_TTL_SECONDS = 300.0


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _invalidate_schema_cache() -> None:
    global _SCHEMA_OK_UNTIL
    _SCHEMA_OK_UNTIL = None


async def ensure_schema(session) -> None:
    """Verify migration prerequisites once per process (cached) — safe for UI job polling."""
    global _SCHEMA_OK_UNTIL
    now = time.monotonic()
    if _SCHEMA_OK_UNTIL is not None and now < _SCHEMA_OK_UNTIL:
        return

    ok = await session.scalar(
        text(
            "SELECT to_regclass('public.polling_identity_jobs') IS NOT NULL "
            "AND to_regclass('public.polling_identity_proposals') IS NOT NULL "
            "AND EXISTS ("
            "  SELECT 1 FROM information_schema.columns "
            "  WHERE table_schema='public' AND table_name='election_booths' "
            "    AND column_name='booth_name'"
            ")"
        )
    )
    if not ok:
        _invalidate_schema_cache()
        raise HTTPException(
            503,
            "Polling Identity requires Alembic migration legacy_20261215_01 "
            "(election_booths.booth_name + polling_identity_* tables). "
            "No automatic migration is performed.",
        )
    script_repair = await session.scalar(
        text(
            "SELECT EXISTS ("
            "  SELECT 1 FROM pg_constraint c "
            "  JOIN pg_class t ON c.conrelid = t.oid "
            "  JOIN pg_namespace n ON t.relnamespace = n.oid "
            "  WHERE n.nspname = 'public' "
            "    AND t.relname = 'polling_identity_proposals' "
            "    AND c.conname = 'polling_identity_proposals_source_check' "
            "    AND pg_get_constraintdef(c.oid) LIKE '%script_decode%'"
            ")"
        )
    )
    if not script_repair:
        _invalidate_schema_cache()
        raise HTTPException(
            503,
            "Polling Identity script repair requires Alembic migration legacy_20261215_02 "
            "(expanded proposal kinds + source script_decode). "
            "Run: make db-migrate against NEW_PRE_PROD (direct URL, not pooler).",
        )
    _SCHEMA_OK_UNTIL = now + _SCHEMA_CACHE_TTL_SECONDS


def proposal_digest(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
