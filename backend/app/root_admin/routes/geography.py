"""Root Admin districts, constituencies, localities, and urban wards HTTP routes."""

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
    UrbanWardCreateIn,
    UrbanWardUpdateIn,
    VillageCreateIn,
    VillageUpdateIn,
)
from ..services import geography as geography_service

router = APIRouter()


@router.get("/districts")
async def list_districts(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    state_code: str | None = Query(default=None, max_length=32),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await geography_service.list_districts(
        session, q=q, state_code=state_code, page=page, page_size=page_size
    )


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
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await geography_service.list_constituencies(
        session, q=q, district_code=district_code, page=page, page_size=page_size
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
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        geometry_touch = payload.gis_boundary is not None or payload.clear_gis_boundary
        status = 422 if geometry_touch else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.get("/localities")
async def list_localities(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    type: str = Query(default="village", pattern="^(village|ward)$"),
    q: str | None = Query(default=None, max_length=100),
    ac_no: int | None = Query(default=None),
    district_code: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    include_inactive: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        return await geography_service.list_localities(
            session,
            type=type,
            q=q,
            ac_no=ac_no,
            district_code=district_code,
            page=page,
            page_size=page_size,
            include_inactive=include_inactive,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/localities/{village_id}")
async def get_locality(
    village_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await geography_service.get_locality(session, village_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Village village_id={village_id} was not found.")
    return detail


@router.post("/localities", status_code=201)
async def create_locality(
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
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.patch("/localities/{village_id}")
async def patch_locality(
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
            name=payload.name,
            village_code=payload.village_code,
            sentiment=payload.sentiment,
            clear_village_code=payload.clear_village_code,
            clear_sentiment=payload.clear_sentiment,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/urban-wards")
async def list_urban_wards(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    district_code: int | None = Query(default=None),
    ac_no: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    include_inactive: bool = Query(default=False),
) -> dict[str, Any]:
    return await geography_service.list_urban_wards(
        session,
        q=q,
        district_code=district_code,
        ac_no=ac_no,
        page=page,
        page_size=page_size,
        include_inactive=include_inactive,
    )


@router.get("/urban-wards/{ward_id}")
async def get_urban_ward(
    ward_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await geography_service.get_urban_ward(session, ward_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Urban ward ward_id={ward_id} was not found.")
    return detail


@router.post("/urban-wards", status_code=201)
async def create_urban_ward(
    payload: UrbanWardCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await geography_service.create_urban_ward(
            session,
            acting_root_admin=root_admin,
            district_code=payload.district_code,
            ward_name=payload.ward_name,
            ward_code=payload.ward_code,
            ward_name_hi=payload.ward_name_hi,
            ac_no=payload.ac_no,
            gis_boundary=payload.gis_boundary,
            is_active=payload.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/urban-wards/{ward_id}")
async def patch_urban_ward(
    ward_id: int,
    payload: UrbanWardUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await geography_service.update_urban_ward(
            session,
            acting_root_admin=root_admin,
            ward_id=ward_id,
            ward_name=payload.ward_name,
            ward_code=payload.ward_code,
            ward_name_hi=payload.ward_name_hi,
            ac_no=payload.ac_no,
            clear_ac_no=payload.clear_ac_no,
            clear_ward_code=payload.clear_ward_code,
            clear_ward_name_hi=payload.clear_ward_name_hi,
            clear_gis_boundary=payload.clear_gis_boundary,
            gis_boundary=payload.gis_boundary,
            is_active=payload.is_active,
            set_ac_no=payload.set_ac_no or payload.ac_no is not None,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
