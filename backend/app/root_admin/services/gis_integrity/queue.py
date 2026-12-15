"""Queue adapter abstraction with durable PostgreSQL FOR UPDATE SKIP LOCKED backend and optional Redis adapter."""
from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import insert, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from electoral_db.models import GIS_JOBS_TABLE as J
from .common import one, rows, serialize


class LeaseLostError(RuntimeError):
    """Raised when a worker loses its fencing token / lease."""


class JobCancelledError(RuntimeError):
    """Raised when cooperative cancellation is detected mid-job."""


class BaseQueueAdapter(ABC):
    backend_name: str

    @abstractmethod
    async def enqueue(
        self,
        session,
        *,
        requested_by: int,
        scope_type: str,
        ac_no: int | None = None,
        district_code: int | None = None,
        audit_id: UUID | None = None,
        parent_job_id: UUID | None = None,
        correlation_id: UUID | None = None,
        idempotency_key: str | None = None,
        priority: int = 100,
        ai_mode: str = "hybrid",
        ai_provider: str | None = None,
        ai_model: str | None = None,
        max_attempts: int = 3,
        payload: dict[str, Any] | None = None,
        retain_days: int = 90,
    ) -> dict[str, Any]:
        ...

    @abstractmethod
    async def claim(self, session, *, worker_id: str, lease_seconds: int = 90) -> dict[str, Any] | None:
        ...

    @abstractmethod
    async def heartbeat(self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, lease_seconds: int = 90) -> bool:
        ...

    @abstractmethod
    async def report_progress(
        self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, progress: int, phase: str
    ) -> None:
        ...

    @abstractmethod
    async def complete(
        self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, result: dict[str, Any], audit_id: UUID | None = None
    ) -> bool:
        ...

    @abstractmethod
    async def fail_or_retry(
        self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, error: str
    ) -> str:
        ...

    @abstractmethod
    async def mark_cancelled(self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, reason: str) -> bool:
        ...


