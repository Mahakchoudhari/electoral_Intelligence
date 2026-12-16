"""Root Admin polling services — physical stations and election booths.

Schema constraints (no invented columns):
- polling_stations: ps_id, ac_no, name, location, village_id; non-unique lookup index on (ac_no, village_id, lower(btrim(name)))
- election_booths: booth_id, election_id, ac_no, booth_no(TEXT), ps_id, village_id,
  source_file, source_line
- Hierarchy: District → AC → Locality(villages) → Polling Station → Election Booth
- No station_code, address, booth_history
- Constituency reassignment and destructive deletion are disabled
"""

from __future__ import annotations

import json
from typing import Any

from geoalchemy2.elements import WKTElement
from geoalchemy2.functions import ST_AsGeoJSON
from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from electoral_db.models import (
    Ac,
    ElectionBooths,
    Elections,
    PollingStations,
    Villages,
)

from .audit import record_admin_audit
from .geography import _is_active_where
from .polling_identity.duplicate_validation import is_ac_name_unique_violation

MAX_PAGE_SIZE = 100
BOOTH_HISTORY_UNAVAILABLE_REASON = "booth_history table not in active schema"


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or 50)))
    return page, page_size


def _as_text(column):
    return cast(column, String)


def _has_geometry_expr(column):
    return column.isnot(None)


def _point_wkt(lat: float | None, lng: float | None) -> WKTElement | None:
    if lat is None or lng is None:
        return None
    if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        raise ValueError("Coordinates must be valid WGS84 latitude/longitude.")
    return WKTElement(f"POINT({lng} {lat})", srid=4326)


def _parse_geojson(raw: Any) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError):
        return None


def _coords_from_geojson(location: dict[str, Any] | None) -> tuple[float | None, float | None]:
    if not location or location.get("type") != "Point":
        return None, None
    coords = location.get("coordinates")
    if not isinstance(coords, (list, tuple)) or len(coords) < 2:
        return None, None
    try:
        lng = float(coords[0])
        lat = float(coords[1])
    except (TypeError, ValueError):
        return None, None
    return lat, lng


async def _scalar_count(session: AsyncSession, stmt: Select) -> int:
    result = await session.execute(stmt)
    return int(result.scalar_one() or 0)


async def _require_ac(session: AsyncSession, ac_no: int) -> Ac:
    record = (await session.execute(select(Ac).where(Ac.ac_no == ac_no))).scalars().first()
    if record is None:
        raise LookupError(f"Constituency ac_no={ac_no} was not found.")
    return record


async def _require_election(session: AsyncSession, election_id: int) -> Elections:
    record = (
        await session.execute(select(Elections).where(Elections.election_id == election_id))
    ).scalars().first()
    if record is None:
        raise LookupError(f"Election election_id={election_id} was not found.")
    return record


async def _require_station(session: AsyncSession, ps_id: int) -> PollingStations:
    record = (
        await session.execute(select(PollingStations).where(PollingStations.ps_id == ps_id))
    ).scalars().first()
    if record is None:
        raise LookupError(f"Polling station ps_id={ps_id} was not found.")
    return record


async def _require_village(session: AsyncSession, village_id: int, *, ac_no: int | None = None) -> Villages:
    record = (
        await session.execute(select(Villages).where(Villages.village_id == village_id))
    ).scalars().first()
    if record is None:
        raise LookupError(f"Locality village_id={village_id} was not found.")
    if ac_no is not None and int(record.ac_no) != int(ac_no):
        raise ValueError(
            f"Locality village_id={village_id} belongs to ac_no={record.ac_no}, not ac_no={ac_no}."
        )
    return record


def _assert_booth_locality_matches_station(
    station: PollingStations,
    *,
    village_id: int | None,
) -> None:
    """Reject booth locality that conflicts with the station's linked locality."""
    station_village_id = getattr(station, "village_id", None)
    if station_village_id is None or village_id is None:
        return
    if int(station_village_id) != int(village_id):
        raise ValueError(
            f"Booth locality village_id={village_id} conflicts with polling station "
            f"ps_id={station.ps_id} locality village_id={station_village_id}."
        )


