"""BullMQ queue producers (official Python SDK) — payloads are references only."""
from __future__ import annotations

import logging
from typing import Any, Literal
from uuid import UUID

from .settings import JobInfraSettings, get_job_infra_settings

logger = logging.getLogger("electoral_intelligence.job_infra.bullmq")

JobDomain = Literal["gis", "polling_identity"]

_queues: dict[str, Any] = {}


def bullmq_job_id(job_id: UUID, dispatch_generation: int) -> str:
    return f"{job_id}:{int(dispatch_generation)}"


def queue_name_for_domain(settings: JobInfraSettings, domain: JobDomain) -> str:
    return settings.bullmq_gis_queue if domain == "gis" else settings.bullmq_identity_queue


async def _get_queue(settings: JobInfraSettings, domain: JobDomain):
    name = queue_name_for_domain(settings, domain)
    if name in _queues:
        return _queues[name]
    from bullmq import Queue

    opts = {"connection": settings.redis_url}
    if settings.redis_key_prefix:
        opts["prefix"] = settings.redis_key_prefix
    q = Queue(name, opts)
    _queues[name] = q
    return q


async def publish_dispatch(
    *,
    domain: JobDomain,
    job_id: UUID,
    dispatch_generation: int,
    priority: int = 100,
) -> None:
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        return
    queue = await _get_queue(settings, domain)
    job_name = "dispatch"
    data = {
        "domain": domain,
        "job_id": str(job_id),
        "dispatch_generation": int(dispatch_generation),
    }
    await queue.add(
        job_name,
        data,
        {
            "jobId": bullmq_job_id(job_id, dispatch_generation),
            "priority": max(1, min(1000, int(priority))),
            "removeOnComplete": {"count": 500},
            "removeOnFail": {"count": 1000},
        },
    )


async def close_bullmq_queues() -> None:
    for q in list(_queues.values()):
        try:
            await q.close()
        except Exception:
            logger.debug("bullmq queue close failed", exc_info=True)
    _queues.clear()