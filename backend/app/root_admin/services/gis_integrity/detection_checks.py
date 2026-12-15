"""Phase 1 PostGIS anomaly checks — deterministic, AC-scoped, index-friendly."""
from __future__ import annotations

import hashlib
import time
from typing import Any, Callable

from .common import one, rows
from .detection_config import DETECTION_CONFIG, DetectionConfig

AddFn = Callable[..., None]


def stable_fingerprint(
    category: str,
    entity_type: str,
    entity_id: int,
    *,
    ac_no: int | None = None,
    peer_ids: list[int] | None = None,
    extra: str = "",
) -> str:
    peers = ",".join(str(x) for x in sorted(peer_ids or []))
    raw = f"{category}|{entity_type}|{entity_id}|{ac_no or ''}|{peers}|{extra}"
    return hashlib.sha256(raw.encode()).hexdigest()[:40]


def _metric(check_metrics: dict[str, Any], name: str, started: float, *, count: int = 0, error: str | None = None):
    check_metrics[name] = {
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "findings": count,
        "ok": error is None,
        "error": error,
    }


def _src_prov(props) -> dict:
    if not isinstance(props, dict):
        return {}
    keys = ("Vill_LGD", "Vill_name", "Dist_LGD", "polygon_object_id", "source", "year_stat", "ac_nos")
    return {k: props.get(k) for k in keys if k in props}


def _emit_overlap_rows(rows_data, add: AddFn, ac_no: int, *, scope: str, cfg: DetectionConfig) -> int:
    count = 0
    for r in rows_data:
        inter = float(r["inter_m2"] or 0.0)
        a_area = float(r["a_area_m2"] or 0.0)
        b_area = float(r["b_area_m2"] or 0.0)
        if not r["exact_equal"] and inter <= cfg.overlap.min_intersection_m2:
            continue  # shared edge / touches only
        union = a_area + b_area - inter if (a_area + b_area - inter) > 0 else inter
        iou = (inter / union) if union > 0 else (1.0 if r["exact_equal"] else 0.0)
        pct_a = (100.0 * inter / a_area) if a_area > 0 else None
        pct_b = (100.0 * inter / b_area) if b_area > 0 else None

        if r["exact_equal"]:
            relation = "exact_duplicate"
        elif iou >= cfg.overlap.near_identical_iou:
            relation = "near_identical"
        elif r["a_contains_b"] or r["b_contains_a"]:
            relation = "complete_containment"
        elif iou >= cfg.overlap.partial_iou_min:
            relation = "partial_overlap"
        else:
            relation = "minor_overlap"

        # Warnings unless evidence of integrity defect (exact/near dup across distinct LGD or AC).
        is_defect = bool(
            r["exact_equal"]
            or (
                relation == "near_identical"
                and (
                    (r["a_lgd"] is not None and r["b_lgd"] is not None and int(r["a_lgd"]) != int(r["b_lgd"]))
                    or scope == "cross_ac"
                )
            )
        )
        severity = "error" if is_defect else "warning"
        classification = (
            "duplicate_or_blank_record"
            if relation in ("exact_duplicate", "near_identical")
            else "village_polygon_overlap"
        )
        category = "village_geometry_overlap"
        peer = [int(r["a_id"]), int(r["b_id"])]
        fp = stable_fingerprint(category, "boundary", int(r["a_id"]), ac_no=ac_no, peer_ids=peer, extra=relation)
        details = {
            "fingerprint": fp,
            "overlap_scope": scope,
            "relation": relation,
            "a_objectid": int(r["a_id"]),
            "b_objectid": int(r["b_id"]),
            "a_name": r["a_name"],
            "b_name": r["b_name"],
            "a_ac_no": int(r["a_ac"]),
            "b_ac_no": int(r["b_ac"]),
            "a_district_code": r["a_district"],
            "b_district_code": r["b_district"],
            "a_vil_lgd": r["a_lgd"],
            "b_vil_lgd": r["b_lgd"],
            "a_village_id": r["a_village_id"],
            "b_village_id": r["b_village_id"],
            "intersection_m2": round(inter, 2),
            "intersection_km2": round(inter / 1e6, 6),
            "pct_of_a": round(pct_a, 4) if pct_a is not None else None,
            "pct_of_b": round(pct_b, 4) if pct_b is not None else None,
            "iou": round(iou, 6),
            "a_valid": bool(r["a_valid"]),
            "b_valid": bool(r["b_valid"]),
            "a_source_provenance": _src_prov(r["a_source"]),
            "b_source_provenance": _src_prov(r["b_source"]),
            "verification_status": "unverified",
            "manual_review_required": not is_defect,
            "correction_eligible": False,
            "recommended_investigation_action": (
                "review_duplicate_or_transfer"
                if is_defect
                else "review_overlap_or_register_legitimate_containment"
            ),
            "note": "Shared edges without positive-area intersection are not reported as overlaps.",
        }
        add(
            category,
            severity,
            "boundary",
            int(r["a_id"]),
            f"Overlap {r['a_name'] or r['a_id']} ↔ {r['b_name'] or r['b_id']} ({relation})",
            details,
            eligible=False,
            classification=classification,
            fingerprint=fp,
        )
        count += 1
    return count


