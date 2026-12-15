"""Bounded asyncio Redis connection pool with health check and graceful close."""
from __future__ import annotations

import logging
from typing import Any

import redis.asyncio as aioredis

from .settings import JobInfraSettings, get_job_infra_settings

logger = logging.getLogger("electoral_intelligence.job_infra.redis")

_pool: aioredis.Redis | None = None


def redis_key(settings: JobInfraSettings, *parts: str) -> str:
    return ":".join((settings.redis_key_prefix, *parts))


async def get_redis() -> aioredis.Redis | None:
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        return None
    global _pool
    if _pool is None:
        _pool = aioredis.from_url(
            settings.redis_url,
            max_connections=settings.redis_max_connections,
            decode_responses=True,
            health_check_interval=30,
        )
    return _pool


async def redis_ping() -> dict[str, Any]:
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        return {"enabled": False, "ok": None, "backend": settings.queue_backend}
    try:
        client = await get_redis()
        assert client is not None
        pong = await client.ping()
        return {"enabled": True, "ok": bool(pong), "backend": settings.queue_backend}
    except Exception as exc:
        logger.warning("Redis ping failed: %s", exc)
        return {"enabled": True, "ok": False, "error": str(exc), "backend": settings.queue_backend}


async def close_redis() -> None:
    global _pool
    if _pool is not None:
        await _pool.aclose()
        _pool = None