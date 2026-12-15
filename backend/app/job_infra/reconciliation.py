"""Re-dispatch eligible queued PostgreSQL jobs missing a published outbox row."""
from __future__ import annotations

import logging
from uuid import uuid4

from sqlalchemy import text

from .metrics import incr
from .outbox import insert_dispatch_outbox

logger = logging.getLogger("electoral_intelligence.job_infra.reconcile")

_STALE_RECLAIM_GIS = text(
    """
    UPDATE public.gis_jobs j
    SET status = 'queued',
        dispatch_generation = j.dispatch_generation + 1,
        lease_id = NULL,
        lease_expires_at = NULL,
        phase = 'Requeued after stale lease',
        next_run_at = now()
    WHERE j.status = 'running'
      AND j.lease_expires_at IS NOT NULL
      AND j.lease_expires_at < now()
      AND j.attempt < j.max_attempts
      AND j.cancel_requested = false
    RETURNING j.job_id, j.dispatch_generation
    """
)

_STALE_RECLAIM_IDENTITY = text(
    """
    UPDATE public.polling_identity_jobs j
    SET status = 'queued',
        dispatch_generation = j.dispatch_generation + 1,
        lease_id = NULL,
        lease_expires_at = NULL,
        phase = 'Requeued after stale lease',
        next_run_at = now()
    WHERE j.status = 'running'
      AND j.lease_expires_at IS NOT NULL
      AND j.lease_expires_at < now()
      AND j.attempt < j.max_attempts
      AND j.cancel_requested = false
    RETURNING j.job_id, j.dispatch_generation
    """
)

GIS_RECONCILE_SQL = text(
    """
    SELECT j.job_id, j.dispatch_generation
    FROM public.gis_jobs j
    WHERE j.status = 'queued'
      AND j.cancel_requested = false
      AND j.next_run_at <= now()
      AND NOT EXISTS (
        SELECT 1 FROM public.job_dispatch_outbox o
        WHERE o.job_id = j.job_id
          AND o.dispatch_generation = j.dispatch_generation
          AND o.published_at IS NOT NULL
      )
    ORDER BY j.created_at ASC
    LIMIT 50
    """
)

IDENTITY_RECONCILE_SQL = text(
    """
    SELECT j.job_id, j.dispatch_generation
    FROM public.polling_identity_jobs j
    WHERE j.status = 'queued'
      AND j.cancel_requested = false
      AND j.next_run_at <= now()
      AND NOT EXISTS (
        SELECT 1 FROM public.job_dispatch_outbox o
        WHERE o.job_id = j.job_id
          AND o.dispatch_generation = j.dispatch_generation
          AND o.published_at IS NOT NULL
      )
    ORDER BY j.created_at ASC
    LIMIT 50
    """
)


async def requeue_stale_reclaimable_jobs(session) -> int:
    """Return expired running jobs to queued with new dispatch generation (Redis mode recovery)."""
    if not await session.scalar(text("SELECT to_regclass('public.gis_jobs') IS NOT NULL")):
        return 0
    created = 0
    for sql, domain in ((_STALE_RECLAIM_GIS, "gis"), (_STALE_RECLAIM_IDENTITY, "polling_identity")):
        try:
            rows = (await session.execute(sql)).mappings().all()
        except Exception:
            continue
        for row in rows:
            if await session.scalar(text("SELECT to_regclass('public.job_dispatch_outbox') IS NOT NULL")):
                await insert_dispatch_outbox(
                    session,
                    job_id=row["job_id"],
                    domain=domain,
                    dispatch_generation=int(row["dispatch_generation"]),
                )
            created += 1
            incr("stale_lease_requeues")
    return created


async def reconcile_undispatched_jobs(session) -> int:
    if not await session.scalar(text("SELECT to_regclass('public.job_dispatch_outbox') IS NOT NULL")):
        return 0
    created = 0
    for sql, domain in ((GIS_RECONCILE_SQL, "gis"), (IDENTITY_RECONCILE_SQL, "polling_identity")):
        rows = (await session.execute(sql)).mappings().all()
        for row in rows:
            await insert_dispatch_outbox(
                session,
                job_id=row["job_id"],
                domain=domain,
                dispatch_generation=int(row["dispatch_generation"]),
            )
            created += 1
    if created:
        logger.info("reconciliation enqueued %s outbox row(s)", created)
    return created


async def run_maintenance_reconciliation(session) -> int:
    """Stale lease reclaim + undispatched outbox repair."""
    n = await requeue_stale_reclaimable_jobs(session)
    n += await reconcile_undispatched_jobs(session)
    return n