"""Root Admin audit logs HTTP routes — read-only, immutable."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..services import audit as audit_service
from ..services.audit import MUTATIONS_DISABLED_REASON

router = APIRouter()


@router.get("/audit-logs")
async def list_audit_logs(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    acting_username: str | None = Query(default=None, max_length=100),
    action: str | None = Query(default=None, max_length=100),
    outcome: str | None = Query(default=None, max_length=20),
    entity_type: str | None = Query(default=None, max_length=100),
    entity_id: str | None = Query(default=None, max_length=120),
    target_user_pid: int | None = Query(default=None, ge=1),
    created_from: str | None = Query(default=None, max_length=64),
    created_to: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    try:
        return await audit_service.list_audit_logs(
            session,
            q=q,
            acting_username=acting_username,
            action=action,
            outcome=outcome,
            entity_type=entity_type,
            entity_id=entity_id,
            target_user_pid=target_user_pid,
            created_from=created_from,
            created_to=created_to,
            page=page,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/audit-logs/filter-options")
async def list_audit_filter_options(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await audit_service.list_audit_filter_options(session)


@router.get("/audit-logs/export")
async def export_audit_logs(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    acting_username: str | None = Query(default=None, max_length=100),
    action: str | None = Query(default=None, max_length=100),
    outcome: str | None = Query(default=None, max_length=20),
    entity_type: str | None = Query(default=None, max_length=100),
    entity_id: str | None = Query(default=None, max_length=120),
    target_user_pid: int | None = Query(default=None, ge=1),
    created_from: str | None = Query(default=None, max_length=64),
    created_to: str | None = Query(default=None, max_length=64),
    max_rows: int = Query(default=5000, ge=1, le=5000),
) -> dict[str, Any]:
    try:
        return await audit_service.export_audit_logs(
            session,
            q=q,
            acting_username=acting_username,
            action=action,
            outcome=outcome,
            entity_type=entity_type,
            entity_id=entity_id,
            target_user_pid=target_user_pid,
            created_from=created_from,
            created_to=created_to,
            max_rows=max_rows,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/audit-logs/{audit_id}")
async def get_audit_log(
    audit_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await audit_service.get_audit_log(session, audit_id)
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=f"Audit log audit_id={audit_id} was not found.",
        )
    return detail


@router.post("/audit-logs", status_code=501)
async def create_audit_log_disabled(
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=MUTATIONS_DISABLED_REASON)


@router.patch("/audit-logs/{audit_id}", status_code=501)
async def update_audit_log_disabled(
    audit_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=MUTATIONS_DISABLED_REASON)


@router.delete("/audit-logs/{audit_id}", status_code=501)
async def delete_audit_log_disabled(
    audit_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=MUTATIONS_DISABLED_REASON)