async def detect_village_overlaps(
    session,
    *,
    ac_no: int,
    add: AddFn,
    check_metrics: dict[str, Any],
    cfg: DetectionConfig | None = None,
) -> None:
    """Same-AC and cross-AC village polygon overlaps (positive area only)."""
    cfg = cfg or DETECTION_CONFIG
    started = time.perf_counter()
    findings = 0
    try:
        same = await rows(
            session,
            """
            WITH base AS (
              SELECT objectid, ac_no, district_code, name, village_id, vil_lgd, source_properties,
                     gis_object, ST_MakeValid(gis_object) AS g,
                     ST_Area(gis_object::geography) AS area_m2,
                     ST_IsValid(gis_object) AS valid
              FROM public.village_boundaries
              WHERE ac_no = :ac AND gis_object IS NOT NULL
            )
            SELECT a.objectid AS a_id, b.objectid AS b_id,
                   a.name AS a_name, b.name AS b_name,
                   a.vil_lgd AS a_lgd, b.vil_lgd AS b_lgd,
                   a.village_id AS a_village_id, b.village_id AS b_village_id,
                   a.ac_no AS a_ac, b.ac_no AS b_ac,
                   a.district_code AS a_district, b.district_code AS b_district,
                   a.valid AS a_valid, b.valid AS b_valid,
                   a.area_m2 AS a_area_m2, b.area_m2 AS b_area_m2,
                   a.source_properties AS a_source, b.source_properties AS b_source,
                   ST_Equals(a.g, b.g) AS exact_equal,
                   ST_Contains(a.g, b.g) AS a_contains_b,
                   ST_Contains(b.g, a.g) AS b_contains_a,
                   ST_Area(ST_CollectionExtract(ST_Intersection(a.g, b.g), 3)::geography) AS inter_m2
            FROM base a
            JOIN base b ON a.objectid < b.objectid AND a.gis_object && b.gis_object
            WHERE ST_Intersects(a.g, b.g)
              AND (
                ST_Equals(a.g, b.g)
                OR ST_Area(ST_CollectionExtract(ST_Intersection(a.g, b.g), 3)::geography) > :min_m2
              )
            ORDER BY a.objectid, b.objectid
            """,
            ac=ac_no,
            min_m2=cfg.overlap.min_intersection_m2,
        )
        findings += _emit_overlap_rows(same, add, ac_no, scope="same_ac", cfg=cfg)

        started_cross = time.perf_counter()
        cross = await rows(
            session,
            """
            SELECT a.objectid AS a_id, b.objectid AS b_id,
                   a.name AS a_name, b.name AS b_name,
                   a.vil_lgd AS a_lgd, b.vil_lgd AS b_lgd,
                   a.village_id AS a_village_id, b.village_id AS b_village_id,
                   a.ac_no AS a_ac, b.ac_no AS b_ac,
                   a.district_code AS a_district, b.district_code AS b_district,
                   ST_IsValid(a.gis_object) AS a_valid, ST_IsValid(b.gis_object) AS b_valid,
                   ST_Area(a.gis_object::geography) AS a_area_m2,
                   ST_Area(b.gis_object::geography) AS b_area_m2,
                   a.source_properties AS a_source, b.source_properties AS b_source,
                   ST_Equals(ST_MakeValid(a.gis_object), ST_MakeValid(b.gis_object)) AS exact_equal,
                   ST_Contains(ST_MakeValid(a.gis_object), ST_MakeValid(b.gis_object)) AS a_contains_b,
                   ST_Contains(ST_MakeValid(b.gis_object), ST_MakeValid(a.gis_object)) AS b_contains_a,
                   ST_Area(ST_CollectionExtract(
                     ST_Intersection(ST_MakeValid(a.gis_object), ST_MakeValid(b.gis_object)), 3
                   )::geography) AS inter_m2
            FROM public.village_boundaries a
            JOIN public.village_boundaries b
              ON b.ac_no <> a.ac_no
             AND b.gis_object IS NOT NULL
             AND a.gis_object && b.gis_object
            WHERE a.ac_no = :ac AND a.gis_object IS NOT NULL
              AND ST_Intersects(ST_MakeValid(a.gis_object), ST_MakeValid(b.gis_object))
              AND (
                ST_Equals(ST_MakeValid(a.gis_object), ST_MakeValid(b.gis_object))
                OR ST_Area(ST_CollectionExtract(
                     ST_Intersection(ST_MakeValid(a.gis_object), ST_MakeValid(b.gis_object)), 3
                   )::geography) > :min_m2
              )
            ORDER BY a.objectid, b.objectid
            LIMIT 2000
            """,
            ac=ac_no,
            min_m2=cfg.overlap.min_intersection_m2,
        )
        findings += _emit_overlap_rows(cross, add, ac_no, scope="cross_ac", cfg=cfg)
        _metric(check_metrics, "village_overlaps", started, count=findings)
        check_metrics["village_overlaps"]["cross_elapsed_ms"] = int(
            (time.perf_counter() - started_cross) * 1000
        )
    except Exception as exc:  # noqa: BLE001 — isolate check failure
        _metric(check_metrics, "village_overlaps", started, count=findings, error=str(exc)[:500])
        raise


