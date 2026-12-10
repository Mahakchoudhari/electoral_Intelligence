"""Root Admin GIS boundary read APIs (Phase 1 — list/detail/preview only)."""

from __future__ import annotations

import json
from typing import Any, Literal

from geoalchemy2 import Geography
from geoalchemy2.functions import ST_Area, ST_AsGeoJSON, ST_IsValid, ST_NPoints, ST_SimplifyPreserveTopology
from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from electoral_db.models import Ac, Districts, VillageBoundaries, Villages

MAX_PAGE_SIZE = 100
PREVIEW_TOLERANCE = 0.0003  # degrees ≈ ~30m at equator; keeps payloads small


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or 50)))
    return page, page_size


def _as_text(column):
    return cast(column, String)


def _parse_geojson(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


async def list_boundaries(
    session: AsyncSession,
    *,
    q: str | None = None,
    ac_no: int | None = None,
    district_code: int | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """List village_boundaries metadata only — never ship full GeoJSON blobs."""
    page, page_size = _clamp_page(page, page_size)
    filters = []
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                VillageBoundaries.name.ilike(pattern),
                VillageBoundaries.alternate_name.ilike(pattern),
                _as_text(VillageBoundaries.objectid).ilike(pattern),
                _as_text(VillageBoundaries.vil_lgd).ilike(pattern),
            )
        )
    if ac_no is not None:
        filters.append(VillageBoundaries.ac_no == ac_no)
    if district_code is not None:
        filters.append(VillageBoundaries.district_code == district_code)

    # GeometryType / ST_GeometryType + ST_IsValid / ST_NPoints / ST_Area via SQL
    geom_type_expr = func.GeometryType(VillageBoundaries.gis_object)
    is_valid_expr = ST_IsValid(VillageBoundaries.gis_object)
    vertex_expr = ST_NPoints(VillageBoundaries.gis_object)
    # geography cast for approximate area in m² → km²
    area_expr = ST_Area(cast(VillageBoundaries.gis_object, Geography)) / 1_000_000.0

    base = (
        select(
            VillageBoundaries.objectid,
            VillageBoundaries.village_id,
            VillageBoundaries.ac_no,
            VillageBoundaries.district_code,
            VillageBoundaries.vil_lgd,
            VillageBoundaries.name,
            VillageBoundaries.alternate_name,
            Villages.name.label("village_name"),
            Ac.name.label("ac_name"),
            Districts.name.label("district_name"),
            geom_type_expr.label("geom_type"),
            is_valid_expr.label("is_valid"),
            vertex_expr.label("vertex_count"),
            area_expr.label("area_sq_km"),
        )
        .select_from(VillageBoundaries)
        .outerjoin(Villages, Villages.village_id == VillageBoundaries.village_id)
        .outerjoin(Ac, Ac.ac_no == VillageBoundaries.ac_no)
        .outerjoin(Districts, Districts.district_code == VillageBoundaries.district_code)
    )
    if filters:
        base = base.where(and_(*filters))

    total_result = await session.execute(
        select(func.count()).select_from(base.order_by(None).subquery())
    )
    total = int(total_result.scalar_one() or 0)

    rows = (
        await session.execute(
            base.order_by(VillageBoundaries.objectid.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).mappings().all()

    items = []
    for row in rows:
        geom_type = row["geom_type"]
        # Normalize ST_GeometryType / GeometryType output (e.g. ST_MultiPolygon → MultiPolygon)
        if isinstance(geom_type, str) and geom_type.startswith("ST_"):
            geom_type = geom_type[3:]
        items.append(
            {
                "objectid": int(row["objectid"]),
                "name": row["name"],
                "alternate_name": row["alternate_name"],
                "ac_no": int(row["ac_no"]) if row["ac_no"] is not None else None,
                "ac_name": row["ac_name"],
                "district_code": int(row["district_code"]) if row["district_code"] is not None else None,
                "district_name": row["district_name"],
                "village_id": int(row["village_id"]) if row["village_id"] is not None else None,
                "village_name": row["village_name"],
                "vil_lgd": int(row["vil_lgd"]) if row["vil_lgd"] is not None else None,
                "v_lgd": int(row["vil_lgd"]) if row["vil_lgd"] is not None else None,
                "geom_type": geom_type,
                "is_valid": bool(row["is_valid"]) if row["is_valid"] is not None else None,
                "vertex_count": int(row["vertex_count"]) if row["vertex_count"] is not None else None,
                "area_sq_km": float(row["area_sq_km"]) if row["area_sq_km"] is not None else None,
                "linked": row["village_id"] is not None,
                # Explicit: list never includes full geometry
                "gis_object": None,
            }
        )

    return {"items": items, "page": page, "page_size": page_size, "total": total, "layer": "village_boundaries"}


async def get_boundary(
    session: AsyncSession,
    objectid: int,
    *,
    include_geojson: Literal["none", "preview", "full"] = "preview",
) -> dict[str, Any] | None:
    geom_type_expr = func.GeometryType(VillageBoundaries.gis_object)
    is_valid_expr = ST_IsValid(VillageBoundaries.gis_object)
    vertex_expr = ST_NPoints(VillageBoundaries.gis_object)
    area_expr = ST_Area(cast(VillageBoundaries.gis_object, Geography)) / 1_000_000.0

    cols = [
        VillageBoundaries.objectid,
        VillageBoundaries.village_id,
        VillageBoundaries.ac_no,
        VillageBoundaries.district_code,
        VillageBoundaries.vil_lgd,
        VillageBoundaries.name,
        VillageBoundaries.alternate_name,
        VillageBoundaries.source_properties,
        Villages.name.label("village_name"),
        Ac.name.label("ac_name"),
        Districts.name.label("district_name"),
        geom_type_expr.label("geom_type"),
        is_valid_expr.label("is_valid"),
        vertex_expr.label("vertex_count"),
        area_expr.label("area_sq_km"),
    ]

    if include_geojson == "preview":
        cols.append(
            ST_AsGeoJSON(
                ST_SimplifyPreserveTopology(VillageBoundaries.gis_object, PREVIEW_TOLERANCE)
            ).label("geojson")
        )
    elif include_geojson == "full":
        cols.append(ST_AsGeoJSON(VillageBoundaries.gis_object).label("geojson"))

    row = (
        await session.execute(
            select(*cols)
            .select_from(VillageBoundaries)
            .outerjoin(Villages, Villages.village_id == VillageBoundaries.village_id)
            .outerjoin(Ac, Ac.ac_no == VillageBoundaries.ac_no)
            .outerjoin(Districts, Districts.district_code == VillageBoundaries.district_code)
            .where(VillageBoundaries.objectid == objectid)
        )
    ).mappings().first()
    if row is None:
        return None

    geom_type = row["geom_type"]
    if isinstance(geom_type, str) and geom_type.startswith("ST_"):
        geom_type = geom_type[3:]

    gis_object = None
    if include_geojson != "none":
        gis_object = _parse_geojson(row.get("geojson"))

    boundary = {
        "objectid": int(row["objectid"]),
        "name": row["name"],
        "alternate_name": row["alternate_name"],
        "ac_no": int(row["ac_no"]) if row["ac_no"] is not None else None,
        "ac_name": row["ac_name"],
        "district_code": int(row["district_code"]) if row["district_code"] is not None else None,
        "district_name": row["district_name"],
        "village_id": int(row["village_id"]) if row["village_id"] is not None else None,
        "village_name": row["village_name"],
        "vil_lgd": int(row["vil_lgd"]) if row["vil_lgd"] is not None else None,
        "v_lgd": int(row["vil_lgd"]) if row["vil_lgd"] is not None else None,
        "geom_type": geom_type,
        "is_valid": bool(row["is_valid"]) if row["is_valid"] is not None else None,
        "vertex_count": int(row["vertex_count"]) if row["vertex_count"] is not None else None,
        "area_sq_km": float(row["area_sq_km"]) if row["area_sq_km"] is not None else None,
        "linked": row["village_id"] is not None,
        "source_properties": row["source_properties"],
        "gis_object": gis_object,
        "geojson_mode": include_geojson,
        "read_only": True,
    }
    return {
        "boundary": boundary,
        "read_only": True,
        "strictGeometryValidation": True,
    }
