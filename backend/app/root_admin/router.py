"""Root Admin HTTP routes — users/RBAC + Phase 1 geography/GIS/dashboard."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from .dependencies import get_database_session, require_root_admin
from .schemas import (
    BlockUserIn,
    ConstituencyCreateIn,
    ConstituencyUpdateIn,
    DistrictUpdateIn,
    ResetPasswordIn,
    UnblockUserIn,
    UserCreateIn,
    UserRolesPutIn,
    UserUpdateIn,
    VillageCreateIn,
    VillageUpdateIn,
)
from .services import dashboard as dashboard_service
from .services import geography as geography_service
from .services import gis as gis_service
from .services import roles as roles_service
from .services import users as users_service

router = APIRouter(prefix="/api/root-admin", tags=["Root Admin"])


# ---------------------------------------------------------------------------
# Roles & Users (existing — unchanged contract)
# ---------------------------------------------------------------------------


@router.get("/roles")
async def list_roles(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    catalog = await roles_service.load_role_catalog(session)
    return {
        "roles": catalog,
        "portals": [
            {"portal": "analytics", "label": "Analytics", "allowed_roles": ["admin"]},
            {"portal": "caller", "label": "Caller", "allowed_roles": ["caller", "admin"]},
        ],
        "interfaces": [
            {
                "interface": "analytics",
                "label": "Analytics",
                "path": "/analytics",
                "portal": "analytics",
                "role": "admin",
            },
            {
                "interface": "caller_admin",
                "label": "Caller Admin",
                "path": "/caller/admin",
                "portal": "caller",
                "role": "admin",
            },
            {
                "interface": "caller",
                "label": "Caller",
                "path": "/caller",
                "portal": "caller",
                "role": "caller",
            },
        ],
    }


@router.get("/users/summary")
async def users_summary(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await users_service.users_summary(session)


@router.get("/users")
async def list_users(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    portal: str | None = Query(default="ALL"),
    role: str | None = Query(default="ALL"),
    status: str | None = Query(default="ALL"),
    credential_status: str | None = Query(default="ALL"),
    sort: str | None = Query(default="pid"),
    sort_dir: str | None = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    return await users_service.list_users(
        session,
        q=q,
        portal=portal,
        role=role,
        status=status,
        credential_status=credential_status,
        sort=sort or "pid",
        sort_dir=sort_dir or "desc",
        page=page,
        page_size=page_size,
    )


@router.get("/users/{user_id}")
async def get_user(
    user_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await users_service.get_user_detail(session, user_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"User pid={user_id} was not found.")
    return detail


@router.get("/users/{user_id}/activity")
async def get_user_activity(
    user_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    user = await users_service.get_user_or_none(session, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail=f"User pid={user_id} was not found.")
    activity = await users_service.list_user_activity(session, user_id)
    return {"activity": activity}


@router.post("/users", status_code=201)
async def create_user(
    payload: UserCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await users_service.create_user(
            session,
            acting_root_admin=root_admin,
            username=payload.username,
            role=payload.role,
            portals=list(payload.portals) if payload.portals is not None else None,
            interfaces=list(payload.interfaces) if payload.interfaces is not None else None,
            is_active=payload.is_active,
            temporary_password=payload.temporary_password,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.patch("/users/{user_id}")
async def patch_user(
    user_id: int,
    payload: UserUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await users_service.update_user(
            session,
            acting_root_admin=root_admin,
            user_pid=user_id,
            username=payload.username,
            role=payload.role,
            portals=list(payload.portals) if payload.portals is not None else None,
            interfaces=list(payload.interfaces) if payload.interfaces is not None else None,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/users/{user_id}/roles")
async def put_user_roles(
    user_id: int,
    payload: UserRolesPutIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await users_service.update_user_roles(
            session,
            acting_root_admin=root_admin,
            user_pid=user_id,
            role=payload.role,
            portals=list(payload.portals) if payload.portals is not None else None,
            interfaces=list(payload.interfaces) if payload.interfaces is not None else None,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/users/{user_id}/reset-password")
async def reset_password(
    user_id: int,
    payload: ResetPasswordIn | None = None,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    body = payload or ResetPasswordIn()
    try:
        return await users_service.reset_user_password(
            session,
            acting_root_admin=root_admin,
            user_pid=user_id,
            temporary_password=body.temporary_password,
            reason=body.reason,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/users/{user_id}/block")
async def block_user(
    user_id: int,
    payload: BlockUserIn | None = None,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    body = payload or BlockUserIn()
    try:
        return await users_service.set_user_blocked(
            session,
            acting_root_admin=root_admin,
            user_pid=user_id,
            block=True,
            reason=body.reason,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/users/{user_id}/unblock")
async def unblock_user(
    user_id: int,
    payload: UnblockUserIn | None = None,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    body = payload or UnblockUserIn()
    try:
        return await users_service.set_user_blocked(
            session,
            acting_root_admin=root_admin,
            user_pid=user_id,
            block=False,
            reason=body.reason,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/users/{user_id}/revoke-sessions")
async def revoke_user_sessions(
    user_id: int,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await users_service.revoke_sessions(
            session,
            acting_root_admin=root_admin,
            user_pid=user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


@router.get("/dashboard/summary")
async def dashboard_summary(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await dashboard_service.dashboard_summary(session)


# ---------------------------------------------------------------------------
# Districts
# ---------------------------------------------------------------------------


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
) -> dict[str, Any]:
    detail = await geography_service.get_district(session, district_code)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"District district_code={district_code} was not found.")
    return detail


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
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/districts", status_code=501)
async def create_district_not_supported(
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(
        status_code=501,
        detail="District create is disabled in Phase 1: gis_boundary is NOT NULL and empty polygons are forbidden.",
    )


# ---------------------------------------------------------------------------
# Constituencies
# ---------------------------------------------------------------------------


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
) -> dict[str, Any]:
    detail = await geography_service.get_constituency(session, ac_no)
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
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Localities (villages / wards)
# ---------------------------------------------------------------------------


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
) -> dict[str, Any]:
    try:
        result = await geography_service.list_localities(
            session,
            type=type,
            q=q,
            ac_no=ac_no,
            district_code=district_code,
            page=page,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if type == "ward" and not result.get("available", False):
        # Explicit unavailable contract for FE wards tab
        return result
    return result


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


# ---------------------------------------------------------------------------
# GIS Boundaries (read-only Phase 1)
# ---------------------------------------------------------------------------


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