async def detect_slivers(
    session,
    *,
    ac_no: int,
    ac_total_km2: float,
    add: AddFn,
    check_metrics: dict[str, Any],
    cfg: DetectionConfig | None = None,
) -> None:
    cfg = cfg or DETECTION_CONFIG
    started = time.perf_counter()
    try:
        data = await rows(
            session,
            """
            SELECT b.objectid, b.name, b.vil_lgd, b.village_id, b.district_code, b.source_properties,
                   ST_IsValid(b.gis_object) AS valid,
                   ST_SRID(b.gis_object) AS srid,
                   ST_Area(b.gis_object::geography)/1e6 AS area_km2,
                   ST_Perimeter(b.gis_object::geography) AS perimeter_m,
                   CASE WHEN ST_Area(b.gis_object::geography) > 0
                     THEN 4.0 * pi() * ST_Area(b.gis_object::geography)
                          / NULLIF(power(ST_Perimeter(b.gis_object::geography), 2), 0)
                     ELSE 0 END AS compactness,
                   EXISTS (
                     SELECT 1 FROM public.village_boundaries o
                     WHERE o.ac_no = b.ac_no AND o.objectid <> b.objectid
                       AND o.gis_object && b.gis_object
                       AND ST_Touches(ST_MakeValid(o.gis_object), ST_MakeValid(b.gis_object))
                   ) AS touches_neighbor
            FROM public.village_boundaries b
            WHERE b.ac_no = :ac AND b.gis_object IS NOT NULL AND NOT ST_IsEmpty(b.gis_object)
            ORDER BY b.objectid
            """,
            ac=ac_no,
        )
        findings = 0
        for r in data:
            area = float(r["area_km2"] or 0.0)
            compact = float(r["compactness"] or 0.0)
            peri = float(r["perimeter_m"] or 0.0)
            rel = (area / ac_total_km2) if ac_total_km2 > 0 else None
            abs_hit = area > 0 and area <= cfg.sliver.absolute_area_km2
            rel_hit = rel is not None and rel <= cfg.sliver.relative_area_of_ac
            shape_hit = peri >= cfg.sliver.min_perimeter_m and compact <= cfg.sliver.max_compactness and area <= max(
                cfg.sliver.absolute_area_km2 * 20, 0.05
            )
            if not (abs_hit or rel_hit or shape_hit):
                continue
            reasons = []
            if abs_hit:
                reasons.append("absolute_area")
            if rel_hit:
                reasons.append("relative_area")
            if shape_hit:
                reasons.append("low_compactness")
            fp = stable_fingerprint("sliver_polygon", "boundary", int(r["objectid"]), ac_no=ac_no, extra=",".join(reasons))
            add(
                "sliver_polygon",
                "warning",
                "boundary",
                int(r["objectid"]),
                f"Sliver candidate {r['name'] or r['objectid']} ({area:.4f} km²)",
                {
                    "fingerprint": fp,
                    "area_km2": round(area, 6),
                    "relative_area_of_ac": round(rel, 8) if rel is not None else None,
                    "perimeter_m": round(peri, 2),
                    "compactness": round(compact, 6),
                    "sliver_reasons": reasons,
                    "touches_neighbor": bool(r["touches_neighbor"]),
                    "vil_lgd": r["vil_lgd"],
                    "village_id": r["village_id"],
                    "district_code": r["district_code"],
                    "valid": bool(r["valid"]),
                    "srid": r["srid"],
                    "source_provenance": _src_prov(r["source_properties"]),
                    "thresholds": {
                        "absolute_area_km2": cfg.sliver.absolute_area_km2,
                        "relative_area_of_ac": cfg.sliver.relative_area_of_ac,
                        "max_compactness": cfg.sliver.max_compactness,
                    },
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "investigate_sliver_do_not_auto_delete",
                    "note": "Slivers are flagged for investigation only; never auto-deleted or redistributed.",
                },
                eligible=False,
                classification="sliver_geometry",
                fingerprint=fp,
            )
            findings += 1
        _metric(check_metrics, "sliver_polygons", started, count=findings)
    except Exception as exc:  # noqa: BLE001
        _metric(check_metrics, "sliver_polygons", started, error=str(exc)[:500])
        raise