def _station_item(row: Any) -> dict[str, Any]:
    location = _parse_geojson(row["location_geojson"])
    lat, lng = _coords_from_geojson(location)
    village_id = int(row["village_id"]) if row.get("village_id") is not None else None
    return {
        "ps_id": int(row["ps_id"]),
        "ac_no": int(row["ac_no"]),
        "ac_name": row["ac_name"],
        "name": row["name"],
        "village_id": village_id,
        "village_name": row.get("village_name"),
        "has_coords": location is not None,
        "location": location,
        "lat": lat,
        "lng": lng,
        "booth_count": int(row["booth_count"] or 0),
        "is_active": bool(row.get("is_active", True)),
        # Explicitly unavailable schema fields — do not invent values
        "station_code": None,
        "address": None,
        "normalized_name": None,
        "identity_disambiguator": None,
        "station_code_available": False,
        "address_available": False,
    }


# ---------------------------------------------------------------------------
# Polling stations
# ---------------------------------------------------------------------------


async def list_polling_stations(
    session: AsyncSession,
    *,
    q: str | None = None,
    ac_no: int | None = None,
    has_coords: str | None = None,
    is_active: str | None = "all",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = []
    active_clause = _is_active_where(PollingStations.is_active, is_active)
    if active_clause is not None:
        filters.append(active_clause)
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                PollingStations.name.ilike(pattern),
                _as_text(PollingStations.ps_id).ilike(pattern),
                _as_text(PollingStations.ac_no).ilike(pattern),
                Ac.name.ilike(pattern),
            )
        )
    if ac_no is not None:
        filters.append(PollingStations.ac_no == ac_no)
    coords_filter = (has_coords or "ALL").upper()
    if coords_filter == "MAPPED":
        filters.append(PollingStations.location.isnot(None))
    elif coords_filter == "MISSING":
        filters.append(PollingStations.location.is_(None))

    booth_count_sq = (
        select(ElectionBooths.ps_id, func.count().label("booth_count"))
        .where(ElectionBooths.ps_id.isnot(None))
        .group_by(ElectionBooths.ps_id)
        .subquery()
    )

    base = (
        select(
            PollingStations.ps_id,
            PollingStations.ac_no,
            PollingStations.name,
            PollingStations.village_id,
            PollingStations.is_active,
            Ac.name.label("ac_name"),
            Villages.name.label("village_name"),
            ST_AsGeoJSON(PollingStations.location).label("location_geojson"),
            func.coalesce(booth_count_sq.c.booth_count, 0).label("booth_count"),
        )
        .select_from(PollingStations)
        .outerjoin(Ac, Ac.ac_no == PollingStations.ac_no)
        .outerjoin(Villages, Villages.village_id == PollingStations.village_id)
        .outerjoin(booth_count_sq, booth_count_sq.c.ps_id == PollingStations.ps_id)
    )
    if filters:
        base = base.where(and_(*filters))

    total = await _scalar_count(
        session, select(func.count()).select_from(base.order_by(None).subquery())
    )
    rows = (
        await session.execute(
            base.order_by(PollingStations.ps_id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).mappings().all()

    return {
        "items": [_station_item(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "schema_notes": {
            "station_code_available": False,
            "address_available": False,
            "unique_constraint": None,
            "lookup_index": "(ac_no, village_id, lower(btrim(name)))",
        },
    }


async def get_polling_station(session: AsyncSession, ps_id: int) -> dict[str, Any] | None:
    booth_count = await _scalar_count(
        session,
        select(func.count())
        .select_from(ElectionBooths)
        .where(ElectionBooths.ps_id == ps_id),
    )
    row = (
        await session.execute(
            select(
                PollingStations.ps_id,
                PollingStations.ac_no,
                PollingStations.name,
                PollingStations.village_id,
                Ac.name.label("ac_name"),
                Villages.name.label("village_name"),
                ST_AsGeoJSON(PollingStations.location).label("location_geojson"),
            )
            .outerjoin(Ac, Ac.ac_no == PollingStations.ac_no)
            .outerjoin(Villages, Villages.village_id == PollingStations.village_id)
            .where(PollingStations.ps_id == ps_id)
        )
    ).mappings().first()
    if row is None:
        return None
    item = _station_item({**row, "booth_count": booth_count})
    return item


async def create_polling_station(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    ac_no: int,
    name: str,
    lat: float | None = None,
    lng: float | None = None,
    village_id: int | None = None,
    is_active: bool = True,
) -> dict[str, Any]:
    await _require_ac(session, ac_no)
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Station name is required.")

    location = _point_wkt(lat, lng) if lat is not None and lng is not None else None
    if (lat is None) ^ (lng is None):
        raise ValueError("Both lat and lng are required to set coordinates.")

    linked_village_id = None
    if village_id is not None:
        await _require_village(session, village_id, ac_no=ac_no)
        linked_village_id = int(village_id)

    matches = (
        await session.execute(
            select(PollingStations.ps_id, PollingStations.village_id).where(
                PollingStations.ac_no == ac_no,
                func.lower(func.trim(PollingStations.name)) == cleaned.lower(),
            )
        )
    ).all()
    for m_ps_id, m_village_id in matches:
        if linked_village_id is None:
            raise ValueError(
                f'A polling station named "{cleaned}" already exists in AC {ac_no} (ps_id={m_ps_id}); '
                "assign a verified village to allow identical station names across different villages."
            )
        if m_village_id is None or int(m_village_id) == linked_village_id:
            raise ValueError(
                f'A polling station named "{cleaned}" already exists in AC {ac_no} '
                f'in the same or unverified village (ps_id={m_ps_id}).'
            )

    record = PollingStations(
        ac_no=ac_no,
        name=cleaned,
        location=location,
        village_id=linked_village_id,
        is_active=bool(is_active),
    )
    session.add(record)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        if is_ac_name_unique_violation(exc):
            raise ValueError(
                f'Database constraint uq_polling_station_ac_name (ac_no, name) prevents '
                f'creating "{cleaned}" across different villages in AC {ac_no} until schema approval.'
            ) from exc
        raise

    detail = await get_polling_station(session, int(record.ps_id))
    assert detail is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="POLLING_STATION_CREATE",
        entity_type="polling_station",
        entity_id=detail["ps_id"],
        previous_value=None,
        updated_value={
            "ps_id": detail["ps_id"],
            "ac_no": detail["ac_no"],
            "name": detail["name"],
            "village_id": detail["village_id"],
            "has_coords": detail["has_coords"],
            "entity_label": f"{detail['name']} (PS-{detail['ps_id']})",
        },
        reason="Created physical polling station",
    )
    await session.commit()
    return detail


async def update_polling_station(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    ps_id: int,
    name: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    clear_location: bool = False,
    village_id: int | None = None,
    clear_village_id: bool = False,
    is_active: bool | None = None,
) -> dict[str, Any]:
    record = await _require_station(session, ps_id)
    before = await get_polling_station(session, ps_id)
    assert before is not None

    if clear_location:
        record.location = None
    elif lat is not None or lng is not None:
        if lat is None or lng is None:
            raise ValueError("Both lat and lng are required to set coordinates.")
        record.location = _point_wkt(lat, lng)

    if clear_village_id:
        record.village_id = None
    elif village_id is not None:
        await _require_village(session, village_id, ac_no=int(record.ac_no))
        record.village_id = int(village_id)
    if is_active is not None:
        record.is_active = bool(is_active)

    effective_village_id = (
        int(record.village_id) if record.village_id is not None else None
    )
    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Station name is required.")
        matches = (
            await session.execute(
                select(PollingStations.ps_id, PollingStations.village_id).where(
                    PollingStations.ac_no == record.ac_no,
                    func.lower(func.trim(PollingStations.name)) == cleaned.lower(),
                    PollingStations.ps_id != ps_id,
                )
            )
        ).all()
        for m_ps_id, m_village_id in matches:
            if effective_village_id is None:
                raise ValueError(
                    f'A polling station named "{cleaned}" already exists in AC {record.ac_no} '
                    f'(ps_id={m_ps_id}); assign a verified village before reusing this name.'
                )
            if m_village_id is None or int(m_village_id) == effective_village_id:
                raise ValueError(
                    f'A polling station named "{cleaned}" already exists in AC {record.ac_no} '
                    f'in the same or unverified village (ps_id={m_ps_id}).'
                )
        record.name = cleaned

    # ac_no reassignment intentionally unsupported
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        if is_ac_name_unique_violation(exc):
            raise ValueError(
                f'Database constraint uq_polling_station_ac_name (ac_no, name) prevents '
                f'renaming to "{record.name}" across different villages in AC {record.ac_no} until schema approval.'
            ) from exc
        raise
    after = await get_polling_station(session, ps_id)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="POLLING_STATION_UPDATE",
        entity_type="polling_station",
        entity_id=ps_id,
        previous_value={
            "ps_id": before["ps_id"],
            "ac_no": before["ac_no"],
            "name": before["name"],
            "village_id": before["village_id"],
            "has_coords": before["has_coords"],
            "lat": before["lat"],
            "lng": before["lng"],
        },
        updated_value={
            "ps_id": after["ps_id"],
            "ac_no": after["ac_no"],
            "name": after["name"],
            "village_id": after["village_id"],
            "has_coords": after["has_coords"],
            "lat": after["lat"],
            "lng": after["lng"],
            "entity_label": f"{after['name']} (PS-{after['ps_id']})",
        },
        reason="Updated physical polling station",
    )
    await session.commit()
    return after


# ---------------------------------------------------------------------------
# Election booths
# ---------------------------------------------------------------------------


def _booth_item(row: Any) -> dict[str, Any]:
    station_location = _parse_geojson(row.get("station_location_geojson"))
    lat, lng = _coords_from_geojson(station_location)
    village_id = int(row["village_id"]) if row["village_id"] is not None else None
    return {
        "booth_id": int(row["booth_id"]),
        "election_id": int(row["election_id"]),
        "election_year": int(row["election_year"]) if row["election_year"] is not None else None,
        "election_type": row["election_type"],
        "election_name": row["election_name"]
        or (
            f"{row['election_year']} {row['election_type']}"
            if row["election_year"] is not None
            else f"Election #{row['election_id']}"
        ),
        "ac_no": int(row["ac_no"]),
        "ac_name": row["ac_name"],
        "booth_no": str(row["booth_no"]),
        "booth_name": row.get("booth_name"),
        "ps_id": int(row["ps_id"]) if row["ps_id"] is not None else None,
        "station_name": row["station_name"],
        "village_id": village_id,
        "village_name": row["village_name"],
        "source_file": row["source_file"],
        "source_line": int(row["source_line"]) if row["source_line"] is not None else None,
        "has_station_coords": station_location is not None,
        "station_location": station_location,
        "lat": lat,
        "lng": lng,
        # Explicitly unavailable
        "area_type": None,
        "station_name_override": None,
        "area_type_available": False,
        "booth_history_available": False,
        "is_active": bool(row.get("is_active", True)),
    }


async def list_election_booths(
    session: AsyncSession,
    *,
    q: str | None = None,
    election_id: int | None = None,
    ac_no: int | None = None,
    ps_id: int | None = None,
    village_id: int | None = None,
    is_active: str | None = "all",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = []
    active_clause = _is_active_where(ElectionBooths.is_active, is_active)
    if active_clause is not None:
        filters.append(active_clause)
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                ElectionBooths.booth_no.ilike(pattern),
                _as_text(ElectionBooths.booth_id).ilike(pattern),
                PollingStations.name.ilike(pattern),
                Villages.name.ilike(pattern),
                Ac.name.ilike(pattern),
            )
        )
    if election_id is not None:
        filters.append(ElectionBooths.election_id == election_id)
    if ac_no is not None:
        filters.append(ElectionBooths.ac_no == ac_no)
    if ps_id is not None:
        filters.append(ElectionBooths.ps_id == ps_id)
    if village_id is not None:
        filters.append(ElectionBooths.village_id == village_id)

    base = (
        select(
            ElectionBooths.booth_id,
            ElectionBooths.election_id,
            ElectionBooths.ac_no,
            ElectionBooths.booth_no,
            ElectionBooths.booth_name,
            ElectionBooths.ps_id,
            ElectionBooths.village_id,
            ElectionBooths.source_file,
            ElectionBooths.source_line,
            ElectionBooths.is_active,
            Elections.election_year,
            Elections.election_type,
            Elections.election_name,
            Ac.name.label("ac_name"),
            PollingStations.name.label("station_name"),
            ST_AsGeoJSON(PollingStations.location).label("station_location_geojson"),
            Villages.name.label("village_name"),
        )
        .select_from(ElectionBooths)
        .outerjoin(Elections, Elections.election_id == ElectionBooths.election_id)
        .outerjoin(Ac, Ac.ac_no == ElectionBooths.ac_no)
        .outerjoin(PollingStations, PollingStations.ps_id == ElectionBooths.ps_id)
        .outerjoin(Villages, Villages.village_id == ElectionBooths.village_id)
    )
    if filters:
        base = base.where(and_(*filters))

    total = await _scalar_count(
        session, select(func.count()).select_from(base.order_by(None).subquery())
    )
    rows = (
        await session.execute(
            base.order_by(
                ElectionBooths.election_id.desc(),
                ElectionBooths.ac_no.asc(),
                ElectionBooths.booth_id.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).mappings().all()

    return {
        "items": [_booth_item(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "schema_notes": {
            "area_type_available": False,
            "booth_history_available": False,
            "booth_history_unavailable_reason": BOOTH_HISTORY_UNAVAILABLE_REASON,
            "booth_no_type": "TEXT",
            "booth_name_available": True,
        },
    }


async def get_election_booth(session: AsyncSession, booth_id: int) -> dict[str, Any] | None:
    row = (
        await session.execute(
            select(
                ElectionBooths.booth_id,
                ElectionBooths.election_id,
                ElectionBooths.ac_no,
                ElectionBooths.booth_no,
                ElectionBooths.booth_name,
                ElectionBooths.ps_id,
                ElectionBooths.village_id,
                ElectionBooths.source_file,
                ElectionBooths.source_line,
                Elections.election_year,
                Elections.election_type,
                Elections.election_name,
                Ac.name.label("ac_name"),
                PollingStations.name.label("station_name"),
                ST_AsGeoJSON(PollingStations.location).label("station_location_geojson"),
                Villages.name.label("village_name"),
            )
            .select_from(ElectionBooths)
            .outerjoin(Elections, Elections.election_id == ElectionBooths.election_id)
            .outerjoin(Ac, Ac.ac_no == ElectionBooths.ac_no)
            .outerjoin(PollingStations, PollingStations.ps_id == ElectionBooths.ps_id)
            .outerjoin(Villages, Villages.village_id == ElectionBooths.village_id)
            .where(ElectionBooths.booth_id == booth_id)
        )
    ).mappings().first()
    if row is None:
        return None
    return _booth_item(row)


async def create_election_booth(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    election_id: int,
    ac_no: int,
    booth_no: str,
    booth_name: str | None = None,
    ps_id: int | None = None,
    village_id: int | None = None,
    source_file: str | None = None,
    source_line: int | None = None,
    is_active: bool = True,
) -> dict[str, Any]:
    await _require_election(session, election_id)
    await _require_ac(session, ac_no)
    cleaned_booth = booth_no.strip()
    if not cleaned_booth:
        raise ValueError("booth_no is required.")

    station = None
    if ps_id is not None:
        station = await _require_station(session, ps_id)
        if int(station.ac_no) != int(ac_no):
            raise ValueError(
                f"Polling station ps_id={ps_id} belongs to ac_no={station.ac_no}, not ac_no={ac_no}."
            )
    if village_id is not None:
        await _require_village(session, village_id, ac_no=ac_no)
    if station is not None:
        _assert_booth_locality_matches_station(station, village_id=village_id)

    # Soft uniqueness guard for new rows (existing historical duplicates are preserved)
    existing = (
        await session.execute(
            select(ElectionBooths.booth_id).where(
                ElectionBooths.election_id == election_id,
                ElectionBooths.ac_no == ac_no,
                ElectionBooths.booth_no == cleaned_booth,
            )
        )
    ).first()
    if existing is not None:
        raise ValueError(
            f'Booth "{cleaned_booth}" already exists for AC {ac_no} in election {election_id}.'
        )

    resolved_source = source_file or "root_admin_manual_entry"
    cleaned_booth_name = booth_name.strip() if booth_name else None
    record = ElectionBooths(
        election_id=election_id,
        ac_no=ac_no,
        booth_no=cleaned_booth,
        booth_name=cleaned_booth_name or None,
        ps_id=ps_id,
        village_id=village_id,
        source_file=resolved_source,
        source_line=source_line,
        is_active=bool(is_active),
    )
    session.add(record)
    await session.flush()

    detail = await get_election_booth(session, int(record.booth_id))
    assert detail is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="ELECTION_BOOTH_CREATE",
        entity_type="election_booth",
        entity_id=detail["booth_id"],
        previous_value=None,
        updated_value={
            "booth_id": detail["booth_id"],
            "election_id": detail["election_id"],
            "ac_no": detail["ac_no"],
            "booth_no": detail["booth_no"],
            "booth_name": detail.get("booth_name"),
            "ps_id": detail["ps_id"],
            "village_id": detail["village_id"],
            "entity_label": f"Booth {detail['booth_no']} (AC {detail['ac_no']})",
        },
        reason="Created election booth mapping",
    )
    await session.commit()
    return detail


async def update_election_booth(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    booth_id: int,
    booth_name: str | None = None,
    clear_booth_name: bool = False,
    ps_id: int | None = None,
    clear_ps_id: bool = False,
    village_id: int | None = None,
    clear_village_id: bool = False,
    is_active: bool | None = None,
) -> dict[str, Any]:
    record = (
        await session.execute(select(ElectionBooths).where(ElectionBooths.booth_id == booth_id))
    ).scalars().first()
    if record is None:
        raise LookupError(f"Election booth booth_id={booth_id} was not found.")

    before = await get_election_booth(session, booth_id)
    assert before is not None

    if clear_booth_name:
        record.booth_name = None
    elif booth_name is not None:
        record.booth_name = booth_name.strip() or None

    if clear_ps_id:
        record.ps_id = None
    elif ps_id is not None:
        station = await _require_station(session, ps_id)
        if int(station.ac_no) != int(record.ac_no):
            raise ValueError(
                f"Polling station ps_id={ps_id} belongs to ac_no={station.ac_no}, "
                f"not booth ac_no={record.ac_no}."
            )
        record.ps_id = ps_id

    if clear_village_id:
        record.village_id = None
    elif village_id is not None:
        await _require_village(session, village_id, ac_no=int(record.ac_no))
        record.village_id = village_id

    effective_ps_id = None if clear_ps_id else (ps_id if ps_id is not None else record.ps_id)
    effective_village_id = (
        None if clear_village_id else (village_id if village_id is not None else record.village_id)
    )
    if effective_ps_id is not None:
        station = await _require_station(session, int(effective_ps_id))
        _assert_booth_locality_matches_station(
            station,
            village_id=int(effective_village_id) if effective_village_id is not None else None,
        )
    if is_active is not None:
        record.is_active = bool(is_active)

    await session.flush()
    after = await get_election_booth(session, booth_id)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="ELECTION_BOOTH_UPDATE",
        entity_type="election_booth",
        entity_id=booth_id,
        previous_value={
            "booth_id": before["booth_id"],
            "booth_name": before.get("booth_name"),
            "ps_id": before["ps_id"],
            "village_id": before["village_id"],
        },
        updated_value={
            "booth_id": after["booth_id"],
            "booth_name": after.get("booth_name"),
            "ps_id": after["ps_id"],
            "village_id": after["village_id"],
            "entity_label": f"Booth {after['booth_no']} (AC {after['ac_no']})",
        },
        reason="Updated election booth mapping",
    )
    await session.commit()
    return after


async def list_election_options(session: AsyncSession) -> dict[str, Any]:
    """Lightweight election list for polling filters (expanded in Phase 4)."""
    rows = (
        await session.execute(
            select(
                Elections.election_id,
                Elections.election_year,
                Elections.election_type,
                Elections.election_name,
            )
            .where(Elections.is_active.is_(True))
            .order_by(Elections.election_year.desc(), Elections.election_id.desc())
        )
    ).mappings().all()
    items = [
        {
            "election_id": int(row["election_id"]),
            "election_year": int(row["election_year"]),
            "election_type": row["election_type"],
            "election_name": row["election_name"]
            or f"{row['election_year']} {row['election_type']}",
        }
        for row in rows
    ]
    return {"items": items, "total": len(items)}
