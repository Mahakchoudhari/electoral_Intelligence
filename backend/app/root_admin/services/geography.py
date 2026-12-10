"""Root Admin geography services — districts, constituencies, localities.

Phase 1 constraints:
- District CREATE disabled (gis_boundary NOT NULL; no invented polygons).
- Urban wards unavailable (no urban_wards table).
- Village edit must not reassign ac_no.
"""

from __future__ import annotations

import json
from typing import Any

from geoalchemy2.elements import WKTElement
from geoalchemy2.functions import ST_AsGeoJSON
from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from electoral_db.models import Ac, Districts, ElectionBooths, Villages

from .audit import record_admin_audit

WARD_UNAVAILABLE_REASON = "urban_wards table not in active schema"
MAX_PAGE_SIZE = 100


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or 50)))
    return page, page_size


def _has_geometry_expr(column):
    return column.isnot(None)


def _as_text(column):
    return cast(column, String)


async def _scalar_count(session: AsyncSession, stmt: Select) -> int:
    result = await session.execute(stmt)
    return int(result.scalar_one() or 0)


# ---------------------------------------------------------------------------
# Districts
# ---------------------------------------------------------------------------


def _district_base_filters(
    *,
    q: str | None,
    state_code: str | None,
):
    clauses = []
    if q:
        pattern = f"%{q.strip()}%"
        clauses.append(
            or_(
                Districts.name.ilike(pattern),
                _as_text(Districts.district_code).ilike(pattern),
                _as_text(Districts.district_lgd).ilike(pattern),
                Districts.state_name.ilike(pattern),
                Districts.state_code.ilike(pattern),
            )
        )
    if state_code and state_code != "ALL":
        clauses.append(Districts.state_code == str(state_code))
    return clauses


