"""Transactional job dispatch outbox (PostgreSQL) — replay-safe BullMQ relay."""
from __future__ import annotations

import logging
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import text

JobDomain = Literal["gis", "polling_identity"]

logger = logging.getLogger("electoral_intelligence.job_infra.outbox")

INSERT_OUTBOX_SQL = text(
    """
    INSERT INTO public.job_dispatch_outbox (
        outbox_id, job_id, domain, dispatch_generation
    ) VALUES (
        :oid, :jid, :domain, :gen
    )
    ON CONFLICT (job_id, dispatch_generation) DO NOTHING
    """
)

SELECT_PENDING_SQL = text(
    """
    SELECT outbox_id, job_id, domain, dispatch_generation, publish_attempts
    FROM public.job_dispatch_outbox
    WHERE published_at IS NULL
    ORDER BY created_at ASC
    LIMIT :lim
    FOR UPDATE SKIP LOCKED
    """
)

MARK_PUBLISHED_SQL = text(
    """
    UPDATE public.job_dispatch_outbox
    SET published_at = now(),
        last_error = NULL
    WHERE outbox_id = :oid AND published_at IS NULL
    """
)

MARK_FAILED_SQL = text(
    """
    UPDATE public.job_dispatch_outbox
    SET publish_attempts = publish_attempts + 1,
        last_error = :err
    WHERE outbox_id = :oid
    """
)


async def insert_dispatch_outbox(
    session,
    *,
    job_id: UUID,
    domain: JobDomain,
    dispatch_generation: int,
) -> None:
    await session.execute(
        INSERT_OUTBOX_SQL,
        {"oid": uuid4(), "jid": job_id, "domain": domain, "gen": int(dispatch_generation)},
    )


async def fetch_pending_outbox_batch(session, *, limit: int) -> list[dict[str, Any]]:
    result = await session.execute(SELECT_PENDING_SQL, {"lim": limit})
    return [dict(r) for r in result.mappings().all()]


async def mark_outbox_published(session, *, outbox_id: UUID) -> None:
    await session.execute(MARK_PUBLISHED_SQL, {"oid": outbox_id})


async def mark_outbox_publish_failed(session, *, outbox_id: UUID, error: str) -> None:
    await session.execute(MARK_FAILED_SQL, {"oid": outbox_id, "err": error[:2000]})