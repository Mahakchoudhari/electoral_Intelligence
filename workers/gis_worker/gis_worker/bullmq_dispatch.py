"""BullMQ workers that trigger PostgreSQL claim-by-ID (authoritative leases)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import UUID

from sqlalchemy import text

from app.job_infra.bullmq_bridge import close_bullmq_queues, queue_name_for_domain
from app.job_infra.settings import get_job_infra_settings
from app.root_admin.services.gis_integrity.queue import get_queue_adapter
from app.root_admin.services.polling_identity.queue import get_identity_queue

logger = logging.getLogger("gis_worker.bullmq")


async def process_dispatch(job: Any, _token: str) -> None:
    """BullMQ processor — claim in PostgreSQL, then run via orchestrator dispatch."""
    data = job.data or {}
    domain = data.get("domain")
    job_id = UUID(str(data["job_id"]))
    generation = int(data.get("dispatch_generation") or 1)
    orchestrator = getattr(process_dispatch, "_orchestrator", None)
    runtime = getattr(process_dispatch, "_runtime", None)
    if orchestrator is None or runtime is None:
        raise RuntimeError("bullmq processor not bound to orchestrator")

    queue = get_queue_adapter() if domain == "gis" else get_identity_queue()
    worker_id = orchestrator.config.worker_id
    lease_seconds = orchestrator.config.lease_seconds

    async with orchestrator.db_sem, runtime.transaction() as session:
        if not await session.scalar(text("SELECT to_regclass('public.job_dispatch_outbox') IS NOT NULL")):
            claimed = await queue.claim_by_id(
                session,
                job_id=job_id,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
                dispatch_generation=None,
            )
        else:
            claimed = await queue.claim_by_id(
                session,
                job_id=job_id,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
                dispatch_generation=generation,
            )
    if not claimed:
        logger.info("skip stale bullmq dispatch domain=%s job=%s gen=%s", domain, job_id, generation)
        return
    await orchestrator.dispatch_job(domain, claimed)


_workers: list[Any] = []


async def start_bullmq_workers(orchestrator, runtime) -> None:
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        return
    from bullmq import Worker

    process_dispatch._orchestrator = orchestrator  # type: ignore[attr-defined]
    process_dispatch._runtime = runtime  # type: ignore[attr-defined]

    opts = {"connection": settings.redis_url, "concurrency": orchestrator.config.job_concurrency}
    if settings.redis_key_prefix:
        opts["prefix"] = settings.redis_key_prefix

    for domain in ("gis", "polling_identity"):
        name = queue_name_for_domain(settings, domain)  # type: ignore[arg-type]
        worker = Worker(name, process_dispatch, opts)
        _workers.append(worker)
        logger.info("BullMQ worker listening queue=%s", name)


async def stop_bullmq_workers() -> None:
    for worker in _workers:
        try:
            await worker.close()
        except Exception:
            logger.debug("bullmq worker close failed", exc_info=True)
    _workers.clear()
    await close_bullmq_queues()