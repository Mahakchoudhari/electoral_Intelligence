"""Root Admin dashboard HTTP routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..services import dashboard as dashboard_service

router = APIRouter()


@router.get("/dashboard/summary")
async def dashboard_summary(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await dashboard_service.dashboard_summary(session)
