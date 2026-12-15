"""Root Admin geography services — districts, constituencies, villages.

Constraints:
- District CREATE requires a valid MultiPolygon gis_boundary (NOT NULL).
- Locality AC reassignment requires a valid constituency and an audit reason.
- Locality identifiers stay stable; linked records are not moved implicitly.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from geoalchemy2.elements import WKTElement
from geoalchemy2.functions import ST_AsGeoJSON
from sqlalchemy import String, and_, cast, delete, exists, func, insert, literal, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql import Select

from electoral_db.models import (
    Ac, Districts, ElectionBooths, RootAdminAuditLogs, VillageBoundaries,
    VillageBoundaryCsvMatchReview, VillageBoundaryVillageLinks, Villages,
)

from .audit import record_admin_audit

MAX_PAGE_SIZE = 100


class LocalityInUseError(ValueError):
    """The locality cannot be removed while other records reference it."""


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or 50)))
    return page, page_size


def _is_active_filter(mode: str | None):
    """Catalog list filter: all | true | false."""
    cleaned = (mode or "all").strip().lower()
    if cleaned in {"true", "1", "active", "yes"}:
        return True
    if cleaned in {"false", "0", "inactive", "no"}:
        return False
    return None


def _is_active_where(column, mode: str | None):
    which = _is_active_filter(mode)
    if which is True:
        return column.is_(True)
    if which is False:
        return column.is_(False)
    return None


def _has_geometry_expr(column):
    return column.isnot(None)


def _as_text(column):
    return cast(column, String)


async def _scalar_count(session: AsyncSession, stmt: Select) -> int:
    result = await session.execute(stmt)
    return int(result.scalar_one() or 0)


def _normalize_multipolygon_geojson(geojson: Any) -> dict[str, Any]:
    """Thin local MultiPolygon normalizer (does not edit Workstream A GIS modules)."""
    if not isinstance(geojson, dict):
        raise ValueError("gis_boundary must be a GeoJSON object")

    payload = geojson
    gtype = payload.get("type")
    if gtype == "Feature":
        payload = payload.get("geometry")
        if not isinstance(payload, dict):
            raise ValueError("gis_boundary Feature.geometry is required")
        gtype = payload.get("type")
    elif gtype == "FeatureCollection":
        features = payload.get("features") or []
        if not features or not isinstance(features[0], dict):
            raise ValueError("gis_boundary FeatureCollection must contain a Feature")
        payload = features[0].get("geometry")
        if not isinstance(payload, dict):
            raise ValueError("gis_boundary Feature.geometry is required")
        gtype = payload.get("type")

    if gtype == "Polygon":
        coords = payload.get("coordinates")
        if not coords:
            raise ValueError("gis_boundary Polygon coordinates are required")
        return {"type": "MultiPolygon", "coordinates": [coords]}
    if gtype != "MultiPolygon":
        raise ValueError("gis_boundary must be MultiPolygon (or Polygon)")
    coords = payload.get("coordinates")
    if not coords:
        raise ValueError("gis_boundary MultiPolygon coordinates are required")
    return {"type": "MultiPolygon", "coordinates": coords}


async def _wkt_from_multipolygon_geojson(
    session: AsyncSession,
    geojson: Any,
    *,
    field_name: str = "gis_boundary",
) -> WKTElement:
    """Parse/validate GeoJSON via PostGIS; return WKTElement for ORM assignment."""
    normalized = _normalize_multipolygon_geojson(geojson)
    gj = json.dumps(normalized)
    row = (
        await session.execute(
            text(
                """
                SELECT
                  ST_IsValid(ST_SetSRID(ST_GeomFromGeoJSON(:gj), 4326)) AS is_valid,
                  ST_IsEmpty(ST_SetSRID(ST_GeomFromGeoJSON(:gj), 4326)) AS is_empty,
                  ST_NPoints(ST_SetSRID(ST_GeomFromGeoJSON(:gj), 4326)) AS npoints,
                  ST_AsText(
                    ST_Multi(ST_CollectionExtract(
                      ST_SetSRID(ST_GeomFromGeoJSON(:gj), 4326), 3
                    ))
                  ) AS wkt
                """
            ),
            {"gj": gj},
        )
    ).mappings().first()
    if row is None:
        raise ValueError(f"{field_name} could not be parsed as GeoJSON geometry")
    if row["is_empty"]:
        raise ValueError(f"{field_name} must not be an empty geometry")
    if not row["is_valid"]:
        raise ValueError(f"{field_name} failed PostGIS ST_IsValid")
    if int(row["npoints"] or 0) < 4:
        raise ValueError(f"{field_name} has insufficient vertices for a polygon")
    wkt = row["wkt"]
    if not wkt or not str(wkt).upper().startswith("MULTIPOLYGON"):
        raise ValueError(f"{field_name} must resolve to MultiPolygon geometry")
    return WKTElement(str(wkt), srid=4326)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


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


async def district_options(
    session: AsyncSession,
    *,
    active_only: bool = True,
) -> dict[str, Any]:
    """Lean district dropdown payload — code/lgd/name only, no counts or geometry."""
    statement = select(Districts.district_code, Districts.district_lgd, Districts.name).order_by(
        Districts.district_code.asc()
    )
    if active_only:
        statement = statement.where(Districts.is_active.is_(True))
    rows = (await session.execute(statement)).mappings().all()
    items = [
        {
            "district_code": int(row["district_code"]),
            "district_lgd": int(row["district_lgd"]) if row["district_lgd"] is not None else None,
            "name": row["name"],
        }
        for row in rows
    ]
    return {"items": items, "total": len(items)}


async def list_districts(
    session: AsyncSession,
    *,
    q: str | None = None,
    state_code: str | None = None,
    is_active: str | None = "all",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = _district_base_filters(q=q, state_code=state_code)
    active_clause = _is_active_where(Districts.is_active, is_active)
    if active_clause is not None:
        filters.append(active_clause)

    ac_count_sq = (
        select(Ac.district_code, func.count().label("ac_count"))
        .group_by(Ac.district_code)
        .subquery()
    )
    village_count_sq = (
        select(Ac.district_code, func.count(Villages.village_id).label("village_count"))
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
            Districts.is_active,
            _has_geometry_expr(Districts.gis_boundary).label("has_geometry"),
            func.coalesce(ac_count_sq.c.ac_count, 0).label("ac_count"),
            func.coalesce(village_count_sq.c.village_count, 0).label("village_count"),
        )
        .select_from(Districts)
        .outerjoin(ac_count_sq, ac_count_sq.c.district_code == Districts.district_code)
        .outerjoin(village_count_sq, village_count_sq.c.district_code == Districts.district_code)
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
            "is_active": bool(row["is_active"]),
            "ac_count": int(row["ac_count"] or 0),
            "village_count": int(row["village_count"] or 0),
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


def _parse_geojson_column(raw: Any) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


async def get_district(
    session: AsyncSession,
    district_code: int,
    *,
    include_geojson: str = "none",
) -> dict[str, Any] | None:
    ac_count = await _scalar_count(
        session, select(func.count()).select_from(Ac).where(Ac.district_code == district_code)
    )
    village_count = await _scalar_count(
        session,
        select(func.count())
        .select_from(Villages)
        .join(Ac, Villages.ac_no == Ac.ac_no)
        .where(Ac.district_code == district_code),
    )
    cols = [
        Districts.district_code,
        Districts.district_lgd,
        Districts.name,
        Districts.state_code,
        Districts.state_name,
        Districts.is_active,
        _has_geometry_expr(Districts.gis_boundary).label("has_geometry"),
    ]
    if include_geojson == "full":
        cols.append(ST_AsGeoJSON(Districts.gis_boundary).label("gis_boundary_geojson"))
    row = (
        await session.execute(
            select(*cols).where(Districts.district_code == district_code)
        )
    ).mappings().first()
    if row is None:
        return None
    gis_boundary = None
    if include_geojson == "full":
        gis_boundary = _parse_geojson_column(row.get("gis_boundary_geojson"))
    return {
        "district_code": int(row["district_code"]),
        "district_lgd": int(row["district_lgd"]) if row["district_lgd"] is not None else None,
        "name": row["name"],
        "state_code": row["state_code"],
        "state_name": row["state_name"],
        "has_geometry": bool(row["has_geometry"]),
        "is_active": bool(row["is_active"]),
        "ac_count": ac_count,
        "village_count": village_count,
        "gis_boundary": gis_boundary,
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
    gis_boundary: dict[str, Any] | None = None,
    reason: str | None = None,
    is_active: bool | None = None,
) -> dict[str, Any]:
    district = (
        await session.execute(select(Districts).where(Districts.district_code == district_code))
    ).scalars().first()
    if district is None:
        raise LookupError(f"District district_code={district_code} was not found.")

    geometry_changed = gis_boundary is not None
    if geometry_changed:
        cleaned_reason = (reason or "").strip()
        if not cleaned_reason:
            raise ValueError("reason is required when updating gis_boundary.")

    before = {
        "district_code": int(district.district_code),
        "name": district.name,
        "district_lgd": int(district.district_lgd) if district.district_lgd is not None else None,
        "state_code": district.state_code,
        "state_name": district.state_name,
        "has_geometry": district.gis_boundary is not None,
        "is_active": bool(district.is_active),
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
    if gis_boundary is not None:
        district.gis_boundary = await _wkt_from_multipolygon_geojson(
            session, gis_boundary, field_name="gis_boundary"
        )
    if is_active is not None:
        district.is_active = bool(is_active)

    await session.flush()
    after = await get_district(
        session, district_code, include_geojson="full" if geometry_changed else "none"
    )
    assert after is not None
    audit_reason = (
        (reason or "").strip()
        if geometry_changed
        else "Updated district metadata"
    )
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
            "has_geometry": after["has_geometry"],
            "geometry_changed": geometry_changed,
            "entity_label": f"{after['name']} ({district_code})",
        },
        reason=audit_reason,
    )
    await session.commit()
    return after


async def create_district(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    district_code: int,
    name: str,
    gis_boundary: dict[str, Any],
    district_lgd: int | None = None,
    state_code: str | None = None,
    state_name: str | None = None,
    source_properties: dict[str, Any] | None = None,
    is_active: bool = True,
) -> dict[str, Any]:
    cleaned = (name or "").strip()
    if not cleaned:
        raise ValueError("District name is required.")
    if district_code <= 0:
        raise ValueError("district_code must be a positive integer.")
    if gis_boundary is None:
        raise ValueError("gis_boundary MultiPolygon is required.")

    existing = (
        await session.execute(
            select(Districts.district_code).where(Districts.district_code == district_code)
        )
    ).first()
    if existing is not None:
        raise ValueError(f"District district_code={district_code} already exists.")

    if district_lgd is not None:
        conflict = (
            await session.execute(
                select(Districts.district_code).where(Districts.district_lgd == district_lgd)
            )
        ).first()
        if conflict is not None:
            raise ValueError(f"district_lgd {district_lgd} must be unique.")

    geom = await _wkt_from_multipolygon_geojson(session, gis_boundary, field_name="gis_boundary")
    props = dict(source_properties or {})
    props.setdefault("source", "root_admin")

    record = Districts(
        district_code=district_code,
        name=cleaned,
        district_lgd=district_lgd,
        state_code=(str(state_code).strip() or None) if state_code is not None else None,
        state_name=(state_name.strip() or None) if state_name is not None else None,
        gis_boundary=geom,
        source_properties=props,
        is_active=bool(is_active),
    )
    session.add(record)
    await session.flush()
    after = await get_district(session, district_code)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="DISTRICT_CREATE",
        entity_type="district",
        entity_id=district_code,
        previous_value=None,
        updated_value={
            "district_code": district_code,
            "name": cleaned,
            "district_lgd": district_lgd,
            "state_code": after.get("state_code"),
            "state_name": after.get("state_name"),
            "has_geometry": True,
            "entity_label": f"{cleaned} ({district_code})",
        },
        reason="Created district with gis_boundary",
    )
    await session.commit()
    return after


# ---------------------------------------------------------------------------
# Constituencies (ac)
# ---------------------------------------------------------------------------


async def constituency_options(
    session: AsyncSession,
    *,
    district_code: int | None = None,
    active_only: bool = True,
) -> dict[str, Any]:
    """Complete small AC dropdown, without geometry or per-AC aggregates."""
    statement = select(Ac.ac_no, Ac.name, Ac.district_code).order_by(Ac.ac_no)
    if district_code is not None:
        statement = statement.where(Ac.district_code == district_code)
    if active_only:
        statement = statement.where(Ac.is_active.is_(True))
    rows = (await session.execute(statement)).mappings().all()
    items = [dict(row) for row in rows]
    return {"items": items, "total": len(items)}


async def list_constituencies(
    session: AsyncSession,
    *,
    q: str | None = None,
    district_code: int | None = None,
    is_active: str | None = "all",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = []
    active_clause = _is_active_where(Ac.is_active, is_active)
    if active_clause is not None:
        filters.append(active_clause)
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
            Ac.is_active,
            _has_geometry_expr(Ac.gis_boundary).label("has_geometry"),
            _has_geometry_expr(Ac.location).label("has_location"),
            # List path skips ST_AsGeoJSON(location); detail endpoint still returns it.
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
        items.append(
            {
                "ac_no": int(row["ac_no"]),
                "name": row["name"],
                "district_code": int(row["district_code"]) if row["district_code"] is not None else None,
                "district_name": row["district_name"],
                "geojson_name": row["geojson_name"],
                "has_geometry": bool(row["has_geometry"]),
                "has_location": bool(row["has_location"]),
                "is_active": bool(row["is_active"]),
                "gis_boundary": {"type": "MultiPolygon"} if row["has_geometry"] else None,
                "location": None,
                "village_count": int(row["village_count"] or 0),
                "booth_count": int(row["booth_count"] or 0),
            }
        )

    return {"items": items, "page": page, "page_size": page_size, "total": total}


async def get_constituency(
    session: AsyncSession,
    ac_no: int,
    *,
    include_geojson: str = "none",
) -> dict[str, Any] | None:
    village_count = await _scalar_count(
        session, select(func.count()).select_from(Villages).where(Villages.ac_no == ac_no)
    )
    booth_count = await _scalar_count(
        session, select(func.count()).select_from(ElectionBooths).where(ElectionBooths.ac_no == ac_no)
    )
    cols = [
        Ac.ac_no,
        Ac.name,
        Ac.district_code,
        Ac.geojson_name,
        Districts.name.label("district_name"),
        Ac.is_active,
        _has_geometry_expr(Ac.gis_boundary).label("has_geometry"),
        ST_AsGeoJSON(Ac.location).label("location_geojson"),
    ]
    if include_geojson == "full":
        cols.append(ST_AsGeoJSON(Ac.gis_boundary).label("gis_boundary_geojson"))
    row = (
        await session.execute(
            select(*cols)
            .outerjoin(Districts, Districts.district_code == Ac.district_code)
            .where(Ac.ac_no == ac_no)
        )
    ).mappings().first()
    if row is None:
        return None
    location = _parse_geojson_column(row["location_geojson"])
    if include_geojson == "full":
        gis_boundary = _parse_geojson_column(row.get("gis_boundary_geojson"))
    else:
        gis_boundary = {"type": "MultiPolygon"} if row["has_geometry"] else None
    return {
        "ac_no": int(row["ac_no"]),
        "name": row["name"],
        "district_code": int(row["district_code"]) if row["district_code"] is not None else None,
        "district_name": row["district_name"],
        "geojson_name": row["geojson_name"],
        "has_geometry": bool(row["has_geometry"]),
        "is_active": bool(row["is_active"]),
        "gis_boundary": gis_boundary,
        "location": location,
        "village_count": village_count,
        "booth_count": booth_count,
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
    is_active: bool = True,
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
        is_active=bool(is_active),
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
    gis_boundary: dict[str, Any] | None = None,
    clear_gis_boundary: bool = False,
    reason: str | None = None,
    is_active: bool | None = None,
) -> dict[str, Any]:
    record = (await session.execute(select(Ac).where(Ac.ac_no == ac_no))).scalars().first()
    if record is None:
        raise LookupError(f"Constituency ac_no={ac_no} was not found.")

    if clear_gis_boundary and gis_boundary is not None:
        raise ValueError("Provide either gis_boundary or clear_gis_boundary, not both.")
    geometry_changed = clear_gis_boundary or gis_boundary is not None
    if geometry_changed:
        cleaned_reason = (reason or "").strip()
        if not cleaned_reason:
            raise ValueError("reason is required when updating gis_boundary.")

    before = {
        "ac_no": int(record.ac_no),
        "name": record.name,
        "district_code": int(record.district_code) if record.district_code is not None else None,
        "geojson_name": record.geojson_name,
        "has_geometry": record.gis_boundary is not None,
        "is_active": bool(record.is_active),
    }

    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Constituency name is required.")
        record.name = cleaned
    if is_active is not None:
        record.is_active = bool(is_active)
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
    if clear_gis_boundary:
        record.gis_boundary = None
    elif gis_boundary is not None:
        record.gis_boundary = await _wkt_from_multipolygon_geojson(
            session, gis_boundary, field_name="gis_boundary"
        )

    await session.flush()
    after = await get_constituency(
        session, ac_no, include_geojson="full" if geometry_changed else "none"
    )
    assert after is not None
    audit_reason = (
        (reason or "").strip()
        if geometry_changed
        else "Updated assembly constituency"
    )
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
            "has_geometry": after["has_geometry"],
            "geometry_changed": geometry_changed,
            "entity_label": f"AC {ac_no} · {after['name']}",
        },
        reason=audit_reason,
    )
    await session.commit()
    return after


# ---------------------------------------------------------------------------
# Villages
# ---------------------------------------------------------------------------


async def _village_boundary_links(
    session: AsyncSession, ids: list[int],
) -> dict[int, list[dict[str, Any]]]:
    """Fetch direct and shared geometry links for one page, without coordinates."""
    boundary_by_village: dict[int, list[dict[str, Any]]] = {}
    if not ids:
        return boundary_by_village
    direct = select(
        VillageBoundaries.village_id.label("village_id"),
        VillageBoundaries.objectid, VillageBoundaries.name, VillageBoundaries.ac_no,
        VillageBoundaries.village_id.label("primary_village_id"),
        literal("primary_village_id").label("match_method"),
        literal(True).label("confirmed"),
    ).where(VillageBoundaries.village_id.in_(ids), VillageBoundaries.gis_object.isnot(None))
    shared = select(
        VillageBoundaryVillageLinks.village_id,
        VillageBoundaries.objectid, VillageBoundaries.name, VillageBoundaries.ac_no,
        VillageBoundaries.village_id.label("primary_village_id"),
        VillageBoundaryVillageLinks.match_method,
        or_(
            VillageBoundaryVillageLinks.match_method == "existing_reviewed_link",
            exists(select(VillageBoundaryCsvMatchReview.village_id).where(
                VillageBoundaryCsvMatchReview.boundary_objectid == VillageBoundaryVillageLinks.boundary_objectid,
                VillageBoundaryCsvMatchReview.village_id == VillageBoundaryVillageLinks.village_id,
                VillageBoundaryCsvMatchReview.review_status == "mapped",
            )),
        ).label("confirmed"),
    ).join(
        VillageBoundaries,
        VillageBoundaries.objectid == VillageBoundaryVillageLinks.boundary_objectid,
    ).where(VillageBoundaryVillageLinks.village_id.in_(ids), VillageBoundaries.gis_object.isnot(None))
    links = (await session.execute(direct.union(shared).order_by("village_id", "objectid"))).mappings().all()
    unique_links: dict[tuple[int, int], dict[str, Any]] = {}
    for link in links:
        key = (int(link["village_id"]), int(link["objectid"]))
        candidate = {
            "objectid": int(link["objectid"]), "name": link["name"], "ac_no": int(link["ac_no"]),
            "primary_village_id": link["primary_village_id"],
            "match_method": link["match_method"], "confirmed": bool(link["confirmed"]),
        }
        previous = unique_links.get(key)
        if previous is None or (candidate["confirmed"] and not previous["confirmed"]) or candidate["match_method"] == "primary_village_id":
            unique_links[key] = candidate
    for (village_id, _), boundary in unique_links.items():
        boundary_by_village.setdefault(village_id, []).append(boundary)
    return boundary_by_village


async def list_villages(
    session: AsyncSession,
    *,
    q: str | None = None,
    ac_no: int | None = None,
    district_code: int | None = None,
    is_active: str | None = "all",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = []
    active_clause = _is_active_where(Villages.is_active, is_active)
    if active_clause is not None:
        filters.append(active_clause)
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
            Villages.locality_type,
            Villages.is_active,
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

    boundary_by_village = await _village_boundary_links(session, [int(row["village_id"]) for row in rows])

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
            "locality_type": row["locality_type"] or "unknown",
            "is_active": bool(row["is_active"]),
            "has_geometry": bool(row["has_geometry"]),
            "booth_count": int(row["booth_count"] or 0),
            "boundaries": boundary_by_village.get(int(row["village_id"]), []),
            # Fields not in active ORM schema — explicit nulls for FE compatibility
            "village_lgd": None,
            "habitation_status": None,
            "identity_disambiguator": None,
        }
        for row in rows
    ]
    return {
        "available": True,
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
    }


async def get_village_geometry(session: AsyncSession, village_id: int) -> dict[str, Any] | None:
    row = (await session.execute(select(
        Villages.village_id, Villages.name, Villages.ac_no,
        ST_AsGeoJSON(Villages.gis_object).label("geometry"),
    ).where(Villages.village_id == village_id))).mappings().first()
    if row is None:
        return None
    return {
        "village_id": int(row["village_id"]), "name": row["name"], "ac_no": int(row["ac_no"]),
        "geometry": json.loads(row["geometry"]) if row["geometry"] else None,
    }


async def get_village(session: AsyncSession, village_id: int) -> dict[str, Any] | None:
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
                Villages.locality_type,
                Villages.is_active,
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
        "locality_type": row["locality_type"] or "unknown",
        "is_active": bool(row["is_active"]),
        "has_geometry": bool(row["has_geometry"]),
        "booth_count": booth_count,
        "village_lgd": None,
        "habitation_status": None,
        "identity_disambiguator": None,
    }


_LOCALITY_TYPES = frozenset({"village", "city_town", "ward", "area", "unknown"})


def _normalize_locality_type(value: str | None) -> str:
    cleaned = (value or "unknown").strip().lower() or "unknown"
    if cleaned not in _LOCALITY_TYPES:
        raise ValueError(
            "locality_type must be one of: village, city_town, ward, area, unknown"
        )
    return cleaned


async def create_village(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    name: str,
    ac_no: int,
    village_code: str | None = None,
    sentiment: str | None = None,
    locality_type: str = "unknown",
    is_active: bool = True,
) -> dict[str, Any]:
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Locality name is required.")
    locality = _normalize_locality_type(locality_type)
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
        raise ValueError(f'Locality "{cleaned}" already exists in AC {ac_no}.')

    record = Villages(
        ac_no=ac_no,
        name=cleaned,
        village_code=code,
        sentiment=(sentiment or "").strip() or None,
        locality_type=locality,
        is_active=bool(is_active),
    )
    session.add(record)
    await session.flush()
    after = await get_village(session, int(record.village_id))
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
        reason="Created village",
    )
    await session.commit()
    return after


async def delete_village(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    village_id: int,
    _commit: bool = True,
) -> dict[str, Any]:
    record = (
        await session.execute(
            select(Villages).where(Villages.village_id == village_id).with_for_update()
        )
    ).scalars().first()
    if record is None:
        raise LookupError(f"Locality village_id={village_id} was not found.")
    before = {
        "village_id": int(record.village_id),
        "name": record.name,
        "ac_no": int(record.ac_no),
        "village_code": record.village_code,
        "sentiment": record.sentiment,
        "locality_type": getattr(record, "locality_type", None) or "unknown",
    }
    try:
        await session.delete(record)
        # Foreign keys protect linked booths, polling stations, boundaries,
        # contacts and calls. Never cascade-delete these records through this API.
        await session.flush()
        await record_admin_audit(
            session,
            acting_root_admin=acting_root_admin,
            action="VILLAGE_DELETE",
            entity_type="village",
            entity_id=village_id,
            previous_value=before,
            updated_value={"village_id": village_id, "deleted": True},
            reason="Deleted locality from Root Admin list",
        )
        if _commit:
            await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        code = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
        if code == "23503":
            raise LocalityInUseError(
                "This locality is linked to other records. Reassign or unlink its booths, "
                "polling stations, boundaries, contacts or calls before deleting it."
            ) from exc
        raise
    except Exception:
        await session.rollback()
        raise
    return {"village_id": village_id, "deleted": True}


async def bulk_delete_villages(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    village_ids: list[int],
) -> dict[str, Any]:
    if not 1 <= len(village_ids) <= MAX_PAGE_SIZE or len(set(village_ids)) != len(village_ids):
        raise ValueError("Select 1–100 unique localities to delete.")
    try:
        rows = (await session.execute(
            select(
                Villages.village_id, Villages.name, Villages.ac_no,
                Villages.village_code, Villages.sentiment, Villages.locality_type,
            )
            .where(Villages.village_id.in_(village_ids))
            .order_by(Villages.village_id)
            .with_for_update()
        )).mappings().all()
        found = {int(row["village_id"]) for row in rows}
        missing = sorted(set(village_ids) - found)
        if missing:
            raise LookupError(f"Localities were not found: {', '.join(map(str, missing))}.")

        # Core statements avoid per-row ORM deletes and audit flushes. Foreign
        # keys still reject the entire DELETE when any locality is referenced.
        await session.execute(
            delete(Villages.__table__).where(Villages.village_id.in_(village_ids))
        )
        audit_rows = []
        for row in rows:
            village_id = int(row["village_id"])
            entity = {"entity_type": "village", "entity_id": village_id}
            audit_rows.append({
                "acting_root_admin_id": int(acting_root_admin["root_admin_id"]),
                "acting_username": str(acting_root_admin["username"]),
                "target_user_pid": None,
                "action": "VILLAGE_DELETE",
                "outcome": "SUCCESS",
                "entity_type": "village",
                "entity_id": str(village_id),
                "previous_value": {**dict(row), "locality_type": row["locality_type"] or "unknown", **entity},
                "updated_value": {"village_id": village_id, "deleted": True, **entity},
                "reason": "Deleted locality from Root Admin list",
            })
        await session.execute(insert(RootAdminAuditLogs.__table__).values(audit_rows))
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        code = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
        if code == "23503":
            raise LocalityInUseError(
                "One or more selected localities are linked to other records. "
                "Reassign or unlink their booths, polling stations, boundaries, contacts "
                "or calls first. No localities were deleted."
            ) from exc
        raise
    except Exception:
        await session.rollback()
        raise
    return {"deleted_count": len(village_ids), "village_ids": village_ids}


async def update_village(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    village_id: int,
    ac_no: int | None = None,
    reason: str | None = None,
    name: str | None = None,
    village_code: str | None = None,
    sentiment: str | None = None,
    locality_type: str | None = None,
    clear_village_code: bool = False,
    clear_sentiment: bool = False,
    is_active: bool | None = None,
) -> dict[str, Any]:
    record = (
        await session.execute(
            select(Villages).where(Villages.village_id == village_id).with_for_update()
        )
    ).scalars().first()
    if record is None:
        raise LookupError(f"Locality village_id={village_id} was not found.")

    before = {
        "village_id": int(record.village_id),
        "name": record.name,
        "ac_no": int(record.ac_no),
        "village_code": record.village_code,
        "sentiment": record.sentiment,
        "locality_type": getattr(record, "locality_type", None) or "unknown",
        "is_active": bool(record.is_active),
    }

    target_ac = int(ac_no) if ac_no is not None else int(record.ac_no)
    ac_changed = target_ac != int(record.ac_no)
    if ac_changed:
        if not reason or not reason.strip():
            raise ValueError("A reason is required when changing a locality's AC.")
        ac = (await session.execute(select(Ac.ac_no).where(Ac.ac_no == target_ac))).first()
        if ac is None:
            raise ValueError(f"Constituency ac_no={target_ac} was not found.")

    if name is not None or ac_changed:
        cleaned = name.strip() if name is not None else record.name
        if not cleaned:
            raise ValueError("Locality name is required.")
        name_conflict = (
            await session.execute(
                select(Villages.village_id).where(
                    Villages.ac_no == target_ac,
                    Villages.name == cleaned,
                    Villages.village_id != village_id,
                )
            )
        ).first()
        if name_conflict is not None:
            raise ValueError(f'Locality "{cleaned}" already exists in AC {target_ac}.')
        record.name = cleaned

    record.ac_no = target_ac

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

    if locality_type is not None:
        record.locality_type = _normalize_locality_type(locality_type)
    if is_active is not None:
        record.is_active = bool(is_active)

    await session.flush()
    after = await get_village(session, village_id)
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
            "locality_type": after["locality_type"],
            "entity_label": f"{after['name']} (AC {after['ac_no']})",
        },
        reason=reason.strip() if reason and reason.strip() else "Updated locality",
    )
    await session.commit()
    return after


# ---------------------------------------------------------------------------