async def list_districts(
    session: AsyncSession,
    *,
    q: str | None = None,
    state_code: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = _district_base_filters(q=q, state_code=state_code)

    ac_count_sq = (
        select(Ac.district_code, func.count().label("ac_count"))
        .group_by(Ac.district_code)
        .subquery()
    )
    locality_count_sq = (
        select(Ac.district_code, func.count(Villages.village_id).label("locality_count"))
        .select_from(Ac)
        .join(Villages, Villages.ac_no == Ac.ac_no, isouter=True)
        .group_by(Ac.district_code)
        .subquery()
    )

    base = (
        select(
            Districts.district_code,
            Districts.district_lgd,
            Districts.name,
            Districts.state_code,
            Districts.state_name,
            _has_geometry_expr(Districts.gis_boundary).label("has_geometry"),
            func.coalesce(ac_count_sq.c.ac_count, 0).label("ac_count"),
            func.coalesce(locality_count_sq.c.locality_count, 0).label("locality_count"),
        )
        .select_from(Districts)
        .outerjoin(ac_count_sq, ac_count_sq.c.district_code == Districts.district_code)
        .outerjoin(locality_count_sq, locality_count_sq.c.district_code == Districts.district_code)
    )
    if filters:
        base = base.where(and_(*filters))

    total = await _scalar_count(
        session,
        select(func.count()).select_from(base.order_by(None).subquery()),
    )

    rows = (
        await session.execute(
            base.order_by(Districts.district_code.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).mappings().all()

    # Distinct states for filter dropdown (no separate states table)
    state_rows = (
        await session.execute(
            select(Districts.state_code, Districts.state_name)
            .where(Districts.state_code.isnot(None))
            .distinct()
            .order_by(Districts.state_code.asc())
        )
    ).all()
    states = [
        {
            "state_code": row[0],
            "state_name": row[1] or f"State {row[0]}",
        }
        for row in state_rows
        if row[0] is not None
    ]

    items = [
        {
            "district_code": int(row["district_code"]),
            "district_lgd": int(row["district_lgd"]) if row["district_lgd"] is not None else None,
            "name": row["name"],
            "state_code": row["state_code"],
            "state_name": row["state_name"] or (f"State #{row['state_code']}" if row["state_code"] else None),
            "has_geometry": bool(row["has_geometry"]),
            "ac_count": int(row["ac_count"] or 0),
            "locality_count": int(row["locality_count"] or 0),
            "gis_boundary": None,
        }
        for row in rows
    ]

    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "states": states,
    }


async def get_district(session: AsyncSession, district_code: int) -> dict[str, Any] | None:
    ac_count = await _scalar_count(
        session, select(func.count()).select_from(Ac).where(Ac.district_code == district_code)
    )
    locality_count = await _scalar_count(
        session,
        select(func.count())
        .select_from(Villages)
        .join(Ac, Villages.ac_no == Ac.ac_no)
        .where(Ac.district_code == district_code),
    )
    row = (
        await session.execute(
            select(
                Districts.district_code,
                Districts.district_lgd,
                Districts.name,
                Districts.state_code,
                Districts.state_name,
                _has_geometry_expr(Districts.gis_boundary).label("has_geometry"),
            ).where(Districts.district_code == district_code)
        )
    ).mappings().first()
    if row is None:
        return None
    return {
        "district_code": int(row["district_code"]),
        "district_lgd": int(row["district_lgd"]) if row["district_lgd"] is not None else None,
        "name": row["name"],
        "state_code": row["state_code"],
        "state_name": row["state_name"],
        "has_geometry": bool(row["has_geometry"]),
        "ac_count": ac_count,
        "locality_count": locality_count,
        "gis_boundary": None,
    }


async def update_district(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    district_code: int,
    name: str | None = None,
    district_lgd: int | None = None,
    state_code: str | None = None,
    state_name: str | None = None,
    clear_district_lgd: bool = False,
) -> dict[str, Any]:
    district = (
        await session.execute(select(Districts).where(Districts.district_code == district_code))
    ).scalars().first()
    if district is None:
        raise LookupError(f"District district_code={district_code} was not found.")

    before = {
        "district_code": int(district.district_code),
        "name": district.name,
        "district_lgd": int(district.district_lgd) if district.district_lgd is not None else None,
        "state_code": district.state_code,
        "state_name": district.state_name,
    }

    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("District name is required.")
        district.name = cleaned
    if clear_district_lgd:
        district.district_lgd = None
    elif district_lgd is not None:
        conflict = (
            await session.execute(
                select(Districts.district_code).where(
                    Districts.district_lgd == district_lgd,
                    Districts.district_code != district_code,
                )
            )
        ).first()
        if conflict is not None:
            raise ValueError(f"district_lgd {district_lgd} must be unique.")
        district.district_lgd = district_lgd
    if state_code is not None:
        district.state_code = str(state_code).strip() or None
    if state_name is not None:
        district.state_name = state_name.strip() or None

    await session.flush()
    after = await get_district(session, district_code)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="DISTRICT_UPDATE",
        entity_type="district",
        entity_id=district_code,
        previous_value=before,
        updated_value={
            "district_code": after["district_code"],
            "name": after["name"],
            "district_lgd": after["district_lgd"],
            "state_code": after["state_code"],
            "state_name": after["state_name"],
            "entity_label": f"{after['name']} ({district_code})",
        },
        reason="Updated district metadata",
    )
    await session.commit()
    return after


# ---------------------------------------------------------------------------
# Constituencies (ac)
# ---------------------------------------------------------------------------


async def list_constituencies(
    session: AsyncSession,
    *,
    q: str | None = None,
    district_code: int | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = []
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Ac.name.ilike(pattern),
                Ac.geojson_name.ilike(pattern),
                _as_text(Ac.ac_no).ilike(pattern),
            )
        )
    if district_code is not None:
        filters.append(Ac.district_code == district_code)

    village_count_sq = (
        select(Villages.ac_no, func.count().label("village_count"))
        .group_by(Villages.ac_no)
        .subquery()
    )
    booth_count_sq = (
        select(ElectionBooths.ac_no, func.count().label("booth_count"))
        .group_by(ElectionBooths.ac_no)
        .subquery()
    )

    base = (
        select(
            Ac.ac_no,
            Ac.name,
            Ac.district_code,
            Ac.geojson_name,
            Districts.name.label("district_name"),
            _has_geometry_expr(Ac.gis_boundary).label("has_geometry"),
            _has_geometry_expr(Ac.location).label("has_location"),
            ST_AsGeoJSON(Ac.location).label("location_geojson"),
            func.coalesce(village_count_sq.c.village_count, 0).label("village_count"),
            func.coalesce(booth_count_sq.c.booth_count, 0).label("booth_count"),
        )
        .select_from(Ac)
        .outerjoin(Districts, Districts.district_code == Ac.district_code)
        .outerjoin(village_count_sq, village_count_sq.c.ac_no == Ac.ac_no)
        .outerjoin(booth_count_sq, booth_count_sq.c.ac_no == Ac.ac_no)
    )
    if filters:
        base = base.where(and_(*filters))

    total = await _scalar_count(
        session, select(func.count()).select_from(base.order_by(None).subquery())
    )
    rows = (
        await session.execute(
            base.order_by(Ac.ac_no.asc()).offset((page - 1) * page_size).limit(page_size)
        )
    ).mappings().all()

    items = []
    for row in rows:
        location = None
        if row["location_geojson"]:
            try:
                location = json.loads(row["location_geojson"])
            except (TypeError, json.JSONDecodeError):
                location = None
        items.append(
            {
                "ac_no": int(row["ac_no"]),
                "name": row["name"],
                "district_code": int(row["district_code"]) if row["district_code"] is not None else None,
                "district_name": row["district_name"],
                "geojson_name": row["geojson_name"],
                "has_geometry": bool(row["has_geometry"]),
                "gis_boundary": {"type": "MultiPolygon"} if row["has_geometry"] else None,
                "location": location,
                "village_count": int(row["village_count"] or 0),
                "booth_count": int(row["booth_count"] or 0),
                "ward_count": None,
                "ward_count_available": False,
            }
        )

    return {"items": items, "page": page, "page_size": page_size, "total": total}


