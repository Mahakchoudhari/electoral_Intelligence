"""In-process SSE fan-out from Redis pub/sub with bounded buffers."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .live_events import CHANNEL_SUFFIX
from .redis_client import get_redis, redis_key
from .settings import get_job_infra_settings

logger = logging.getLogger("electoral_intelligence.job_infra.sse")


@dataclass
class SseClient:
    queue: asyncio.Queue[dict[str, Any]]
    last_seq: dict[str, int] = field(default_factory=dict)
    ac_no: int | None = None
    domains: frozenset[str] = frozenset({"gis", "polling_identity"})


class JobEventHub:
    def __init__(self) -> None:
        self._clients: list[SseClient] = []
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        settings = get_job_infra_settings()
        if not settings.redis_enabled:
            return
        if self._task is not None:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._listen_loop(), name="job-event-hub")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._clients.clear()

    def register(
        self,
        *,
        ac_no: int | None = None,
        domains: frozenset[str] | None = None,
    ) -> SseClient:
        settings = get_job_infra_settings()
        client = SseClient(
            queue=asyncio.Queue(maxsize=settings.sse_buffer_max),
            ac_no=ac_no,
            domains=domains or frozenset({"gis", "polling_identity"}),
        )
        self._clients.append(client)
        return client

    def unregister(self, client: SseClient) -> None:
        with contextlib.suppress(ValueError):
            self._clients.remove(client)

    def _deliver(self, envelope: dict[str, Any]) -> None:
        domain = envelope.get("domain")
        ac = envelope.get("ac_no")
        job_id = envelope.get("job_id")
        seq = int(envelope.get("seq") or 0)
        for client in list(self._clients):
            if domain not in client.domains:
                continue
            if client.ac_no is not None and ac is not None and int(client.ac_no) != int(ac):
                continue
            prev = client.last_seq.get(job_id, 0)
            if seq and seq <= prev:
                continue
            if seq:
                client.last_seq[job_id] = seq
            try:
                client.queue.put_nowait(envelope)
            except asyncio.QueueFull:
                try:
                    client.queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                with contextlib.suppress(asyncio.QueueFull):
                    client.queue.put_nowait(envelope)

    async def _listen_loop(self) -> None:
        settings = get_job_infra_settings()
        client = await get_redis()
        if client is None:
            return
        channel = redis_key(settings, CHANNEL_SUFFIX)
        pubsub = client.pubsub()
        await pubsub.subscribe(channel)
        try:
            while not self._stop.is_set():
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if not message or message.get("type") != "message":
                    continue
                try:
                    envelope = json.loads(message["data"])
                except (TypeError, json.JSONDecodeError):
                    continue
                self._deliver(envelope)
        finally:
            with contextlib.suppress(Exception):
                await pubsub.unsubscribe(channel)
                await pubsub.aclose()


_hub: JobEventHub | None = None


def get_job_event_hub() -> JobEventHub:
    global _hub
    if _hub is None:
        _hub = JobEventHub()
    return _hub