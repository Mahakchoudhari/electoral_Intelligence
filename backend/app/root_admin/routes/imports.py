"""Root Admin import/staging HTTP routes — staging + commit lifecycle."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..schemas.imports import ImportBatchCommitIn, ImportBatchCreateIn
from ..services import imports as imports_service
from ..services.imports import (
    GEOJSON_DISABLED_REASON,
    REFRESH_DISABLED_REASON,
)

router = APIRouter()


@router.get("/import-batches")
async def list_import_batches(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    election_id: int | None = Query(default=None, ge=1),
    status: str | None = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await imports_service.list_import_batches(
        session,
        q=q,
        election_id=election_id,
        status=status,
        page=page,
        page_size=page_size,
    )


@router.get("/import-batches/filter-options")
async def list_import_filter_options(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await imports_service.list_import_filter_options(session)


@router.get("/import-batches/export")
async def export_import_batches(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    election_id: int | None = Query(default=None, ge=1),
    status: str | None = Query(default=None, max_length=40),
    max_rows: int = Query(default=5000, ge=1, le=5000),
) -> dict[str, Any]:
    return await imports_service.export_import_batches(
        session,
        q=q,
        election_id=election_id,
        status=status,
        max_rows=max_rows,
    )


@router.post("/import-batches")
async def create_import_batch(
    body: ImportBatchCreateIn,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await imports_service.create_import_batch(
            session,
            acting_root_admin=actor,
            election_id=body.election_id,
            source_file=body.source_file,
            rows=[row.model_dump() for row in body.rows],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/import-batches/{batch_id}")
async def get_import_batch(
    batch_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await imports_service.get_import_batch(session, batch_id)
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=f"Import batch batch_id={batch_id} was not found.",
        )
    return detail


@router.get("/import-batches/{batch_id}/staging")
async def list_staging_rows(
    batch_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    ac_no: str | None = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    try:
        return await imports_service.list_staging_rows(
            session,
            batch_id,
            q=q,
            ac_no=ac_no,
            page=page,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/import-batches/{batch_id}/staging/export")
async def export_staging_rows(
    batch_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    max_rows: int = Query(default=5000, ge=1, le=5000),
) -> dict[str, Any]:
    try:
        return await imports_service.export_staging_rows(
            session, batch_id, max_rows=max_rows
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/import-batches/{batch_id}/validate")
async def validate_import_batch(
    batch_id: int,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await imports_service.validate_import_batch(
            session,
            batch_id,
            acting_root_admin=actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/import-batches/{batch_id}/abort")
async def abort_import_batch(
    batch_id: int,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    delete_staging: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        return await imports_service.abort_import_batch(
            session,
            batch_id,
            acting_root_admin=actor,
            delete_staging=delete_staging,
        )
    except ValueError as exc:
        detail = str(exc)
        status = 404 if "was not found" in detail else 400
        raise HTTPException(status_code=status, detail=detail) from exc


@router.post("/import-batches/{batch_id}/commit")
async def commit_import_batch(
    batch_id: int,
    body: ImportBatchCommitIn,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await imports_service.commit_import_batch(
            session,
            batch_id,
            acting_root_admin=actor,
            reason=body.reason,
            confirm=body.confirm,
            notes=body.notes,
        )
    except ValueError as exc:
        detail = str(exc)
        status = 404 if "was not found" in detail else 400
        raise HTTPException(status_code=status, detail=detail) from exc


@router.post("/import-batches/{batch_id}/apply")
async def apply_import_batch(
    batch_id: int,
    body: ImportBatchCommitIn,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Alias for commit — same transactional promotion path."""
    return await commit_import_batch(
        batch_id=batch_id,
        body=body,
        actor=actor,
        session=session,
    )


@router.post("/import-batches/geojson", status_code=501)
async def geojson_import_disabled(
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=GEOJSON_DISABLED_REASON)


@router.post("/import-batches/refresh", status_code=501)
@router.post("/database/refresh", status_code=501)
async def production_refresh_disabled(
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=REFRESH_DISABLED_REASON)