async def detect_boundary_gaps(
    session,
    *,
    ac_no: int,
    ac_total_km2: float,
    add: AddFn,
    check_metrics: dict[str, Any],
    cfg: DetectionConfig | None = None,
) -> None:
    """Uncovered AC area with preliminary gap classifications (no auto-assignment)."""
    cfg = cfg or DETECTION_CONFIG
    started = time.perf_counter()
    try:
        gap = await one(
            session,
            """
            WITH ac_g AS (SELECT ST_MakeValid(gis_boundary) AS geom FROM public.ac WHERE ac_no = :ac),
                 vb AS (
                   SELECT ST_Union(ST_MakeValid(gis_object)) AS geom,
                          count(*) AS boundary_count
                   FROM public.village_boundaries
                   WHERE ac_no = :ac AND gis_object IS NOT NULL
                 ),
                 gap AS (
                   SELECT CASE WHEN vb.geom IS NULL THEN ac_g.geom
                               ELSE ST_Difference(ac_g.geom, vb.geom) END AS geom,
                          vb.boundary_count
                   FROM ac_g, vb
                 ),
                 edge AS (
                   SELECT ST_Buffer(ST_Boundary(ac_g.geom)::geography, :buf)::geometry AS ring
                   FROM ac_g
                 )
            SELECT
              ST_Area(gap.geom::geography)/1e6 AS uncovered_km2,
              ST_Area(ST_Intersection(gap.geom, edge.ring)::geography)/1e6 AS edge_gap_km2,
              GREATEST(0, ST_Area(gap.geom::geography)/1e6
                - COALESCE(ST_Area(ST_Intersection(gap.geom, edge.ring)::geography)/1e6, 0)) AS interior_gap_km2,
              gap.boundary_count,
              ST_IsEmpty(gap.geom) AS gap_empty,
              CASE WHEN NOT ST_IsEmpty(gap.geom) AND ST_NPoints(gap.geom) < 5000
                   THEN encode(ST_AsEWKB(ST_CollectionExtract(gap.geom, 3)), 'hex') END AS gap_ewkb,
              (
                SELECT jsonb_agg(jsonb_build_object('objectid', x.objectid, 'name', x.name))
                FROM (
                  SELECT vb2.objectid, vb2.name
                  FROM public.village_boundaries vb2, gap
                  WHERE vb2.ac_no = :ac AND vb2.gis_object IS NOT NULL
                    AND ST_Intersects(ST_MakeValid(vb2.gis_object), ST_Boundary(gap.geom))
                  ORDER BY vb2.objectid LIMIT 40
                ) x
              ) AS adjacent_boundaries
            FROM gap, edge
            """,
            ac=ac_no,
            buf=cfg.gap.edge_gap_buffer_m,
        )
        if not gap or gap["gap_empty"]:
            _metric(check_metrics, "boundary_gaps", started, count=0)
            return

        uncovered = float(gap["uncovered_km2"] or 0.0)
        interior = float(gap["interior_gap_km2"] or 0.0)
        edge_km2 = float(gap["edge_gap_km2"] or 0.0)
        boundary_count = int(gap["boundary_count"] or 0)
        if uncovered <= cfg.gap.uncovered_warn_km2 and interior <= cfg.gap.internal_gap_min_km2:
            _metric(check_metrics, "boundary_gaps", started, count=0)
            return

        # Preliminary classification — confirmed only with strong evidence.
        if boundary_count == 0 and uncovered > cfg.gap.uncovered_warn_km2:
            classification = "incomplete_source_coverage"
            severity = "warning"
            prelim = "incomplete_source_coverage"
        elif interior > cfg.gap.internal_gap_min_km2 and boundary_count >= 3 and edge_km2 < interior * 0.35:
            classification = "suspected_topology_gap"
            severity = "warning"
            prelim = "suspected_topology_gap"
        elif uncovered > cfg.gap.uncovered_warn_km2:
            classification = "potential_legitimate_gap"
            severity = "info"
            prelim = "potential_legitimate_gap"
        else:
            classification = "requires_manual_verification"
            severity = "info"
            prelim = "requires_manual_verification"

        category = "boundary_gaps"
        fp = stable_fingerprint(category, "ac", ac_no, ac_no=ac_no, extra=f"{uncovered:.3f}:{prelim}")
        add(
            category,
            severity,
            "ac",
            ac_no,
            f"AC {ac_no} uncovered area ({uncovered:.2f} km² · {prelim})",
            {
                "fingerprint": fp,
                "ac_no": ac_no,
                "uncovered_km2": round(uncovered, 4),
                "interior_gap_km2": round(interior, 4),
                "edge_gap_km2": round(edge_km2, 4),
                "ac_total_km2": round(ac_total_km2, 4),
                "boundary_count": boundary_count,
                "adjacent_boundaries": gap["adjacent_boundaries"] or [],
                "gap_ewkb": gap["gap_ewkb"],
                "preliminary_classification": prelim,
                "verification_status": "unverified",
                "manual_review_required": True,
                "correction_eligible": False,
                "recommended_investigation_action": "review_gap_vs_source_coverage_do_not_nearest_assign",
                "note": (
                    "Uncovered land is not automatically an incorrect boundary. "
                    "Do not assign uncovered land to the nearest village."
                ),
            },
            eligible=False,
            classification=classification,
            fingerprint=fp,
        )
        _metric(check_metrics, "boundary_gaps", started, count=1)
    except Exception as exc:  # noqa: BLE001
        _metric(check_metrics, "boundary_gaps", started, error=str(exc)[:500])
        raise


