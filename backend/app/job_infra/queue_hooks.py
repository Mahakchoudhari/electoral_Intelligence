"""Hooks invoked from PostgreSQL queue adapters (live events + outbox)."""
from __future__ import annotations

import time
from typing import Any
from uuid import UUID

from .live_events import ProgressThrottle, publish_job_event
from .metrics import incr
from .outbox import insert_dispatch_outbox
from .settings import get_job_infra_settings

_throttles: dict[str, ProgressThrottle] = {}
_live_coalesce: dict[str, float] = {}


def _throttle_for(job_id: UUID) -> ProgressThrottle:
    key = str(job_id)
    if key not in _throttles:
        settings = get_job_infra_settings()
        _throttles[key] = ProgressThrottle(pg_interval=settings.live_progress_pg_interval_seconds)
    return _throttles[key]


async def _outbox_ready(session) -> bool:
    from sqlalchemy import text

    return bool(
        await session.scalar(text("SELECT to_regclass('public.job_dispatch_outbox') IS NOT NULL"))
    )


async def on_job_enqueued(
    session,
    *,
    domain: str,
    job_id: UUID,
    dispatch_generation: int,
    ac_no: int | None,
) -> None:
    settings = get_job_infra_settings()
    if settings.redis_enabled and await _outbox_ready(session):
        await insert_dispatch_outbox(
            session,
            job_id=job_id,
            domain=domain,  # type: ignore[arg-type]
            dispatch_generation=dispatch_generation,
        )
        await publish_job_event(
            domain=domain,  # type: ignore[arg-type]
            job_id=job_id,
            event_type="job.queued",
            seq=1,
            payload={"dispatch_generation": dispatch_generation},
            ac_no=ac_no,
        )


async def on_job_started(domain: str, job: dict[str, Any]) -> None:
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        return
    job_id = job["job_id"] if isinstance(job["job_id"], UUID) else UUID(str(job["job_id"]))
    await publish_job_event(
        domain=domain,  # type: ignore[arg-type]
        job_id=job_id,
        event_type="job.started",
        seq=2,
        payload={"progress": job.get("progress"), "phase": job.get("phase")},
        ac_no=int(job["ac_no"]) if job.get("ac_no") is not None else None,
    )


async def should_persist_progress_pg(job_id: UUID, *, force: bool = False) -> bool:
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        return True
    return _throttle_for(job_id).should_persist_pg(force=force)


async def on_progress(
    domain: str,
    *,
    job_id: UUID,
    progress: int,
    phase: str,
    ac_no: int | None,
    seq: int,
) -> None:
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        return
    key = str(job_id)
    now = time.monotonic()
    force = progress >= 100
    last = _live_coalesce.get(key, 0.0)
    if not force and (now - last) < settings.live_event_coalesce_seconds:
        incr("live_progress_coalesced")
        return
    _live_coalesce[key] = now
    incr("live_progress_published")
    await publish_job_event(
        domain=domain,  # type: ignore[arg-type]
        job_id=job_id,
        event_type="job.progress",
        seq=seq,
        payload={"progress": progress, "phase": phase},
        ac_no=ac_no,
    )


async def on_terminal(
    domain: str,
    *,
    job_id: UUID,
    event_type: str,
    ac_no: int | None,
    payload: dict,
    seq: int = 1000,
) -> None:
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        return
    key = str(job_id)
    _throttles.pop(key, None)
    _live_coalesce.pop(key, None)
    await publish_job_event(
        domain=domain,  # type: ignore[arg-type]
        job_id=job_id,
        event_type=event_type,  # type: ignore[arg-type]
        seq=seq,
        payload=payload,
        ac_no=ac_no,
    )