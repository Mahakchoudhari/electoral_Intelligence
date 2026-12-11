"""Root Admin historical booth results HTTP routes — read + controlled corrections."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..schemas import BoothResultCorrectionIn
from ..services import results as results_service
from ..services.results import (
    CORRECTABLE_FIELDS,
    CREATE_DISABLED_REASON,
    DELETE_DISABLED_REASON,
)

router = APIRouter()


@router.get("/booth-results")
async def list_booth_results(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    election_id: int | None = Query(default=None, ge=1),
    ac_no: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await results_service.list_booth_results(
        session,
        q=q,
        election_id=election_id,
        ac_no=ac_no,
        page=page,
        page_size=page_size,
    )


@router.get("/booth-results/filter-options")
async def list_result_filter_options(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await results_service.list_result_filter_options(session)


@router.get("/booth-results/export")
async def export_booth_results(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    election_id: int | None = Query(default=None, ge=1),
    ac_no: int | None = Query(default=None, ge=1),
    max_rows: int = Query(default=5000, ge=1, le=5000),
) -> dict[str, Any]:
    return await results_service.export_booth_results(
        session,
        q=q,
        election_id=election_id,
        ac_no=ac_no,
        max_rows=max_rows,
    )


@router.get("/booth-results/{booth_id}/corrections")
async def list_booth_result_corrections(
    booth_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    try:
        return await results_service.list_booth_result_corrections(
            session,
            booth_id,
            page=page,
            page_size=page_size,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/booth-results/{booth_id}")
async def get_booth_result(
    booth_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await results_service.get_booth_result(session, booth_id)
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=f"Booth result booth_id={booth_id} was not found.",
        )
    return detail


@router.post("/booth-results", status_code=501)
async def create_booth_result_disabled(
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=CREATE_DISABLED_REASON)


@router.patch("/booth-results/{booth_id}")
async def correct_booth_result(
    booth_id: int,
    payload: BoothResultCorrectionIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    changes: dict[str, int | None] = {}
    for field in CORRECTABLE_FIELDS:
        value = getattr(payload, field, None)
        if value is not None:
            changes[field] = value
    try:
        return await results_service.correct_booth_result(
            session,
            acting_root_admin=root_admin,
            booth_id=booth_id,
            reason=payload.reason,
            changes=changes,
            expected=payload.expected,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/booth-results/{booth_id}", status_code=501)
async def delete_booth_result_disabled(
    booth_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=DELETE_DISABLED_REASON)
