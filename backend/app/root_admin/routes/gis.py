"""Root Admin GIS boundary HTTP routes (read-only until approved workflow)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..services import gis as gis_service

router = APIRouter()


@router.get("/boundaries")
async def list_boundaries(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    ac_no: int | None = Query(default=None),
    district_code: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await gis_service.list_boundaries(
        session, q=q, ac_no=ac_no, district_code=district_code, page=page, page_size=page_size
    )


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


@router.post("/boundaries", status_code=501)
async def create_boundary_not_supported(
    _: dict[str, Any] = Depends(require_root_admin),
) -> None:
    raise HTTPException(status_code=501, detail="GIS boundary create is disabled in Phase 1 (read-only).")


@router.patch("/boundaries/{objectid}", status_code=501)
async def patch_boundary_not_supported(
    objectid: int,
    _: dict[str, Any] = Depends(require_root_admin),
) -> None:
    raise HTTPException(
        status_code=501,
        detail=f"GIS boundary update for objectid={objectid} is disabled in Phase 1 (read-only).",
    )
