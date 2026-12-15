"""Shared helpers for Polling Identity (no geometry)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text

from ..gis_integrity.common import actor_id, digest, one, rows, serialize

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


__all__ = [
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


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def ensure_schema(session) -> None:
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
        raise HTTPException(
            503,
            "Polling Identity requires Alembic migration legacy_20261215_01 "
            "(election_booths.booth_name + polling_identity_* tables). "
            "No automatic migration is performed.",
        )


def proposal_digest(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
