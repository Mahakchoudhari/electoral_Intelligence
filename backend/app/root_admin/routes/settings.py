"""Root Admin settings routes — capabilities only; no secrets or demo controls."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..services import settings as settings_service

router = APIRouter()


@router.get("/settings/capabilities")
async def settings_capabilities(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await settings_service.get_settings_capabilities(session)


@router.get("/settings")
async def settings_overview(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Alias overview — capabilities + preference storage policy."""
    caps = await settings_service.get_settings_capabilities(session)
    return {
        **caps,
        "message": (
            "Server-side settings table is not used. "
            "Use browser-local preferences for UI defaults. "
            "Demo latency/reset/mock-audit controls have been removed."
        ),
    }


@router.post("/settings", status_code=501)
@router.put("/settings", status_code=501)
@router.patch("/settings", status_code=501)
async def settings_persist_disabled(
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(
        status_code=501,
        detail=(
            "Persisted server-side Root Admin settings are not enabled. "
            "Use browser-local preferences for UI defaults only."
        ),
    )


@router.post("/settings/demo/reset", status_code=501)
@router.post("/settings/reset-demo", status_code=501)
async def demo_reset_disabled(
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(
        status_code=501,
        detail="Demo data reset is not available in production Root Admin.",
    )
