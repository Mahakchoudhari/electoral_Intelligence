"""Root Admin polling stations and election booths HTTP routes."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..schemas import (
    ElectionBoothCreateIn,
    ElectionBoothUpdateIn,
    PollingStationCreateIn,
    PollingStationUpdateIn,
)
from ..services import polling as polling_service

router = APIRouter()


@router.get("/polling-stations")
async def list_polling_stations(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    ac_no: int | None = Query(default=None, gt=0),
    has_coords: str | None = Query(default=None, max_length=16),
    is_active: Literal["all", "true", "false"] = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await polling_service.list_polling_stations(
        session,
        q=q,
        ac_no=ac_no,
        has_coords=has_coords,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )


@router.get("/polling-stations/{ps_id}")
async def get_polling_station(
    ps_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await polling_service.get_polling_station(session, ps_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Polling station ps_id={ps_id} was not found.")
    return detail


@router.post("/polling-stations", status_code=201)
async def create_polling_station(
    payload: PollingStationCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await polling_service.create_polling_station(
            session,
            acting_root_admin=root_admin,
            ac_no=payload.ac_no,
            name=payload.name,
            lat=payload.lat,
            lng=payload.lng,
            village_id=payload.village_id,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/polling-stations/{ps_id}")
async def patch_polling_station(
    ps_id: int,
    payload: PollingStationUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await polling_service.update_polling_station(
            session,
            acting_root_admin=root_admin,
            ps_id=ps_id,
            name=payload.name,
            lat=payload.lat,
            lng=payload.lng,
            clear_location=payload.clear_location,
            village_id=payload.village_id,
            clear_village_id=payload.clear_village_id,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/polling-stations/{ps_id}", status_code=501)
async def delete_polling_station_not_supported(
    ps_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(
        status_code=501,
        detail=(
            f"Polling station deletion is disabled (ps_id={ps_id}): "
            "stations may be referenced by election booths and historical results."
        ),
    )


@router.get("/election-booths")
async def list_election_booths(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    election_id: int | None = Query(default=None, gt=0),
    ac_no: int | None = Query(default=None, gt=0),
    ps_id: int | None = Query(default=None, gt=0),
    village_id: int | None = Query(default=None, gt=0),
    is_active: Literal["all", "true", "false"] = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await polling_service.list_election_booths(
        session,
        q=q,
        election_id=election_id,
        ac_no=ac_no,
        ps_id=ps_id,
        village_id=village_id,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )


@router.get("/election-booths/{booth_id}")
async def get_election_booth(
    booth_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await polling_service.get_election_booth(session, booth_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Election booth booth_id={booth_id} was not found.")
    return detail


@router.post("/election-booths", status_code=201)
async def create_election_booth(
    payload: ElectionBoothCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await polling_service.create_election_booth(
            session,
            acting_root_admin=root_admin,
            election_id=payload.election_id,
            ac_no=payload.ac_no,
            booth_no=payload.booth_no,
            booth_name=payload.booth_name,
            ps_id=payload.ps_id,
            village_id=payload.village_id,
            source_file=payload.source_file,
            source_line=payload.source_line,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/election-booths/{booth_id}")
async def patch_election_booth(
    booth_id: int,
    payload: ElectionBoothUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await polling_service.update_election_booth(
            session,
            acting_root_admin=root_admin,
            booth_id=booth_id,
            booth_name=payload.booth_name,
            clear_booth_name=payload.clear_booth_name,
            ps_id=payload.ps_id,
            clear_ps_id=payload.clear_ps_id,
            village_id=payload.village_id,
            clear_village_id=payload.clear_village_id,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/election-booths/{booth_id}", status_code=501)
async def delete_election_booth_not_supported(
    booth_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(
        status_code=501,
        detail=(
            f"Election booth deletion is disabled (booth_id={booth_id}): "
            "booths are linked to historical booth_results."
        ),
    )


@router.get("/election-options")
async def list_election_options(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Lightweight election dropdown for polling filters (full Elections API in Phase 4)."""
    return await polling_service.list_election_options(session)
