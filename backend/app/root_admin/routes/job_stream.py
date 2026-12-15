"""SSE job event stream for Root Admin (GIS Integrity + Polling Identity)."""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from ..dependencies import require_root_admin
from ...job_infra.metrics import metrics_enabled, snapshot
from ...job_infra.settings import get_job_infra_settings
from ...job_infra.sse_hub import get_job_event_hub

router = APIRouter(prefix="/job-stream", tags=["Job Stream"])


async def _event_generator(client) -> AsyncIterator[bytes]:
    yield b": connected\n\n"
    while True:
        try:
            envelope = await asyncio.wait_for(client.queue.get(), timeout=25.0)
        except asyncio.TimeoutError:
            yield b": keepalive\n\n"
            continue
        payload = json.dumps(envelope, default=str)
        ev_type = envelope.get("type", "message")
        yield f"event: {ev_type}\ndata: {payload}\n\n".encode()


@router.get("")
async def stream_jobs(
    request: Request,
    ac_no: int | None = Query(default=None, gt=0),
    domains: str | None = Query(default=None, description="Comma-separated: gis,polling_identity"),
    actor=Depends(require_root_admin),
) -> StreamingResponse:
    settings = get_job_infra_settings()
    if not settings.redis_enabled:
        raise HTTPException(503, "Job event stream requires GIS_QUEUE_BACKEND=redis and REDIS_URL")
    allowed = frozenset({"gis", "polling_identity"})
    if domains:
        picked = frozenset(d.strip() for d in domains.split(",") if d.strip())
        if not picked or not picked.issubset(allowed):
            raise HTTPException(400, "domains must be a subset of gis,polling_identity")
        domain_filter = picked
    else:
        domain_filter = allowed

    hub = get_job_event_hub()
    await hub.start()
    client = hub.register(ac_no=ac_no, domains=domain_filter)

    async def wrapped() -> AsyncIterator[bytes]:
        try:
            async for chunk in _event_generator(client):
                if await request.is_disconnected():
                    break
                yield chunk
        finally:
            hub.unregister(client)

    return StreamingResponse(
        wrapped(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/health")
async def stream_health(actor=Depends(require_root_admin)) -> dict[str, Any]:
    settings = get_job_infra_settings()
    return {
        "redis_enabled": settings.redis_enabled,
        "queue_backend": settings.queue_backend,
        "metrics_enabled": metrics_enabled(),
    }


@router.get("/metrics")
async def stream_metrics(actor=Depends(require_root_admin)) -> dict[str, Any]:
    if not metrics_enabled():
        raise HTTPException(503, "Set JOB_INFRA_METRICS=1 to collect local benchmark counters")
    return {"counters": snapshot()}