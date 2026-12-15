"""Root Admin GIS boundary APIs — write-enabled against village_boundaries.

Supports create/update/validate, version history + rollback, GeoJSON import/export,
and advanced snap/split/merge. Geometry mutations insert a version row;
all mutations, including deletion, record an audit entry in the same transaction.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from geoalchemy2 import Geography
from geoalchemy2.functions import (
    ST_Area,
    ST_AsGeoJSON,
    ST_CollectionExtract,
    ST_GeomFromGeoJSON,
    ST_IsValid,
    ST_MakeValid,
    ST_Multi,
    ST_NPoints,
    ST_SetSRID,
    ST_SimplifyPreserveTopology,
    ST_Snap,
    ST_Union,
)
from sqlalchemy import BigInteger, String, and_, cast, delete, func, insert, literal, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from electoral_db.models import (
    Ac,
    Districts,
    RootAdminAuditLogs,
    VillageBoundaries,
    VillageBoundaryVersions,
    Villages,
)

from .audit import record_admin_audit
from .geography import _is_active_where

MAX_PAGE_SIZE = 100
PREVIEW_TOLERANCE = 0.0003  # degrees ≈ ~30m at equator; keeps payloads small
MAX_VERTICES = 50_000
MIN_AREA_SQ_KM = 1e-6
MAX_AREA_SQ_KM = 100_000.0
DEFAULT_SNAP_TOLERANCE_DEG = 0.00005  # ≈ 5m at equator
ENTITY_TYPE = "village_boundary"
ALLOWED_CHANGE_TYPES = frozenset({"create", "update", "rollback", "import", "split", "merge"})


class GisValidationError(ValueError):
    """Invalid geometry or request payload — maps to HTTP 422."""


class GisConflictError(RuntimeError):
    """Stale version or conflicting state — maps to HTTP 409."""


async def _guard_budhana_identity(
    session: AsyncSession, *, ac_no: int, name: str,
    geometry: dict[str, Any], source_properties: dict[str, Any] | None,
    village_id: int | None, objectid: int | None = None,
) -> None:
    """AC11 correction contract: no generated identities or silent polygon copies."""
    if int(ac_no) != 11:
        return
    if not name.strip() or re.fullmatch(r"(?:Locality|Imported boundary)\s+\d+", name.strip(), re.I):
        raise GisValidationError("Budhana boundaries require a source village name; generated placeholder names are not accepted.")
    props = source_properties or {}
    review = props.get("shared_boundary_review") or {}
    reviewed_shared = (
        isinstance(review, dict) and review.get("verified") is True
        and bool(str(review.get("evidence") or "").strip()) and village_id is not None
    )
    source_acs = props.get("ac_nos")
    if isinstance(source_acs, list) and source_acs and "11" not in {str(a) for a in source_acs} and not reviewed_shared:
        raise GisValidationError("Source AC metadata excludes Budhana; verify identity instead of applying a default AC.")
    # Serialize AC11 application writes so concurrent imports cannot pass the same
    # duplicate check before either transaction commits. No schema objects added.
    await session.execute(text("SELECT pg_advisory_xact_lock(17497,11)"))
    source_id = props.get("polygon_object_id")
    if source_id is not None:
        if not str(source_id).isdigit():
            raise GisValidationError("polygon_object_id must be a numeric source identifier.")
        source_id = int(source_id)
    duplicate = (await session.execute(text("""
        SELECT objectid, ac_no FROM public.village_boundaries
        WHERE (CAST(:objectid AS bigint) IS NULL OR objectid<>:objectid)
          AND (objectid=CAST(:source_id AS bigint) OR (
            gis_object && ST_SetSRID(ST_GeomFromGeoJSON(:geometry),4326)
            AND ST_Equals(gis_object,ST_SetSRID(ST_GeomFromGeoJSON(:geometry),4326))))
        ORDER BY (ac_no=11) DESC,objectid LIMIT 1
    """), {"objectid": objectid, "source_id": source_id, "geometry": _geometry_json(geometry)})).mappings().first()
    if duplicate and not (reviewed_shared and int(duplicate["ac_no"]) != 11):
        raise GisConflictError(
            f"Geometry already exists as boundary {duplicate['objectid']}; reuse its village links. "
            "A shared cross-AC boundary requires an explicit identity review with evidence."
        )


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


def _normalize_to_multipolygon(geometry: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(geometry, dict) or "type" not in geometry:
        raise GisValidationError("Geometry object is required.")
    geom_type = geometry.get("type")
    coords = geometry.get("coordinates")
    if geom_type == "Polygon":
        return {"type": "MultiPolygon", "coordinates": [coords]}
    if geom_type == "MultiPolygon":
        return {"type": "MultiPolygon", "coordinates": coords}
    raise GisValidationError(
        f'Unsupported geometry type "{geom_type}". Expected Polygon or MultiPolygon.'
    )


def _geometry_json(geometry: dict[str, Any]) -> str:
    normalized = _normalize_to_multipolygon(geometry)
    return json.dumps(normalized, separators=(",", ":"))


def _geom_expr_from_geojson(geometry: dict[str, Any]):
    """Build a PostGIS MultiPolygon(4326) expression from client GeoJSON."""
    payload = _geometry_json(geometry)
    return ST_Multi(
        ST_CollectionExtract(
            ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(payload), 4326)),
            3,
        )
    )


async def _validate_geometry_expr(
    session: AsyncSession,
    geometry: dict[str, Any],
) -> dict[str, Any]:
    """Dry-run PostGIS validation. Raises GisValidationError on failure."""
    try:
        geom_expr = _geom_expr_from_geojson(geometry)
    except GisValidationError:
        raise
    except Exception as exc:  # noqa: BLE001 — surface malformed GeoJSON as 422
        raise GisValidationError(f"Unable to parse GeoJSON geometry: {exc}") from exc

    row = (
        await session.execute(
            select(
                ST_IsValid(geom_expr).label("is_valid"),
                func.GeometryType(geom_expr).label("geom_type"),
                ST_NPoints(geom_expr).label("vertex_count"),
                (ST_Area(cast(geom_expr, Geography)) / 1_000_000.0).label("area_sq_km"),
                ST_AsGeoJSON(geom_expr).label("geojson"),
            )
        )
    ).mappings().one()

    errors: list[str] = []
    warnings: list[str] = []

    geom_type = row["geom_type"]
    if isinstance(geom_type, str) and geom_type.startswith("ST_"):
        geom_type = geom_type[3:]
    if geom_type not in {"MultiPolygon", "POLYGON", "MULTIPOLYGON"}:
        # GeometryType returns without ST_ prefix usually; normalize case
        if str(geom_type).upper() not in {"MULTIPOLYGON"}:
            errors.append(
                f'Geometry must be MultiPolygon after normalization; got "{geom_type}".'
            )

    if not bool(row["is_valid"]):
        errors.append("PostGIS ST_IsValid rejected the geometry (self-intersection or topology error).")

    vertex_count = int(row["vertex_count"] or 0)
    if vertex_count < 4:
        errors.append("Geometry requires at least 4 vertices (closed ring).")
    if vertex_count > MAX_VERTICES:
        errors.append(f"Geometry exceeds maximum vertex count ({MAX_VERTICES}).")

    area_sq_km = float(row["area_sq_km"] or 0.0)
    if area_sq_km < MIN_AREA_SQ_KM:
        errors.append(f"Geometry area {area_sq_km} sq km is below minimum ({MIN_AREA_SQ_KM}).")
    if area_sq_km > MAX_AREA_SQ_KM:
        errors.append(f"Geometry area {area_sq_km} sq km exceeds maximum ({MAX_AREA_SQ_KM}).")

    if errors:
        raise GisValidationError("; ".join(errors))

    if area_sq_km < 0.0001:
        warnings.append("Polygon area is near zero (< 0.0001 sq km).")

    return {
        "valid": True,
        "errors": [],
        "warnings": warnings,
        "geom_type": "MultiPolygon",
        "vertex_count": vertex_count,
        "area_sq_km": area_sq_km,
        "srid": 4326,
        "geojson": _parse_geojson(row["geojson"]),
    }


async def _current_version_no(session: AsyncSession, objectid: int) -> int:
    result = await session.execute(
        select(func.coalesce(func.max(VillageBoundaryVersions.version_no), 0)).where(
            VillageBoundaryVersions.objectid == objectid
        )
    )
    return int(result.scalar_one() or 0)


async def _assert_expected_version(
    session: AsyncSession,
    objectid: int,
    expected_version_no: int | None,
) -> int:
    current = await _current_version_no(session, objectid)
    if expected_version_no is None:
        raise GisValidationError("expected_version_no is required for concurrent geometry updates.")
    if int(expected_version_no) != current:
        raise GisConflictError(
            f"Stale boundary version for objectid={objectid}: "
            f"expected_version_no={expected_version_no} but current is {current}."
        )
    return current


async def _load_boundary_row(session: AsyncSession, objectid: int):
    row = (
        await session.execute(
            select(VillageBoundaries).where(VillageBoundaries.objectid == objectid)
        )
    ).scalars().first()
    if row is None:
        raise LookupError(f"Boundary objectid={objectid} was not found.")
    return row


async def _snapshot_dict(session: AsyncSession, objectid: int) -> dict[str, Any]:
    detail = await get_boundary(session, objectid, include_geojson="full")
    assert detail is not None
    boundary = detail["boundary"]
    return {
        "objectid": boundary["objectid"],
        "name": boundary["name"],
        "alternate_name": boundary["alternate_name"],
        "ac_no": boundary["ac_no"],
        "district_code": boundary["district_code"],
        "village_id": boundary["village_id"],
        "vil_lgd": boundary["vil_lgd"],
        "version_no": boundary["version_no"],
        "gis_object": boundary["gis_object"],
        "source_properties": boundary["source_properties"],
        "entity_type": ENTITY_TYPE,
        "entity_id": str(objectid),
        "entity_label": f"{boundary['name']} (#{objectid})",
    }


async def _insert_version(
    session: AsyncSession,
    *,
    boundary: VillageBoundaries,
    version_no: int,
    change_type: str,
    reason: str | None,
    acting_root_admin: dict[str, Any],
    geom_expr=None,
) -> VillageBoundaryVersions:
    if change_type not in ALLOWED_CHANGE_TYPES:
        raise GisValidationError(f"Unsupported change_type '{change_type}'.")
    source_properties = boundary.source_properties
    if source_properties is None:
        source_properties = {}
    if not isinstance(source_properties, dict):
        source_properties = dict(source_properties) if source_properties else {}

    # Prefer an explicit geometry expression. Falling back to ORM attribute access
    # after flush triggers async lazy-load (MissingGreenlet); use a scalar subquery.
    if geom_expr is None:
        geom_expr = (
            select(VillageBoundaries.gis_object)
            .where(VillageBoundaries.objectid == int(boundary.objectid))
            .scalar_subquery()
        )

    version = VillageBoundaryVersions(
        objectid=int(boundary.objectid),
        version_no=int(version_no),
        village_id=boundary.village_id,
        ac_no=int(boundary.ac_no),
        district_code=int(boundary.district_code),
        vil_lgd=boundary.vil_lgd,
        name=str(boundary.name),
        alternate_name=boundary.alternate_name,
        gis_object=geom_expr,
        source_properties=source_properties,
        change_type=change_type,
        reason=reason,
        acting_root_admin_id=int(acting_root_admin["root_admin_id"]),
        acting_username=str(acting_root_admin["username"]),
    )
    session.add(version)
    await session.flush()
    return version


async def _ensure_legacy_baseline(
    session: AsyncSession,
    *,
    boundary: VillageBoundaries,
    acting_root_admin: dict[str, Any],
) -> int:
    """Preserve original legacy geometry as version 1 before first mutation."""
    current = await _current_version_no(session, int(boundary.objectid))
    if current > 0:
        return current
    await _insert_version(
        session,
        boundary=boundary,
        version_no=1,
        change_type="update",
        reason="legacy_baseline_preserved_before_first_mutation",
        acting_root_admin=acting_root_admin,
    )
    return 1


async def _resolve_fk_context(
    session: AsyncSession,
    *,
    ac_no: int,
    district_code: int | None,
    village_id: int | None,
) -> tuple[int, int | None]:
    ac = (
        await session.execute(select(Ac).where(Ac.ac_no == ac_no))
    ).scalars().first()
    if ac is None:
        raise GisValidationError(f"Constituency ac_no={ac_no} was not found.")

    resolved_district = district_code if district_code is not None else (
        int(ac.district_code) if ac.district_code is not None else None
    )
    if resolved_district is None:
        raise GisValidationError("district_code is required (AC has no district assignment).")
    district = (
        await session.execute(
            select(Districts).where(Districts.district_code == resolved_district)
        )
    ).scalars().first()
    if district is None:
        raise GisValidationError(f"District district_code={resolved_district} was not found.")

    if village_id is not None:
        village = (
            await session.execute(select(Villages).where(Villages.village_id == village_id))
        ).scalars().first()
        if village is None:
            raise GisValidationError(f"Village village_id={village_id} was not found.")
        if int(village.ac_no) != int(ac_no):
            raise GisValidationError(
                f"Village village_id={village_id} belongs to ac_no={village.ac_no}, "
                f"not ac_no={ac_no}."
            )
    return int(resolved_district), village_id


async def list_boundaries(
    session: AsyncSession,
    *,
    q: str | None = None,
    ac_no: int | None = None,
    district_code: int | None = None,
    linked: bool | None = None,
    is_active: str | None = "all",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """List village_boundaries metadata only — never ship full GeoJSON blobs."""
    page, page_size = _clamp_page(page, page_size)
    filters = []
    active_clause = _is_active_where(VillageBoundaries.is_active, is_active)
    if active_clause is not None:
        filters.append(active_clause)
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
    if linked is True:
        filters.append(VillageBoundaries.village_id.is_not(None))
    elif linked is False:
        filters.append(VillageBoundaries.village_id.is_(None))

    has_geometry_expr = VillageBoundaries.gis_object.is_not(None)
    version_sq = (
        select(
            VillageBoundaryVersions.objectid.label("objectid"),
            func.max(VillageBoundaryVersions.version_no).label("version_no"),
        )
        .group_by(VillageBoundaryVersions.objectid)
        .subquery()
    )

    base = (
        select(
            VillageBoundaries.objectid,
            VillageBoundaries.village_id,
            VillageBoundaries.ac_no,
            VillageBoundaries.district_code,
            VillageBoundaries.vil_lgd,
            VillageBoundaries.name,
            VillageBoundaries.alternate_name,
            VillageBoundaries.is_active,
            Villages.name.label("village_name"),
            Ac.name.label("ac_name"),
            Districts.name.label("district_name"),
            has_geometry_expr.label("has_geometry"),
            func.coalesce(version_sq.c.version_no, 0).label("version_no"),
        )
        .select_from(VillageBoundaries)
        .outerjoin(Villages, Villages.village_id == VillageBoundaries.village_id)
        .outerjoin(Ac, Ac.ac_no == VillageBoundaries.ac_no)
        .outerjoin(Districts, Districts.district_code == VillageBoundaries.district_code)
        .outerjoin(version_sq, version_sq.c.objectid == VillageBoundaries.objectid)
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
        has_geometry = bool(row["has_geometry"])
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
                "geom_type": None,
                "has_geometry": has_geometry,
                "is_valid": None,
                "vertex_count": None,
                "area_sq_km": None,
                "version_no": int(row["version_no"] or 0),
                "linked": row["village_id"] is not None,
                "is_active": bool(row["is_active"]),
                "gis_object": None,
            }
        )

    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "layer": "village_boundaries",
        "read_only": False,
        "writable": True,
    }


async def editor_catalogs(session: AsyncSession, ac_no: int) -> dict[str, Any]:
    """Small metadata-only dropdowns in one round trip, independent of geometry."""
    row = (await session.execute(text("""
        SELECT
          COALESCE((SELECT json_agg(x) FROM (
            SELECT ac_no, name FROM ac ORDER BY ac_no
          ) x), '[]'::json) AS acs,
          COALESCE((SELECT json_agg(x) FROM (
            SELECT objectid, name, ac_no FROM village_boundaries
            WHERE ac_no=:ac_no ORDER BY name, objectid LIMIT 500
          ) x), '[]'::json) AS "allBoundaries",
          COALESCE((SELECT json_agg(x) FROM (
            SELECT village_id, name, ac_no FROM villages
            WHERE ac_no=:ac_no ORDER BY name, village_id LIMIT 1000
          ) x), '[]'::json) AS villages
    """), {"ac_no": ac_no})).mappings().one()
    return dict(row)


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
    version_expr = (
        select(func.coalesce(func.max(VillageBoundaryVersions.version_no), 0))
        .where(VillageBoundaryVersions.objectid == objectid)
        .scalar_subquery()
    )

    cols = [
        version_expr.label("version_no"),
        VillageBoundaries.objectid,
        VillageBoundaries.village_id,
        VillageBoundaries.ac_no,
        VillageBoundaries.district_code,
        VillageBoundaries.vil_lgd,
        VillageBoundaries.name,
        VillageBoundaries.alternate_name,
        VillageBoundaries.source_properties,
        VillageBoundaries.is_active,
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
    version_no = int(row["version_no"] or 0)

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
        "version_no": version_no,
        "linked": row["village_id"] is not None,
        "is_active": bool(row["is_active"]),
        "source_properties": row["source_properties"],
        "gis_object": gis_object,
        "geojson_mode": include_geojson,
        "read_only": False,
    }
    return {
        "boundary": boundary,
        "read_only": False,
        "writable": True,
        "strictGeometryValidation": True,
        "expected_version_no": version_no,
    }


async def validate_geometry(
    session: AsyncSession,
    *,
    geometry: dict[str, Any],
) -> dict[str, Any]:
    """Dry-run validation — no writes."""
    try:
        result = await _validate_geometry_expr(session, geometry)
        return result
    except GisValidationError as exc:
        return {
            "valid": False,
            "errors": [str(exc)],
            "warnings": [],
            "geom_type": None,
            "vertex_count": None,
            "area_sq_km": None,
            "srid": 4326,
            "geojson": None,
        }


async def create_boundary(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    name: str,
    ac_no: int,
    geometry: dict[str, Any],
    district_code: int | None = None,
    village_id: int | None = None,
    vil_lgd: int | None = None,
    alternate_name: str | None = None,
    source_properties: dict[str, Any] | None = None,
    reason: str | None = None,
    is_active: bool = True,
    _commit: bool = True,
) -> dict[str, Any]:
    cleaned_name = (name or "").strip()
    if not cleaned_name:
        raise GisValidationError("Boundary name is required.")

    validation = await _validate_geometry_expr(session, geometry)
    await _guard_budhana_identity(
        session, ac_no=ac_no, name=cleaned_name, geometry=geometry,
        source_properties=source_properties, village_id=village_id,
    )

    resolved_district, resolved_village = await _resolve_fk_context(
        session, ac_no=ac_no, district_code=district_code, village_id=village_id
    )
    geom_expr = _geom_expr_from_geojson(geometry)

    objectid = int(
        (
            await session.execute(text("SELECT nextval('village_boundaries_objectid_seq')"))
        ).scalar_one()
    )

    boundary = VillageBoundaries(
        objectid=objectid,
        village_id=resolved_village,
        ac_no=int(ac_no),
        district_code=int(resolved_district),
        vil_lgd=vil_lgd,
        name=cleaned_name,
        alternate_name=(alternate_name.strip() if alternate_name else None) or None,
        gis_object=geom_expr,
        source_properties=source_properties or {},
        is_active=bool(is_active),
    )
    session.add(boundary)
    await session.flush()

    await _insert_version(
        session,
        boundary=boundary,
        version_no=1,
        change_type="create",
        reason=reason or "Created village boundary",
        acting_root_admin=acting_root_admin,
        geom_expr=geom_expr,
    )

    after = await _snapshot_dict(session, objectid)
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="GIS_BOUNDARY_CREATE",
        entity_type=ENTITY_TYPE,
        entity_id=str(objectid),
        previous_value=None,
        updated_value={
            **after,
            "validation": {
                "vertex_count": validation["vertex_count"],
                "area_sq_km": validation["area_sq_km"],
            },
        },
        reason=reason or "Created village boundary",
    )
    if _commit:
        await session.commit()
    detail = await get_boundary(session, objectid, include_geojson="full")
    assert detail is not None
    return detail


async def update_boundary(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    objectid: int,
    expected_version_no: int,
    ac_no: int | None = None,
    geometry: dict[str, Any] | None = None,
    name: str | None = None,
    alternate_name: str | None = None,
    village_id: int | None = None,
    clear_village_id: bool = False,
    vil_lgd: int | None = None,
    clear_vil_lgd: bool = False,
    source_properties: dict[str, Any] | None = None,
    reason: str | None = None,
    is_active: bool | None = None,
    change_type: str = "update",
    _commit: bool = True,
) -> dict[str, Any]:
    if change_type not in ALLOWED_CHANGE_TYPES:
        raise GisValidationError(f"Unsupported change_type '{change_type}'.")

    boundary = await _load_boundary_row(session, objectid)
    target_ac = int(ac_no) if ac_no is not None else int(boundary.ac_no)
    ac_changed = target_ac != int(boundary.ac_no)
    target_village = None if clear_village_id else (
        village_id if village_id is not None else (None if ac_changed else boundary.village_id)
    )
    target_district = int(boundary.district_code)
    if ac_changed:
        if not reason or not str(reason).strip():
            raise GisValidationError("reason is required when reassigning a boundary AC.")
        target_district, _ = await _resolve_fk_context(
            session, ac_no=target_ac, district_code=None, village_id=target_village,
        )
    ac11_validation = None
    if target_ac == 11 and (ac_changed or geometry is not None or name is not None or source_properties is not None):
        if geometry is not None:
            ac11_validation = await _validate_geometry_expr(session, geometry)
        current_detail = await get_boundary(session, objectid, include_geojson="full")
        await _guard_budhana_identity(
            session, ac_no=target_ac, name=name if name is not None else boundary.name,
            geometry=geometry if geometry is not None else current_detail["boundary"]["gis_object"],
            source_properties=source_properties if source_properties is not None else boundary.source_properties,
            village_id=target_village,
            objectid=objectid,
        )
    current = await _assert_expected_version(session, objectid, expected_version_no)
    before = await _snapshot_dict(session, objectid)

    # Preserve legacy original geometry as version 1 before the first mutation.
    if current == 0:
        await _ensure_legacy_baseline(
            session, boundary=boundary, acting_root_admin=acting_root_admin
        )
    current_after_baseline = await _current_version_no(session, objectid)

    if ac_changed:
        boundary.ac_no = target_ac
        boundary.district_code = target_district
        boundary.village_id = target_village

    validation = None
    geom_expr = None
    if geometry is not None:
        if not reason or not str(reason).strip():
            raise GisValidationError("reason is required when overwriting boundary geometry.")
        validation = ac11_validation or await _validate_geometry_expr(session, geometry)
        geom_expr = _geom_expr_from_geojson(geometry)
        boundary.gis_object = geom_expr

    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise GisValidationError("Boundary name is required.")
        boundary.name = cleaned
    if alternate_name is not None:
        boundary.alternate_name = alternate_name.strip() or None
    if clear_village_id:
        boundary.village_id = None
    elif village_id is not None:
        await _resolve_fk_context(
            session,
            ac_no=int(boundary.ac_no),
            district_code=int(boundary.district_code),
            village_id=village_id,
        )
        boundary.village_id = village_id
    if clear_vil_lgd:
        boundary.vil_lgd = None
    elif vil_lgd is not None:
        boundary.vil_lgd = vil_lgd
    if source_properties is not None:
        boundary.source_properties = source_properties
    if is_active is not None:
        boundary.is_active = bool(is_active)

    await session.flush()

    next_version = current_after_baseline + 1
    await _insert_version(
        session,
        boundary=boundary,
        version_no=next_version,
        change_type=change_type,
        reason=reason or "Updated village boundary",
        acting_root_admin=acting_root_admin,
        geom_expr=geom_expr,
    )

    after = await _snapshot_dict(session, objectid)
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="GIS_BOUNDARY_UPDATE",
        entity_type=ENTITY_TYPE,
        entity_id=str(objectid),
        previous_value=before,
        updated_value={
            **after,
            "validation": (
                {
                    "vertex_count": validation["vertex_count"],
                    "area_sq_km": validation["area_sq_km"],
                }
                if validation
                else None
            ),
            "change_type": change_type,
        },
        reason=reason or "Updated village boundary",
    )
    if _commit:
        await session.commit()
    detail = await get_boundary(session, objectid, include_geojson="full")
    assert detail is not None
    return detail


async def delete_boundary(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    objectid: int,
    expected_version_no: int,
    _commit: bool = True,
) -> dict[str, Any]:
    """Delete a parcel and preserve its final snapshot in the immutable audit log."""
    boundary = (
        await session.execute(
            select(VillageBoundaries)
            .where(VillageBoundaries.objectid == objectid)
            .with_for_update()
        )
    ).scalars().first()
    if boundary is None:
        raise LookupError(f"Boundary objectid={objectid} was not found.")
    await _assert_expected_version(session, objectid, expected_version_no)
    before = await _snapshot_dict(session, objectid)
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="GIS_BOUNDARY_DELETE",
        entity_type=ENTITY_TYPE,
        entity_id=str(objectid),
        previous_value=before,
        updated_value={"objectid": objectid, "deleted": True},
        reason="Deleted boundary parcel from Root Admin list",
    )
    await session.delete(boundary)
    if _commit:
        await session.commit()
    return {"objectid": objectid, "deleted": True}


async def bulk_delete_boundaries(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    boundaries: list[dict[str, int]],
) -> dict[str, Any]:
    """Delete a bounded selection atomically, auditing each parcel."""
    ids = [item["objectid"] for item in boundaries]
    if not 1 <= len(ids) <= MAX_PAGE_SIZE or len(set(ids)) != len(ids):
        raise GisValidationError("Select 1–100 unique boundaries to delete.")
    try:
        # Lock in a consistent order before mutations to avoid batch deadlocks.
        current_version = (
            select(func.coalesce(func.max(VillageBoundaryVersions.version_no), 0))
            .where(VillageBoundaryVersions.objectid == VillageBoundaries.objectid)
            .correlate(VillageBoundaries)
            .scalar_subquery()
        )
        rows = (await session.execute(
            select(
                VillageBoundaries.objectid, current_version.label("version_no"),
            )
            .where(VillageBoundaries.objectid.in_(ids))
            .order_by(VillageBoundaries.objectid)
            .with_for_update()
        )).mappings().all()
        missing = sorted(set(ids) - {int(row["objectid"]) for row in rows})
        if missing:
            raise LookupError(f"Boundaries were not found: {', '.join(map(str, missing))}.")
        versions = {int(row["objectid"]): int(row["version_no"]) for row in rows}
        for item in boundaries:
            current = int(versions.get(item["objectid"], 0))
            if item["expected_version_no"] != current:
                raise GisConflictError(
                    f"Stale boundary version for objectid={item['objectid']}: "
                    f"expected_version_no={item['expected_version_no']} but current is {current}."
                )
        boundary = VillageBoundaries.__table__.c
        entity_id = cast(boundary.objectid, String)
        snapshot = func.json_build_object(
            "objectid", boundary.objectid, "name", boundary.name,
            "alternate_name", boundary.alternate_name, "ac_no", boundary.ac_no,
            "district_code", boundary.district_code, "village_id", boundary.village_id,
            "vil_lgd", boundary.vil_lgd, "source_properties", boundary.source_properties,
            "gis_object", cast(ST_AsGeoJSON(boundary.gis_object), RootAdminAuditLogs.__table__.c.previous_value.type),
            "version_no", current_version, "entity_type", ENTITY_TYPE, "entity_id", entity_id,
            "entity_label", func.concat(boundary.name, " (#", entity_id, ")"),
        )
        audit = insert(RootAdminAuditLogs.__table__).from_select(
            ["acting_root_admin_id", "acting_username", "action", "outcome",
             "entity_type", "entity_id", "previous_value", "updated_value", "reason"],
            select(
                literal(int(acting_root_admin["root_admin_id"])),
                literal(str(acting_root_admin["username"])),
                literal("GIS_BOUNDARY_DELETE"), literal("SUCCESS"), literal(ENTITY_TYPE),
                entity_id, snapshot,
                func.json_build_object("objectid", boundary.objectid, "deleted", True,
                                       "entity_type", ENTITY_TYPE, "entity_id", entity_id),
                literal("Deleted boundary parcel from Root Admin list"),
            ).where(boundary.objectid.in_(ids)),
        ).returning(RootAdminAuditLogs.__table__.c.entity_id).cte("audited_boundaries")
        # A data-modifying CTE keeps full geometry snapshots inside PostgreSQL.
        # Deletion depends on the audit insert and shares its atomic statement.
        await session.execute(
            delete(VillageBoundaries.__table__).where(
                boundary.objectid.in_(select(cast(audit.c.entity_id, BigInteger)))
            )
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    return {"deleted_count": len(ids), "objectids": ids}


async def list_versions(
    session: AsyncSession,
    objectid: int,
    *,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    await _load_boundary_row(session, objectid)
    page, page_size = _clamp_page(page, page_size)

    total = int(
        (
            await session.execute(
                select(func.count()).select_from(VillageBoundaryVersions).where(
                    VillageBoundaryVersions.objectid == objectid
                )
            )
        ).scalar_one()
        or 0
    )

    rows = (
        await session.execute(
            select(
                VillageBoundaryVersions.version_id,
                VillageBoundaryVersions.version_no,
                VillageBoundaryVersions.change_type,
                VillageBoundaryVersions.reason,
                VillageBoundaryVersions.acting_root_admin_id,
                VillageBoundaryVersions.acting_username,
                VillageBoundaryVersions.created_at,
                VillageBoundaryVersions.name,
                ST_NPoints(VillageBoundaryVersions.gis_object).label("vertex_count"),
                (ST_Area(cast(VillageBoundaryVersions.gis_object, Geography)) / 1_000_000.0).label(
                    "area_sq_km"
                ),
            )
            .where(VillageBoundaryVersions.objectid == objectid)
            .order_by(VillageBoundaryVersions.version_no.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).mappings().all()

    items = [
        {
            "version_id": int(row["version_id"]),
            "objectid": objectid,
            "version_no": int(row["version_no"]),
            "change_type": row["change_type"],
            "reason": row["reason"],
            "acting_root_admin_id": (
                int(row["acting_root_admin_id"]) if row["acting_root_admin_id"] is not None else None
            ),
            "acting_username": row["acting_username"],
            "created_at": row["created_at"].isoformat() if row["created_at"] is not None else None,
            "name": row["name"],
            "vertex_count": int(row["vertex_count"]) if row["vertex_count"] is not None else None,
            "area_sq_km": float(row["area_sq_km"]) if row["area_sq_km"] is not None else None,
        }
        for row in rows
    ]
    return {
        "objectid": objectid,
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "current_version_no": await _current_version_no(session, objectid),
    }


async def get_version(
    session: AsyncSession,
    objectid: int,
    version_no: int,
    *,
    include_geojson: bool = True,
) -> dict[str, Any] | None:
    cols = [
        VillageBoundaryVersions.version_id,
        VillageBoundaryVersions.objectid,
        VillageBoundaryVersions.version_no,
        VillageBoundaryVersions.village_id,
        VillageBoundaryVersions.ac_no,
        VillageBoundaryVersions.district_code,
        VillageBoundaryVersions.vil_lgd,
        VillageBoundaryVersions.name,
        VillageBoundaryVersions.alternate_name,
        VillageBoundaryVersions.source_properties,
        VillageBoundaryVersions.change_type,
        VillageBoundaryVersions.reason,
        VillageBoundaryVersions.acting_root_admin_id,
        VillageBoundaryVersions.acting_username,
        VillageBoundaryVersions.created_at,
        ST_NPoints(VillageBoundaryVersions.gis_object).label("vertex_count"),
        (ST_Area(cast(VillageBoundaryVersions.gis_object, Geography)) / 1_000_000.0).label(
            "area_sq_km"
        ),
        ST_IsValid(VillageBoundaryVersions.gis_object).label("is_valid"),
        func.GeometryType(VillageBoundaryVersions.gis_object).label("geom_type"),
    ]
    if include_geojson:
        cols.append(ST_AsGeoJSON(VillageBoundaryVersions.gis_object).label("geojson"))

    row = (
        await session.execute(
            select(*cols).where(
                VillageBoundaryVersions.objectid == objectid,
                VillageBoundaryVersions.version_no == version_no,
            )
        )
    ).mappings().first()
    if row is None:
        return None

    geom_type = row["geom_type"]
    if isinstance(geom_type, str) and geom_type.startswith("ST_"):
        geom_type = geom_type[3:]

    return {
        "version_id": int(row["version_id"]),
        "objectid": int(row["objectid"]),
        "version_no": int(row["version_no"]),
        "village_id": int(row["village_id"]) if row["village_id"] is not None else None,
        "ac_no": int(row["ac_no"]),
        "district_code": int(row["district_code"]),
        "vil_lgd": int(row["vil_lgd"]) if row["vil_lgd"] is not None else None,
        "name": row["name"],
        "alternate_name": row["alternate_name"],
        "source_properties": row["source_properties"],
        "change_type": row["change_type"],
        "reason": row["reason"],
        "acting_root_admin_id": (
            int(row["acting_root_admin_id"]) if row["acting_root_admin_id"] is not None else None
        ),
        "acting_username": row["acting_username"],
        "created_at": row["created_at"].isoformat() if row["created_at"] is not None else None,
        "vertex_count": int(row["vertex_count"]) if row["vertex_count"] is not None else None,
        "area_sq_km": float(row["area_sq_km"]) if row["area_sq_km"] is not None else None,
        "is_valid": bool(row["is_valid"]) if row["is_valid"] is not None else None,
        "geom_type": geom_type,
        "gis_object": _parse_geojson(row["geojson"]) if include_geojson else None,
    }


async def rollback_boundary(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    objectid: int,
    target_version_no: int,
    expected_version_no: int,
    reason: str,
) -> dict[str, Any]:
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise GisValidationError("reason is required for boundary rollback.")

    boundary = await _load_boundary_row(session, objectid)
    await _assert_expected_version(session, objectid, expected_version_no)
    before = await _snapshot_dict(session, objectid)

    target = (
        await session.execute(
            select(VillageBoundaryVersions).where(
                VillageBoundaryVersions.objectid == objectid,
                VillageBoundaryVersions.version_no == target_version_no,
            )
        )
    ).scalars().first()
    if target is None:
        raise LookupError(
            f"Version version_no={target_version_no} for objectid={objectid} was not found."
        )

    if int(target.ac_no) == 11:
        target_detail = await get_version(session, objectid, target_version_no)
        await _guard_budhana_identity(
            session, ac_no=11, name=target.name,
            geometry=target_detail["gis_object"], source_properties=target.source_properties,
            village_id=target.village_id, objectid=objectid,
        )

    # Copy target geometry onto live boundary
    boundary.gis_object = target.gis_object
    boundary.name = target.name
    boundary.alternate_name = target.alternate_name
    boundary.ac_no = target.ac_no
    boundary.district_code = target.district_code
    boundary.village_id = target.village_id
    boundary.vil_lgd = target.vil_lgd
    boundary.source_properties = target.source_properties or {}
    await session.flush()

    next_version = int(expected_version_no) + 1
    # If no versions somehow (shouldn't happen if target exists), still increment from current
    current = await _current_version_no(session, objectid)
    next_version = current + 1

    await _insert_version(
        session,
        boundary=boundary,
        version_no=next_version,
        change_type="rollback",
        reason=cleaned_reason,
        acting_root_admin=acting_root_admin,
        geom_expr=target.gis_object,
    )

    after = await _snapshot_dict(session, objectid)
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="GIS_BOUNDARY_ROLLBACK",
        entity_type=ENTITY_TYPE,
        entity_id=str(objectid),
        previous_value=before,
        updated_value={
            **after,
            "rolled_back_to_version_no": int(target_version_no),
            "change_type": "rollback",
        },
        reason=cleaned_reason,
    )
    await session.commit()
    detail = await get_boundary(session, objectid, include_geojson="full")
    assert detail is not None
    return detail


async def export_boundary_geojson(
    session: AsyncSession,
    objectid: int,
) -> dict[str, Any]:
    detail = await get_boundary(session, objectid, include_geojson="full")
    if detail is None:
        raise LookupError(f"Boundary objectid={objectid} was not found.")
    boundary = detail["boundary"]
    return {
        "type": "Feature",
        "id": objectid,
        "properties": {
            "objectid": objectid,
            "name": boundary["name"],
            "alternate_name": boundary["alternate_name"],
            "ac_no": boundary["ac_no"],
            "district_code": boundary["district_code"],
            "village_id": boundary["village_id"],
            "vil_lgd": boundary["vil_lgd"],
            "version_no": boundary["version_no"],
            "layer": "village_boundaries",
        },
        "geometry": boundary["gis_object"],
    }


async def import_geojson(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    geojson: dict[str, Any],
    reason: str,
    default_ac_no: int | None = None,
    default_district_code: int | None = None,
    apply: bool = True,
) -> dict[str, Any]:
    """Apply GeoJSON Feature / FeatureCollection as create or update paths.

    Features with properties.objectid update that boundary (requires
    properties.expected_version_no). Features without objectid create new
    boundaries (require ac_no on feature or default_ac_no).
    """
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise GisValidationError("reason is required for GeoJSON import apply.")
    if not apply:
        raise GisValidationError("Import dry-run-only is not supported on this path; use /validate.")

    if not isinstance(geojson, dict) or "type" not in geojson:
        raise GisValidationError("GeoJSON object with a type is required.")

    features: list[dict[str, Any]]
    if geojson["type"] == "FeatureCollection":
        features = list(geojson.get("features") or [])
    elif geojson["type"] == "Feature":
        features = [geojson]
    elif geojson["type"] in {"Polygon", "MultiPolygon"}:
        features = [{"type": "Feature", "properties": {}, "geometry": geojson}]
    else:
        raise GisValidationError(
            f'Unsupported GeoJSON type "{geojson["type"]}". Expected Feature, FeatureCollection, or Polygon/MultiPolygon.'
        )

    if not features:
        raise GisValidationError("GeoJSON import contains no features.")

    results: list[dict[str, Any]] = []
    try:
        for idx, feature in enumerate(features):
            if not isinstance(feature, dict):
                raise GisValidationError(f"Feature #{idx + 1} is not an object.")
            geometry = feature.get("geometry")
            props = feature.get("properties") or {}
            if not isinstance(props, dict):
                props = {}
            if geometry is None:
                raise GisValidationError(f"Feature #{idx + 1} is missing geometry.")

            objectid = props.get("objectid")
            if objectid is not None:
                expected = props.get("expected_version_no")
                if expected is None:
                    raise GisValidationError(
                        f"Feature #{idx + 1} update requires properties.expected_version_no."
                    )
                detail = await update_boundary(
                    session,
                    acting_root_admin=acting_root_admin,
                    objectid=int(objectid),
                    expected_version_no=int(expected),
                    geometry=geometry,
                    name=props.get("name"),
                    alternate_name=props.get("alternate_name"),
                    village_id=int(props["village_id"]) if props.get("village_id") is not None else None,
                    vil_lgd=int(props["vil_lgd"]) if props.get("vil_lgd") is not None else None,
                    source_properties={k: v for k, v in props.items() if k not in {
                        "objectid", "expected_version_no", "name", "alternate_name",
                        "village_id", "vil_lgd", "ac_no", "district_code",
                    }},
                    reason=cleaned_reason,
                    change_type="import",
                    _commit=False,
                )
                # Keep the complete import in one transaction, including audit/version rows.
                results.append({"action": "update", "objectid": int(objectid), "detail": detail})
            else:
                ac_no = props.get("ac_no", default_ac_no)
                if ac_no is None:
                    raise GisValidationError(
                        f"Feature #{idx + 1} create requires properties.ac_no or default_ac_no."
                    )
                name = props.get("name") or f"Imported boundary {idx + 1}"
                detail = await create_boundary(
                    session,
                    acting_root_admin=acting_root_admin,
                    name=str(name),
                    ac_no=int(ac_no),
                    geometry=geometry,
                    district_code=(
                        int(props["district_code"])
                        if props.get("district_code") is not None
                        else default_district_code
                    ),
                    village_id=int(props["village_id"]) if props.get("village_id") is not None else None,
                    vil_lgd=int(props["vil_lgd"]) if props.get("vil_lgd") is not None else None,
                    alternate_name=props.get("alternate_name"),
                    source_properties={k: v for k, v in props.items() if k not in {
                        "name", "alternate_name", "village_id", "vil_lgd", "ac_no", "district_code",
                    }},
                    reason=cleaned_reason,
                    _commit=False,
                )
                results.append({
                    "action": "create",
                    "objectid": detail["boundary"]["objectid"],
                    "detail": detail,
                })

        await session.commit()
    except BaseException:
        await session.rollback()
        raise

    return {
        "imported": len(results),
        "results": [
            {
                "action": r["action"],
                "objectid": r["objectid"],
                "version_no": r["detail"]["boundary"]["version_no"],
            }
            for r in results
        ],
        "reason": cleaned_reason,
    }


async def snap_boundary(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    objectid: int,
    expected_version_no: int,
    tolerance_deg: float | None = None,
    reference_objectid: int | None = None,
    reason: str,
) -> dict[str, Any]:
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise GisValidationError("reason is required for snap.")
    tolerance = float(tolerance_deg if tolerance_deg is not None else DEFAULT_SNAP_TOLERANCE_DEG)
    if tolerance <= 0 or tolerance > 0.01:
        raise GisValidationError("tolerance_deg must be in (0, 0.01].")

    boundary = await _load_boundary_row(session, objectid)
    await _assert_expected_version(session, objectid, expected_version_no)

    if reference_objectid is not None:
        ref = await _load_boundary_row(session, int(reference_objectid))
        reference_geom = ref.gis_object
    else:
        # Snap to union of nearby boundaries in the same AC (excluding self)
        nearby = (
            await session.execute(
                select(func.ST_Union(VillageBoundaries.gis_object)).where(
                    VillageBoundaries.ac_no == boundary.ac_no,
                    VillageBoundaries.objectid != objectid,
                )
            )
        ).scalar_one_or_none()
        if nearby is None:
            raise GisValidationError("No reference geometries available in the same AC to snap against.")
        reference_geom = nearby

    snapped_expr = ST_Multi(
        ST_CollectionExtract(
            ST_MakeValid(ST_Snap(boundary.gis_object, reference_geom, tolerance)),
            3,
        )
    )
    geojson_raw = (
        await session.execute(select(ST_AsGeoJSON(snapped_expr)))
    ).scalar_one()
    geometry = _parse_geojson(geojson_raw)
    if geometry is None:
        raise GisValidationError("Snap produced an empty or unreadable geometry.")

    return await update_boundary(
        session,
        acting_root_admin=acting_root_admin,
        objectid=objectid,
        expected_version_no=expected_version_no,
        geometry=geometry,
        reason=cleaned_reason,
        change_type="update",
    )


async def split_boundary(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    objectid: int,
    expected_version_no: int,
    blade: dict[str, Any],
    reason: str,
) -> dict[str, Any]:
    """Split a boundary with a LineString/MultiLineString blade.

    Keeps the largest resulting polygon part on the original objectid and
    creates a new boundary for the second-largest part. Additional parts
    become further new boundaries.
    """
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise GisValidationError("reason is required for split.")
    if not isinstance(blade, dict) or blade.get("type") not in {"LineString", "MultiLineString"}:
        raise GisValidationError("blade must be a GeoJSON LineString or MultiLineString.")

    boundary = await _load_boundary_row(session, objectid)
    await _assert_expected_version(session, objectid, expected_version_no)
    before = await _snapshot_dict(session, objectid)

    blade_json = json.dumps(blade, separators=(",", ":"))

    parts_sql = text(
        """
        SELECT ST_AsGeoJSON(ST_Multi(geom)) AS geojson,
               ST_Area(geom::geography) / 1000000.0 AS area_sq_km
        FROM (
            SELECT (ST_Dump(ST_CollectionExtract(ST_MakeValid(ST_Split(
                (SELECT gis_object FROM village_boundaries WHERE objectid = :objectid),
                ST_SetSRID(ST_GeomFromGeoJSON(:blade), 4326)
            )), 3))).geom AS geom
        ) dumped
        WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
        ORDER BY ST_Area(geom::geography) DESC
        """
    )
    part_rows = (
        await session.execute(parts_sql, {"objectid": objectid, "blade": blade_json})
    ).mappings().all()

    if len(part_rows) < 2:
        raise GisValidationError(
            "Split did not produce at least two polygon parts. Adjust the blade so it crosses the boundary."
        )

    # Primary part stays on original
    primary_geom = _parse_geojson(part_rows[0]["geojson"])
    assert primary_geom is not None

    # Use update_boundary path for primary (commits). Then create children.
    primary_detail = await update_boundary(
        session,
        acting_root_admin=acting_root_admin,
        objectid=objectid,
        expected_version_no=expected_version_no,
        geometry=primary_geom,
        reason=cleaned_reason,
        change_type="split",
    )

    created: list[dict[str, Any]] = []
    for part in part_rows[1:]:
        geom = _parse_geojson(part["geojson"])
        if geom is None:
            continue
        child = await create_boundary(
            session,
            acting_root_admin=acting_root_admin,
            name=f"{boundary.name} (split)",
            ac_no=int(boundary.ac_no),
            district_code=int(boundary.district_code),
            village_id=None,
            vil_lgd=None,
            alternate_name=boundary.alternate_name,
            geometry=geom,
            source_properties={
                "split_from_objectid": objectid,
                "split_reason": cleaned_reason,
            },
            reason=cleaned_reason,
        )
        # Tag version change_type for create is already 'create'; record extra audit note
        created.append({
            "objectid": child["boundary"]["objectid"],
            "version_no": child["boundary"]["version_no"],
            "area_sq_km": child["boundary"]["area_sq_km"],
        })

    return {
        "original": {
            "objectid": objectid,
            "version_no": primary_detail["boundary"]["version_no"],
            "area_sq_km": primary_detail["boundary"]["area_sq_km"],
            "before_version_no": before["version_no"],
        },
        "created": created,
        "part_count": len(part_rows),
        "reason": cleaned_reason,
        "blade_type": blade.get("type"),
    }


async def merge_boundaries(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    target_objectid: int,
    source_objectid: int,
    expected_version_no: int,
    reason: str,
    retire_source: bool = False,
) -> dict[str, Any]:
    """Merge source geometry into target via ST_Union. Source remains unless retire_source.

    Retiring source is intentionally not supported (no delete API) — flag rejected.
    """
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise GisValidationError("reason is required for merge.")
    if retire_source:
        raise GisValidationError(
            "retire_source is not supported; source boundary is preserved. "
            "Merge copies unioned geometry onto the target only."
        )
    if int(target_objectid) == int(source_objectid):
        raise GisValidationError("target_objectid and source_objectid must differ.")

    target = await _load_boundary_row(session, target_objectid)
    source = await _load_boundary_row(session, source_objectid)
    await _assert_expected_version(session, target_objectid, expected_version_no)

    if int(target.ac_no) != int(source.ac_no):
        raise GisValidationError("Merge requires both boundaries to share the same ac_no.")

    union_expr = ST_Multi(
        ST_CollectionExtract(
            ST_MakeValid(ST_Union(target.gis_object, source.gis_object)),
            3,
        )
    )
    geojson_raw = (await session.execute(select(ST_AsGeoJSON(union_expr)))).scalar_one()
    geometry = _parse_geojson(geojson_raw)
    if geometry is None:
        raise GisValidationError("Merge produced an empty or unreadable geometry.")

    detail = await update_boundary(
        session,
        acting_root_admin=acting_root_admin,
        objectid=target_objectid,
        expected_version_no=expected_version_no,
        geometry=geometry,
        reason=cleaned_reason,
        change_type="merge",
        source_properties={
            **(target.source_properties or {} if isinstance(target.source_properties, dict) else {}),
            "merged_from_objectid": int(source_objectid),
        },
    )
    return {
        "target": {
            "objectid": target_objectid,
            "version_no": detail["boundary"]["version_no"],
            "area_sq_km": detail["boundary"]["area_sq_km"],
        },
        "source": {"objectid": source_objectid, "preserved": True},
        "reason": cleaned_reason,
        "boundary": detail["boundary"],
        "read_only": False,
        "writable": True,
        "strictGeometryValidation": True,
        "expected_version_no": detail["boundary"]["version_no"],
    }