async def get_constituency(session: AsyncSession, ac_no: int) -> dict[str, Any] | None:
    village_count = await _scalar_count(
        session, select(func.count()).select_from(Villages).where(Villages.ac_no == ac_no)
    )
    booth_count = await _scalar_count(
        session, select(func.count()).select_from(ElectionBooths).where(ElectionBooths.ac_no == ac_no)
    )
    row = (
        await session.execute(
            select(
                Ac.ac_no,
                Ac.name,
                Ac.district_code,
                Ac.geojson_name,
                Districts.name.label("district_name"),
                _has_geometry_expr(Ac.gis_boundary).label("has_geometry"),
                ST_AsGeoJSON(Ac.location).label("location_geojson"),
            )
            .outerjoin(Districts, Districts.district_code == Ac.district_code)
            .where(Ac.ac_no == ac_no)
        )
    ).mappings().first()
    if row is None:
        return None
    location = None
    if row["location_geojson"]:
        try:
            location = json.loads(row["location_geojson"])
        except (TypeError, json.JSONDecodeError):
            location = None
    return {
        "ac_no": int(row["ac_no"]),
        "name": row["name"],
        "district_code": int(row["district_code"]) if row["district_code"] is not None else None,
        "district_name": row["district_name"],
        "geojson_name": row["geojson_name"],
        "has_geometry": bool(row["has_geometry"]),
        "gis_boundary": {"type": "MultiPolygon"} if row["has_geometry"] else None,
        "location": location,
        "village_count": village_count,
        "booth_count": booth_count,
        "ward_count": None,
        "ward_count_available": False,
    }


def _point_wkt(lat: float | None, lng: float | None) -> WKTElement | None:
    if lat is None or lng is None:
        return None
    if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        raise ValueError("lat/lng out of valid geographic range.")
    return WKTElement(f"POINT({lng} {lat})", srid=4326)


async def create_constituency(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    ac_no: int,
    name: str,
    district_code: int | None,
    geojson_name: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
) -> dict[str, Any]:
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Constituency name is required.")
    if ac_no <= 0:
        raise ValueError("ac_no must be a positive integer.")

    existing = (
        await session.execute(select(Ac.ac_no).where(Ac.ac_no == ac_no))
    ).first()
    if existing is not None:
        raise ValueError(f"AC #{ac_no} already exists.")

    if district_code is not None:
        district = (
            await session.execute(
                select(Districts.district_code).where(Districts.district_code == district_code)
            )
        ).first()
        if district is None:
            raise ValueError(f"District district_code={district_code} was not found.")

    location = _point_wkt(lat, lng)
    record = Ac(
        ac_no=ac_no,
        name=cleaned,
        district_code=district_code,
        geojson_name=(geojson_name or cleaned.upper().replace(" ", "_")).strip() or None,
        location=location,
        gis_boundary=None,
        geojson_properties={"source": "root_admin"},
    )
    session.add(record)
    await session.flush()
    after = await get_constituency(session, ac_no)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="AC_CREATE",
        entity_type="ac",
        entity_id=ac_no,
        previous_value=None,
        updated_value={
            "ac_no": ac_no,
            "name": cleaned,
            "district_code": district_code,
            "entity_label": f"AC {ac_no} · {cleaned}",
        },
        reason="Created assembly constituency",
    )
    await session.commit()
    return after


