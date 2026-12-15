"""Root Admin GIS boundary HTTP routes (write-enabled Workstream A)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..schemas.geography import (
    BoundaryBulkDeleteIn,
    BoundaryCreateIn,
    BoundaryImportIn,
    BoundaryMergeIn,
    BoundaryRollbackIn,
    BoundarySnapIn,
    BoundarySplitIn,
    BoundaryUpdateIn,
    BoundaryValidateIn,
)
from ..services import gis as gis_service
from ..services.gis import GisConflictError, GisValidationError

router = APIRouter()


def _http_from_gis(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, GisConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, GisValidationError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail=str(exc))
    raise exc


@router.get("/boundaries")
async def list_boundaries(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    ac_no: int | None = Query(default=None),
    district_code: int | None = Query(default=None),
    linked: bool | None = Query(default=None),
    is_active: Literal["all", "true", "false"] = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await gis_service.list_boundaries(
        session,
        q=q,
        ac_no=ac_no,
        district_code=district_code,
        linked=linked,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )


@router.post("/boundaries/bulk-delete")
async def bulk_delete_boundaries(
    payload: BoundaryBulkDeleteIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await gis_service.bulk_delete_boundaries(
            session,
            acting_root_admin=root_admin,
            boundaries=[item.model_dump() for item in payload.boundaries],
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_from_gis(exc) from exc


@router.get("/boundaries/editor-catalogs")
async def boundary_editor_catalogs(
    ac_no: int = Query(gt=0),
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await gis_service.editor_catalogs(session, ac_no)


@router.get("/boundaries/{objectid}")
async def get_boundary(
    objectid: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    include_geojson: Literal["none", "preview", "full"] = Query(default="preview"),
) -> dict[str, Any]:
    detail = await gis_service.get_boundary(session, objectid, include_geojson=include_geojson)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Boundary objectid={objectid} was not found.")
    return detail


@router.post("/boundaries/validate")
async def validate_boundary_geometry(
    payload: BoundaryValidateIn,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await gis_service.validate_geometry(session, geometry=payload.geometry)


@router.post("/boundaries", status_code=201)
async def create_boundary(
    payload: BoundaryCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await gis_service.create_boundary(
            session,
            acting_root_admin=root_admin,
            name=payload.name,
            ac_no=payload.ac_no,
            geometry=payload.geometry,
            district_code=payload.district_code,
            village_id=payload.village_id,
            vil_lgd=payload.vil_lgd,
            alternate_name=payload.alternate_name,
            source_properties=payload.source_properties,
            reason=payload.reason,
            is_active=payload.is_active,
        )
    except Exception as exc:  # noqa: BLE001 — mapped below
        raise _http_from_gis(exc) from exc


@router.patch("/boundaries/{objectid}")
async def patch_boundary(
    objectid: int,
    payload: BoundaryUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await gis_service.update_boundary(
            session,
            acting_root_admin=root_admin,
            objectid=objectid,
            expected_version_no=payload.expected_version_no,
            ac_no=payload.ac_no,
            geometry=payload.geometry,
            name=payload.name,
            alternate_name=payload.alternate_name,
            village_id=payload.village_id,
            clear_village_id=payload.clear_village_id,
            vil_lgd=payload.vil_lgd,
            clear_vil_lgd=payload.clear_vil_lgd,
            source_properties=payload.source_properties,
            reason=payload.reason,
            is_active=payload.is_active,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_from_gis(exc) from exc


@router.delete("/boundaries/{objectid}")
async def delete_boundary(
    objectid: int,
    expected_version_no: int = Query(ge=0),
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await gis_service.delete_boundary(
            session,
            acting_root_admin=root_admin,
            objectid=objectid,
            expected_version_no=expected_version_no,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_from_gis(exc) from exc


@router.get("/boundaries/{objectid}/versions")
async def list_boundary_versions(
    objectid: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    try:
        return await gis_service.list_versions(
            session, objectid, page=page, page_size=page_size
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_from_gis(exc) from exc


@router.get("/boundaries/{objectid}/versions/{version_no}")
async def get_boundary_version(
    objectid: int,
    version_no: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    include_geojson: bool = Query(default=True),
) -> dict[str, Any]:
    detail = await gis_service.get_version(
        session, objectid, version_no, include_geojson=include_geojson
    )
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=f"Version version_no={version_no} for objectid={objectid} was not found.",
        )
    return detail


async def _rollback_impl(
    *,
    objectid: int,
    payload: BoundaryRollbackIn,
    root_admin: dict[str, Any],
    session: AsyncSession,
) -> dict[str, Any]:
    try:
        return await gis_service.rollback_boundary(
            session,
            acting_root_admin=root_admin,
            objectid=objectid,
            target_version_no=payload.target_version_no,
            expected_version_no=payload.expected_version_no,
            reason=payload.reason,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_from_gis(exc) from exc


@router.post("/boundaries/{objectid}/rollback")
async def rollback_boundary(
    objectid: int,
    payload: BoundaryRollbackIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await _rollback_impl(
        objectid=objectid, payload=payload, root_admin=root_admin, session=session
    )


@router.post("/boundaries/{objectid}/versions/{version_no}/rollback")
async def rollback_boundary_version_path(
    objectid: int,
    version_no: int,
    payload: BoundaryRollbackIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Compatibility path used by ops-contract probes (target version in URL)."""
    merged = BoundaryRollbackIn(
        target_version_no=version_no,
        expected_version_no=payload.expected_version_no,
        reason=payload.reason,
    )
    return await _rollback_impl(
        objectid=objectid, payload=merged, root_admin=root_admin, session=session
    )


@router.get("/boundaries/{objectid}/export")
async def export_boundary(
    objectid: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await gis_service.export_boundary_geojson(session, objectid)
    except Exception as exc:  # noqa: BLE001
        raise _http_from_gis(exc) from exc


@router.post("/boundaries/import")
async def import_boundaries(
    payload: BoundaryImportIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await gis_service.import_geojson(
            session,
            acting_root_admin=root_admin,
            geojson=payload.geojson,
            reason=payload.reason,
            default_ac_no=payload.default_ac_no,
            default_district_code=payload.default_district_code,
            apply=payload.apply,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_from_gis(exc) from exc


@router.post("/boundaries/{objectid}/snap")
async def snap_boundary(
    objectid: int,
    payload: BoundarySnapIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await gis_service.snap_boundary(
            session,
            acting_root_admin=root_admin,
            objectid=objectid,
            expected_version_no=payload.expected_version_no,
            tolerance_deg=payload.tolerance_deg,
            reference_objectid=payload.reference_objectid,
            reason=payload.reason,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_from_gis(exc) from exc


@router.post("/boundaries/{objectid}/split")
async def split_boundary(
    objectid: int,
    payload: BoundarySplitIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await gis_service.split_boundary(
            session,
            acting_root_admin=root_admin,
            objectid=objectid,
            expected_version_no=payload.expected_version_no,
            blade=payload.blade,
            reason=payload.reason,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_from_gis(exc) from exc


@router.post("/boundaries/merge")
async def merge_boundaries(
    payload: BoundaryMergeIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await gis_service.merge_boundaries(
            session,
            acting_root_admin=root_admin,
            target_objectid=payload.target_objectid,
            source_objectid=payload.source_objectid,
            expected_version_no=payload.expected_version_no,
            reason=payload.reason,
            retire_source=payload.retire_source,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http_from_gis(exc) from exc
