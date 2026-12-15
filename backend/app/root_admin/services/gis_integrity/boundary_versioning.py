"""Boundary versioning for village_boundaries and AC boundaries.

Provides immutable version snapshots into ``village_boundary_versions`` and
``ac_boundary_versions``, geometry fingerprinting, metadata capture, and
conflict-aware rollback that refuses to overwrite intervening newer versions
without explicit conflict resolution.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Literal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, insert, text

from electoral_db.models import (
    AC_BOUNDARY_VERSIONS_TABLE as ACV,
    VILLAGE_BOUNDARY_VERSIONS_TABLE as VBV,
)
from .common import ROW_HASH, actor_id, one, rows, serialize
from .contracts import BoundaryVersionSummary

ALLOWED_VILLAGE_CHANGE_TYPES = frozenset(
    {
        "create",
        "update",
        "rollback",
        "import",
        "split",
        "merge",
        "repair_apply",
        "repair_rollback",
        "geometry_repair",
        "srid_normalization",
    }
)

ALLOWED_AC_CHANGE_TYPES = frozenset(
    {
        "baseline",
        "repair_apply",
        "repair_rollback",
        "manual_edit",
    }
)


def compute_geometry_fingerprint(
    ewkb_hex: str | None,
    *,
    srid: int | None = None,
    extra: str = "",
) -> str:
    """Compute a deterministic SHA-256 fingerprint for a geometry EWKB payload."""
    normalized = (ewkb_hex or "").strip().lower()
    raw = f"{normalized}|srid={srid if srid is not None else ''}|{extra}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def geometry_metadata_from_state(state: dict[str, Any]) -> dict[str, Any]:
    """Extract serializable geometry and validity metadata from a boundary state dict."""
    return {
        "objectid": int(state["objectid"]),
        "ac_no": int(state["ac_no"]),
        "district_code": int(state["district_code"]) if state.get("district_code") is not None else None,
        "village_id": int(state["village_id"]) if state.get("village_id") is not None else None,
        "vil_lgd": int(state["vil_lgd"]) if state.get("vil_lgd") is not None else None,
        "name": state.get("name"),
        "srid": int(state["srid"]) if state.get("srid") is not None else None,
        "geom_type": state.get("geom_type"),
        "valid": bool(state["valid"]) if state.get("valid") is not None else None,
        "validity_reason": state.get("validity_reason"),
        "empty": bool(state["empty"]) if state.get("empty") is not None else None,
        "npoints": int(state["npoints"]) if state.get("npoints") is not None else None,
        "num_geometries": int(state["num_geometries"]) if state.get("num_geometries") is not None else None,
        "area_m2": round(float(state["area_m2"]), 4) if state.get("area_m2") is not None else None,
        "perimeter_m": round(float(state["perimeter_m"]), 4) if state.get("perimeter_m") is not None else None,
        "geometry_fingerprint": state.get("geometry_fingerprint"),
        "row_fingerprint": state.get("row_fingerprint"),
    }


async def fetch_village_boundary_state(session, objectid: int) -> dict[str, Any] | None:
    """Load current village_boundaries row with full geometry metrics and version number."""
    row = await one(
        session,
        f"""
        SELECT b.objectid,
               b.village_id,
               b.ac_no,
               b.district_code,
               b.vil_lgd,
               b.name,
               b.alternate_name,
               b.source_properties,
               {ROW_HASH} AS row_fingerprint,
               encode(ST_AsEWKB(b.gis_object), 'hex') AS gis_object_ewkb,
               ST_AsGeoJSON(b.gis_object) AS geojson,
               ST_IsValid(b.gis_object) AS valid,
               ST_IsValidReason(b.gis_object) AS validity_reason,
               ST_IsEmpty(b.gis_object) AS empty,
               ST_SRID(b.gis_object) AS srid,
               GeometryType(b.gis_object) AS geom_type,
               ST_NPoints(b.gis_object) AS npoints,
               ST_NumGeometries(b.gis_object) AS num_geometries,
               CASE
                 WHEN b.gis_object IS NOT NULL AND ST_SRID(b.gis_object) = 4326 AND NOT ST_IsEmpty(b.gis_object)
                 THEN ST_Area(b.gis_object::geography)
                 ELSE NULL
               END AS area_m2,
               CASE
                 WHEN b.gis_object IS NOT NULL AND ST_SRID(b.gis_object) = 4326 AND NOT ST_IsEmpty(b.gis_object)
                 THEN ST_Perimeter(b.gis_object::geography)
                 ELSE NULL
               END AS perimeter_m,
               (
                 SELECT COALESCE(MAX(v.version_no), 0)
                 FROM public.village_boundary_versions v
                 WHERE v.objectid = b.objectid
               ) AS current_version_no
        FROM public.village_boundaries b
        WHERE b.objectid = :oid
        """,
        oid=int(objectid),
    )
    if not row:
        return None
    out = dict(row)
    out["geometry_fingerprint"] = compute_geometry_fingerprint(
        out.get("gis_object_ewkb"),
        srid=out.get("srid"),
    )
    return out


async def next_village_version_no(session, objectid: int) -> int:
    """Compute the next sequential version_no for a village_boundaries objectid."""
    cur = await session.scalar(
        text("SELECT COALESCE(MAX(version_no), 0) FROM public.village_boundary_versions WHERE objectid = :oid"),
        {"oid": int(objectid)},
    )
    return int(cur or 0) + 1


async def _version_column_requires_4326_multipolygon(session) -> bool:
    """Inspect village_boundary_versions.gis_object column typmod for strict 4326 enforcement."""
    fmt = await session.scalar(
        text(
            """
            SELECT format_type(a.atttypid, a.atttypmod)
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname = 'village_boundary_versions'
              AND a.attname = 'gis_object'
              AND NOT a.attisdropped
            """
        )
    )
    return bool(fmt and "4326" in str(fmt))


def _to_summary(row: dict[str, Any], *, entity_type: Literal["ac", "village_boundary"]) -> dict[str, Any]:
    entity_id = int(row["ac_no"] if entity_type == "ac" else row["objectid"])
    created_at = row.get("created_at")
    return BoundaryVersionSummary(
        entity_type=entity_type,
        entity_id=entity_id,
        version_no=int(row["version_no"]),
        change_type=str(row["change_type"]),
        plan_id=row.get("plan_id"),
        geometry_fingerprint=row.get("geometry_fingerprint"),
        actor=row.get("acting_username") or (
            str(row["acting_root_admin_id"]) if row.get("acting_root_admin_id") is not None else None
        ),
        created_at=created_at.isoformat() if hasattr(created_at, "isoformat") else created_at,
        validation_outcome=dict(row.get("validation_outcome") or {}),
    ).model_dump(mode="json")


async def record_village_boundary_version(
    session,
    boundary_state: dict[str, Any],
    *,
    change_type: str,
    reason: str,
    plan_id: UUID | None,
    actor: dict[str, Any],
    validation_outcome: dict[str, Any] | None = None,
    previous_metadata: dict[str, Any] | None = None,
    updated_metadata: dict[str, Any] | None = None,
    ewkb_hex: str | None = None,
) -> dict[str, Any]:
    """Snapshot a village_boundaries state into village_boundary_versions."""
    if change_type not in ALLOWED_VILLAGE_CHANGE_TYPES:
        raise HTTPException(422, f"Unsupported village boundary change_type '{change_type}'")

    objectid = int(boundary_state["objectid"])
    next_ver = await next_village_version_no(session, objectid)
    geom_hex = ewkb_hex or boundary_state.get("gis_object_ewkb")
    if not geom_hex:
        raise HTTPException(409, f"Cannot snapshot boundary #{objectid} without geometry EWKB")

    srid = boundary_state.get("srid")
    geom_fp = boundary_state.get("geometry_fingerprint") or compute_geometry_fingerprint(geom_hex, srid=srid)

    outcome: dict[str, Any] = dict(validation_outcome or {})
    if previous_metadata is not None:
        outcome["previous_geometry_metadata"] = previous_metadata
    if updated_metadata is not None:
        outcome["updated_geometry_metadata"] = updated_metadata
    elif "updated_geometry_metadata" not in outcome:
        outcome["captured_geometry_metadata"] = geometry_metadata_from_state(boundary_state)

    strict_4326 = await _version_column_requires_4326_multipolygon(session)
    if strict_4326 and srid is not None and int(srid) != 4326:
        # Preserve raw pre-normalization CRS details inside validation_outcome so
        # column typmod (MultiPolygon, 4326) is respected without losing provenance.
        outcome["pre_normalization_srid"] = int(srid)
        outcome["pre_normalization_ewkb_sha256"] = compute_geometry_fingerprint(geom_hex, srid=int(srid))
        geom_expr = func.ST_Multi(
            func.ST_CollectionExtract(
                func.ST_MakeValid(
                    func.ST_SetSRID(func.ST_GeomFromEWKB(func.decode(geom_hex, "hex")), 4326)
                ),
                3,
            )
        )
    else:
        geom_expr = func.ST_Multi(
            func.ST_CollectionExtract(
                func.ST_GeomFromEWKB(func.decode(geom_hex, "hex")),
                3,
            )
        ) if str(boundary_state.get("geom_type") or "").upper() == "POLYGON" else func.ST_GeomFromEWKB(
            func.decode(geom_hex, "hex")
        )

    src_props = boundary_state.get("source_properties")
    if src_props is None:
        src_props = {}

    inserted = (
        await session.execute(
            insert(VBV)
            .values(
                objectid=objectid,
                version_no=next_ver,
                village_id=boundary_state.get("village_id"),
                ac_no=int(boundary_state["ac_no"]),
                district_code=int(boundary_state["district_code"]),
                vil_lgd=boundary_state.get("vil_lgd"),
                name=str(boundary_state["name"]),
                alternate_name=boundary_state.get("alternate_name"),
                gis_object=geom_expr,
                source_properties=src_props,
                change_type=change_type,
                reason=reason,
                acting_root_admin_id=actor_id(actor),
                acting_username=actor.get("username"),
                plan_id=plan_id,
                geometry_fingerprint=geom_fp,
                validation_outcome=outcome,
            )
            .returning(
                VBV.c.version_id,
                VBV.c.objectid,
                VBV.c.version_no,
                VBV.c.change_type,
                VBV.c.plan_id,
                VBV.c.geometry_fingerprint,
                VBV.c.acting_root_admin_id,
                VBV.c.acting_username,
                VBV.c.created_at,
                VBV.c.validation_outcome,
            )
        )
    ).mappings().one()
    return _to_summary(dict(inserted), entity_type="village_boundary")


async def ensure_village_baseline_version(
    session,
    objectid: int,
    *,
    plan_id: UUID | None,
    actor: dict[str, Any],
    reason: str = "Pre-repair baseline snapshot",
) -> dict[str, Any]:
    """Ensure the live village_boundaries state is captured in village_boundary_versions before mutation.

    Returns ``{"state": state, "baseline_version": summary_or_none, "baseline_version_no": int}``.
    """
    state = await fetch_village_boundary_state(session, objectid)
    if not state:
        raise HTTPException(409, f"Village boundary #{objectid} not found")

    latest = await one(
        session,
        """
        SELECT version_no, geometry_fingerprint
        FROM public.village_boundary_versions
        WHERE objectid = :oid
        ORDER BY version_no DESC
        LIMIT 1
        """,
        oid=int(objectid),
    )
    if latest and latest["geometry_fingerprint"] == state["geometry_fingerprint"]:
        return {
            "state": state,
            "baseline_version": None,
            "baseline_version_no": int(latest["version_no"]),
        }

    baseline_summary = await record_village_boundary_version(
        session,
        state,
        change_type="update",
        reason=reason,
        plan_id=plan_id,
        actor=actor,
        validation_outcome={"baseline_captured": True},
        previous_metadata=geometry_metadata_from_state(state),
    )
    return {
        "state": state,
        "baseline_version": baseline_summary,
        "baseline_version_no": int(baseline_summary["version_no"]),
    }


async def check_village_rollback_conflicts(
    session,
    objectid: int,
    *,
    expected_applied_version_no: int,
    allow_conflict_resolution: bool = False,
    conflict_resolution_note: str | None = None,
) -> dict[str, Any]:
    """Refuse rollback if intervening newer versions or unrecorded live edits exist.

    Unless ``allow_conflict_resolution=True`` with a non-empty
    ``conflict_resolution_note``, any version newer than
    ``expected_applied_version_no`` (or live geometry divergence from the applied
    version) raises HTTP 409.
    """
    newer = await rows(
        session,
        """
        SELECT version_no, change_type, plan_id, geometry_fingerprint, acting_username, created_at
        FROM public.village_boundary_versions
        WHERE objectid = :oid AND version_no > :ver
        ORDER BY version_no ASC
        """,
        oid=int(objectid),
        ver=int(expected_applied_version_no),
    )
    applied_ver = await one(
        session,
        """
        SELECT version_no, geometry_fingerprint, change_type, plan_id
        FROM public.village_boundary_versions
        WHERE objectid = :oid AND version_no = :ver
        """,
        oid=int(objectid),
        ver=int(expected_applied_version_no),
    )
    if not applied_ver:
        raise HTTPException(
            409,
            f"Applied boundary version v{expected_applied_version_no} for #{objectid} is missing; rollback refused",
        )

    live_state = await fetch_village_boundary_state(session, objectid)
    if not live_state:
        raise HTTPException(409, f"Village boundary #{objectid} no longer exists; rollback refused")

    live_diverged = bool(
        applied_ver["geometry_fingerprint"]
        and live_state["geometry_fingerprint"] != applied_ver["geometry_fingerprint"]
    )
    has_conflicts = bool(newer) or live_diverged

    if has_conflicts:
        note_ok = bool(str(conflict_resolution_note or "").strip())
        if not (allow_conflict_resolution and note_ok):
            reasons = []
            if newer:
                latest_v = int(newer[-1]["version_no"])
                reasons.append(
                    f"{len(newer)} intervening newer version(s) exist (applied v{expected_applied_version_no}, latest v{latest_v})"
                )
            if live_diverged:
                reasons.append("live boundary geometry diverged from applied version snapshot")
            raise HTTPException(
                409,
                f"Rollback conflict on boundary #{objectid}: {'; '.join(reasons)}. "
                "Explicit conflict resolution with justification is required.",
            )

    return {
        "has_conflicts": has_conflicts,
        "intervening_versions": [serialize(r) for r in newer],
        "live_diverged": live_diverged,
        "resolution_authorized": bool(has_conflicts and allow_conflict_resolution),
        "conflict_resolution_note": str(conflict_resolution_note).strip() if conflict_resolution_note else None,
    }


async def rollback_village_boundary_to_version(
    session,
    objectid: int,
    *,
    restore_version_no: int,
    expected_applied_version_no: int,
    plan_id: UUID,
    actor: dict[str, Any],
    reason: str,
    allow_conflict_resolution: bool = False,
    conflict_resolution_note: str | None = None,
) -> dict[str, Any]:
    """Safely restore a village_boundaries row to ``restore_version_no`` with version tracking."""
    conflict_report = await check_village_rollback_conflicts(
        session,
        objectid,
        expected_applied_version_no=expected_applied_version_no,
        allow_conflict_resolution=allow_conflict_resolution,
        conflict_resolution_note=conflict_resolution_note,
    )

    target = await one(
        session,
        """
        SELECT version_no, village_id, ac_no, district_code, vil_lgd, name, alternate_name,
               source_properties, geometry_fingerprint,
               encode(ST_AsEWKB(gis_object), 'hex') AS gis_object_ewkb
        FROM public.village_boundary_versions
        WHERE objectid = :oid AND version_no = :ver
        """,
        oid=int(objectid),
        ver=int(restore_version_no),
    )
    if not target:
        raise HTTPException(
            409,
            f"Target restore version v{restore_version_no} for boundary #{objectid} was not found",
        )

    pre_rollback_state = await fetch_village_boundary_state(session, objectid)
    if not pre_rollback_state:
        raise HTTPException(409, f"Boundary #{objectid} not found during rollback")

    await session.execute(
        text(
            """
            UPDATE public.village_boundaries
            SET gis_object = ST_GeomFromEWKB(decode(:ewkb, 'hex')),
                village_id = :vid,
                ac_no = :ac_no,
                district_code = :district_code,
                vil_lgd = :vil_lgd,
                name = :name,
                alternate_name = :alt_name,
                source_properties = CAST(:src_props AS jsonb)
            WHERE objectid = :oid
            """
        ),
        {
            "ewkb": target["gis_object_ewkb"],
            "vid": target["village_id"],
            "ac_no": int(target["ac_no"]),
            "district_code": int(target["district_code"]),
            "vil_lgd": target["vil_lgd"],
            "name": target["name"],
            "alt_name": target["alternate_name"],
            "src_props": json.dumps(target["source_properties"] or {}),
            "oid": int(objectid),
        },
    )

    post_rollback_state = await fetch_village_boundary_state(session, objectid)
    if not post_rollback_state:
        raise HTTPException(409, f"Boundary #{objectid} disappeared after rollback update")

    rollback_summary = await record_village_boundary_version(
        session,
        post_rollback_state,
        change_type="repair_rollback",
        reason=reason,
        plan_id=plan_id,
        actor=actor,
        validation_outcome={
            "restored_from_version_no": int(restore_version_no),
            "expected_applied_version_no": int(expected_applied_version_no),
            "conflict_report": conflict_report,
        },
        previous_metadata=geometry_metadata_from_state(pre_rollback_state),
        updated_metadata=geometry_metadata_from_state(post_rollback_state),
    )
    return {
        "objectid": int(objectid),
        "restored_from_version_no": int(restore_version_no),
        "rollback_version": rollback_summary,
        "conflict_report": conflict_report,
    }


async def record_ac_boundary_version(
    session,
    ac_snap: dict[str, Any],
    *,
    change_type: str,
    reason: str,
    plan_id: UUID | None,
    actor: dict[str, Any],
) -> dict[str, Any]:
    """Record an AC boundary snapshot into ac_boundary_versions (reusing corrections.py pattern)."""
    if change_type not in ALLOWED_AC_CHANGE_TYPES:
        raise HTTPException(422, f"Unsupported AC boundary change_type '{change_type}'")

    ac_no = int(ac_snap["ac_no"])
    cur_ver = await session.scalar(
        text("SELECT COALESCE(MAX(version_no), 0) FROM public.ac_boundary_versions WHERE ac_no = :ac"),
        {"ac": ac_no},
    )
    next_ver = int(cur_ver or 0) + 1
    orig = ac_snap["original"]
    inserted = (
        await session.execute(
            insert(ACV)
            .values(
                ac_no=ac_no,
                version_no=next_ver,
                name=orig["name"],
                district_code=orig["district_code"],
                geojson_name=orig.get("geojson_name"),
                geojson_properties=orig.get("geojson_properties") or {},
                gis_boundary=func.ST_GeomFromEWKB(func.decode(orig["gis_boundary"], "hex")),
                change_type=change_type,
                reason=reason,
                plan_id=plan_id,
                acting_root_admin_id=actor_id(actor),
                acting_username=actor.get("username"),
            )
            .returning(
                ACV.c.version_id,
                ACV.c.ac_no,
                ACV.c.version_no,
                ACV.c.change_type,
                ACV.c.plan_id,
                ACV.c.acting_root_admin_id,
                ACV.c.acting_username,
                ACV.c.created_at,
            )
        )
    ).mappings().one()
    row_dict = dict(inserted)
    row_dict["geometry_fingerprint"] = compute_geometry_fingerprint(
        orig.get("gis_boundary"),
        srid=ac_snap.get("srid"),
    )
    row_dict["validation_outcome"] = {"ac_fingerprint": ac_snap.get("fingerprint")}
    return _to_summary(row_dict, entity_type="ac")


async def list_boundary_versions(
    session,
    *,
    entity_type: Literal["ac", "village_boundary"],
    entity_id: int,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List BoundaryVersionSummary-compatible version history for an AC or village boundary."""
    lim = max(1, min(int(limit or 50), 200))
    if entity_type == "ac":
        data = await rows(
            session,
            """
            SELECT ac_no, version_no, change_type, plan_id, acting_root_admin_id, acting_username, created_at,
                   encode(ST_AsEWKB(gis_boundary), 'hex') AS ewkb_hex,
                   ST_SRID(gis_boundary) AS srid
            FROM public.ac_boundary_versions
            WHERE ac_no = :eid
            ORDER BY version_no DESC
            LIMIT :lim
            """,
            eid=int(entity_id),
            lim=lim,
        )
        out = []
        for r in data:
            row_d = dict(r)
            row_d["geometry_fingerprint"] = compute_geometry_fingerprint(
                row_d.pop("ewkb_hex", None),
                srid=row_d.pop("srid", None),
            )
            out.append(_to_summary(row_d, entity_type="ac"))
        return out

    data = await rows(
        session,
        """
        SELECT objectid, version_no, change_type, plan_id, geometry_fingerprint,
               acting_root_admin_id, acting_username, created_at, validation_outcome
        FROM public.village_boundary_versions
        WHERE objectid = :eid
        ORDER BY version_no DESC
        LIMIT :lim
        """,
        eid=int(entity_id),
        lim=lim,
    )
    return [_to_summary(dict(r), entity_type="village_boundary") for r in data]