async def update_constituency(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    ac_no: int,
    name: str | None = None,
    district_code: int | None = None,
    geojson_name: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    clear_location: bool = False,
    set_district: bool = False,
) -> dict[str, Any]:
    record = (await session.execute(select(Ac).where(Ac.ac_no == ac_no))).scalars().first()
    if record is None:
        raise LookupError(f"Constituency ac_no={ac_no} was not found.")

    before = {
        "ac_no": int(record.ac_no),
        "name": record.name,
        "district_code": int(record.district_code) if record.district_code is not None else None,
        "geojson_name": record.geojson_name,
    }

    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Constituency name is required.")
        record.name = cleaned
    if set_district:
        if district_code is not None:
            district = (
                await session.execute(
                    select(Districts.district_code).where(Districts.district_code == district_code)
                )
            ).first()
            if district is None:
                raise ValueError(f"District district_code={district_code} was not found.")
        record.district_code = district_code
    if geojson_name is not None:
        record.geojson_name = geojson_name.strip() or None
    if clear_location:
        record.location = None
    elif lat is not None and lng is not None:
        record.location = _point_wkt(lat, lng)

    await session.flush()
    after = await get_constituency(session, ac_no)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="AC_UPDATE",
        entity_type="ac",
        entity_id=ac_no,
        previous_value=before,
        updated_value={
            "ac_no": after["ac_no"],
            "name": after["name"],
            "district_code": after["district_code"],
            "geojson_name": after["geojson_name"],
            "entity_label": f"AC {ac_no} · {after['name']}",
        },
        reason="Updated assembly constituency",
    )
    await session.commit()
    return after


# ---------------------------------------------------------------------------
# Localities (villages + wards unavailable)
# ---------------------------------------------------------------------------


