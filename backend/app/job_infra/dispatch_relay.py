"""Outbox relay daemon — publishes pending rows to BullMQ (replay-safe)."""
from __future__ import annotations

import asyncio
import contextlib
import logging

import redis as sync_redis

from .adaptive_backoff import AdaptiveBackoff
from .bullmq_bridge import publish_dispatch
from .metrics import incr
from .outbox import fetch_pending_outbox_batch, mark_outbox_publish_failed, mark_outbox_published
from .redis_client import get_redis, redis_key
from .settings import get_job_infra_settings

logger = logging.getLogger("electoral_intelligence.job_infra.relay")

OUTBOX_WAKE_CHANNEL_SUFFIX = "outbox:wake"

_outbox_wake = asyncio.Event()
_wake_listener_task: asyncio.Task | None = None


def _publish_outbox_wake_redis() -> None:
    settings = get_job_infra_settings()
    if not settings.redis_enabled or not settings.redis_url:
        return
    try:
        channel = redis_key(settings, OUTBOX_WAKE_CHANNEL_SUFFIX)
        sync_redis.from_url(settings.redis_url, decode_responses=True).publish(channel, "1")
        incr("outbox_wake_redis_publish")
    except Exception as exc:
        logger.debug("outbox wake redis publish failed: %s", exc)


def notify_outbox_relay() -> None:
    """Wake relay after commit (local + Redis pub/sub for cross-process workers)."""
    _outbox_wake.set()
    incr("outbox_wake_signals")
    _publish_outbox_wake_redis()


async def _outbox_wake_redis_listener(stop_event: asyncio.Event) -> None:
    settings = get_job_infra_settings()
    client = await get_redis()
    if client is None:
        return
    channel = redis_key(settings, OUTBOX_WAKE_CHANNEL_SUFFIX)
    pubsub = client.pubsub()
    await pubsub.subscribe(channel)
    try:
        while not stop_event.is_set():
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if not message or message.get("type") != "message":
                continue
            _outbox_wake.set()
            incr("outbox_wake_redis_received")
    finally:
        with contextlib.suppress(Exception):
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()


async def relay_outbox_once(runtime) -> int:
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        return 0
    published = 0
    incr("outbox_relay_ticks")
    async with runtime.transaction() as session:
        batch = await fetch_pending_outbox_batch(session, limit=settings.outbox_batch_size)
        if not batch:
            return 0
        for row in batch:
            try:
                await publish_dispatch(
                    domain=row["domain"],
                    job_id=row["job_id"],
                    dispatch_generation=int(row["dispatch_generation"]),
                )
                await mark_outbox_published(session, outbox_id=row["outbox_id"])
                published += 1
                incr("outbox_published")
            except Exception as exc:
                await mark_outbox_publish_failed(session, outbox_id=row["outbox_id"], error=str(exc))
                logger.warning("outbox publish failed %s: %s", row["outbox_id"], exc)
    return published


async def _wait_relay_interval(stop_event: asyncio.Event, seconds: float) -> str:
    """Return 'stop', 'wake', or 'timeout'."""
    _outbox_wake.clear()
    wake_task = asyncio.create_task(_outbox_wake.wait(), name="outbox-wake")
    stop_task = asyncio.create_task(stop_event.wait(), name="outbox-stop")
    sleep_task = asyncio.create_task(asyncio.sleep(seconds), name="outbox-sleep")
    try:
        done, pending = await asyncio.wait(
            {wake_task, stop_task, sleep_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if stop_task in done:
            return "stop"
        if wake_task in done:
            incr("outbox_wake_handled")
            return "wake"
        return "timeout"
    finally:
        for t in pending:
            t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*pending, return_exceptions=True)


async def outbox_relay_daemon(runtime, *, stop_event: asyncio.Event) -> None:
    global _wake_listener_task
    settings = get_job_infra_settings()
    if settings.redis_enabled and _wake_listener_task is None:
        _wake_listener_task = asyncio.create_task(
            _outbox_wake_redis_listener(stop_event),
            name="outbox-wake-redis-listener",
        )
    backoff = AdaptiveBackoff(settings.outbox_poll_seconds, settings.outbox_poll_max_seconds)
    while not stop_event.is_set():
        sleep_for = backoff.min_seconds
        try:
            count = await relay_outbox_once(runtime)
            if count:
                logger.info("outbox relay published %s message(s)", count)
                sleep_for = backoff.on_work()
            else:
                sleep_for = backoff.on_idle()
        except Exception:
            logger.exception("outbox relay tick failed")
            sleep_for = backoff.on_idle()
        reason = await _wait_relay_interval(stop_event, sleep_for)
        if reason == "stop":
            break
        if reason == "wake":
            backoff.reset()