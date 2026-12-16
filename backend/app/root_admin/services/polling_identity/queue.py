"""Durable queue for polling_identity_jobs — mirrors GIS lease/fencing without sharing gis_jobs."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import insert, text, update
from sqlalchemy.exc import IntegrityError

from electoral_db.models import POLLING_IDENTITY_JOBS_TABLE as J

from app.job_infra.queue_hooks import (
    on_job_enqueued,
    on_job_started,
    on_progress,
    on_terminal,
    should_persist_progress_pg,
)
from app.job_infra.settings import get_job_infra_settings

from ..gis_integrity.queue import JobCancelledError, LeaseLostError
from .common import one, serialize


class PostgresIdentityQueue:
    backend_name = "postgres"

    def __init__(self) -> None:
        settings = get_job_infra_settings()
        self.backend_name = "redis" if settings.redis_enabled else "postgres"

    async def enqueue(
        self,
        session,
        *,
        requested_by: int,
        scope_type: str,
        ac_no: int | None = None,
        district_code: int | None = None,
        parent_job_id: UUID | None = None,
        correlation_id: UUID | None = None,
        idempotency_key: str | None = None,
        priority: int = 100,
        ai_mode: str = "hybrid",
        ai_provider: str | None = None,
        ai_model: str | None = None,
        max_attempts: int = 3,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if scope_type not in ("ac", "district"):
            raise ValueError("scope_type must be ac or district")
        if idempotency_key:
            existing = await one(
                session,
                """
                SELECT * FROM public.polling_identity_jobs
                WHERE idempotency_key = :ikey AND status IN ('queued', 'running')
                LIMIT 1
                """,
                ikey=idempotency_key,
            )
            if existing:
                return {**serialize(existing), "deduplicated": True}

        job_id = uuid4()
        corr_id = correlation_id or uuid4()
        stmt = (
            insert(J)
            .values(
                job_id=job_id,
                correlation_id=corr_id,
                parent_job_id=parent_job_id,
                scope_type=scope_type,
                ac_no=ac_no,
                district_code=district_code,
                idempotency_key=idempotency_key,
                priority=max(1, min(1000, int(priority))),
                ai_mode=ai_mode,
                ai_provider=ai_provider,
                ai_model=ai_model,
                max_attempts=max(1, min(10, int(max_attempts))),
                payload=payload or {},
                requested_by=requested_by,
            )
            .returning(J)
        )
        try:
            row = (await session.execute(stmt)).mappings().one()
            data = dict(row)
            await on_job_enqueued(
                session,
                domain="polling_identity",
                job_id=data["job_id"],
                dispatch_generation=int(data.get("dispatch_generation") or 1),
                ac_no=int(data["ac_no"]) if data.get("ac_no") is not None else None,
            )
            return {**serialize(row), "deduplicated": False}
        except IntegrityError:
            if idempotency_key:
                existing = await one(
                    session,
                    """
                    SELECT * FROM public.polling_identity_jobs
                    WHERE idempotency_key = :ikey AND status IN ('queued','running') LIMIT 1
                    """,
                    ikey=idempotency_key,
                )
                if existing:
                    return {**serialize(existing), "deduplicated": True}
            raise

    async def claim(self, session, *, worker_id: str, lease_seconds: int = 90) -> dict[str, Any] | None:
        exists = await session.scalar(text("SELECT to_regclass('public.polling_identity_jobs') IS NOT NULL"))
        if not exists:
            return None
        lease_id = uuid4()
        row = await one(
            session,
            """
            WITH candidate AS (
                SELECT job_id
                FROM public.polling_identity_jobs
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
                ORDER BY priority ASC, next_run_at ASC, created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE public.polling_identity_jobs j
            SET status = 'running',
                attempt = j.attempt + 1,
                fencing_token = j.fencing_token + 1,
                lease_id = :lease_id,
                worker_id = :worker_id,
                heartbeat_at = now(),
                lease_expires_at = now() + make_interval(secs => :lease_secs),
                started_at = COALESCE(j.started_at, now()),
                progress = GREATEST(j.progress, 2),
                phase = CASE WHEN j.status = 'running'
                    THEN 'Recovered after lease expiry'
                    ELSE 'Claimed by identity worker' END,
                error = NULL
            FROM candidate c
            WHERE j.job_id = c.job_id
            RETURNING j.*
            """,
            lease_id=lease_id,
            worker_id=worker_id,
            lease_secs=int(lease_seconds),
        )
        if row:
            claimed = dict(row)
            await on_job_started("polling_identity", claimed)
            return claimed
        return None

    async def claim_by_id(
        self,
        session,
        *,
        job_id: UUID,
        worker_id: str,
        lease_seconds: int = 90,
        dispatch_generation: int | None = None,
    ) -> dict[str, Any] | None:
        lease_id = uuid4()
        gen_clause = "AND j.dispatch_generation = :gen" if dispatch_generation is not None else ""
        params: dict[str, Any] = {
            "jid": job_id,
            "lease_id": lease_id,
            "worker_id": worker_id,
            "lease_secs": int(lease_seconds),
        }
        if dispatch_generation is not None:
            params["gen"] = int(dispatch_generation)
        row = await one(
            session,
            f"""
            UPDATE public.polling_identity_jobs j
            SET status = 'running',
                attempt = j.attempt + 1,
                fencing_token = j.fencing_token + 1,
                lease_id = :lease_id,
                worker_id = :worker_id,
                heartbeat_at = now(),
                lease_expires_at = now() + make_interval(secs => :lease_secs),
                started_at = COALESCE(j.started_at, now()),
                progress = GREATEST(j.progress, 2),
                phase = CASE WHEN j.status = 'running'
                    THEN 'Recovered after lease expiry'
                    ELSE 'Claimed by identity worker' END,
                error = NULL
            WHERE j.job_id = :jid
              AND (
                (j.status = 'queued' AND j.cancel_requested = false AND j.next_run_at <= now())
                OR (
                    j.status = 'running'
                    AND j.lease_expires_at IS NOT NULL
                    AND j.lease_expires_at < now()
                    AND j.attempt < j.max_attempts
                )
              )
              {gen_clause}
            RETURNING j.*
            """,
            **params,
        )
        if row:
            claimed = dict(row)
            await on_job_started("polling_identity", claimed)
            return claimed
        return None

    async def heartbeat(
        self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, lease_seconds: int = 90
    ) -> bool:
        row = await one(
            session,
            """
            UPDATE public.polling_identity_jobs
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
        if row is None:
            raise LeaseLostError(f"Lost lease/fencing token on polling_identity_job {job_id}")
        if row["cancel_requested"]:
            raise JobCancelledError(f"Cancellation requested on polling_identity_job {job_id}")
        return True

    async def report_progress(
        self,
        session,
        *,
        job_id: UUID,
        lease_id: UUID,
        fencing_token: int,
        progress: int,
        phase: str,
        lease_seconds: int = 90,
    ) -> None:
        prog = max(0, min(100, int(progress)))
        phase_s = phase[:200]
        persist_pg = await should_persist_progress_pg(job_id, force=prog >= 100)
        if persist_pg:
            row = await one(
                session,
                """
                UPDATE public.polling_identity_jobs
                SET progress = :prog,
                    phase = :phase,
                    heartbeat_at = now(),
                    lease_expires_at = now() + make_interval(secs => :lease_secs)
                WHERE job_id = :jid AND lease_id = :lid AND fencing_token = :ft AND status = 'running'
                RETURNING cancel_requested, ac_no
                """,
                jid=job_id,
                lid=lease_id,
                ft=fencing_token,
                prog=prog,
                phase=phase_s,
                lease_secs=int(lease_seconds),
            )
        else:
            row = await one(
                session,
                """
                UPDATE public.polling_identity_jobs
                SET heartbeat_at = now(),
                    lease_expires_at = now() + make_interval(secs => :lease_secs)
                WHERE job_id = :jid AND lease_id = :lid AND fencing_token = :ft AND status = 'running'
                RETURNING cancel_requested, ac_no
                """,
                jid=job_id,
                lid=lease_id,
                ft=fencing_token,
                lease_secs=int(lease_seconds),
            )
        if row is None:
            raise LeaseLostError(f"Lost lease/fencing token on polling_identity_job {job_id}")
        if row["cancel_requested"]:
            raise JobCancelledError(f"Cancellation requested on polling_identity_job {job_id}")
        await on_progress(
            "polling_identity",
            job_id=job_id,
            progress=prog,
            phase=phase_s,
            ac_no=int(row["ac_no"]) if row.get("ac_no") is not None else None,
            seq=prog,
        )

    async def defer(self, session, *, job_id, lease_id, fencing_token, delay, result, phase: str | None = None):
        """Pause a rate-limited or transiently timed-out job with durable delayed redispatch."""
        import json
        wait_phase = (phase or "Rate limited — waiting to resume")[:200]
        fail_phase = (
            "Rate limited — manual resume required"
            if wait_phase.lower().startswith("rate limited")
            else "Provider unavailable — manual resume required"
        )
        changed = await one(session, """
            UPDATE public.polling_identity_jobs SET
              status=CASE WHEN attempt < max_attempts THEN 'queued' ELSE 'failed' END,
              phase=CASE WHEN attempt < max_attempts THEN :wait_phase ELSE :fail_phase END,
              next_run_at=now()+make_interval(secs => :delay), lease_id=NULL, lease_expires_at=NULL,
              dispatch_generation=dispatch_generation+1, result=CAST(:result AS jsonb)
            WHERE job_id=:jid AND lease_id=:lease AND fencing_token=:fence AND status='running'
            RETURNING dispatch_generation,ac_no,status
            """, jid=job_id, lease=lease_id, fence=fencing_token, delay=float(delay),
            wait_phase=wait_phase, fail_phase=fail_phase, result=json.dumps(result))
        if changed and changed["status"] == "queued":
            await on_job_enqueued(session, domain="polling_identity", job_id=job_id,
                dispatch_generation=int(changed["dispatch_generation"]), ac_no=changed.get("ac_no"))
        return changed

    async def complete(
        self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, result: dict[str, Any]
    ) -> bool:
        res = await session.execute(
            update(J)
            .where(
                J.c.job_id == job_id,
                J.c.lease_id == lease_id,
                J.c.fencing_token == fencing_token,
                J.c.status == "running",
            )
            .values(
                status="completed",
                progress=100,
                phase="Completed",
                result=result,
                lease_id=None,
                lease_expires_at=None,
                finished_at=text("now()"),
            )
        )
        if res.rowcount == 1:
            await on_terminal(
                "polling_identity",
                job_id=job_id,
                event_type="job.completed",
                ac_no=None,
                payload={"progress": 100},
            )
        return res.rowcount == 1

    async def fail_or_retry(
        self,
        session,
        *,
        job_id: UUID,
        lease_id: UUID,
        fencing_token: int,
        error: str,
        retryable: bool = True,
    ) -> str:
        cur = await one(
            session,
            """
            SELECT attempt, max_attempts FROM public.polling_identity_jobs
            WHERE job_id=:jid AND lease_id=:lid AND fencing_token=:ft AND status='running' FOR UPDATE
            """,
            jid=job_id,
            lid=lease_id,
            ft=fencing_token,
        )
        if not cur:
            return "stale"
        err_short = str(error)[:2000]
        if retryable and int(cur["attempt"]) < int(cur["max_attempts"]):
            backoff_sec = min(300, 5 * (2 ** (int(cur["attempt"]) - 1)))
            updated = await one(
                session,
                """
                UPDATE public.polling_identity_jobs j
                SET status = 'queued',
                    dispatch_generation = j.dispatch_generation + 1,
                    next_run_at = now() + make_interval(secs => :backoff),
                    lease_id = NULL,
                    lease_expires_at = NULL,
                    phase = :phase,
                    error = :err
                WHERE job_id = :jid AND lease_id = :lid AND fencing_token = :ft
                RETURNING j.dispatch_generation, j.ac_no
                """,
                backoff=backoff_sec,
                phase=f"Retry scheduled in {backoff_sec}s",
                err=err_short,
                jid=job_id,
                lid=lease_id,
                ft=fencing_token,
            )
            if updated:
                await on_job_enqueued(
                    session,
                    domain="polling_identity",
                    job_id=job_id,
                    dispatch_generation=int(updated["dispatch_generation"]),
                    ac_no=int(updated["ac_no"]) if updated.get("ac_no") is not None else None,
                )
            return "requeued"
        terminal_phase = "Failed (retries exhausted)" if retryable else "Failed (non-retryable)"
        await session.execute(
            update(J)
            .where(J.c.job_id == job_id, J.c.lease_id == lease_id, J.c.fencing_token == fencing_token)
            .values(
                status="failed",
                lease_id=None,
                lease_expires_at=None,
                phase=terminal_phase,
                error=err_short,
                finished_at=text("now()"),
            )
        )
        await on_terminal(
            "polling_identity",
            job_id=job_id,
            event_type="job.failed",
            ac_no=None,
            payload={"error": err_short},
        )
        return "failed"

    async def mark_cancelled(
        self, session, *, job_id: UUID, lease_id: UUID, fencing_token: int, reason: str
    ) -> bool:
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
        if res.rowcount == 1:
            await on_terminal(
                "polling_identity",
                job_id=job_id,
                event_type="job.cancelled",
                ac_no=None,
                payload={"reason": reason[:500]},
            )
        return res.rowcount == 1


_queue: PostgresIdentityQueue | None = None


def get_identity_queue() -> PostgresIdentityQueue:
    global _queue
    if _queue is None:
        _queue = PostgresIdentityQueue()
    return _queue
