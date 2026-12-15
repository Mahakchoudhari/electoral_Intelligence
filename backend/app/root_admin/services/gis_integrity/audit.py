"""Repeatable-read PostGIS source inspection. Only the worker persists findings."""
from collections import Counter
import json
from uuid import uuid4

from .common import PLACEHOLDER, ac_snapshot, baseline, dependencies, rows, one
from .detection_checks import run_phase1_checks, stable_fingerprint
from .detection_config import DETECTION_CONFIG


def _is_blank(value) -> bool:
    return not str(value or "").strip()


async def inspect_ac(session, ac_no, progress, mismatch_threshold_pct: float = 5.0):
    before = await baseline(session, ac_no)
    await progress(12, "Inspecting AC and district reference boundaries")
    ac_snap = await ac_snapshot(session, ac_no)
    ac_meta = await one(
        session,
        """
        SELECT a.ac_no, a.name AS ac_name, a.district_code, a.geojson_name, a.geojson_properties,
               d.name AS district_name, d.district_lgd, d.source_properties AS district_source_properties,
               CASE WHEN d.district_code IS NOT NULL
                    THEN encode(sha256(convert_to(row_to_json(d)::text,'UTF8')),'hex') END AS district_fingerprint,
               a.gis_boundary IS NOT NULL AS ac_present,
               ST_IsValid(a.gis_boundary) AS ac_valid,
               ST_SRID(a.gis_boundary) AS ac_srid,
               d.gis_boundary IS NOT NULL AS dist_present,
               ST_IsValid(d.gis_boundary) AS dist_valid,
               CASE WHEN a.gis_boundary IS NOT NULL
                    THEN ST_Area(a.gis_boundary::geography) / 1e6 ELSE 0.0 END AS ac_total_km2,
               CASE WHEN d.gis_boundary IS NOT NULL
                    THEN ST_Area(d.gis_boundary::geography) / 1e6 ELSE 0.0 END AS district_total_km2,
               CASE WHEN a.gis_boundary IS NOT NULL AND d.gis_boundary IS NOT NULL
                    THEN ST_Area(ST_Intersection(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography) / 1e6
                    ELSE 0.0 END AS intersection_km2,
               CASE WHEN a.gis_boundary IS NOT NULL AND d.gis_boundary IS NOT NULL
                    THEN ST_Area(ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography) / 1e6
                    ELSE 0.0 END AS outside_km2
        FROM public.ac a
        LEFT JOIN public.districts d ON d.district_code = a.district_code
        WHERE a.ac_no = :ac
        """,
        ac=ac_no,
    )

    await progress(25, "Checking village polygons, LGD codes and source metadata")
    boundaries = await rows(
        session,
        r"""
      SELECT b.objectid,b.ac_no,b.district_code,b.name,b.village_id,b.vil_lgd,b.source_properties,
        encode(sha256(convert_to(row_to_json(b)::text,'UTF8')),'hex') fingerprint,
        to_jsonb(b)||jsonb_build_object('gis_object',encode(ST_AsEWKB(b.gis_object),'hex')) original,
        ST_IsValid(b.gis_object) valid,ST_IsValidReason(b.gis_object) validity_reason,
        ST_IsEmpty(b.gis_object) empty,ST_SRID(b.gis_object) srid,
        ST_Area(b.gis_object::geography)/1e6 AS area_km2,
        CASE WHEN a.gis_boundary IS NOT NULL AND NOT ST_IsEmpty(a.gis_boundary)
          THEN 100.0*ST_Area(ST_CollectionExtract(ST_Intersection(ST_MakeValid(b.gis_object),
             ST_MakeValid(a.gis_boundary)),3)::geography)/NULLIF(ST_Area(ST_MakeValid(b.gis_object)::geography),0) END overlap_pct,
        CASE WHEN a.gis_boundary IS NOT NULL AND d.gis_boundary IS NOT NULL
          THEN ST_Area(ST_Difference(ST_MakeValid(b.gis_object), ST_MakeValid(d.gis_boundary))::geography)/1e6
          ELSE 0.0 END AS outside_dist_km2,
        (SELECT COALESCE(max(version_no),0) FROM village_boundary_versions v WHERE v.objectid=b.objectid) version,
        (SELECT count(*) FROM village_boundary_village_links l WHERE l.boundary_objectid=b.objectid) links,
        EXISTS(SELECT 1 FROM village_boundary_village_links l JOIN villages v USING(village_id)
          WHERE l.boundary_objectid=b.objectid AND v.ac_no<>b.ac_no) link_ac_mismatch,
        EXISTS(SELECT 1 FROM villages v WHERE v.village_id=b.village_id AND v.ac_no<>b.ac_no) direct_ac_mismatch,
        (SELECT count(*) FROM election_booths eb
         LEFT JOIN village_boundary_village_links l ON l.boundary_objectid=b.objectid
         WHERE eb.ac_no=b.ac_no AND eb.village_id IS NOT NULL
           AND (eb.village_id=b.village_id OR eb.village_id=l.village_id)) AS ac_booths_count,
        other.objectid canonical_id,other.ac_no canonical_ac,other.name canonical_name,
        other.original canonical_original,other.fingerprint canonical_fingerprint,other.version canonical_version,
        (b.source_properties->>'polygon_object_id') source_id,
        referenced.objectid referenced_source_id,referenced.ac_no referenced_source_ac,
        CASE WHEN referenced.objectid IS NOT NULL AND ST_IsValid(b.gis_object) AND ST_IsValid(referenced.gis_object)
          THEN ST_Equals(b.gis_object,referenced.gis_object) END source_geometry_equal,
        (b.district_code<>a.district_code) district_ac_mismatch
      FROM public.village_boundaries b
      JOIN public.ac a ON a.ac_no=b.ac_no
      LEFT JOIN public.districts d ON d.district_code=a.district_code
      LEFT JOIN public.village_boundaries referenced ON referenced.objectid=CASE
        WHEN b.source_properties->>'polygon_object_id' ~ '^[0-9]{1,18}$'
        THEN (b.source_properties->>'polygon_object_id')::bigint END
      LEFT JOIN LATERAL (
        SELECT o.objectid,o.ac_no,o.name,
          to_jsonb(o)||jsonb_build_object('gis_object',encode(ST_AsEWKB(o.gis_object),'hex')) original,
          encode(sha256(convert_to(row_to_json(o)::text,'UTF8')),'hex') fingerprint,
          (SELECT COALESCE(max(version_no),0) FROM village_boundary_versions v WHERE v.objectid=o.objectid) version
        FROM public.village_boundaries o WHERE o.objectid<>b.objectid AND o.gis_object && b.gis_object
          AND CASE WHEN ST_IsValid(o.gis_object) AND ST_IsValid(b.gis_object)
            THEN ST_Equals(o.gis_object,b.gis_object) ELSE false END
        ORDER BY (o.objectid::text=COALESCE(b.source_properties->>'polygon_object_id','')) DESC,
          (o.name !~* '^Locality\s+[0-9]+$' AND NULLIF(TRIM(o.name),'') IS NOT NULL) DESC,o.objectid LIMIT 1
      ) other ON true WHERE b.ac_no=:ac ORDER BY b.objectid
    """,
        ac=ac_no,
    )

    potential = [
        r["objectid"]
        for r in boundaries
        if (PLACEHOLDER.fullmatch(r["name"] or "") or _is_blank(r["name"]))
    ]
    await progress(45, "Inspecting direct, indirect and historical dependencies")
    dep = await dependencies(session, potential)

    # Pre-load LGD peers across all ACs for LGD conflict & cross-AC canonical detection.
    lgd_vals = sorted(
        {
            int(r["vil_lgd"])
            for r in boundaries
            if r["vil_lgd"] is not None
        }
        | {
            int(r["source_properties"]["Vill_LGD"])
            for r in boundaries
            if isinstance(r["source_properties"], dict)
            and str(r["source_properties"].get("Vill_LGD") or "").isdigit()
        }
    )
    lgd_peers: dict[int, list[dict]] = {}
    if lgd_vals:
        peer_rows = await rows(
            session,
            """
            SELECT vb.objectid, vb.ac_no, vb.district_code, vb.vil_lgd, vb.name, vb.village_id,
                   EXISTS(SELECT 1 FROM public.villages v WHERE v.village_id=vb.village_id AND v.ac_no=vb.ac_no) AS has_direct_village_in_ac,
                   EXISTS(
                     SELECT 1 FROM election_booths eb
                     LEFT JOIN village_boundary_village_links l ON l.boundary_objectid=vb.objectid
                     WHERE eb.ac_no=vb.ac_no AND eb.village_id IS NOT NULL
                       AND (eb.village_id=vb.village_id OR eb.village_id=l.village_id)
                   ) AS has_booths_in_ac,
                   (SELECT COUNT(*) FROM election_booths eb
                    LEFT JOIN village_boundary_village_links l ON l.boundary_objectid=vb.objectid
                    WHERE eb.ac_no=vb.ac_no AND eb.village_id IS NOT NULL
                      AND (eb.village_id=vb.village_id OR eb.village_id=l.village_id)) AS booth_count
            FROM public.village_boundaries vb
            WHERE vb.vil_lgd = ANY(:lgds)
            ORDER BY vb.objectid
            """,
            lgds=lgd_vals,
        )
        for pr in peer_rows:
            lgd_peers.setdefault(int(pr["vil_lgd"]), []).append(dict(pr))

    issues: list[dict] = []
    check_metrics: dict = {}

    def add(
        category,
        severity,
        typ,
        entity_id,
        label,
        details,
        eligible=False,
        classification="requires_manual_verification",
        fingerprint=None,
    ):
        fp = fingerprint or (details or {}).get("fingerprint")
        if not fp:
            fp = stable_fingerprint(category, typ, int(entity_id), ac_no=ac_no)
        if isinstance(details, dict) and "fingerprint" not in details:
            details = {**details, "fingerprint": fp}
        issues.append(
            dict(
                issue_id=uuid4(),
                category=category,
                severity=severity,
                entity_type=typ,
                entity_id=entity_id,
                label=label or f"{typ} {entity_id}",
                eligible=eligible,
                status="open",
                classification=classification,
                details=details,
                fingerprint=fp,
            )
        )

    # 1. AC boundary validity, AC-district mismatch, neighboring overlaps & interior gaps
    ac_total_km2 = float(ac_meta["ac_total_km2"] or 0.0)
    inter_km2 = float(ac_meta["intersection_km2"] or 0.0)
    outside_km2 = float(ac_meta["outside_km2"] or 0.0)
    outside_pct = (outside_km2 / ac_total_km2 * 100.0) if ac_total_km2 > 0 else 0.0

    if not ac_meta["ac_present"] or not ac_meta["ac_valid"] or ac_meta["ac_srid"] != 4326:
        add(
            "ac_boundary_unverified",
            "error",
            "ac",
            ac_no,
            ac_meta["ac_name"],
            {
                "present": ac_meta["ac_present"],
                "valid": ac_meta["ac_valid"],
                "srid": ac_meta["ac_srid"],
                "note": "Supply a verified reference boundary; no clipping or assignment is inferred.",
            },
            classification="invalid_geometry",
        )

    await progress(60, "Analyzing AC-district boundary overlap, neighbor overlaps and gaps")

    outside_by_district: list[dict] = []
    if ac_meta["ac_present"] and ac_meta["dist_present"] and outside_km2 > 0.01:
        outside_by_district = [
            dict(r)
            for r in await rows(
                session,
                """
                WITH ext AS (
                    SELECT ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary)) AS geom
                    FROM public.ac a
                    JOIN public.districts d ON d.district_code = a.district_code
                    WHERE a.ac_no = :ac
                )
                SELECT d.district_code, d.district_lgd, d.name AS district_name,
                       d.source_properties->>'year_stat' AS year_stat,
                       ST_Area(ST_Intersection(ext.geom, ST_MakeValid(d.gis_boundary))::geography)/1e6 AS outside_km2
                FROM ext
                JOIN public.districts d ON ST_Intersects(ext.geom, d.gis_boundary)
                WHERE ST_Area(ST_Intersection(ext.geom, ST_MakeValid(d.gis_boundary))::geography)/1e6 > 0.01
                ORDER BY outside_km2 DESC, d.district_code
                """,
                ac=ac_no,
            )
        ]

    # Check neighboring AC overlaps
    ac_overlaps = []
    if ac_meta["ac_present"] and ac_meta["ac_valid"]:
        ac_overlaps = [
            dict(r)
            for r in await rows(
                session,
                """
                SELECT b.ac_no AS other_ac_no, b.name AS other_ac_name, b.district_code AS other_district_code,
                       ST_Area(ST_Intersection(ST_MakeValid(a.gis_boundary), ST_MakeValid(b.gis_boundary))::geography)/1e6 AS overlap_km2
                FROM public.ac a
                JOIN public.ac b ON b.ac_no <> a.ac_no AND b.gis_boundary IS NOT NULL
                  AND ST_Intersects(a.gis_boundary, b.gis_boundary)
                WHERE a.ac_no = :ac
                  AND ST_Area(ST_Intersection(ST_MakeValid(a.gis_boundary), ST_MakeValid(b.gis_boundary))::geography)/1e6 > 0.01
                ORDER BY overlap_km2 DESC, b.ac_no
                """,
                ac=ac_no,
            )
        ]
        for ov in ac_overlaps:
            add(
                "overlapping_ac_polygons",
                "error",
                "ac",
                ac_no,
                f"AC {ac_no} ↔ AC {ov['other_ac_no']} ({ov['other_ac_name']})",
                {
                    "ac_no": ac_no,
                    "other_ac_no": ov["other_ac_no"],
                    "other_ac_name": ov["other_ac_name"],
                    "other_district_code": ov["other_district_code"],
                    "overlap_km2": round(float(ov["overlap_km2"]), 4),
                    "ac_fingerprint": ac_snap["fingerprint"] if ac_snap else None,
                },
                classification="spatial_topology_defect",
            )

    # Phase 1 comprehensive anomaly checks (overlaps, slivers, gaps, PS, orphans)
    failed_checks = await run_phase1_checks(
        session,
        ac_no=ac_no,
        ac_total_km2=ac_total_km2,
        ac_present=bool(ac_meta["ac_present"]),
        ac_valid=bool(ac_meta["ac_valid"]),
        add=add,
        progress=progress,
        check_metrics=check_metrics,
        cfg=DETECTION_CONFIG,
    )

    # Check source/version mismatch between AC and assigned district
    ac_src_props = ac_meta["geojson_properties"] or {}
    dist_src_props = ac_meta["district_source_properties"] or {}
    ac_src_dist = str(ac_src_props.get("DIST_NAME") or "").strip().upper()
    dist_name_up = str(ac_meta["district_name"] or "").strip().upper()
    dist_year_stat = str(dist_src_props.get("year_stat") or "")
    if (ac_src_dist and dist_name_up and ac_src_dist != dist_name_up) or (
        dist_year_stat and dist_year_stat != "2011_c" and outside_pct >= 5.0
    ):
        add(
            "boundary_source_version_mismatch",
            "info",
            "ac",
            ac_no,
            f"AC {ac_no} source ({ac_src_dist or 'unknown'}) vs District {ac_meta['district_code']} ({dist_year_stat or 'unknown'})",
            {
                "ac_no": ac_no,
                "ac_geojson_dist_name": ac_src_props.get("DIST_NAME"),
                "ac_geojson_dtcode11": ac_src_props.get("dtcode11"),
                "district_code": ac_meta["district_code"],
                "district_name": ac_meta["district_name"],
                "district_year_stat": dist_year_stat,
                "outside_km2": round(outside_km2, 4),
                "outside_pct": round(outside_pct, 2),
                "note": "District and AC boundaries originate from different administrative/delimitation vintages; cross-district boundaries may be legitimate.",
            },
            classification="boundary_source_version_mismatch",
        )

    # Identify neighboring-AC territory transfer candidates inside AC (never auto-clipping!)
    # Group non-placeholder boundaries in ac_no that have 0 AC booths/links and whose vil_lgd
    # maps canonically to another AC with active booths in that target AC.
    transfer_groups: dict[int, list[dict]] = {}
    for source in boundaries:
        r = dict(source)
        generated = bool(PLACEHOLDER.fullmatch(r["name"] or ""))
        blank_name = _is_blank(r["name"])
        if generated or blank_name or r["vil_lgd"] is None:
            continue
        if r["village_id"] is not None or r["links"] > 0 or (r["ac_booths_count"] or 0) > 0:
            continue
        peers = [
            p
            for p in lgd_peers.get(int(r["vil_lgd"]), [])
            if p["ac_no"] != ac_no and (p["has_booths_in_ac"] or p.get("has_direct_village_in_ac"))
        ]
        target_acs = {int(p["ac_no"]) for p in peers}
        if len(target_acs) == 1:
            target_ac = next(iter(target_acs))
            transfer_groups.setdefault(target_ac, []).append(r)

    threshold_pct = max(0.1, float(mismatch_threshold_pct or 5.0))
    verified_exc = None
    if ac_meta["district_code"] is not None and ac_snap and ac_meta["district_fingerprint"]:
        has_exc_tbl = await one(session, "SELECT to_regclass('public.gis_verified_exceptions') IS NOT NULL AS ok")
        if has_exc_tbl and has_exc_tbl["ok"]:
            verified_exc = await one(
                session,
                """
                SELECT exception_id, exception_type, reason, area_km2, created_at
                FROM public.gis_verified_exceptions
                WHERE ac_no = :ac AND district_code = :dc
                  AND ac_geometry_fingerprint = :afp
                  AND district_geometry_fingerprint = :dfp
                  AND active = true
                ORDER BY created_at DESC LIMIT 1
                """,
                ac=ac_no,
                dc=ac_meta["district_code"],
                afp=ac_snap["fingerprint"],
                dfp=ac_meta["district_fingerprint"],
            )

    if outside_pct >= threshold_pct:
        add(
            "ac_district_boundary_mismatch",
            "info" if verified_exc else "warning",
            "ac",
            ac_no,
            f"AC {ac_no} ({ac_meta['ac_name']}) extends {outside_km2:.2f} km² ({outside_pct:.2f}%) outside {ac_meta['district_name']}",
            {
                "ac_no": ac_no,
                "ac_name": ac_meta["ac_name"],
                "district_code": ac_meta["district_code"],
                "district_name": ac_meta["district_name"],
                "district_fingerprint": ac_meta["district_fingerprint"],
                "ac_total_km2": round(ac_total_km2, 4),
                "district_total_km2": round(float(ac_meta["district_total_km2"] or 0.0), 4),
                "intersection_km2": round(inter_km2, 4),
                "outside_km2": round(outside_km2, 4),
                "outside_pct": round(outside_pct, 2),
                "threshold_pct": threshold_pct,
                "outside_by_district": outside_by_district,
                "ac_fingerprint": ac_snap["fingerprint"] if ac_snap else None,
                "verified_exception_id": str(verified_exc["exception_id"]) if verified_exc else None,
                "verified_exception_reason": verified_exc["reason"] if verified_exc else None,
                "note": (
                    f"Covered by active verified cross-district exception ({verified_exc['reason']})."
                    if verified_exc
                    else "Do NOT automatically clip to district boundary. Inspect legitimate cross-district delimitation territory separately from incorrect AC geometry."
                ),
            },
            eligible=False,
            classification="valid_cross_district_boundary" if verified_exc else "boundary_source_version_mismatch",
        )

    for target_ac, grp_rows in sorted(transfer_groups.items()):
        grp_oids = [int(x["objectid"]) for x in grp_rows]
        grp_metrics = await one(
            session,
            """
            WITH ac_g AS (SELECT ST_MakeValid(gis_boundary) AS geom FROM public.ac WHERE ac_no = :ac),
                 d_g AS (
                     SELECT ST_MakeValid(d.gis_boundary) AS geom
                     FROM public.ac a JOIN public.districts d ON d.district_code = a.district_code
                     WHERE a.ac_no = :ac
                 ),
                 t_g AS (
                     SELECT ST_MakeValid(gis_boundary) AS geom FROM public.ac WHERE ac_no = :target_ac
                 ),
                 ext AS (SELECT ST_Difference(ac_g.geom, d_g.geom) AS geom FROM ac_g, d_g),
                 v_u AS (
                     SELECT ST_Union(ST_MakeValid(gis_object)) AS geom
                     FROM public.village_boundaries WHERE objectid = ANY(:oids)
                 ),
                 xfer AS (
                     SELECT ST_Intersection(ac_g.geom, v_u.geom) AS geom FROM ac_g, v_u
                 )
            SELECT
                (SELECT name FROM public.ac WHERE ac_no = :target_ac) AS target_ac_name,
                ST_Area(xfer.geom::geography)/1e6 AS transfer_area_km2,
                ST_Area(ST_Intersection(ext.geom, v_u.geom)::geography)/1e6 AS outside_discrepancy_km2,
                ST_Area(ST_Intersection(ST_Intersection(ac_g.geom, d_g.geom), v_u.geom)::geography)/1e6 AS border_sliver_inside_district_km2,
                ST_IsValid(ST_Difference(ac_g.geom, xfer.geom)) AS after_ac_valid,
                NOT ST_IsEmpty(ST_Difference(ac_g.geom, xfer.geom)) AS after_ac_nonempty,
                ST_IsValid(ST_Union(t_g.geom, xfer.geom)) AS after_target_valid
            FROM ac_g, d_g, t_g, ext, v_u, xfer
            """,
            ac=ac_no,
            target_ac=target_ac,
            oids=grp_oids,
        )
        if not grp_metrics:
            continue
        xfer_km2 = float(grp_metrics["transfer_area_km2"] or 0.0)
        ext_disc_km2 = float(grp_metrics["outside_discrepancy_km2"] or 0.0)
        sliver_km2 = float(grp_metrics["border_sliver_inside_district_km2"] or 0.0)
        verified_transfer = bool(
            xfer_km2 > 0.1
            and grp_metrics["after_ac_valid"]
            and grp_metrics["after_ac_nonempty"]
            and grp_metrics["after_target_valid"]
        )
        add(
            "ac_territory_transfer_candidate",
            "error",
            "ac",
            target_ac,
            f"Transfer {len(grp_oids)} {grp_metrics['target_ac_name']}-block polygons ({xfer_km2:.2f} km²) from AC {ac_no} → AC {target_ac}",
            {
                "ac_no": ac_no,
                "target_ac_no": target_ac,
                "target_ac_name": grp_metrics["target_ac_name"],
                "boundary_objectids": grp_oids,
                "village_names": [x["name"] for x in grp_rows],
                "vil_lgds": [int(x["vil_lgd"]) for x in grp_rows],
                "outside_discrepancy_km2": round(ext_disc_km2, 4),
                "border_sliver_inside_district_km2": round(sliver_km2, 4),
                "transfer_area_km2": round(xfer_km2, 4),
                "reconciliation_note": (
                    f"{ext_disc_km2:.4f} km² outside assigned district + "
                    f"{sliver_km2:.4f} km² border edge inside assigned district = "
                    f"{xfer_km2:.4f} km² full encroachment inside AC {ac_no}."
                ),
                "ac_fingerprint": ac_snap["fingerprint"] if ac_snap else None,
            },
            eligible=verified_transfer,
            classification="incorrect_ac_geometry",
        )

    # 2–11. Per-village-boundary checks
    lgd_counts_in_ac = Counter(int(r["vil_lgd"]) for r in boundaries if r["vil_lgd"] is not None)
    canonical_by_lgd_in_ac = {}
    for r in boundaries:
        if (
            r["vil_lgd"] is not None
            and not _is_blank(r["name"])
            and not PLACEHOLDER.fullmatch(r["name"] or "")
        ):
            canonical_by_lgd_in_ac.setdefault(int(r["vil_lgd"]), []).append(dict(r))

    for source in boundaries:
        r = dict(source)
        overlap = float(r["overlap_pct"]) if r["overlap_pct"] is not None else None
        out_dist_km2 = float(r["outside_dist_km2"] or 0.0)
        generated = bool(PLACEHOLDER.fullmatch(r["name"] or ""))
        blank_name = _is_blank(r["name"])
        props = r["source_properties"] or {}
        details = {
            "boundary": r["original"],
            "fingerprint": r["fingerprint"],
            "version": r["version"],
            "overlap_pct": overlap,
            "outside_dist_km2": round(out_dist_km2, 4),
            "area_km2": round(float(r["area_km2"] or 0.0), 4),
            "valid": r["valid"],
            "validity_reason": r["validity_reason"],
            "canonical_id": r["canonical_id"],
            "canonical_ac": r["canonical_ac"],
            "canonical_name": r["canonical_name"],
            "canonical": r["canonical_original"],
            "canonical_fingerprint": r["canonical_fingerprint"],
            "canonical_version": r["canonical_version"],
            "dependencies": dep.get(r["objectid"], []),
            "ac_booths_count": int(r["ac_booths_count"] or 0),
            "identity_note": "Overlap is screening evidence, not authority to assign a village or AC.",
        }

        if generated:
            canonical_generated = bool(PLACEHOLDER.fullmatch(r["canonical_name"] or ""))
            independently_verified = bool(
                r["canonical_id"]
                and not canonical_generated
                and r["source_id"] == str(r["canonical_id"])
                and r["village_id"] is None
                and r["vil_lgd"] is None
                and r["original"].get("alternate_name") is None
                and r["valid"]
                and not r["empty"]
                and not dep.get(r["objectid"])
            )
            category = (
                ("cross_ac_duplicate" if r["canonical_ac"] != ac_no else "same_ac_duplicate")
                if r["canonical_id"]
                else "unresolved_placeholder"
            )
            details["canonical_verified"] = independently_verified
            add(
                category,
                "error",
                "boundary",
                r["objectid"],
                r["name"],
                details,
                independently_verified,
                classification="duplicate_or_blank_record",
            )
        elif blank_name:
            src_lgd_raw = props.get("Vill_LGD")
            src_lgd = int(src_lgd_raw) if str(src_lgd_raw or "").isdigit() else None
            src_name = props.get("Vill_name") or props.get("source_polygon_name") or ""
            same_ac_matches = canonical_by_lgd_in_ac.get(src_lgd, []) if src_lgd else []
            non_blank_deps = [
                d for d in dep.get(r["objectid"], []) if d.get("table") != "village_boundary_village_links"
            ]
            # Eligible for safe blank_name_repair if a single named canonical polygon exists in this AC
            # with matching Vill_LGD and no non-link FK/audit blockers.
            eligible_blank = bool(
                len(same_ac_matches) == 1
                and r["village_id"] is None
                and not non_blank_deps
                and (overlap is None or overlap >= 50.0)
            )
            details["blank_source_name"] = src_name
            details["blank_source_lgd"] = src_lgd
            if len(same_ac_matches) == 1:
                m0 = same_ac_matches[0]
                details["canonical_target_id"] = m0["objectid"]
                details["canonical_target_name"] = m0["name"]
                details["canonical_target_fingerprint"] = m0["fingerprint"]
                details["canonical_target_version"] = m0["version"]
                details["canonical"] = m0["original"]
            add(
                "blank_name_boundary",
                "error",
                "boundary",
                r["objectid"],
                f"Blank boundary #{r['objectid']} ({src_name or 'unnamed'})",
                details,
                eligible=eligible_blank,
                classification="duplicate_or_blank_record" if eligible_blank else "incorrect_village_mapping",
            )
        elif r["canonical_id"]:
            add(
                "shared_or_ambiguous_geometry",
                "warning",
                "boundary",
                r["objectid"],
                r["name"],
                details,
                classification="duplicate_or_blank_record",
            )

        if not r["valid"] or r["empty"] or r["srid"] != 4326:
            add(
                "invalid_geometry",
                "error",
                "boundary",
                r["objectid"],
                r["name"],
                details,
                classification="invalid_geometry",
            )

        if not generated and not blank_name and (overlap is None or overlap < 95):
            # Classify Budhana-block AC-11 duplicates vs valid/edge discrepancies
            lgd_val = int(r["vil_lgd"]) if r["vil_lgd"] is not None else None
            in_transfer_set = any(
                r["objectid"] in {int(x["objectid"]) for x in grp}
                for grp in transfer_groups.values()
            )
            if in_transfer_set:
                add(
                    "incorrect_ac_assignment",
                    "error",
                    "boundary",
                    r["objectid"],
                    r["name"],
                    details,
                    classification="incorrect_ac_assignment" if False else "incorrect_village_mapping",
                )
            else:
                add(
                    "outside_ac_reference" if overlap is not None and overlap < 1 else "boundary_discrepancy",
                    "warning",
                    "boundary",
                    r["objectid"],
                    r["name"],
                    details,
                    classification="boundary_source_version_mismatch",
                )

        # LGD code conflicts (duplicate LGD across rows or mismatch with source_properties)
        if r["vil_lgd"] is not None:
            lgd_int = int(r["vil_lgd"])
            peers = lgd_peers.get(lgd_int, [])
            other_acs = sorted({int(p["ac_no"]) for p in peers if int(p["ac_no"]) != ac_no})
            src_lgd = props.get("Vill_LGD")
            if (
                len(peers) > 1
                and (lgd_counts_in_ac[lgd_int] > 1 or other_acs)
            ) or (src_lgd is not None and str(src_lgd).isdigit() and int(src_lgd) != lgd_int):
                details_lgd = {
                    **details,
                    "vil_lgd": lgd_int,
                    "source_vill_lgd": src_lgd,
                    "peer_objectids": [p["objectid"] for p in peers if p["objectid"] != r["objectid"]],
                    "peer_acs": other_acs,
                }
                add(
                    "lgd_code_conflict",
                    "warning",
                    "boundary",
                    r["objectid"],
                    f"{r['name'] or 'Boundary'} (LGD {lgd_int})",
                    details_lgd,
                    classification="lgd_code_conflict",
                )

        source_acs = props.get("ac_nos")
        linked_acs = props.get("linked_ac_numbers")
        if (isinstance(source_acs, list) and source_acs and str(ac_no) not in {str(v) for v in source_acs}) or (
            isinstance(linked_acs, list) and linked_acs and str(ac_no) not in {str(v) for v in linked_acs}
        ):
            add(
                "source_ac_conflict",
                "error",
                "boundary",
                r["objectid"],
                r["name"] or f"Boundary #{r['objectid']}",
                details,
                classification="incorrect_village_mapping",
            )
        if not props or (r["source_id"] is not None and not str(r["source_id"]).isdigit()):
            add(
                "source_metadata_unverified",
                "warning",
                "boundary",
                r["objectid"],
                r["name"],
                details,
                classification="boundary_source_version_mismatch",
            )
        if r["source_id"] is not None and str(r["source_id"]).isdigit() and r["referenced_source_id"] is None:
            add(
                "source_polygon_missing",
                "warning",
                "boundary",
                r["objectid"],
                r["name"],
                details,
                classification="boundary_source_version_mismatch",
            )
        if r["source_geometry_equal"] is False:
            add(
                "source_polygon_geometry_mismatch",
                "error",
                "boundary",
                r["objectid"],
                r["name"],
                details,
                classification="boundary_source_version_mismatch",
            )

        # District assignment checks (distinguishing valid cross-district vs wrong district_code)
        src_dist_lgd = props.get("Dist_LGD")
        if r["district_ac_mismatch"] or (
            src_dist_lgd is not None
            and str(src_dist_lgd).isdigit()
            and ac_meta["district_lgd"] is not None
            and int(src_dist_lgd) != int(ac_meta["district_lgd"])
            and r["district_code"] == ac_meta["district_code"]
        ):
            # Is this a valid cross-district village (has active booths in this AC and lies outside assigned district)?
            is_valid_cross_district = bool(
                not blank_name
                and not generated
                and (r["ac_booths_count"] or 0) > 0
                and out_dist_km2 > 0.5
            )
            # Is this a wrong district_code where source metadata matches AC's district LGD & polygon sits inside AC's district?
            can_fix_district = bool(
                not blank_name
                and not generated
                and r["district_ac_mismatch"]
                and src_dist_lgd is not None
                and str(src_dist_lgd).isdigit()
                and ac_meta["district_lgd"] is not None
                and int(src_dist_lgd) == int(ac_meta["district_lgd"])
                and out_dist_km2 < 0.25
            )
            cls = (
                "valid_cross_district_boundary"
                if is_valid_cross_district
                else ("incorrect_district_geometry" if can_fix_district else "boundary_source_version_mismatch")
            )
            if blank_name and src_dist_lgd is not None and str(src_dist_lgd).isdigit() and ac_meta["district_lgd"] and int(src_dist_lgd) == int(ac_meta["district_lgd"]):
                cls = "incorrect_village_mapping"
            add(
                "district_ac_mismatch",
                "info" if is_valid_cross_district else "error",
                "boundary",
                r["objectid"],
                r["name"] or f"Boundary #{r['objectid']} ({props.get('Vill_name') or 'blank'})",
                {
                    **details,
                    "boundary_district_code": r["district_code"],
                    "ac_district_code": ac_meta["district_code"],
                    "source_dist_lgd": src_dist_lgd,
                    "target_district_code": ac_meta["district_code"] if can_fix_district else None,
                },
                eligible=can_fix_district,
                classification=cls,
            )

        if not generated and not blank_name and any(v != "confirmed" for v in props.get("mapping_statuses", [])):
            add(
                "identity_unverified",
                "warning",
                "boundary",
                r["objectid"],
                r["name"],
                details,
                classification="requires_manual_verification",
            )
        if r["link_ac_mismatch"] or r["direct_ac_mismatch"]:
            add(
                "village_boundary_ac_mismatch",
                "error",
                "boundary",
                r["objectid"],
                r["name"],
                details,
                classification="incorrect_village_mapping",
            )
        if r["village_id"] is None and not r["links"] and not generated and not blank_name:
            # Check if this is one of the Budhana-block AC-11 duplicates vs unverified missing link (like Shahpur 509935)
            is_xfer_dup = any(
                r["objectid"] in {int(x["objectid"]) for x in grp}
                for grp in transfer_groups.values()
            )
            add(
                "boundary_without_village",
                "warning",
                "boundary",
                r["objectid"],
                r["name"],
                details,
                eligible=False,
                classification="incorrect_village_mapping" if is_xfer_dup else "requires_manual_verification",
            )

    await progress(80, "Checking village and election relationships")
    unlinked = await rows(
        session,
        """SELECT v.village_id,v.name,v.village_code,
      v.gis_object IS NOT NULL AS has_inline_geometry FROM villages v WHERE v.ac_no=:ac
      AND NOT EXISTS(SELECT 1 FROM village_boundaries b WHERE b.village_id=v.village_id)
      AND NOT EXISTS(SELECT 1 FROM village_boundary_village_links l WHERE l.village_id=v.village_id)
      ORDER BY v.village_id""",
        ac=ac_no,
    )
    for r in unlinked:
        add(
            "village_without_boundary",
            "warning",
            "village",
            r["village_id"],
            r["name"],
            dict(r),
            classification="missing_relationship",
        )

    booths = await rows(
        session,
        """SELECT eb.booth_id,eb.booth_no,eb.election_id,e.election_year,
      eb.village_id,eb.ps_id,eb.source_file,eb.source_line
      FROM election_booths eb JOIN elections e USING(election_id)
      WHERE eb.ac_no=:ac AND (eb.village_id IS NULL OR eb.ps_id IS NULL) ORDER BY eb.booth_id""",
        ac=ac_no,
    )
    for r in booths:
        if r["village_id"] is None:
            add(
                "booth_without_village",
                "warning",
                "booth",
                r["booth_id"],
                f"{r['election_year']} · Booth {r['booth_no']}",
                dict(r),
                classification="missing_relationship",
            )
        if r["ps_id"] is None:
            add(
                "booth_without_station",
                "info",
                "booth",
                r["booth_id"],
                f"{r['election_year']} · Booth {r['booth_no']}",
                dict(r),
                classification="missing_relationship",
            )

    summary = dict(Counter(i["category"] for i in issues))
    class_counts = dict(Counter(i["classification"] for i in issues))
    summary.update(
        boundaries=len(boundaries),
        issues=len(issues),
        # Preserve exact meaning of verified_redundant_copies for duplicate cleanup compatibility:
        verified_redundant_copies=sum(
            1
            for i in issues
            if i["eligible"] and i["category"] in ("cross_ac_duplicate", "same_ac_duplicate")
        ),
        eligible_repairs=sum(1 for i in issues if i["eligible"]),
        missing_village_links=len(unlinked),
        missing_booth_villages=sum(r["village_id"] is None for r in booths),
        missing_station_references=sum(r["ps_id"] is None for r in booths),
        elections=before["elections"],
        ac_total_km2=round(ac_total_km2, 4),
        intersection_km2=round(inter_km2, 4),
        outside_km2=round(outside_km2, 4),
        outside_pct=round(outside_pct, 2),
        outside_by_district=outside_by_district,
        overlapping_acs=len(ac_overlaps),
        classification_counts=class_counts,
        check_metrics=check_metrics,
        failed_checks=failed_checks,
        anomaly_checks_healthy=len(failed_checks) == 0,
        detection_thresholds={
            "sliver": {
                "absolute_area_km2": DETECTION_CONFIG.sliver.absolute_area_km2,
                "relative_area_of_ac": DETECTION_CONFIG.sliver.relative_area_of_ac,
                "max_compactness": DETECTION_CONFIG.sliver.max_compactness,
            },
            "overlap": {
                "min_intersection_m2": DETECTION_CONFIG.overlap.min_intersection_m2,
                "near_identical_iou": DETECTION_CONFIG.overlap.near_identical_iou,
            },
            "gap": {
                "uncovered_warn_km2": DETECTION_CONFIG.gap.uncovered_warn_km2,
                "internal_gap_min_km2": DETECTION_CONFIG.gap.internal_gap_min_km2,
            },
        },
    )
    await progress(95, "Saving immutable audit evidence")
    return before, summary, issues