async def detect_polling_station_spatial(
    session,
    *,
    ac_no: int,
    add: AddFn,
    check_metrics: dict[str, Any],
) -> None:
    """PS coordinate integrity — containment is evidence, never authoritative reassignment."""
    started = time.perf_counter()
    try:
        data = await rows(
            session,
            """
            SELECT p.ps_id, p.name, p.ac_no, p.village_id, p.location IS NOT NULL AS has_location,
                   ST_SRID(p.location) AS srid,
                   ST_IsValid(p.location) AS loc_valid,
                   ST_X(p.location) AS lon, ST_Y(p.location) AS lat,
                   a.gis_boundary IS NOT NULL AS ac_has_geom,
                   ST_IsValid(a.gis_boundary) AS ac_valid,
                   CASE WHEN p.location IS NOT NULL AND a.gis_boundary IS NOT NULL AND ST_IsValid(a.gis_boundary)
                        THEN ST_Within(p.location, ST_MakeValid(a.gis_boundary)) END AS inside_ac,
                   v.name AS village_name, v.ac_no AS village_ac_no,
                   vb.objectid AS village_boundary_id,
                   vb.valid AS village_boundary_valid,
                   CASE WHEN p.location IS NOT NULL AND vb.geom IS NOT NULL AND vb.valid
                        THEN ST_Within(p.location, vb.geom) END AS inside_village_geom
            FROM public.polling_stations p
            JOIN public.ac a ON a.ac_no = p.ac_no
            LEFT JOIN public.villages v ON v.village_id = p.village_id
            LEFT JOIN LATERAL (
              SELECT b.objectid, ST_MakeValid(b.gis_object) AS geom, ST_IsValid(b.gis_object) AS valid
              FROM public.village_boundaries b
              WHERE (b.village_id = p.village_id)
                 OR EXISTS (
                   SELECT 1 FROM public.village_boundary_village_links l
                   WHERE l.boundary_objectid = b.objectid AND l.village_id = p.village_id
                 )
              ORDER BY b.objectid LIMIT 1
            ) vb ON true
            WHERE p.ac_no = :ac
            ORDER BY p.ps_id
            """,
            ac=ac_no,
        )
        findings = 0
        for r in data:
            problems = []
            if not r["has_location"]:
                problems.append("missing_coordinates")
            else:
                if r["srid"] != 4326:
                    problems.append("incorrect_srid")
                if r["loc_valid"] is False:
                    problems.append("invalid_coordinates")
                if r["ac_has_geom"] and r["ac_valid"] and r["inside_ac"] is False:
                    problems.append("outside_assigned_ac")
                if r["village_id"] is not None:
                    if r["village_ac_no"] is not None and int(r["village_ac_no"]) != ac_no:
                        problems.append("conflicting_village_ac_association")
                    if r["village_boundary_id"] is None:
                        problems.append("verification_blocked_missing_village_boundary")
                    elif r["village_boundary_valid"] is False:
                        problems.append("verification_blocked_invalid_village_boundary")
                    elif r["inside_village_geom"] is False:
                        problems.append("outside_associated_village_geometry")

            if not problems:
                continue

            severity = "error" if any(
                p in problems
                for p in ("invalid_coordinates", "incorrect_srid", "outside_assigned_ac", "conflicting_village_ac_association")
            ) else "warning"
            fp = stable_fingerprint(
                "polling_station_spatial",
                "polling_station",
                int(r["ps_id"]),
                ac_no=ac_no,
                extra=",".join(problems),
            )
            add(
                "polling_station_spatial",
                severity,
                "polling_station",
                int(r["ps_id"]),
                f"PS {r['name']} · {', '.join(problems)}",
                {
                    "fingerprint": fp,
                    "ps_id": int(r["ps_id"]),
                    "ac_no": ac_no,
                    "village_id": r["village_id"],
                    "village_name": r["village_name"],
                    "problems": problems,
                    "srid": r["srid"],
                    "lon": float(r["lon"]) if r["lon"] is not None else None,
                    "lat": float(r["lat"]) if r["lat"] is not None else None,
                    "inside_ac": r["inside_ac"],
                    "inside_village_geom": r["inside_village_geom"],
                    "village_boundary_id": r["village_boundary_id"],
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "review_ps_assignment_do_not_auto_relocate",
                    "note": (
                        "Coordinate containment alone must not establish authoritative village or AC assignment. "
                        "Stations are never automatically relocated."
                    ),
                },
                eligible=False,
                classification="polling_station_spatial_discrepancy",
                fingerprint=fp,
            )
            findings += 1
        _metric(check_metrics, "polling_station_spatial", started, count=findings)
    except Exception as exc:  # noqa: BLE001
        _metric(check_metrics, "polling_station_spatial", started, error=str(exc)[:500])
        raise