async def compare_boundary_versions(
    session,
    *,
    entity_type: Literal["ac", "village_boundary"],
    ac_no: int,
    from_version: int,
    to_version: int,
    objectid: int | None = None,
) -> dict[str, Any]:
    """Compare two boundary version snapshots and return geometry deltas + GeoJSON."""
    if from_version < 1 or to_version < 1:
        raise HTTPException(422, "from_version and to_version must be >= 1")
    if entity_type == "village_boundary" and objectid is None:
        raise HTTPException(422, "objectid is required for village_boundary compare")

    if entity_type == "ac":
        pair = await one(
            session,
            """
            WITH versions AS (
              SELECT version_no,
                     encode(ST_AsEWKB(gis_boundary), 'hex') AS ewkb_hex,
                     ST_SRID(gis_boundary) AS srid,
                     ST_AsGeoJSON(gis_boundary) AS geojson,
                     CASE WHEN gis_boundary IS NOT NULL
                          THEN ST_Area(ST_Transform(ST_MakeValid(gis_boundary), 3857)) ELSE NULL END AS area_m2,
                     CASE WHEN gis_boundary IS NOT NULL
                          THEN ST_Perimeter(ST_Transform(ST_MakeValid(gis_boundary), 3857)) ELSE NULL END AS perimeter_m
              FROM public.ac_boundary_versions
              WHERE ac_no = :ac AND version_no IN (:from_v, :to_v)
            )
            SELECT
              (SELECT ewkb_hex FROM versions WHERE version_no = :from_v) AS from_ewkb,
              (SELECT srid FROM versions WHERE version_no = :from_v) AS from_srid,
              (SELECT geojson FROM versions WHERE version_no = :from_v) AS from_geojson,
              (SELECT area_m2 FROM versions WHERE version_no = :from_v) AS from_area,
              (SELECT perimeter_m FROM versions WHERE version_no = :from_v) AS from_perimeter,
              (SELECT ewkb_hex FROM versions WHERE version_no = :to_v) AS to_ewkb,
              (SELECT srid FROM versions WHERE version_no = :to_v) AS to_srid,
              (SELECT geojson FROM versions WHERE version_no = :to_v) AS to_geojson,
              (SELECT area_m2 FROM versions WHERE version_no = :to_v) AS to_area,
              (SELECT perimeter_m FROM versions WHERE version_no = :to_v) AS to_perimeter,
              (
                SELECT CASE
                  WHEN f.gis_boundary IS NULL OR t.gis_boundary IS NULL THEN NULL
                  ELSE ST_Equals(ST_MakeValid(f.gis_boundary), ST_MakeValid(t.gis_boundary))
                END
                FROM public.ac_boundary_versions f
                JOIN public.ac_boundary_versions t ON t.ac_no = f.ac_no
                WHERE f.ac_no = :ac AND f.version_no = :from_v AND t.version_no = :to_v
              ) AS geometries_equal
            """,
            ac=int(ac_no),
            from_v=int(from_version),
            to_v=int(to_version),
        )
    else:
        pair = await one(
            session,
            """
            WITH versions AS (
              SELECT version_no, geometry_fingerprint,
                     encode(ST_AsEWKB(gis_object), 'hex') AS ewkb_hex,
                     ST_SRID(gis_object) AS srid,
                     ST_AsGeoJSON(gis_object) AS geojson,
                     CASE WHEN gis_object IS NOT NULL
                          THEN ST_Area(ST_Transform(ST_MakeValid(gis_object), 3857)) ELSE NULL END AS area_m2,
                     CASE WHEN gis_object IS NOT NULL
                          THEN ST_Perimeter(ST_Transform(ST_MakeValid(gis_object), 3857)) ELSE NULL END AS perimeter_m
              FROM public.village_boundary_versions
              WHERE objectid = :oid AND ac_no = :ac AND version_no IN (:from_v, :to_v)
            )
            SELECT
              (SELECT ewkb_hex FROM versions WHERE version_no = :from_v) AS from_ewkb,
              (SELECT srid FROM versions WHERE version_no = :from_v) AS from_srid,
              (SELECT geojson FROM versions WHERE version_no = :from_v) AS from_geojson,
              (SELECT area_m2 FROM versions WHERE version_no = :from_v) AS from_area,
              (SELECT perimeter_m FROM versions WHERE version_no = :from_v) AS from_perimeter,
              (SELECT geometry_fingerprint FROM versions WHERE version_no = :from_v) AS from_fp,
              (SELECT ewkb_hex FROM versions WHERE version_no = :to_v) AS to_ewkb,
              (SELECT srid FROM versions WHERE version_no = :to_v) AS to_srid,
              (SELECT geojson FROM versions WHERE version_no = :to_v) AS to_geojson,
              (SELECT area_m2 FROM versions WHERE version_no = :to_v) AS to_area,
              (SELECT perimeter_m FROM versions WHERE version_no = :to_v) AS to_perimeter,
              (SELECT geometry_fingerprint FROM versions WHERE version_no = :to_v) AS to_fp,
              (
                SELECT CASE
                  WHEN f.gis_object IS NULL OR t.gis_object IS NULL THEN NULL
                  ELSE ST_Equals(ST_MakeValid(f.gis_object), ST_MakeValid(t.gis_object))
                END
                FROM public.village_boundary_versions f
                JOIN public.village_boundary_versions t ON t.objectid = f.objectid
                WHERE f.objectid = :oid AND f.ac_no = :ac
                  AND f.version_no = :from_v AND t.version_no = :to_v
              ) AS geometries_equal
            """,
            oid=int(objectid),
            ac=int(ac_no),
            from_v=int(from_version),
            to_v=int(to_version),
        )

    if not pair or pair.get("from_ewkb") is None or pair.get("to_ewkb") is None:
        raise HTTPException(404, "One or both boundary versions were not found")

    from_fp = pair.get("from_fp") or compute_geometry_fingerprint(pair.get("from_ewkb"), srid=pair.get("from_srid"))
    to_fp = pair.get("to_fp") or compute_geometry_fingerprint(pair.get("to_ewkb"), srid=pair.get("to_srid"))
    from_area = float(pair["from_area"]) if pair.get("from_area") is not None else None
    to_area = float(pair["to_area"]) if pair.get("to_area") is not None else None
    from_perim = float(pair["from_perimeter"]) if pair.get("from_perimeter") is not None else None
    to_perim = float(pair["to_perimeter"]) if pair.get("to_perimeter") is not None else None
    geq = pair.get("geometries_equal")
    area_delta = (to_area - from_area) if from_area is not None and to_area is not None else None
    perim_delta = (to_perim - from_perim) if from_perim is not None and to_perim is not None else None

    def _fc(geojson_text: str | None, role: str) -> dict[str, Any]:
        if not geojson_text:
            return {"type": "FeatureCollection", "features": []}
        geom = json.loads(geojson_text)
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": geom,
                    "properties": {
                        "role": role,
                        "ac_no": int(ac_no),
                        "objectid": int(objectid) if objectid is not None else None,
                        "entity_type": entity_type,
                    },
                }
            ],
        }

    ac_gj = await session.scalar(
        text("SELECT ST_AsGeoJSON(gis_boundary) FROM public.ac WHERE ac_no=:ac"),
        {"ac": int(ac_no)},
    )
    ac_feature = {
        "type": "Feature",
        "geometry": json.loads(ac_gj) if ac_gj else None,
        "properties": {"ac_no": int(ac_no), "role": "ac_reference"},
    }

    return {
        "entity_type": entity_type,
        "ac_no": int(ac_no),
        "objectid": int(objectid) if objectid is not None else None,
        "from_version": int(from_version),
        "to_version": int(to_version),
        "from_fingerprint": from_fp,
        "to_fingerprint": to_fp,
        "geometries_equal": bool(geq) if geq is not None else False,
        "area_delta_m2": round(area_delta, 4) if area_delta is not None else None,
        "perimeter_delta_m": round(perim_delta, 4) if perim_delta is not None else None,
        "has_conflicts": False,
        "conflict_reason": None,
        "from_geojson": _fc(pair.get("from_geojson"), "from_version"),
        "to_geojson": _fc(pair.get("to_geojson"), "to_version"),
        "ac_geojson": ac_feature,
    }