async def list_localities(
    session: AsyncSession,
    *,
    type: str = "village",
    q: str | None = None,
    ac_no: int | None = None,
    district_code: int | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    locality_type = (type or "village").strip().lower()
    if locality_type == "ward":
        return {
            "available": False,
            "items": [],
            "page": 1,
            "page_size": page_size,
            "total": 0,
            "reason": WARD_UNAVAILABLE_REASON,
            "type": "ward",
        }
    if locality_type != "village":
        raise ValueError("type must be 'village' or 'ward'")

    page, page_size = _clamp_page(page, page_size)
    filters = []
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Villages.name.ilike(pattern),
                Villages.village_code.ilike(pattern),
                _as_text(Villages.village_id).ilike(pattern),
            )
        )
    if ac_no is not None:
        filters.append(Villages.ac_no == ac_no)
    if district_code is not None:
        filters.append(Ac.district_code == district_code)

    booth_count_sq = (
        select(ElectionBooths.village_id, func.count().label("booth_count"))
        .where(ElectionBooths.village_id.isnot(None))
        .group_by(ElectionBooths.village_id)
        .subquery()
    )

    base = (
        select(
            Villages.village_id,
            Villages.ac_no,
            Villages.name,
            Villages.village_code,
            Villages.sentiment,
            Ac.name.label("ac_name"),
            Ac.district_code,
            Districts.name.label("district_name"),
            _has_geometry_expr(Villages.gis_object).label("has_geometry"),
            func.coalesce(booth_count_sq.c.booth_count, 0).label("booth_count"),
        )
        .select_from(Villages)
        .join(Ac, Ac.ac_no == Villages.ac_no)
        .outerjoin(Districts, Districts.district_code == Ac.district_code)
        .outerjoin(booth_count_sq, booth_count_sq.c.village_id == Villages.village_id)
    )
    if filters:
        base = base.where(and_(*filters))

    total = await _scalar_count(
        session, select(func.count()).select_from(base.order_by(None).subquery())
    )
    rows = (
        await session.execute(
            base.order_by(Villages.village_id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).mappings().all()

    items = [
        {
            "village_id": int(row["village_id"]),
            "ac_no": int(row["ac_no"]),
            "ac_name": row["ac_name"],
            "district_code": int(row["district_code"]) if row["district_code"] is not None else None,
            "district_name": row["district_name"],
            "name": row["name"],
            "village_code": row["village_code"],
            "sentiment": row["sentiment"],
            "has_geometry": bool(row["has_geometry"]),
            "booth_count": int(row["booth_count"] or 0),
            # Fields not in active ORM schema — explicit nulls for FE compatibility
            "village_lgd": None,
            "habitation_status": None,
            "identity_disambiguator": None,
            "type": "village",
        }
        for row in rows
    ]
    return {
        "available": True,
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "type": "village",
    }


async def get_locality(session: AsyncSession, village_id: int) -> dict[str, Any] | None:
    booth_count = await _scalar_count(
        session,
        select(func.count()).select_from(ElectionBooths).where(ElectionBooths.village_id == village_id),
    )
    row = (
        await session.execute(
            select(
                Villages.village_id,
                Villages.ac_no,
                Villages.name,
                Villages.village_code,
                Villages.sentiment,
                Ac.name.label("ac_name"),
                Ac.district_code,
                Districts.name.label("district_name"),
                _has_geometry_expr(Villages.gis_object).label("has_geometry"),
            )
            .join(Ac, Ac.ac_no == Villages.ac_no)
            .outerjoin(Districts, Districts.district_code == Ac.district_code)
            .where(Villages.village_id == village_id)
        )
    ).mappings().first()
    if row is None:
        return None
    return {
        "village_id": int(row["village_id"]),
        "ac_no": int(row["ac_no"]),
        "ac_name": row["ac_name"],
        "district_code": int(row["district_code"]) if row["district_code"] is not None else None,
        "district_name": row["district_name"],
        "name": row["name"],
        "village_code": row["village_code"],
        "sentiment": row["sentiment"],
        "has_geometry": bool(row["has_geometry"]),
        "booth_count": booth_count,
        "village_lgd": None,
        "habitation_status": None,
        "identity_disambiguator": None,
        "type": "village",
    }


async def create_village(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    name: str,
    ac_no: int,
    village_code: str | None = None,
    sentiment: str | None = None,
) -> dict[str, Any]:
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Village name is required.")
    ac = (await session.execute(select(Ac.ac_no).where(Ac.ac_no == ac_no))).first()
    if ac is None:
        raise ValueError(f"Constituency ac_no={ac_no} was not found.")

    code = (village_code or "").strip() or None
    if code:
        conflict = (
            await session.execute(
                select(Villages.village_id).where(Villages.village_code == code)
            )
        ).first()
        if conflict is not None:
            raise ValueError(f'village_code "{code}" must be unique.')

    # Unique (ac_no, name) constraint
    name_conflict = (
        await session.execute(
            select(Villages.village_id).where(Villages.ac_no == ac_no, Villages.name == cleaned)
        )
    ).first()
    if name_conflict is not None:
        raise ValueError(f'Village "{cleaned}" already exists in AC {ac_no}.')

    record = Villages(
        ac_no=ac_no,
        name=cleaned,
        village_code=code,
        sentiment=(sentiment or "").strip() or None,
    )
    session.add(record)
    await session.flush()
    after = await get_locality(session, int(record.village_id))
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="VILLAGE_CREATE",
        entity_type="village",
        entity_id=after["village_id"],
        previous_value=None,
        updated_value={
            "village_id": after["village_id"],
            "name": cleaned,
            "ac_no": ac_no,
            "village_code": code,
            "entity_label": f"{cleaned} (AC {ac_no})",
        },
        reason="Created village locality",
    )
    await session.commit()
    return after


async def update_village(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    village_id: int,
    name: str | None = None,
    village_code: str | None = None,
    sentiment: str | None = None,
    clear_village_code: bool = False,
    clear_sentiment: bool = False,
) -> dict[str, Any]:
    record = (
        await session.execute(select(Villages).where(Villages.village_id == village_id))
    ).scalars().first()
    if record is None:
        raise LookupError(f"Village village_id={village_id} was not found.")

    before = {
        "village_id": int(record.village_id),
        "name": record.name,
        "ac_no": int(record.ac_no),
        "village_code": record.village_code,
        "sentiment": record.sentiment,
    }

    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Village name is required.")
        name_conflict = (
            await session.execute(
                select(Villages.village_id).where(
                    Villages.ac_no == record.ac_no,
                    Villages.name == cleaned,
                    Villages.village_id != village_id,
                )
            )
        ).first()
        if name_conflict is not None:
            raise ValueError(f'Village "{cleaned}" already exists in AC {record.ac_no}.')
        record.name = cleaned

    # Do NOT reassign ac_no on edit (preserve geographic relationships).

    if clear_village_code:
        record.village_code = None
    elif village_code is not None:
        code = village_code.strip() or None
        if code:
            conflict = (
                await session.execute(
                    select(Villages.village_id).where(
                        Villages.village_code == code,
                        Villages.village_id != village_id,
                    )
                )
            ).first()
            if conflict is not None:
                raise ValueError(f'village_code "{code}" must be unique.')
        record.village_code = code

    if clear_sentiment:
        record.sentiment = None
    elif sentiment is not None:
        record.sentiment = sentiment.strip() or None

    await session.flush()
    after = await get_locality(session, village_id)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="VILLAGE_UPDATE",
        entity_type="village",
        entity_id=village_id,
        previous_value=before,
        updated_value={
            "village_id": after["village_id"],
            "name": after["name"],
            "ac_no": after["ac_no"],
            "village_code": after["village_code"],
            "sentiment": after["sentiment"],
            "entity_label": f"{after['name']} (AC {after['ac_no']})",
        },
        reason="Updated village locality",
    )
    await session.commit()
    return after