async def detect_orphan_relationships(
    session,
    *,
    ac_no: int,
    add: AddFn,
    check_metrics: dict[str, Any],
) -> None:
    """Dangling village_id / link / version references (detection only)."""
    started = time.perf_counter()
    findings = 0
    try:
        dangling_links = await rows(
            session,
            """
            SELECT l.boundary_objectid, l.village_id, b.ac_no AS boundary_ac, v.ac_no AS village_ac
            FROM public.village_boundary_village_links l
            JOIN public.village_boundaries b ON b.objectid = l.boundary_objectid
            LEFT JOIN public.villages v ON v.village_id = l.village_id
            WHERE b.ac_no = :ac AND (v.village_id IS NULL OR v.ac_no <> b.ac_no)
            ORDER BY l.boundary_objectid, l.village_id
            LIMIT 500
            """,
            ac=ac_no,
        )
        for r in dangling_links:
            fp = stable_fingerprint(
                "orphan_gis_relationship",
                "boundary",
                int(r["boundary_objectid"]),
                ac_no=ac_no,
                peer_ids=[int(r["village_id"])],
                extra="dangling_link",
            )
            add(
                "orphan_gis_relationship",
                "error",
                "boundary",
                int(r["boundary_objectid"]),
                f"Dangling boundary↔village link #{r['boundary_objectid']}→{r['village_id']}",
                {
                    "fingerprint": fp,
                    "boundary_objectid": int(r["boundary_objectid"]),
                    "village_id": int(r["village_id"]),
                    "boundary_ac": r["boundary_ac"],
                    "village_ac": r["village_ac"],
                    "orphan_kind": "dangling_link",
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "review_or_remove_dangling_link",
                },
                eligible=False,
                classification="orphan_gis_relationship",
                fingerprint=fp,
            )
            findings += 1

        bad_direct = await rows(
            session,
            """
            SELECT b.objectid, b.village_id, b.name
            FROM public.village_boundaries b
            WHERE b.ac_no = :ac AND b.village_id IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM public.villages v WHERE v.village_id = b.village_id)
            ORDER BY b.objectid LIMIT 500
            """,
            ac=ac_no,
        )
        for r in bad_direct:
            fp = stable_fingerprint(
                "orphan_gis_relationship",
                "boundary",
                int(r["objectid"]),
                ac_no=ac_no,
                peer_ids=[int(r["village_id"])],
                extra="missing_village_row",
            )
            add(
                "orphan_gis_relationship",
                "error",
                "boundary",
                int(r["objectid"]),
                f"Boundary {r['name'] or r['objectid']} points to missing village {r['village_id']}",
                {
                    "fingerprint": fp,
                    "boundary_objectid": int(r["objectid"]),
                    "village_id": int(r["village_id"]),
                    "orphan_kind": "missing_village_row",
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "clear_or_relink_missing_village_fk",
                },
                eligible=False,
                classification="orphan_gis_relationship",
                fingerprint=fp,
            )
            findings += 1

        _metric(check_metrics, "orphan_relationships", started, count=findings)
    except Exception as exc:  # noqa: BLE001
        _metric(check_metrics, "orphan_relationships", started, error=str(exc)[:500])
        raise


