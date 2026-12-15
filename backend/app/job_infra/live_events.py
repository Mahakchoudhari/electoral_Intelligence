"""Redis-backed live job events and throttled durable progress checkpoints."""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from .redis_client import get_redis, redis_key
from .settings import get_job_infra_settings

logger = logging.getLogger("electoral_intelligence.job_infra.live_events")

JobDomain = Literal["gis", "polling_identity"]
CHANNEL_SUFFIX = "job-events"

EVENT_TYPES = frozenset(
    {
        "job.queued",
        "job.started",
        "job.progress",
        "job.phase",
        "job.completed",
        "job.failed",
        "job.cancelled",
        "proposals.batch",
        "worker.status",
    }
)


@dataclass
class ProgressThrottle:
    pg_interval: float
    _last_pg_write: float = field(default=0.0)

    def should_persist_pg(self, *, force: bool = False) -> bool:
        if force:
            self._last_pg_write = time.monotonic()
            return True
        now = time.monotonic()
        if now - self._last_pg_write >= self.pg_interval:
            self._last_pg_write = now
            return True
        return False


def _channel() -> str:
    settings = get_job_infra_settings()
    return redis_key(settings, CHANNEL_SUFFIX)


async def publish_job_event(
    *,
    domain: JobDomain,
    job_id: UUID,
    event_type: str,
    seq: int,
    payload: dict[str, Any],
    ac_no: int | None = None,
) -> None:
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unsupported event type {event_type}")
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        return
    client = await get_redis()
    if client is None:
        return
    envelope = {
        "type": event_type,
        "domain": domain,
        "job_id": str(job_id),
        "seq": int(seq),
        "ts": time.time(),
        "ac_no": ac_no,
        "payload": payload,
    }
    key = redis_key(settings, "job", domain, str(job_id))
    try:
        pipe = client.pipeline()
        pipe.hset(
            key,
            mapping={
                "last_type": event_type,
                "last_seq": str(seq),
                "updated_at": str(envelope["ts"]),
            },
        )
        pipe.expire(key, 86400)
        pipe.publish(_channel(), json.dumps(envelope, separators=(",", ":"), default=str))
        await pipe.execute()
    except Exception:
        logger.warning("live event publish failed for %s", job_id, exc_info=True)