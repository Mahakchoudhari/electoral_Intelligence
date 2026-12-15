"""Root Admin data-quality HTTP routes — computed checks + persistent resolve."""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..schemas.data_quality import DataQualityResolveIn
from ..services import data_quality as dq_service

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
    include_resolved: bool = Query(default=False),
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
            include_resolved=include_resolved,
            page=page,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/data-quality/resolutions")
async def list_data_quality_resolutions(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    status: str | None = Query(default=None, max_length=40),
    issue_type: str | None = Query(default=None, max_length=120),
    entity_type: str | None = Query(default=None, max_length=80),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    try:
        return await dq_service.list_data_quality_resolutions(
            session,
            q=q,
            status=status,
            issue_type=issue_type,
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
    include_resolved: bool = Query(default=False),
    max_rows: int = Query(default=5000, ge=1, le=5000),
) -> dict[str, Any]:
    try:
        return await dq_service.export_data_quality_issues(
            session,
            q=q,
            severity=severity,
            check_id=check_id,
            entity_type=entity_type,
            include_resolved=include_resolved,
            max_rows=max_rows,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/data-quality/issues/{issue_id:path}/resolve")
async def resolve_data_quality_issue(
    issue_id: str,
    body: DataQualityResolveIn,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    decoded = unquote(issue_id)
    try:
        return await dq_service.resolve_data_quality_issue(
            session,
            acting_root_admin=actor,
            issue_id=decoded,
            status=body.status,
            reason=body.reason,
            confirm=body.confirm,
            resolution_note=body.resolution_note,
            issue_key=body.issue_key or decoded,
            issue_type=body.issue_type,
            entity_type=body.entity_type,
            entity_id=body.entity_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/data-quality/resolve")
async def resolve_data_quality_by_body(
    body: DataQualityResolveIn,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await dq_service.resolve_data_quality_issue(
            session,
            acting_root_admin=actor,
            issue_id=body.issue_key,
            status=body.status,
            reason=body.reason,
            confirm=body.confirm,
            resolution_note=body.resolution_note,
            issue_key=body.issue_key,
            issue_type=body.issue_type,
            entity_type=body.entity_type,
            entity_id=body.entity_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/data-quality/ac/{ac_no}/boundary-audit")
async def audit_ac_district_boundary(
    ac_no: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    include_geojson: bool = Query(default=False),
    threshold_pct: float = Query(default=dq_service.AC_DISTRICT_MISMATCH_MIN_PCT, ge=0.0, le=100.0),
) -> dict[str, Any]:
    result = await dq_service.audit_ac_district_boundary(
        session,
        ac_no,
        include_geojson=include_geojson,
        threshold_pct=threshold_pct,
    )
    if result is None:
        raise HTTPException(status_code=404, detail=f"Assembly constituency ac_no={ac_no} was not found.")
    return result
