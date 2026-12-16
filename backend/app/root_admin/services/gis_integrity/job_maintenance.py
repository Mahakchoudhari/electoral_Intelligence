"""Operational queue maintenance: stale lease detection and safe terminal transitions."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import text

from .common import rows, serialize

ACTIVE_JOB_STATUSES = ("queued", "running")
AC_JOB_SCOPES = ("ac", "post_correction")


async def find_active_ac_gis_job(session, *, ac_no: int) -> dict[str, Any] | None:
    """Most recent queued/running AC-scoped GIS job for duplicate prevention."""
    row = await session.execute(
        text(
            """
            SELECT *
            FROM public.gis_jobs
            WHERE ac_no = :ac
              AND scope_type = ANY(:scopes)
              AND status = ANY(:statuses)
            ORDER BY created_at DESC
            LIMIT 1
            """
        ),
        {"ac": ac_no, "scopes": list(AC_JOB_SCOPES), "statuses": list(ACTIVE_JOB_STATUSES)},
    )
    mapped = row.mappings().first()
    return dict(mapped) if mapped else None


async def reconcile_exhausted_stale_jobs(session, *, table: str = "gis_jobs") -> dict[str, Any]:
    """
    Mark running jobs whose lease expired and attempts are exhausted as failed.
    Does not reset active leases or requeue jobs that may still be executing.
    """
    if table not in ("gis_jobs", "polling_identity_jobs"):
        raise ValueError(f"unsupported table {table}")
    result = await session.execute(
        text(
            f"""
            UPDATE public.{table} j
            SET status = 'failed',
                lease_id = NULL,
                lease_expires_at = NULL,
                phase = 'Failed (lease expired, retries exhausted)',
                error = COALESCE(NULLIF(TRIM(j.error), ''), 'Worker lease expired with no retries remaining'),
                finished_at = COALESCE(j.finished_at, now())
            WHERE j.status = 'running'
              AND j.lease_expires_at IS NOT NULL
              AND j.lease_expires_at < now()
              AND j.attempt >= j.max_attempts
            RETURNING j.job_id, j.worker_id, j.scope_type, j.attempt, j.max_attempts
            """
        )
    )
    reclaimed = [serialize(r) for r in result.mappings().all()]
    return {"table": table, "failed_stale_exhausted": reclaimed, "count": len(reclaimed)}


async def queue_ops_snapshot(
    session, *, stale_after_seconds: int = 90, ac_no: int | None = None
) -> dict[str, Any]:
    """Read-only operational snapshot for Root Admin monitoring."""
    now = datetime.now(timezone.utc)
    gis_counts = {
        r["status"]: int(r["cnt"])
        for r in await rows(
            session,
            "SELECT status, count(*) AS cnt FROM public.gis_jobs GROUP BY status",
        )
    }
    identity_counts: dict[str, int] = {}
    if await session.scalar(text("SELECT to_regclass('public.polling_identity_jobs') IS NOT NULL")):
        identity_counts = {
            r["status"]: int(r["cnt"])
            for r in await rows(
                session,
                "SELECT status, count(*) AS cnt FROM public.polling_identity_jobs GROUP BY status",
            )
        }

    workers = await rows(
        session,
        """
        SELECT
          worker_id,
          hostname,
          status,
          last_heartbeat_at,
          active_jobs,
          queue_backend,
          (status = 'online' AND last_heartbeat_at > now() - make_interval(secs => :stale)) AS fresh_online,
          (last_heartbeat_at <= now() - make_interval(secs => :stale)) AS heartbeat_stale
        FROM public.gis_worker_heartbeats
        ORDER BY last_heartbeat_at DESC NULLS LAST
        LIMIT 50
        """,
        stale=int(stale_after_seconds),
    )

    stale_gis = await rows(
        session,
        """
        SELECT job_id, scope_type, ac_no, status, attempt, max_attempts, worker_id,
               lease_expires_at, heartbeat_at, phase, created_at, started_at
        FROM public.gis_jobs
        WHERE status = 'running'
          AND lease_expires_at IS NOT NULL
          AND lease_expires_at < now()
        ORDER BY lease_expires_at ASC
        LIMIT 25
        """
    )
    stale_identity: list[dict[str, Any]] = []
    if await session.scalar(text("SELECT to_regclass('public.polling_identity_jobs') IS NOT NULL")):
        stale_identity = await rows(
            session,
            """
            SELECT job_id, ac_no, status, attempt, max_attempts, worker_id,
                   lease_expires_at, heartbeat_at, phase, created_at
            FROM public.polling_identity_jobs
            WHERE status = 'running'
              AND lease_expires_at IS NOT NULL
              AND lease_expires_at < now()
            ORDER BY lease_expires_at ASC
            LIMIT 25
            """
        )

    waiting = await rows(
        session,
        """
        SELECT job_id, scope_type, ac_no, priority, created_at, phase,
               EXTRACT(EPOCH FROM (now() - created_at)) AS wait_seconds
        FROM public.gis_jobs
        WHERE status = 'queued' AND cancel_requested = false
        ORDER BY priority ASC, created_at ASC
        LIMIT 25
        """
    )

    recent_failures = await rows(
        session,
        """
        SELECT job_id, scope_type, ac_no, attempt, error, finished_at
        FROM public.gis_jobs
        WHERE status = 'failed'
        ORDER BY finished_at DESC NULLS LAST
        LIMIT 15
        """
    )

    active_identity: list[dict[str, Any]] = []
    if await session.scalar(text("SELECT to_regclass('public.polling_identity_jobs') IS NOT NULL")):
        id_clauses = ["status IN ('queued', 'running')"]
        id_params: dict[str, Any] = {}
        if ac_no is not None:
            id_clauses.append("ac_no = :ac")
            id_params["ac"] = ac_no
        active_identity = await rows(
            session,
            f"""
            SELECT job_id, ac_no, status, progress, phase, cancel_requested, ai_mode, payload,
                   attempt, max_attempts, worker_id, heartbeat_at, created_at, started_at
            FROM public.polling_identity_jobs
            WHERE {" AND ".join(id_clauses)}
            ORDER BY created_at DESC
            LIMIT 15
            """,
            **id_params,
        )

    active_gis: list[dict[str, Any]] = []
    gis_clauses = ["status IN ('queued', 'running')"]
    gis_params: dict[str, Any] = {}
    if ac_no is not None:
        gis_clauses.append("ac_no = :ac")
        gis_params["ac"] = ac_no
    active_gis = await rows(
        session,
        f"""
        SELECT job_id, scope_type, ac_no, status, progress, phase, cancel_requested,
               attempt, max_attempts, worker_id, heartbeat_at, created_at, started_at
        FROM public.gis_jobs
        WHERE {" AND ".join(gis_clauses)}
        ORDER BY created_at DESC
        LIMIT 15
        """,
        **gis_params,
    )

    return {
        "as_of": now.isoformat(),
        "gis_job_counts": gis_counts,
        "polling_identity_job_counts": identity_counts,
        "workers": [
            {
                **serialize(w),
                # UI expects `healthy`; SQL computes `fresh_online` from heartbeats.
                "healthy": bool(w.get("fresh_online")),
            }
            for w in workers
        ],
        "stale_running_gis_jobs": [serialize(r) for r in stale_gis],
        "stale_running_identity_jobs": [serialize(r) for r in stale_identity],
        "queued_waiting_sample": [serialize(r) for r in waiting],
        "recent_failed_gis_jobs": [serialize(r) for r in recent_failures],
        "active_polling_identity_jobs": [_public_active_identity(r) for r in active_identity],
        "active_gis_jobs": [serialize(r) for r in active_gis],
    }


def _public_active_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Strip large per-record AI checkpoints from worker-status snapshots."""
    data = serialize(dict(row))
    payload = dict(data.get("payload") or {})
    v1 = payload.pop("ai_checkpoints", {})
    v2 = payload.pop("ai_v2_checkpoints", {})
    failures = payload.pop("ai_v2_failures", {})
    payload.pop("ai_v2_cursor", None)
    data["payload"] = payload
    if isinstance(data.get("result"), dict):
        result = dict(data["result"])
        result.pop("provider_diagnostics", None)
        data["result"] = result
    data["checkpoint_records"] = (len(v1) if isinstance(v1, dict) else 0) + (len(v2) if isinstance(v2, dict) else 0)
    data["failed_station_count"] = len(failures) if isinstance(failures, dict) else 0
    return data


def classify_stale_job(row: dict[str, Any]) -> str:
    """Distinguish reclaimable stale lease vs exhausted terminal candidate."""
    attempt = int(row.get("attempt") or 0)
    max_attempts = int(row.get("max_attempts") or 1)
    if attempt >= max_attempts:
        return "stale_exhausted"
    return "stale_reclaimable"