async def run_phase1_checks(
    session,
    *,
    ac_no: int,
    ac_total_km2: float,
    ac_present: bool,
    ac_valid: bool,
    add: AddFn,
    progress,
    check_metrics: dict[str, Any],
    cfg: DetectionConfig | None = None,
) -> list[str]:
    """Run Phase 1 spatial checks with per-check failure isolation.

    Returns list of check names that failed (for summary / health gating).
    A failed check must not silently mark the AC healthy.
    """
    cfg = cfg or DETECTION_CONFIG
    failed: list[str] = []

    await progress(62, "Detecting village geometry overlaps")
    try:
        await detect_village_overlaps(session, ac_no=ac_no, add=add, check_metrics=check_metrics, cfg=cfg)
    except Exception:  # noqa: BLE001
        failed.append("village_overlaps")

    await progress(68, "Detecting sliver polygons")
    try:
        await detect_slivers(
            session, ac_no=ac_no, ac_total_km2=ac_total_km2, add=add, check_metrics=check_metrics, cfg=cfg
        )
    except Exception:  # noqa: BLE001
        failed.append("sliver_polygons")

    if ac_present and ac_valid:
        await progress(74, "Classifying boundary gaps / uncovered areas")
        try:
            await detect_boundary_gaps(
                session, ac_no=ac_no, ac_total_km2=ac_total_km2, add=add, check_metrics=check_metrics, cfg=cfg
            )
        except Exception:  # noqa: BLE001
            failed.append("boundary_gaps")
    else:
        check_metrics["boundary_gaps"] = {
            "elapsed_ms": 0,
            "findings": 0,
            "ok": True,
            "skipped": "ac_boundary_unavailable",
        }

    await progress(80, "Checking polling station spatial integrity")
    try:
        await detect_polling_station_spatial(session, ac_no=ac_no, add=add, check_metrics=check_metrics)
    except Exception:  # noqa: BLE001
        failed.append("polling_station_spatial")

    await progress(86, "Checking orphan GIS relationships")
    try:
        await detect_orphan_relationships(session, ac_no=ac_no, add=add, check_metrics=check_metrics)
    except Exception:  # noqa: BLE001
        failed.append("orphan_relationships")

    from .historical_checks import run_historical_checks

    failed.extend(
        await run_historical_checks(
            session,
            ac_no=ac_no,
            add=add,
            progress=progress,
            check_metrics=check_metrics,
        )
    )

    return failed