class PostgresQueueAdapter(BaseQueueAdapter):
    """Primary PostgreSQL-backed durable queue using FOR UPDATE SKIP LOCKED & fencing tokens."""

    backend_name = "postgres"

    async def enqueue(
        self,
        session,
        *,
        requested_by: int,
        scope_type: str,
        ac_no: int | None = None,
        district_code: int | None = None,
        audit_id: UUID | None = None,
        parent_job_id: UUID | None = None,
        correlation_id: UUID | None = None,
        idempotency_key: str | None = None,
        priority: int = 100,
        ai_mode: str = "hybrid",
        ai_provider: str | None = None,
        ai_model: str | None = None,
        max_attempts: int = 3,
        payload: dict[str, Any] | None = None,
        retain_days: int = 90,
    ) -> dict[str, Any]:
        if idempotency_key:
            existing = await one(
                session,
                """
                SELECT * FROM public.gis_jobs
                WHERE idempotency_key = :ikey AND status IN ('queued', 'running')
                LIMIT 1
                """,
                ikey=idempotency_key,
            )
            if existing:
                return {**serialize(existing), "deduplicated": True}

        job_id = uuid4()
        corr_id = correlation_id or uuid4()
        retain_until = datetime.now(timezone.utc) + timedelta(days=max(1, retain_days))
        stmt = (
            insert(J)
            .values(
                job_id=job_id,
                correlation_id=corr_id,
                parent_job_id=parent_job_id,
                scope_type=scope_type,
                ac_no=ac_no,
                district_code=district_code,
                audit_id=audit_id,
                idempotency_key=idempotency_key,
                priority=max(1, min(1000, int(priority))),
                ai_mode=ai_mode,
                ai_provider=ai_provider,
                ai_model=ai_model,
                max_attempts=max(1, min(10, int(max_attempts))),
                payload=payload or {},
                requested_by=requested_by,
                retain_until=retain_until,
            )
            .returning(J)
        )
        try:
            row = (await session.execute(stmt)).mappings().one()
            return {**serialize(row), "deduplicated": False}
        except IntegrityError:
            if idempotency_key:
                existing = await one(
                    session,
                    "SELECT * FROM public.gis_jobs WHERE idempotency_key = :ikey AND status IN ('queued','running') LIMIT 1",
                    ikey=idempotency_key,
                )
                if existing:
                    return {**serialize(existing), "deduplicated": True}
            raise

    async def claim(self, session, *, worker_id: str, lease_seconds: int = 90) -> dict[str, Any] | None:
        exists = await session.scalar(text("SELECT to_regclass('public.gis_jobs') IS NOT NULL"))
        if not exists:
            return None
        lease_id = uuid4()
        row = await one(
            session,
            """
            WITH candidate AS (
                SELECT job_id
                FROM public.gis_jobs
                WHERE (
                    status = 'queued'
                    AND cancel_requested = false
                    AND next_run_at <= now()
                ) OR (
                    status = 'running'
                    AND lease_expires_at IS NOT NULL
                    AND lease_expires_at < now()
                    AND attempt < max_attempts
                )
                ORDER BY
                  CASE
                    WHEN scope_type IN ('ac', 'post_correction', 'investigation', 'cluster_investigation') THEN 0
                    ELSE 1
                  END ASC,
                  priority ASC,
                  next_run_at ASC,
                  created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE public.gis_jobs j
            SET status = 'running',
                attempt = j.attempt + 1,
                fencing_token = j.fencing_token + 1,
                lease_id = :lease_id,
                worker_id = :worker_id,
                heartbeat_at = now(),
                lease_expires_at = now() + make_interval(secs => :lease_secs),
                started_at = COALESCE(j.started_at, now()),
                progress = GREATEST(j.progress, 2),
                phase = CASE WHEN j.status = 'running' THEN 'Recovered after lease expiry' ELSE 'Claimed by GIS worker' END,
                error = NULL
            FROM candidate c
            WHERE j.job_id = c.job_id
            RETURNING j.*
            """,
            lease_id=lease_id,
            worker_id=worker_id,
            lease_secs=int(lease_seconds),
        )
        return dict(row) if row else None

    async def heartbeat(self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, lease_seconds: int = 90) -> bool:
        row = await one(
            session,
            """
            UPDATE public.gis_jobs
            SET heartbeat_at = now(),
                lease_expires_at = now() + make_interval(secs => :lease_secs)
            WHERE job_id = :jid AND lease_id = :lid AND fencing_token = :ft AND status = 'running'
            RETURNING cancel_requested
            """,
            jid=job_id,
            lid=lease_id,
            ft=fencing_token,
            lease_secs=int(lease_seconds),
        )
        return row is not None

    async def report_progress(
        self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, progress: int, phase: str
    ) -> None:
        row = await one(
            session,
            """
            UPDATE public.gis_jobs
            SET progress = :prog,
                phase = :phase,
                heartbeat_at = now()
            WHERE job_id = :jid AND lease_id = :lid AND fencing_token = :ft AND status = 'running'
            RETURNING cancel_requested
            """,
            jid=job_id,
            lid=lease_id,
            ft=fencing_token,
            prog=max(0, min(100, int(progress))),
            phase=phase[:200],
        )
        if row is None:
            raise LeaseLostError(f"Lost lease/fencing token on gis_job {job_id}")
        if row["cancel_requested"]:
            raise JobCancelledError(f"Cancellation requested on gis_job {job_id}")

    async def complete(
        self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, result: dict[str, Any], audit_id: UUID | None = None
    ) -> bool:
        res = await session.execute(
            update(J)
            .where(J.c.job_id == job_id, J.c.lease_id == lease_id, J.c.fencing_token == fencing_token, J.c.status == "running")
            .values(
                status="completed",
                progress=100,
                phase="Completed",
                result=result,
                audit_id=audit_id if audit_id is not None else J.c.audit_id,
                lease_id=None,
                lease_expires_at=None,
                finished_at=text("now()"),
            )
        )
        return res.rowcount == 1

    async def fail_or_retry(
        self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, error: str
    ) -> str:
        cur = await one(
            session,
            "SELECT attempt, max_attempts FROM public.gis_jobs WHERE job_id=:jid AND lease_id=:lid AND fencing_token=:ft AND status='running' FOR UPDATE",
            jid=job_id,
            lid=lease_id,
            ft=fencing_token,
        )
        if not cur:
            return "stale"
        err_short = str(error)[:2000]
        if int(cur["attempt"]) < int(cur["max_attempts"]):
            backoff_sec = min(300, 5 * (2 ** (int(cur["attempt"]) - 1)))
            await session.execute(
                text(
                    """
                    UPDATE public.gis_jobs
                    SET status = 'queued',
                        next_run_at = now() + make_interval(secs => :backoff),
                        lease_id = NULL,
                        lease_expires_at = NULL,
                        phase = :phase,
                        error = :err
                    WHERE job_id = :jid AND lease_id = :lid AND fencing_token = :ft
                    """
                ),
                {"backoff": backoff_sec, "phase": f"Retry scheduled in {backoff_sec}s", "err": err_short, "jid": job_id, "lid": lease_id, "ft": fencing_token},
            )
            return "requeued"
        await session.execute(
            update(J)
            .where(J.c.job_id == job_id, J.c.lease_id == lease_id, J.c.fencing_token == fencing_token)
            .values(
                status="failed",
                lease_id=None,
                lease_expires_at=None,
                phase="Failed (retries exhausted)",
                error=err_short,
                finished_at=text("now()"),
            )
        )
        return "failed"

    async def mark_cancelled(self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, reason: str) -> bool:
        res = await session.execute(
            update(J)
            .where(J.c.job_id == job_id, J.c.lease_id == lease_id, J.c.fencing_token == fencing_token)
            .values(
                status="cancelled",
                lease_id=None,
                lease_expires_at=None,
                phase="Cancelled",
                error=reason[:500],
                finished_at=text("now()"),
            )
        )
        return res.rowcount == 1


class RedisOptionalQueueAdapter(PostgresQueueAdapter):
    """
    Optional Redis adapter extending PostgresQueueAdapter for push-wakeup notifications
    when GIS_QUEUE_BACKEND=redis is explicitly configured after benchmarking.
    Falls back cleanly to pure PostgreSQL polling if Redis is unconfigured.
    """

    backend_name = "redis"

    def __init__(self, redis_url: str | None = None):
        self.redis_url = redis_url or os.getenv("REDIS_URL", "").strip()

    async def enqueue(self, session, **kwargs) -> dict[str, Any]:
        job = await super().enqueue(session, **kwargs)
        # Hook point for Redis XADD/PUBLISH wakeup when redis client is configured.
        return job


def get_queue_adapter() -> BaseQueueAdapter:
    backend = os.getenv("GIS_QUEUE_BACKEND", "postgres").strip().lower()
    if backend == "redis":
        return RedisOptionalQueueAdapter()
    return PostgresQueueAdapter()
