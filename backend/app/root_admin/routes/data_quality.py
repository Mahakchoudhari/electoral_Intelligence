"""Root Admin data-quality HTTP routes — computed checks, no persistent resolve."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..services import data_quality as dq_service
from ..services.data_quality import RESOLVE_DISABLED_REASON

router = APIRouter()


@router.get("/data-quality/summary")
async def get_data_quality_summary(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await dq_service.get_data_quality_summary(session)


@router.get("/data-quality/issues")
async def list_data_quality_issues(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    severity: str | None = Query(default=None, max_length=20),
    check_id: str | None = Query(default=None, max_length=80),
    entity_type: str | None = Query(default=None, max_length=80),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    try:
        return await dq_service.list_data_quality_issues(
            session,
            q=q,
            severity=severity,
            check_id=check_id,
            entity_type=entity_type,
            page=page,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/data-quality/filter-options")
async def list_data_quality_filter_options(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await dq_service.list_data_quality_filter_options(session)


@router.get("/data-quality/export")
async def export_data_quality_issues(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    severity: str | None = Query(default=None, max_length=20),
    check_id: str | None = Query(default=None, max_length=80),
    entity_type: str | None = Query(default=None, max_length=80),
    max_rows: int = Query(default=5000, ge=1, le=5000),
) -> dict[str, Any]:
    try:
        return await dq_service.export_data_quality_issues(
            session,
            q=q,
            severity=severity,
            check_id=check_id,
            entity_type=entity_type,
            max_rows=max_rows,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/data-quality/issues/{issue_id}/resolve", status_code=501)
async def resolve_data_quality_issue_disabled(
    issue_id: str,
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=RESOLVE_DISABLED_REASON)


@router.post("/data-quality/resolve", status_code=501)
async def resolve_data_quality_bulk_disabled(
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=RESOLVE_DISABLED_REASON)
