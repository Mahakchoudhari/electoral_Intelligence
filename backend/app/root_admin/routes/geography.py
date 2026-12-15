"""Root Admin districts, constituencies, villages HTTP routes."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..schemas import (
    ConstituencyCreateIn,
    ConstituencyUpdateIn,
    DistrictCreateIn,
    DistrictUpdateIn,
    VillageCreateIn,
    VillageUpdateIn,
)
from ..services import geography as geography_service
from ..schemas.geography import VillageBulkDeleteIn

router = APIRouter()


@router.get("/districts")
async def list_districts(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    state_code: str | None = Query(default=None, max_length=32),
    is_active: Literal["all", "true", "false"] = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await geography_service.list_districts(
        session, q=q, state_code=state_code, is_active=is_active, page=page, page_size=page_size
    )


@router.get("/districts/options")
async def district_options(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    active_only: bool = Query(default=True),
) -> dict[str, Any]:
    return await geography_service.district_options(session, active_only=active_only)


@router.get("/districts/{district_code}")
async def get_district(
    district_code: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    include_geojson: Literal["none", "full"] = Query(default="none"),
) -> dict[str, Any]:
    detail = await geography_service.get_district(
        session, district_code, include_geojson=include_geojson
    )
    if detail is None:
        raise HTTPException(status_code=404, detail=f"District district_code={district_code} was not found.")
    return detail


@router.post("/districts", status_code=201)
async def create_district(
    payload: DistrictCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await geography_service.create_district(
            session,
            acting_root_admin=root_admin,
            district_code=payload.district_code,
            name=payload.name,
            gis_boundary=payload.gis_boundary,
            district_lgd=payload.district_lgd,
            state_code=payload.state_code,
            state_name=payload.state_name,
            source_properties=payload.source_properties,
            is_active=payload.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/districts/{district_code}")
async def patch_district(
    district_code: int,
    payload: DistrictUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await geography_service.update_district(
            session,
            acting_root_admin=root_admin,
            district_code=district_code,
            name=payload.name,
            district_lgd=payload.district_lgd,
            state_code=payload.state_code,
            state_name=payload.state_name,
            clear_district_lgd=payload.clear_district_lgd,
            gis_boundary=payload.gis_boundary,
            reason=payload.reason,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        status = 422 if payload.gis_boundary is not None else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.get("/constituencies")
async def list_constituencies(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    district_code: int | None = Query(default=None),
    is_active: Literal["all", "true", "false"] = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await geography_service.list_constituencies(
        session,
        q=q,
        district_code=district_code,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )


@router.get("/constituencies/options")
async def constituency_options(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    district_code: int | None = Query(default=None),
    active_only: bool = Query(default=True),
) -> dict[str, Any]:
    return await geography_service.constituency_options(
        session, district_code=district_code, active_only=active_only
    )


@router.get("/constituencies/{ac_no}")
async def get_constituency(
    ac_no: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    include_geojson: Literal["none", "full"] = Query(default="none"),
) -> dict[str, Any]:
    detail = await geography_service.get_constituency(
        session, ac_no, include_geojson=include_geojson
    )
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Constituency ac_no={ac_no} was not found.")
    return detail


@router.post("/constituencies", status_code=201)
async def create_constituency(
    payload: ConstituencyCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await geography_service.create_constituency(
            session,
            acting_root_admin=root_admin,
            ac_no=payload.ac_no,
            name=payload.name,
            district_code=payload.district_code,
            geojson_name=payload.geojson_name,
            lat=payload.lat,
            lng=payload.lng,
            is_active=payload.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.patch("/constituencies/{ac_no}")
async def patch_constituency(
    ac_no: int,
    payload: ConstituencyUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await geography_service.update_constituency(
            session,
            acting_root_admin=root_admin,
            ac_no=ac_no,
            name=payload.name,
            district_code=payload.district_code,
            set_district=payload.set_district or payload.district_code is not None,
            geojson_name=payload.geojson_name,
            lat=payload.lat,
            lng=payload.lng,
            clear_location=payload.clear_location,
            gis_boundary=payload.gis_boundary,
            clear_gis_boundary=payload.clear_gis_boundary,
            reason=payload.reason,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        geometry_touch = payload.gis_boundary is not None or payload.clear_gis_boundary
        status = 422 if geometry_touch else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.get("/villages")
async def list_villages(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    ac_no: int | None = Query(default=None),
    district_code: int | None = Query(default=None),
    is_active: Literal["all", "true", "false"] = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    try:
        return await geography_service.list_villages(
            session,
            q=q,
            ac_no=ac_no,
            district_code=district_code,
            is_active=is_active,
            page=page,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/villages/{village_id}")
async def get_village(
    village_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await geography_service.get_village(session, village_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Village village_id={village_id} was not found.")
    return detail


@router.post("/villages", status_code=201)
async def create_village(
    payload: VillageCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await geography_service.create_village(
            session,
            acting_root_admin=root_admin,
            name=payload.name,
            ac_no=payload.ac_no,
            village_code=payload.village_code,
            sentiment=payload.sentiment,
            locality_type=payload.locality_type,
            is_active=payload.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/villages/{village_id}")
async def delete_village(
    village_id: int,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await geography_service.delete_village(
            session, acting_root_admin=root_admin, village_id=village_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except geography_service.LocalityInUseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/villages/bulk-delete")
async def bulk_delete_villages(
    payload: VillageBulkDeleteIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await geography_service.bulk_delete_villages(
            session, acting_root_admin=root_admin, village_ids=payload.village_ids,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except geography_service.LocalityInUseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/villages/{village_id}/geometry")
async def get_village_geometry(
    village_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    result = await geography_service.get_village_geometry(session, village_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Locality was not found.")
    return result


@router.patch("/villages/{village_id}")
async def patch_village(
    village_id: int,
    payload: VillageUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await geography_service.update_village(
            session,
            acting_root_admin=root_admin,
            village_id=village_id,
            ac_no=payload.ac_no,
            reason=payload.reason,
            name=payload.name,
            village_code=payload.village_code,
            sentiment=payload.sentiment,
            locality_type=payload.locality_type,
            clear_village_code=payload.clear_village_code,
            clear_sentiment=payload.clear_sentiment,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
