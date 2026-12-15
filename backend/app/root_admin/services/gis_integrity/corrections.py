"""Recoverable previews, explicit approval, guarded apply and collision-safe rollback."""
import json
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import insert, text, update
from electoral_db.models import (
    AC_BOUNDARY_VERSIONS_TABLE as ACV,
    GIS_INTEGRITY_ISSUES_TABLE as I,
    GIS_INTEGRITY_PLANS_TABLE as P,
    GIS_REPAIR_HISTORY_TABLE as RH,
)
from ..audit import record_admin_audit
from .boundary_versioning import (
    ensure_village_baseline_version,
    fetch_village_boundary_state,
    geometry_metadata_from_state,
    record_village_boundary_version,
    rollback_village_boundary_to_version,
)
from .common import (
    PLACEHOLDER,
    ac_snapshot,
    actor_id,
    baseline,
    boundary,
    boundary_batch,
    dependencies,
    digest,
    one,
    preserved,
    rows,
    scoped_audit,
    scoped_plan,
    serialize,
    utcnow,
)
from .contracts import NEW_PLAN_KINDS
from .spatial_corrections import (
    assert_executable_eligibility,
    build_impact_report,
    build_proposal_payload,
    evaluate_duplicate_candidate,
    evaluate_geometry_repair,
    evaluate_lgd_association_fix,
    evaluate_orphan_relationship_fix,
    evaluate_srid_normalization,
    evaluate_village_boundary_replace,
    validate_typed_batch_proposals,
)

TRANSFER_PLAN_KINDS = frozenset({"ac_boundary_transfer", "composite_ac_repair"})
NEW_PLAN_KINDS_SET = frozenset(NEW_PLAN_KINDS)
NEW_PLAN_ALLOWED_BASELINE: dict[str, set[str]] = {
    "geometry_repair": {"boundaries", "versions"},
    "srid_normalization": {"boundaries", "versions"},
    "orphan_relationship_fix": {"boundaries", "links", "booths", "versions"},
    "lgd_association_fix": {"boundaries", "versions"},
    "village_boundary_replace": {"boundaries", "versions"},
    "typed_batch_correction": {"boundaries", "links", "booths", "versions"},
}
_ELIGIBILITY_PRECEDENCE: dict[str, int] = {
    "blocked": 4,
    "insufficient_evidence": 3,
    "manual_review": 2,
    "preview_only": 1,
    "executable": 0,
}


def _transfer_issue_key(issue: dict) -> tuple[int, tuple[int, ...]]:
    details = issue.get("details") or {}
    target = int(details["target_ac_no"])
    oids = tuple(sorted(int(x) for x in (details.get("boundary_objectids") or [])))
    return (target, oids)


def dedupe_transfer_issues(transfer_issues: list[dict]) -> list[dict]:
    """Collapse identical AC transfer candidates (same target + same boundary set).

    Audit re-runs can leave duplicate open rows for one logical transfer; composite
    preview still allows only one distinct transfer per plan.
    """
    unique: list[dict] = []
    seen: set[tuple[int, tuple[int, ...]]] = set()
    for issue in transfer_issues:
        key = _transfer_issue_key(issue)
        if key in seen:
            continue
        seen.add(key)
        unique.append(issue)
    return unique


def plan_digest(ac_no, kind, issue_ids, snapshot, reason):
    return digest(dict(ac_no=ac_no, kind=kind, issue_ids=sorted(issue_ids), snapshot=snapshot, reason=reason))


def public_plan(plan):
    out = serialize(plan)
    out.pop("snapshot", None)
    return out


async def _record_repair_history(
    s,
    *,
    plan_id: UUID,
    ac_no: int,
    action: str,
    actor: dict,
    reason: str,
    version: int,
    digest_val: str,
    validation_summary: dict | None = None,
    metrics: dict | None = None,
):
    has_tbl = await s.scalar(text("SELECT to_regclass('public.gis_repair_history') IS NOT NULL"))
    if not has_tbl:
        return
    await s.execute(
        insert(RH).values(
            history_id=uuid4(),
            plan_id=plan_id,
            ac_no=ac_no,
            action=action,
            actor_id=actor_id(actor),
            reason=reason,
            plan_version=version,
            plan_digest=digest_val,
            validation_summary=validation_summary or {},
            metrics=metrics or {},
        )
    )


async def retained(session, ac_no, kind, ids, village_id=None):
    if kind in ("duplicate_cleanup", "blank_name_repair", "orphan_blank_boundary_retire", "composite_ac_repair"):
        query = "SELECT b.* FROM village_boundaries b WHERE b.ac_no=:ac AND b.objectid<>ALL(:ids)"
    elif kind in (
        "district_assignment_fix",
        "geometry_repair",
        "srid_normalization",
        "lgd_association_fix",
        "village_boundary_replace",
    ):
        query = "SELECT b.* FROM village_boundaries b WHERE b.ac_no=:ac AND b.objectid<>ALL(:ids)"
    elif kind == "ac_boundary_transfer":
        query = "SELECT b.* FROM village_boundaries b WHERE b.ac_no=:ac AND b.objectid<>ALL(:ids)"
    elif kind == "booth_village_link":
        query = "SELECT b.* FROM election_booths b WHERE b.ac_no=:ac AND b.booth_id<>ALL(:ids)"
    else:
        query = (
            "SELECT l.* FROM village_boundary_village_links l "
            "JOIN village_boundaries b ON b.objectid=l.boundary_objectid "
            "WHERE b.ac_no=:ac AND NOT(l.boundary_objectid=ANY(:ids) AND l.village_id=:village)"
        )
    r = await one(
        session,
        f"SELECT count(*) n,md5(COALESCE(string_agg(h,'' ORDER BY h),'')) hash "
        f"FROM (SELECT md5(row_to_json(r)::text) h FROM ({query}) r) h",
        ac=ac_no,
        ids=ids or [-1],
        **({"village": village_id} if kind == "boundary_village_link" else {}),
    )
    return dict(r)


async def _retained_new_kind(
    session,
    ac_no: int,
    *,
    boundary_ids: list[int] | None = None,
    booth_ids: list[int] | None = None,
    link_pairs: list[tuple[int, int]] | None = None,
) -> dict:
    b_ids = sorted({int(x) for x in (boundary_ids or [])}) or [-1]
    eb_ids = sorted({int(x) for x in (booth_ids or [])}) or [-1]
    lp = link_pairs or []
    link_oids = [int(p[0]) for p in lp] or [-1]
    link_vids = [int(p[1]) for p in lp] or [-1]
    b_row = await one(
        session,
        "SELECT count(*) n, md5(COALESCE(string_agg(h,'' ORDER BY h),'')) hash "
        "FROM (SELECT md5(row_to_json(b)::text) h FROM public.village_boundaries b "
        "WHERE b.ac_no=:ac AND b.objectid<>ALL(:bids)) r",
        ac=ac_no,
        bids=b_ids,
    )
    eb_row = await one(
        session,
        "SELECT count(*) n, md5(COALESCE(string_agg(h,'' ORDER BY h),'')) hash "
        "FROM (SELECT md5(row_to_json(eb)::text) h FROM public.election_booths eb "
        "WHERE eb.ac_no=:ac AND eb.booth_id<>ALL(:ebids)) r",
        ac=ac_no,
        ebids=eb_ids,
    )
    l_row = await one(
        session,
        "SELECT count(*) n, md5(COALESCE(string_agg(h,'' ORDER BY h),'')) hash "
        "FROM (SELECT md5(row_to_json(l)::text) h FROM public.village_boundary_village_links l "
        "JOIN public.village_boundaries b ON b.objectid=l.boundary_objectid "
        "WHERE b.ac_no=:ac AND NOT EXISTS ("
        "  SELECT 1 FROM unnest(CAST(:loids AS bigint[]), CAST(:lvids AS bigint[])) p(oid, vid) "
        "  WHERE l.boundary_objectid=p.oid AND l.village_id=p.vid"
        ")) r",
        ac=ac_no,
        loids=link_oids,
        lvids=link_vids,
    )
    return {
        "boundaries": dict(b_row),
        "booths": dict(eb_row),
        "links": dict(l_row),
    }


def _preserved_for_kind(before: dict, after: dict, kind: str) -> bool:
    if kind in NEW_PLAN_ALLOWED_BASELINE:
        allowed = NEW_PLAN_ALLOWED_BASELINE[kind]
        return all(before[k] == after[k] for k in before if k not in allowed)
    return preserved(before, after, kind)


def _worst_eligibility(eligibilities: list[str]) -> str:
    if not eligibilities:
        return "insufficient_evidence"
    return max(eligibilities, key=lambda e: _ELIGIBILITY_PRECEDENCE.get(e, 99))


async def _load_issue_evidence_map(s, audit_id: UUID, issue_ids: list[str]) -> dict[str, list[dict]]:
    has_tbl = await s.scalar(text("SELECT to_regclass('public.gis_evidence') IS NOT NULL"))
    if not has_tbl or not issue_ids:
        return {}
    ev_rows = await rows(
        s,
        "SELECT evidence_id::text AS evidence_id, issue_id::text AS issue_id, trust_level, source_type, "
        "source_ref, source_version, checksum, payload "
        "FROM public.gis_evidence WHERE audit_id=:aid AND issue_id=ANY(:iids) ORDER BY retrieved_at",
        aid=audit_id,
        iids=[UUID(str(x)) for x in issue_ids],
    )
    grouped: dict[str, list[dict]] = {}
    for r in ev_rows:
        grouped.setdefault(str(r["issue_id"]), []).append(dict(r))
    return grouped


async def _neighbor_overlap_map(session, ac_no: int) -> dict[int, float]:
    res = await rows(
        session,
        """
        SELECT b.ac_no AS other_ac_no,
               ST_Area(ST_Intersection(ST_MakeValid(a.gis_boundary), ST_MakeValid(b.gis_boundary))::geography)/1e6 AS km2
        FROM public.ac a
        JOIN public.ac b ON b.ac_no <> a.ac_no AND b.gis_boundary IS NOT NULL
          AND ST_Intersects(a.gis_boundary, b.gis_boundary)
        WHERE a.ac_no = :ac
        """,
        ac=ac_no,
    )
    return {int(r["other_ac_no"]): round(float(r["km2"] or 0.0), 4) for r in res if float(r["km2"] or 0.0) > 0.01}


async def _compute_transfer_geoms(session, ac_no: int, target_ac_no: int, transfer_oids: list[int]) -> dict:
    row = await one(
        session,
        """
        WITH ac_g AS (SELECT ST_MakeValid(gis_boundary) AS geom FROM public.ac WHERE ac_no = :ac),
             t_g AS (SELECT ST_MakeValid(gis_boundary) AS geom FROM public.ac WHERE ac_no = :target_ac),
             v_u AS (
                 SELECT ST_Union(ST_MakeValid(gis_object)) AS geom
                 FROM public.village_boundaries WHERE objectid = ANY(:oids)
             ),
             xfer AS (SELECT ST_Multi(ST_CollectionExtract(ST_Intersection(ac_g.geom, v_u.geom), 3)) AS geom FROM ac_g, v_u),
             ac_after AS (SELECT ST_Multi(ST_CollectionExtract(ST_Difference(ac_g.geom, xfer.geom), 3)) AS geom FROM ac_g, xfer),
             t_after AS (SELECT ST_Multi(ST_CollectionExtract(ST_Union(t_g.geom, xfer.geom), 3)) AS geom FROM t_g, xfer),
             d_g AS (
                 SELECT ST_MakeValid(d.gis_boundary) AS geom
                 FROM public.ac a JOIN public.districts d ON d.district_code = a.district_code
                 WHERE a.ac_no = :ac
             ),
             ext_before AS (SELECT ST_Difference(ac_g.geom, d_g.geom) AS geom FROM ac_g, d_g),
             ext_after AS (SELECT ST_Difference(ac_after.geom, d_g.geom) AS geom FROM ac_after, d_g)
        SELECT
            ST_AsGeoJSON(ac_g.geom) AS ac_before_geojson,
            ST_AsGeoJSON(ac_after.geom) AS ac_after_geojson,
            encode(ST_AsEWKB(ac_after.geom), 'hex') AS ac_after_ewkb,
            ST_AsGeoJSON(t_g.geom) AS target_before_geojson,
            ST_AsGeoJSON(t_after.geom) AS target_after_geojson,
            encode(ST_AsEWKB(t_after.geom), 'hex') AS target_after_ewkb,
            ST_AsGeoJSON(xfer.geom) AS transfer_geojson,
            ST_Area(ac_g.geom::geography)/1e6 AS ac_before_km2,
            ST_Area(ac_after.geom::geography)/1e6 AS ac_after_km2,
            ST_Area(t_g.geom::geography)/1e6 AS target_before_km2,
            ST_Area(t_after.geom::geography)/1e6 AS target_after_km2,
            ST_Area(xfer.geom::geography)/1e6 AS transfer_km2,
            ST_Area(ext_before.geom::geography)/1e6 AS outside_before_km2,
            ST_Area(ext_after.geom::geography)/1e6 AS outside_after_km2,
            ST_Area(ST_Intersection(ext_before.geom, v_u.geom)::geography)/1e6 AS outside_discrepancy_km2,
            ST_Area(ST_Intersection(ST_Intersection(ac_g.geom, d_g.geom), v_u.geom)::geography)/1e6 AS border_sliver_km2,
            ST_IsValid(ac_after.geom) AS ac_after_valid,
            NOT ST_IsEmpty(ac_after.geom) AS ac_after_nonempty,
            ST_IsValid(t_after.geom) AS target_after_valid,
            NOT ST_IsEmpty(t_after.geom) AS target_after_nonempty,
            ST_Area(ST_Intersection(ac_after.geom, t_after.geom)::geography)/1e6 AS ac_target_overlap_after_km2,
            ST_Area(ST_SymDifference(ST_Union(ac_g.geom, t_g.geom), ST_Union(ac_after.geom, t_after.geom))::geography)/1e6 AS union_conservation_delta_km2
        FROM ac_g, t_g, v_u, xfer, ac_after, t_after, d_g, ext_before, ext_after
        """,
        ac=ac_no,
        target_ac=target_ac_no,
        oids=transfer_oids,
    )
    return dict(row)


async def _verify_transfer_candidate(s, ac_no: int, issue: dict, *, retire_duplicates: bool) -> dict:
    details = issue["details"]
    target_ac_no = int(details["target_ac_no"])
    transfer_oids = [int(x) for x in details["boundary_objectids"]]
    ac_snap = await ac_snapshot(s, ac_no)
    target_snap = await ac_snapshot(s, target_ac_no)
    if not ac_snap or not target_snap or not ac_snap["valid"] or not target_snap["valid"]:
        raise HTTPException(409, "Source or target AC geometry is missing or invalid")
    if details.get("ac_fingerprint") and ac_snap["fingerprint"] != details["ac_fingerprint"]:
        raise HTTPException(409, "AC geometry changed since audit; run a fresh audit")

    cur_rows = await boundary_batch(s, transfer_oids)
    if len(cur_rows) != len(transfer_oids):
        raise HTTPException(409, "Transfer boundary rows changed since audit")
    for oid in transfer_oids:
        b = cur_rows[oid]
        if int(b["ac_no"]) != ac_no or b["village_id"] is not None:
            raise HTTPException(409, f"Boundary #{oid} is no longer unlinked in AC {ac_no}")
        booths_in_ac = await s.scalar(
            text(
                "SELECT count(*) FROM election_booths eb "
                "LEFT JOIN village_boundary_village_links l ON l.boundary_objectid=:oid "
                "WHERE eb.ac_no=:ac AND eb.village_id IS NOT NULL "
                "AND (eb.village_id=:vid OR eb.village_id=l.village_id)"
            ),
            {"oid": oid, "ac": ac_no, "vid": b["village_id"]},
        )
        if booths_in_ac:
            raise HTTPException(409, f"Boundary #{oid} has active booths in AC {ac_no}; transfer refused")
        links_cnt = await s.scalar(
            text("SELECT count(*) FROM village_boundary_village_links WHERE boundary_objectid=:oid"),
            {"oid": oid},
        )
        if links_cnt:
            raise HTTPException(409, f"Boundary #{oid} has existing village links; inspect before transfer")

    if retire_duplicates:
        deps = await dependencies(s, transfer_oids)
        blocking = {oid: d for oid, d in deps.items() if d}
        if blocking:
            raise HTTPException(409, f"Dependencies block retiring transfer duplicate polygons: {list(blocking)}")

    geoms = await _compute_transfer_geoms(s, ac_no, target_ac_no, transfer_oids)
    if (
        not geoms["ac_after_valid"]
        or not geoms["ac_after_nonempty"]
        or not geoms["target_after_valid"]
        or not geoms["target_after_nonempty"]
    ):
        raise HTTPException(409, "Resulting AC geometry failed validity/non-empty check")
    if float(geoms["ac_target_overlap_after_km2"] or 0.0) > 0.001:
        raise HTTPException(409, "Proposed transfer leaves overlap between source and target ACs")
    if float(geoms["union_conservation_delta_km2"] or 0.0) > 0.01:
        raise HTTPException(409, "Proposed transfer fails area conservation check")

    return {
        "ac_before": ac_snap,
        "target_before": target_snap,
        "target_ac_no": target_ac_no,
        "transfer_oids": transfer_oids,
        "transfer_rows": [dict(cur_rows[oid]) for oid in transfer_oids],
        "geoms": geoms,
        "neighbor_overlaps_before": await _neighbor_overlap_map(s, ac_no),
        "target_neighbor_overlaps_before": await _neighbor_overlap_map(s, target_ac_no),
        "target_baseline_before": await baseline(s, target_ac_no),
    }


async def _verify_blank_name_issues(s, ac_no: int, blank_issues: list[dict]) -> list[dict]:
    oids = sorted({int(i["entity_id"]) for i in blank_issues})
    target_ids = sorted({int(i["details"]["canonical_target_id"]) for i in blank_issues if i["details"].get("canonical_target_id")})
    if len(target_ids) != len(blank_issues):
        raise HTTPException(409, "All selected blank-name issues must have a verified canonical target")
    cur = await boundary_batch(s, oids + target_ids)
    deps = await dependencies(s, oids)
    items = []
    for issue in blank_issues:
        oid = int(issue["entity_id"])
        tid = int(issue["details"]["canonical_target_id"])
        b = cur.get(oid)
        t = cur.get(tid)
        ev = issue["details"]
        if not b or not t or int(b["ac_no"]) != ac_no or int(t["ac_no"]) != ac_no:
            raise HTTPException(409, f"Blank-name boundary #{oid} or canonical #{tid} no longer matches AC {ac_no}")
        if b["fingerprint"] != ev["fingerprint"] or t["fingerprint"] != ev.get("canonical_target_fingerprint"):
            raise HTTPException(409, "Blank-name boundary or canonical target changed since audit")
        if b["village_id"] is not None or str(b["name"] or "").strip():
            raise HTTPException(409, f"Boundary #{oid} is no longer an unlinked blank-name row")
        non_link_deps = [d for d in deps.get(oid, []) if d.get("table") != "village_boundary_village_links"]
        if non_link_deps:
            raise HTTPException(409, f"Non-link dependencies prevent retiring blank boundary #{oid}")
        old_links = [
            serialize(r)
            for r in await rows(
                s,
                "SELECT boundary_objectid, village_id, source_csv_labels, source_election_years, match_method, created_at "
                "FROM public.village_boundary_village_links WHERE boundary_objectid=:oid ORDER BY village_id",
                oid=oid,
            )
        ]
        existing_on_target = {
            int(r["village_id"])
            for r in await rows(
                s,
                "SELECT village_id FROM public.village_boundary_village_links WHERE boundary_objectid=:tid",
                tid=tid,
            )
        }
        if t["village_id"] is not None:
            existing_on_target.add(int(t["village_id"]))
        items.append(
            {
                "row": dict(b),
                "target": dict(t),
                "old_links": old_links,
                "links_to_insert": [lnk for lnk in old_links if int(lnk["village_id"]) not in existing_on_target],
            }
        )
    return items


async def _verify_orphan_blank_retire_issues(s, ac_no: int, blank_issues: list[dict]) -> list[dict]:
    """Manual-review blank-name rows with no verified canonical target — delete only after review."""
    oids = sorted({int(i["entity_id"]) for i in blank_issues})
    cur = await boundary_batch(s, oids)
    deps = await dependencies(s, oids)
    items = []
    for issue in blank_issues:
        oid = int(issue["entity_id"])
        b = cur.get(oid)
        ev = issue.get("details") or {}
        if not b or int(b["ac_no"]) != ac_no:
            raise HTTPException(409, f"Blank-name boundary #{oid} no longer belongs to AC {ac_no}")
        if ev.get("fingerprint") and b["fingerprint"] != ev["fingerprint"]:
            raise HTTPException(409, "Blank-name boundary changed since audit")
        if b["village_id"] is not None or str(b["name"] or "").strip():
            raise HTTPException(409, f"Boundary #{oid} is no longer an unlinked blank-name row")
        non_link_deps = [d for d in deps.get(oid, []) if d.get("table") != "village_boundary_village_links"]
        if non_link_deps:
            raise HTTPException(409, f"Non-link dependencies prevent deleting blank boundary #{oid}")
        old_links = [
            serialize(r)
            for r in await rows(
                s,
                "SELECT boundary_objectid, village_id, source_csv_labels, source_election_years, match_method, created_at "
                "FROM public.village_boundary_village_links WHERE boundary_objectid=:oid ORDER BY village_id",
                oid=oid,
            )
        ]
        items.append({"row": dict(b), "old_links": old_links})
    return items


def _json_safe(value):
    return json.loads(json.dumps(value, default=str))


def _before_state_snapshot(state: dict) -> dict:
    return {
        "objectid": int(state["objectid"]),
        "village_id": state.get("village_id"),
        "ac_no": int(state["ac_no"]),
        "district_code": int(state["district_code"]),
        "vil_lgd": state.get("vil_lgd"),
        "name": state.get("name"),
        "alternate_name": state.get("alternate_name"),
        "source_properties": _json_safe(state.get("source_properties") or {}),
        "srid": int(state["srid"]) if state.get("srid") is not None else None,
        "valid": bool(state["valid"]) if state.get("valid") is not None else None,
        "empty": bool(state["empty"]) if state.get("empty") is not None else None,
        "row_fingerprint": state["row_fingerprint"],
        "geometry_fingerprint": state["geometry_fingerprint"],
        "current_version_no": int(state.get("current_version_no") or 0),
    }


async def _preview_new_kind(
    s,
    *,
    plan_id: UUID,
    ac_no: int,
    kind: str,
    audit_id: UUID,
    selected: list[dict],
    issue_ids: list[str],
    before: dict,
    request,
) -> tuple[dict, dict, dict, dict, str, str, str]:
    """Build snapshot, preview summary, proposal, impact, eligibility, risk, status for NEW_PLAN_KINDS."""
    ev_map = await _load_issue_evidence_map(s, audit_id, issue_ids)
    extra_ev = [
        e.model_dump(mode="json") if hasattr(e, "model_dump") else dict(e)
        for e in (getattr(request, "evidence_refs", None) or [])
    ]
    allow_preview_only = bool(getattr(request, "allow_preview_only", False))

    def _ev_for(issue_row: dict | None = None) -> list[dict]:
        combined = list(extra_ev)
        if issue_row is not None:
            combined.extend(ev_map.get(str(issue_row["issue_id"]), []))
        return combined

    rejection_reasons: list[str] = []
    entity_ids: list[int] = []
    boundary_ids: list[int] = []
    booth_ids: list[int] = []
    link_pairs: list[tuple[int, int]] = []
    canonical_source_oids: list[int] = []

    if kind in ("geometry_repair", "srid_normalization"):
        if request.all_verified:
            raise HTTPException(422, f"{kind} requires explicitly selected issue_ids")
        repair_items: list[dict] = []
        eligibilities: list[str] = []
        risks: list[str] = []
        before_feats: list[dict] = []
        after_feats: list[dict] = []
        total_area_delta = 0.0
        all_topo_ok = True

        for issue_row in selected:
            if issue_row["entity_type"] != "boundary":
                raise HTTPException(409, f"{kind} requires boundary issues")
            oid = int(issue_row["entity_id"])
            ev_refs = _ev_for(issue_row)
            if kind == "geometry_repair":
                res = await evaluate_geometry_repair(
                    s, ac_no=ac_no, objectid=oid, issue_ids=[issue_row["issue_id"]], evidence_refs=ev_refs
                )
                cand_ewkb = res.get("repaired_ewkb_hex")
            else:
                prov = getattr(request, "provenance", None) or (issue_row.get("details") or {}).get("crs_provenance")
                res = await evaluate_srid_normalization(
                    s,
                    ac_no=ac_no,
                    objectid=oid,
                    provenance=prov,
                    issue_ids=[issue_row["issue_id"]],
                    evidence_refs=ev_refs,
                )
                cand_ewkb = res.get("normalized_ewkb_hex")

            eligibilities.append(res["eligibility"])
            risks.append(res["risk"])
            rejection_reasons.extend(res.get("rejection_reasons") or [])
            if res.get("area_delta_m2") is not None:
                total_area_delta += float(res["area_delta_m2"])
            if not res.get("topology_ok"):
                all_topo_ok = False
            if res.get("before_geojson"):
                before_feats.append(
                    {"type": "Feature", "properties": {"objectid": oid, "ac_no": ac_no, "role": "original"}, "geometry": res["before_geojson"]}
                )
            if res.get("after_geojson"):
                after_feats.append(
                    {"type": "Feature", "properties": {"objectid": oid, "ac_no": ac_no, "role": "canonical"}, "geometry": res["after_geojson"]}
                )
            repair_items.append(
                {
                    "objectid": oid,
                    "before_state": _before_state_snapshot(res["state"]),
                    "target_ewkb_hex": cand_ewkb,
                    "after_geometry_fingerprint": res.get("after_geometry_fingerprint"),
                    "before_metrics": res.get("before_metrics") or {},
                    "after_metrics": res.get("after_metrics") or {},
                    "area_delta_m2": res.get("area_delta_m2"),
                    "topology_ok": bool(res.get("topology_ok")),
                    "provenance": res.get("provenance"),
                }
            )
            entity_ids.append(oid)
            boundary_ids.append(oid)

        plan_eligibility = _worst_eligibility(eligibilities)
        plan_risk = "high" if "high" in risks else ("medium" if "medium" in risks else "low")
        before_gj = {"type": "FeatureCollection", "features": before_feats} if before_feats else None
        after_gj = {"type": "FeatureCollection", "features": after_feats} if after_feats else None
        retained_snap = await _retained_new_kind(s, ac_no, boundary_ids=boundary_ids)
        snapshot = {
            "before": before,
            "repair_items": repair_items,
            "entity_ids": sorted(set(entity_ids)),
            "resolved_issue_ids": issue_ids,
            "retained": retained_snap,
        }
        summary = {
            "kind": kind,
            "affected_records": len(repair_items),
            "boundaries_before": before["boundaries"]["count"],
            "boundaries_after": before["boundaries"]["count"],
            "historical_elections": before["elections"],
            "geometry_changes": True,
            "area_delta_m2": round(total_area_delta, 4),
            "topology_ok": all_topo_ok,
            "before_geojson": before_gj,
            "after_geojson": after_gj,
            "eligibility": plan_eligibility,
            "rejection_reasons": rejection_reasons,
            "manual_evidence": request.reason,
        }
        proposal_doc = build_proposal_payload(
            proposal_kind=kind,  # type: ignore[arg-type]
            affected_issue_ids=issue_ids,
            affected_entity_ids=sorted(set(entity_ids)),
            supporting_evidence_ids=[e["evidence_id"] for i in selected for e in _ev_for(i) if e.get("evidence_id")],
            source_geometry_versions={str(it["objectid"]): it["before_state"]["current_version_no"] for it in repair_items},
            source_record_versions={str(it["objectid"]): it["before_state"]["row_fingerprint"] for it in repair_items},
            expected_changes={"count": len(repair_items), "operation": kind},
            eligibility=plan_eligibility,  # type: ignore[arg-type]
            risk=plan_risk,  # type: ignore[arg-type]
            manual_review_requirements=rejection_reasons,
            rollback_capable=plan_eligibility == "executable",
        )
        impact_doc = build_impact_report(
            plan_id=plan_id,
            ac_no=ac_no,
            before_metrics={"items": [it["before_metrics"] for it in repair_items]},
            after_metrics={"items": [it["after_metrics"] for it in repair_items]},
            area_delta_m2=total_area_delta,
            topology_ok=all_topo_ok,
            election_totals_preserved=True,
            dependency_impact={"boundary_ids": sorted(set(boundary_ids))},
            rejection_reasons=rejection_reasons,
        )

    elif kind == "village_boundary_replace":
        if request.all_verified or len(selected) != 1:
            raise HTTPException(422, "village_boundary_replace requires exactly one selected issue")
        issue_row = selected[0]
        details = issue_row.get("details") or {}
        oid = int(getattr(request, "entity_id", None) or issue_row["entity_id"])
        canon_oid = getattr(request, "canonical_source_oid", None) or details.get("canonical_source_oid") or details.get("canonical_id")
        rep_gj = getattr(request, "replacement_geojson", None) or details.get("replacement_geojson")
        res = await evaluate_village_boundary_replace(
            s,
            ac_no=ac_no,
            objectid=oid,
            canonical_source_oid=int(canon_oid) if canon_oid is not None else None,
            replacement_geojson=rep_gj,
            evidence_refs=_ev_for(issue_row),
            issue_ids=issue_ids,
            allow_major_area_change=bool(getattr(request, "allow_major_area_change", False)),
        )
        plan_eligibility = res["eligibility"]
        plan_risk = res["risk"]
        rejection_reasons = list(res.get("rejection_reasons") or [])
        if canon_oid is not None:
            canonical_source_oids.append(int(canon_oid))
        boundary_ids = [oid]
        entity_ids = [oid]
        retained_snap = await _retained_new_kind(s, ac_no, boundary_ids=boundary_ids)
        repair_item = {
            "objectid": oid,
            "before_state": _before_state_snapshot(res["state"]),
            "target_ewkb_hex": res.get("replacement_ewkb_hex"),
            "after_geometry_fingerprint": res.get("after_geometry_fingerprint"),
            "canonical_source_oid": res.get("canonical_source_oid"),
            "before_metrics": res.get("before_metrics") or {},
            "after_metrics": res.get("after_metrics") or {},
            "area_delta_m2": res.get("area_delta_m2"),
            "topology_ok": bool(res.get("topology_ok")),
        }
        snapshot = {
            "before": before,
            "repair_items": [repair_item],
            "canonical_source_oids": canonical_source_oids,
            "entity_ids": entity_ids,
            "resolved_issue_ids": issue_ids,
            "retained": retained_snap,
        }
        summary = {
            "kind": kind,
            "affected_records": 1,
            "boundaries_before": before["boundaries"]["count"],
            "boundaries_after": before["boundaries"]["count"],
            "historical_elections": before["elections"],
            "geometry_changes": True,
            "area_delta_m2": res.get("area_delta_m2"),
            "topology_ok": bool(res.get("topology_ok")),
            "before_geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"objectid": oid, "ac_no": ac_no, "role": "original"}, "geometry": res["before_geojson"]}]} if res.get("before_geojson") else None,
            "after_geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"objectid": oid, "ac_no": ac_no, "role": "canonical"}, "geometry": res["after_geojson"]}]} if res.get("after_geojson") else None,
            "eligibility": plan_eligibility,
            "rejection_reasons": rejection_reasons,
            "manual_evidence": request.reason,
        }
        proposal_doc = res["proposal"]
        impact_doc = build_impact_report(
            plan_id=plan_id,
            ac_no=ac_no,
            before_metrics=res.get("before_metrics") or {},
            after_metrics=res.get("after_metrics") or {},
            area_delta_m2=res.get("area_delta_m2"),
            topology_ok=bool(res.get("topology_ok")),
            election_totals_preserved=True,
            dependency_impact={"boundary_ids": [oid], "canonical_source_oids": canonical_source_oids},
            rejection_reasons=rejection_reasons,
        )

    elif kind == "lgd_association_fix":
        if request.all_verified:
            raise HTTPException(422, "lgd_association_fix requires explicitly selected issue_ids")
        lgd_items: list[dict] = []
        eligibilities = []
        risks = []
        for issue_row in selected:
            if issue_row["entity_type"] != "boundary":
                raise HTTPException(409, "lgd_association_fix requires boundary issues")
            oid = int(issue_row["entity_id"])
            details = issue_row.get("details") or {}
            target_lgd = getattr(request, "target_vil_lgd", None) or details.get("target_vil_lgd")
            if target_lgd is None:
                raise HTTPException(422, f"target_vil_lgd is required for boundary #{oid}")
            res = await evaluate_lgd_association_fix(
                s,
                ac_no=ac_no,
                objectid=oid,
                target_vil_lgd=int(target_lgd),
                evidence_refs=_ev_for(issue_row),
                issue_ids=[issue_row["issue_id"]],
            )
            eligibilities.append(res["eligibility"])
            risks.append(res["risk"])
            rejection_reasons.extend(res.get("rejection_reasons") or [])
            lgd_items.append(
                {
                    "objectid": oid,
                    "before_state": _before_state_snapshot(res["state"]),
                    "old_vil_lgd": res["old_vil_lgd"],
                    "target_vil_lgd": res["target_vil_lgd"],
                    "before_metrics": res["before_metrics"],
                    "after_metrics": res["after_metrics"],
                }
            )
            entity_ids.append(oid)
            boundary_ids.append(oid)

        plan_eligibility = _worst_eligibility(eligibilities)
        plan_risk = "high" if "high" in risks else ("medium" if "medium" in risks else "low")
        retained_snap = await _retained_new_kind(s, ac_no, boundary_ids=boundary_ids)
        snapshot = {
            "before": before,
            "lgd_items": lgd_items,
            "entity_ids": sorted(set(entity_ids)),
            "resolved_issue_ids": issue_ids,
            "retained": retained_snap,
        }
        summary = {
            "kind": kind,
            "affected_records": len(lgd_items),
            "boundaries_before": before["boundaries"]["count"],
            "boundaries_after": before["boundaries"]["count"],
            "historical_elections": before["elections"],
            "geometry_changes": False,
            "eligibility": plan_eligibility,
            "rejection_reasons": rejection_reasons,
            "manual_evidence": request.reason,
        }
        proposal_doc = build_proposal_payload(
            proposal_kind="lgd_association_fix",
            affected_issue_ids=issue_ids,
            affected_entity_ids=sorted(set(entity_ids)),
            supporting_evidence_ids=[e["evidence_id"] for i in selected for e in _ev_for(i) if e.get("evidence_id")],
            source_record_versions={str(it["objectid"]): it["before_state"]["row_fingerprint"] for it in lgd_items},
            expected_changes={"updates": [{"objectid": it["objectid"], "target_vil_lgd": it["target_vil_lgd"]} for it in lgd_items]},
            eligibility=plan_eligibility,  # type: ignore[arg-type]
            risk=plan_risk,  # type: ignore[arg-type]
            manual_review_requirements=rejection_reasons,
            rollback_capable=plan_eligibility == "executable",
        )
        impact_doc = build_impact_report(
            plan_id=plan_id,
            ac_no=ac_no,
            before_metrics={"items": [it["before_metrics"] for it in lgd_items]},
            after_metrics={"items": [it["after_metrics"] for it in lgd_items]},
            topology_ok=True,
            election_totals_preserved=True,
            dependency_impact={"boundary_ids": sorted(set(boundary_ids))},
            rejection_reasons=rejection_reasons,
        )

    elif kind == "orphan_relationship_fix":
        if request.all_verified or len(selected) != 1:
            raise HTTPException(422, "orphan_relationship_fix requires exactly one selected issue")
        issue_row = selected[0]
        details = issue_row.get("details") or {}
        cat = issue_row["category"]
        default_okind = (
            "booth_village_link"
            if cat == "booth_without_village"
            else ("boundary_village_link" if cat in ("boundary_without_village", "village_without_boundary") else details.get("orphan_kind"))
        )
        orphan_kind = str(getattr(request, "orphan_kind", None) or default_okind or "")
        if not orphan_kind:
            raise HTTPException(422, "orphan_kind is required for orphan_relationship_fix")

        if issue_row["entity_type"] == "village":
            ent_id = int(getattr(request, "entity_id", None) or 0)
            target_vid = getattr(request, "village_id", None) or getattr(request, "target_village_id", None) or int(issue_row["entity_id"])
        else:
            ent_id = int(getattr(request, "entity_id", None) or issue_row["entity_id"])
            target_vid = getattr(request, "village_id", None) or getattr(request, "target_village_id", None) or details.get("target_village_id")

        if ent_id <= 0:
            raise HTTPException(422, "Valid entity_id is required for orphan_relationship_fix")

        src_vid = getattr(request, "source_village_id", None) or details.get("village_id")
        action = str(getattr(request, "action", None) or details.get("action") or "relink")

        res = await evaluate_orphan_relationship_fix(
            s,
            ac_no=ac_no,
            orphan_kind=orphan_kind,
            entity_id=ent_id,
            target_village_id=int(target_vid) if target_vid is not None else None,
            source_village_id=int(src_vid) if src_vid is not None else None,
            action=action,
            evidence_refs=_ev_for(issue_row),
            issue_ids=issue_ids,
        )
        plan_eligibility = res["eligibility"]
        plan_risk = res["risk"]
        rejection_reasons = list(res.get("rejection_reasons") or [])

        orphan_item: dict = {
            "orphan_kind": orphan_kind,
            "entity_id": ent_id,
            "action": action,
            "source_village_id": int(src_vid) if src_vid is not None else None,
            "target_village_id": int(target_vid) if target_vid is not None else None,
            "target_village": _json_safe(res.get("target_village")),
        }
        if orphan_kind == "dangling_link" and src_vid is not None:
            lnk = await one(
                s,
                "SELECT boundary_objectid, village_id, source_csv_labels, source_election_years, match_method, created_at "
                "FROM public.village_boundary_village_links WHERE boundary_objectid=:oid AND village_id=:vid",
                oid=ent_id,
                vid=int(src_vid),
            )
            orphan_item["old_link"] = serialize(lnk)
            link_pairs.append((ent_id, int(src_vid)))
            if action == "relink" and target_vid is not None:
                link_pairs.append((ent_id, int(target_vid)))
        elif orphan_kind == "missing_village_row":
            st = await fetch_village_boundary_state(s, ent_id)
            if st:
                orphan_item["before_state"] = _before_state_snapshot(st)
            boundary_ids.append(ent_id)
        elif orphan_kind == "booth_village_link":
            eb = await one(
                s,
                "SELECT booth_id, ac_no, village_id, md5(row_to_json(eb)::text) AS fingerprint "
                "FROM public.election_booths eb WHERE booth_id=:bid AND ac_no=:ac",
                bid=ent_id,
                ac=ac_no,
            )
            orphan_item["old_booth"] = serialize(eb)
            booth_ids.append(ent_id)
        elif orphan_kind == "boundary_village_link":
            if target_vid is not None:
                link_pairs.append((ent_id, int(target_vid)))

        retained_snap = await _retained_new_kind(
            s, ac_no, boundary_ids=boundary_ids, booth_ids=booth_ids, link_pairs=link_pairs
        )
        snapshot = {
            "before": before,
            "orphan_item": orphan_item,
            "entity_ids": [ent_id],
            "resolved_issue_ids": issue_ids,
            "retained": retained_snap,
        }
        summary = {
            "kind": kind,
            "affected_records": 1,
            "boundaries_before": before["boundaries"]["count"],
            "boundaries_after": before["boundaries"]["count"],
            "historical_elections": before["elections"],
            "geometry_changes": False,
            "orphan_kind": orphan_kind,
            "action": action,
            "entity_id": ent_id,
            "village_id": int(target_vid) if target_vid is not None else None,
            "eligibility": plan_eligibility,
            "rejection_reasons": rejection_reasons,
            "manual_evidence": request.reason,
        }
        proposal_doc = res["proposal"]
        impact_doc = build_impact_report(
            plan_id=plan_id,
            ac_no=ac_no,
            before_metrics=res.get("before_metrics") or {},
            after_metrics=res.get("after_metrics") or {},
            topology_ok=True,
            election_totals_preserved=True,
            dependency_impact=res.get("dependency_impact") or {},
            rejection_reasons=rejection_reasons,
        )

    elif kind == "typed_batch_correction":
        if request.all_verified:
            raise HTTPException(422, "typed_batch_correction requires explicit sub-proposals")
        raw_items = list(getattr(request, "items", None) or [])
        if not raw_items:
            prop_req = getattr(request, "proposal", None)
            if isinstance(prop_req, dict):
                raw_items = list((prop_req.get("expected_changes") or {}).get("items") or [])
        batch_eval = await validate_typed_batch_proposals(s, ac_no=ac_no, items=raw_items)
        plan_eligibility = batch_eval["eligibility"]
        rejection_reasons = list(batch_eval.get("conflicts") or [])
        batch_items: list[dict] = []
        risks = []

        for entry in batch_eval["items"]:
            sk = entry["sub_kind"]
            r = entry["result"]
            raw = raw_items[entry["index"]]
            if "risk" in r:
                risks.append(r["risk"])
            if sk in ("geometry_repair", "srid_normalization", "village_boundary_replace"):
                oid = int(r["objectid"])
                boundary_ids.append(oid)
                entity_ids.append(oid)
                if r.get("canonical_source_oid") is not None:
                    canonical_source_oids.append(int(r["canonical_source_oid"]))
                ewkb_key = "repaired_ewkb_hex" if sk == "geometry_repair" else ("normalized_ewkb_hex" if sk == "srid_normalization" else "replacement_ewkb_hex")
                batch_items.append(
                    {
                        "sub_kind": sk,
                        "objectid": oid,
                        "before_state": _before_state_snapshot(r["state"]),
                        "target_ewkb_hex": r.get(ewkb_key),
                        "after_geometry_fingerprint": r.get("after_geometry_fingerprint"),
                        "before_metrics": r.get("before_metrics") or {},
                        "after_metrics": r.get("after_metrics") or {},
                        "area_delta_m2": r.get("area_delta_m2"),
                    }
                )
            elif sk == "lgd_association_fix":
                oid = int(r["objectid"])
                boundary_ids.append(oid)
                entity_ids.append(oid)
                batch_items.append(
                    {
                        "sub_kind": sk,
                        "objectid": oid,
                        "before_state": _before_state_snapshot(r["state"]),
                        "old_vil_lgd": r["old_vil_lgd"],
                        "target_vil_lgd": r["target_vil_lgd"],
                    }
                )
            elif sk in ("orphan_relationship_fix", "boundary_village_link", "booth_village_link"):
                okind = r.get("orphan_kind") or ("boundary_village_link" if sk == "boundary_village_link" else "booth_village_link")
                eid = int(r["entity_id"])
                tvid = r.get("target_village_id")
                svid = r.get("source_village_id")
                act = r.get("action") or "relink"
                item_rec: dict = {
                    "sub_kind": "orphan_relationship_fix",
                    "orphan_kind": okind,
                    "entity_id": eid,
                    "action": act,
                    "source_village_id": svid,
                    "target_village_id": tvid,
                    "target_village": _json_safe(r.get("target_village")),
                }
                if okind == "dangling_link" and svid is not None:
                    lnk = await one(
                        s,
                        "SELECT boundary_objectid, village_id, source_csv_labels, source_election_years, match_method, created_at "
                        "FROM public.village_boundary_village_links WHERE boundary_objectid=:oid AND village_id=:vid",
                        oid=eid,
                        vid=int(svid),
                    )
                    item_rec["old_link"] = serialize(lnk)
                    link_pairs.append((eid, int(svid)))
                    if act == "relink" and tvid is not None:
                        link_pairs.append((eid, int(tvid)))
                elif okind == "missing_village_row":
                    st = await fetch_village_boundary_state(s, eid)
                    if st:
                        item_rec["before_state"] = _before_state_snapshot(st)
                    boundary_ids.append(eid)
                elif okind == "booth_village_link":
                    eb = await one(
                        s,
                        "SELECT booth_id, ac_no, village_id, md5(row_to_json(eb)::text) AS fingerprint "
                        "FROM public.election_booths eb WHERE booth_id=:bid AND ac_no=:ac",
                        bid=eid,
                        ac=ac_no,
                    )
                    item_rec["old_booth"] = serialize(eb)
                    booth_ids.append(eid)
                elif okind == "boundary_village_link" and tvid is not None:
                    link_pairs.append((eid, int(tvid)))
                entity_ids.append(eid)
                batch_items.append(item_rec)
            elif sk == "duplicate_cleanup":
                cand_oid = int(r["candidate_oid"])
                canon_oid = int(r["canonical_oid"])
                b_map = await boundary_batch(s, [cand_oid, canon_oid])
                b_row = b_map.get(cand_oid)
                c_row = b_map.get(canon_oid)
                if not b_row or not c_row:
                    raise HTTPException(409, f"Duplicate batch item #{cand_oid} or canonical #{canon_oid} missing")
                boundary_ids.append(cand_oid)
                canonical_source_oids.append(canon_oid)
                entity_ids.append(cand_oid)
                batch_items.append(
                    {
                        "sub_kind": "duplicate_cleanup",
                        "objectid": cand_oid,
                        "canonical_oid": canon_oid,
                        "before_row": dict(b_row),
                        "canonical_row": dict(c_row),
                    }
                )

        plan_risk = "high" if "high" in risks else ("medium" if "medium" in risks else "low")
        retained_snap = await _retained_new_kind(
            s, ac_no, boundary_ids=boundary_ids, booth_ids=booth_ids, link_pairs=link_pairs
        )
        snapshot = {
            "before": before,
            "batch_items": batch_items,
            "boundary_ids": sorted(set(boundary_ids)),
            "booth_ids": sorted(set(booth_ids)),
            "link_pairs": [list(p) for p in sorted(set(link_pairs))],
            "canonical_source_oids": sorted(set(canonical_source_oids)),
            "entity_ids": sorted(set(entity_ids)),
            "resolved_issue_ids": issue_ids,
            "retained": retained_snap,
        }
        summary = {
            "kind": kind,
            "affected_records": len(batch_items),
            "sub_kinds": [bi["sub_kind"] for bi in batch_items],
            "boundaries_before": before["boundaries"]["count"],
            "boundaries_after": before["boundaries"]["count"] - sum(1 for bi in batch_items if bi["sub_kind"] == "duplicate_cleanup"),
            "historical_elections": before["elections"],
            "geometry_changes": any(bi["sub_kind"] in ("geometry_repair", "srid_normalization", "village_boundary_replace") for bi in batch_items),
            "eligibility": plan_eligibility,
            "rejection_reasons": rejection_reasons,
            "manual_evidence": request.reason,
        }
        proposal_doc = build_proposal_payload(
            proposal_kind="typed_batch_correction",
            affected_issue_ids=issue_ids,
            affected_entity_ids=sorted(set(entity_ids)),
            expected_changes={"items_count": len(batch_items), "sub_kinds": summary["sub_kinds"]},
            eligibility=plan_eligibility,  # type: ignore[arg-type]
            risk=plan_risk,  # type: ignore[arg-type]
            manual_review_requirements=rejection_reasons,
            rollback_capable=plan_eligibility == "executable",
        )
        impact_doc = build_impact_report(
            plan_id=plan_id,
            ac_no=ac_no,
            before_metrics={"count": len(batch_items), "sub_kinds": summary["sub_kinds"]},
            after_metrics={"count": len(batch_items), "conflicts": rejection_reasons},
            topology_ok=plan_eligibility == "executable",
            election_totals_preserved=True,
            dependency_impact={"boundary_ids": sorted(set(boundary_ids)), "booth_ids": sorted(set(booth_ids))},
            rejection_reasons=rejection_reasons,
        )
    else:
        raise HTTPException(422, f"Unsupported correction kind: {kind}")

    if plan_eligibility != "executable":
        if not allow_preview_only:
            raise HTTPException(
                409,
                "; ".join(rejection_reasons) or f"Plan eligibility '{plan_eligibility}' does not authorize execution",
            )
        plan_status = "review_required"
    else:
        plan_status = "draft"

    return snapshot, summary, proposal_doc, impact_doc, plan_eligibility, plan_risk, plan_status


async def preview(runtime, actor, request):
    ac_no, kind = request.ac_no, request.kind
    async with runtime.read_only_session() as s:
        await s.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        await s.execute(text("SET LOCAL row_security=off"))
        audit = await scoped_audit(s, request.audit_id, ac_no)
        if audit["status"] != "completed":
            raise HTTPException(409, "Wait for the read-only audit to finish")
        before = await baseline(s, ac_no)
        if before != audit["baseline"]:
            raise HTTPException(409, "AC data changed after this audit. Run a fresh audit before planning corrections.")
        selected = await rows(
            s,
            "SELECT * FROM gis_integrity_issues WHERE audit_id=:audit AND "
            + ("eligible=true AND status='open'" if request.all_verified else "issue_id=ANY(:ids)")
            + " ORDER BY entity_id,issue_id",
            audit=request.audit_id,
            **({} if request.all_verified else {"ids": request.issue_ids}),
        )
        if request.all_verified and kind == "duplicate_cleanup":
            selected = [i for i in selected if i["category"] in ("cross_ac_duplicate", "same_ac_duplicate")]
        if not selected or (not request.all_verified and len(selected) != len(set(request.issue_ids))):
            raise HTTPException(409, "Select issues from this audit only")
        if len(selected) > 500:
            raise HTTPException(422, "Preview at most 500 verified records at a time; select a smaller batch")

        issue_ids = [str(i["issue_id"]) for i in selected]
        snapshots, canonical = [], {}
        snapshot: dict
        summary: dict

        plan_id = uuid4()
        plan_status = "draft"
        plan_eligibility = "executable"
        plan_risk = "medium" if kind in TRANSFER_PLAN_KINDS else "low"
        proposal_doc: dict = {}
        impact_doc: dict = {}

        if kind == "duplicate_cleanup":
            if any(
                not i["eligible"]
                or i["status"] != "open"
                or i["category"] not in ("cross_ac_duplicate", "same_ac_duplicate")
                for i in selected
            ):
                raise HTTPException(409, "Bulk cleanup accepts independently verified redundant copies only")
            selected_ids = sorted(set(i["entity_id"] for i in selected))
            deps = await dependencies(s, selected_ids)
            source_ids = [i["details"]["canonical_id"] for i in selected]
            current_rows = await boundary_batch(s, selected_ids + source_ids)
            equal_ids = await equal_pairs(s, selected_ids, source_ids)
            for issue in selected:
                b = current_rows.get(issue["entity_id"])
                c = current_rows.get(issue["details"]["canonical_id"])
                await verify_redundant(s, b, c, issue["details"], ac_no, deps, issue["entity_id"] in equal_ids)
                snapshots.append(dict(b))
                canonical[str(c["objectid"])] = dict(c)
            resolved = await rows(
                s,
                "SELECT issue_id FROM gis_integrity_issues WHERE audit_id=:audit AND entity_type='boundary' AND entity_id=ANY(:ids)",
                audit=request.audit_id,
                ids=selected_ids,
            )
            snapshot = dict(
                before=before,
                rows=snapshots,
                canonical=canonical,
                entity_ids=selected_ids,
                resolved_issue_ids=[str(i["issue_id"]) for i in resolved],
                retained=await retained(s, ac_no, kind, selected_ids, request.village_id),
            )
            same = sum(
                int(c["ac_no"]) == ac_no
                for c in (canonical[str(r["original"]["source_properties"]["polygon_object_id"])] for r in snapshots)
            )
            summary = dict(
                kind=kind,
                affected_records=len(selected_ids),
                same_ac_copies=same,
                cross_ac_copies=len(selected_ids) - same,
                boundaries_before=before["boundaries"]["count"],
                boundaries_after=before["boundaries"]["count"] - len(selected_ids),
                historical_elections=before["elections"],
                canonical_polygons_preserved=True,
                geometry_changes=False,
                source_reassignment=False,
                manual_evidence=None,
                village_id=None,
                entity_id=None,
                before_link=None,
                after_link=None,
            )

        elif kind in ("boundary_village_link", "booth_village_link"):
            if request.all_verified or len(selected) != 1 or request.entity_id is None or request.village_id is None:
                raise HTTPException(422, "Manual mapping requires one reviewed issue and existing entity/village IDs")
            issue = selected[0]
            village = await one(
                s,
                "SELECT village_id,ac_no,name,village_code,md5(row_to_json(v)::text) fingerprint FROM villages v WHERE village_id=:id",
                id=request.village_id,
            )
            if not village or village["ac_no"] != ac_no:
                raise HTTPException(409, "The existing village must belong to the selected AC")
            selected_ids = [request.entity_id]
            if kind == "boundary_village_link":
                if (
                    issue["category"] not in ("village_without_boundary", "boundary_without_village")
                    or (issue["entity_type"] == "village" and issue["entity_id"] != request.village_id)
                    or (issue["entity_type"] == "boundary" and issue["entity_id"] != request.entity_id)
                ):
                    raise HTTPException(409, "This issue does not authorize the requested missing relationship")
                b = await boundary(s, request.entity_id)
                if not b or b["ac_no"] != ac_no:
                    raise HTTPException(409, "The boundary must belong to the selected AC")
                if PLACEHOLDER.fullmatch(b["name"] or ""):
                    raise HTTPException(409, "Resolve generated polygon identity before mapping a village")
                existing = await one(
                    s,
                    "SELECT 1 FROM village_boundary_village_links WHERE boundary_objectid=:id AND village_id=:v",
                    id=request.entity_id,
                    v=request.village_id,
                )
                if existing or b["village_id"] == request.village_id:
                    raise HTTPException(409, "That village relationship already exists")
                snapshots = [dict(b)]
            else:
                if issue["category"] != "booth_without_village" or issue["entity_id"] != request.entity_id:
                    raise HTTPException(409, "Select the missing-village issue for this booth")
                booth = await one(
                    s,
                    "SELECT to_jsonb(eb) original,md5(row_to_json(eb)::text) fingerprint FROM election_booths eb WHERE booth_id=:id AND ac_no=:ac",
                    id=request.entity_id,
                    ac=ac_no,
                )
                if not booth or booth["original"]["village_id"] is not None:
                    raise HTTPException(409, "Only an unassigned booth in this AC may receive a reviewed existing village link")
                snapshots = [dict(booth)]
            resolved = [{"issue_id": issue["issue_id"]}]
            snapshot = dict(
                before=before,
                rows=snapshots,
                canonical={},
                entity_ids=selected_ids,
                resolved_issue_ids=[str(i["issue_id"]) for i in resolved],
                retained=await retained(s, ac_no, kind, selected_ids, request.village_id),
                village=dict(village),
            )
            summary = dict(
                kind=kind,
                affected_records=len(selected_ids),
                same_ac_copies=0,
                cross_ac_copies=0,
                boundaries_before=before["boundaries"]["count"],
                boundaries_after=before["boundaries"]["count"],
                historical_elections=before["elections"],
                canonical_polygons_preserved=True,
                geometry_changes=False,
                source_reassignment=False,
                manual_evidence=request.reason,
                village_id=request.village_id,
                entity_id=request.entity_id,
                before_link=None,
                after_link=request.village_id,
            )

        elif kind == "orphan_blank_boundary_retire":
            if any(i["status"] != "open" for i in selected):
                raise HTTPException(409, "Only open issues may enter a retire preview")
            if any(i["category"] != "blank_name_boundary" for i in selected):
                raise HTTPException(422, "orphan_blank_boundary_retire accepts blank_name_boundary issues only")
            if any(i["eligible"] for i in selected):
                raise HTTPException(422, "Use blank_name_repair for verified eligible blank-name issues")
            orphan_items = await _verify_orphan_blank_retire_issues(s, ac_no, selected)
            deleted_oids = [int(item["row"]["objectid"]) for item in orphan_items]
            snapshot = {
                "before": before,
                "rows": [],
                "canonical": {},
                "entity_ids": deleted_oids,
                "deleted_objectids": deleted_oids,
                "orphan_blank_items": orphan_items,
                "resolved_issue_ids": issue_ids,
                "retained": await retained(s, ac_no, kind, deleted_oids, None),
            }
            summary = {
                "kind": kind,
                "affected_records": len(deleted_oids),
                "same_ac_copies": 0,
                "cross_ac_copies": 0,
                "boundaries_before": before["boundaries"]["count"],
                "boundaries_after": before["boundaries"]["count"] - len(deleted_oids),
                "blank_rows_retired": len(orphan_items),
                "links_removed": sum(len(x["old_links"]) for x in orphan_items),
                "historical_elections": before["elections"],
                "canonical_polygons_preserved": True,
                "geometry_changes": False,
                "source_reassignment": False,
                "manual_evidence": request.reason,
                "village_id": None,
                "entity_id": None,
                "before_link": None,
                "after_link": None,
            }

        elif kind in ("ac_boundary_transfer", "blank_name_repair", "district_assignment_fix", "composite_ac_repair"):
            # Partition selected eligible issues by category
            if any(not i["eligible"] or i["status"] != "open" for i in selected):
                raise HTTPException(409, "Only independently verified eligible issues may enter an automated repair preview")
            transfer_issues = [i for i in selected if i["category"] == "ac_territory_transfer_candidate"]
            unique_transfers = dedupe_transfer_issues(transfer_issues)
            blank_issues = [i for i in selected if i["category"] == "blank_name_boundary"]
            dup_issues = [i for i in selected if i["category"] in ("cross_ac_duplicate", "same_ac_duplicate")]
            dist_issues = [i for i in selected if i["category"] == "district_ac_mismatch"]

            if kind == "ac_boundary_transfer" and (len(unique_transfers) != 1 or any(i["category"] != "ac_territory_transfer_candidate" for i in selected)):
                raise HTTPException(422, "ac_boundary_transfer requires one verified ac_territory_transfer_candidate issue")
            if kind == "blank_name_repair" and (not blank_issues or len(blank_issues) != len(selected)):
                raise HTTPException(422, "blank_name_repair accepts verified blank_name_boundary issues only")
            if kind == "district_assignment_fix" and (not dist_issues or len(dist_issues) != len(selected)):
                raise HTTPException(422, "district_assignment_fix accepts verified district_ac_mismatch issues only")
            if kind == "composite_ac_repair" and len(unique_transfers) > 1:
                raise HTTPException(422, "composite_ac_repair supports at most one AC territory transfer per plan")

            transfer_bundle = None
            retire_oids: list[int] = []
            if unique_transfers:
                retire_dups = bool(kind == "composite_ac_repair" or request.retire_transfer_duplicates)
                transfer_bundle = await _verify_transfer_candidate(s, ac_no, unique_transfers[0], retire_duplicates=retire_dups)
                if retire_dups:
                    retire_oids.extend(transfer_bundle["transfer_oids"])

            blank_items = await _verify_blank_name_issues(s, ac_no, blank_issues) if blank_issues else []
            blank_oids = [item["row"]["objectid"] for item in blank_items]

            dup_rows = []
            if dup_issues:
                dup_oids = sorted({int(i["entity_id"]) for i in dup_issues})
                deps = await dependencies(s, dup_oids)
                src_ids = [i["details"]["canonical_id"] for i in dup_issues]
                cur_dups = await boundary_batch(s, dup_oids + src_ids)
                eq_dups = await equal_pairs(s, dup_oids, src_ids)
                for di in dup_issues:
                    b = cur_dups.get(di["entity_id"])
                    c = cur_dups.get(di["details"]["canonical_id"])
                    await verify_redundant(s, b, c, di["details"], ac_no, deps, di["entity_id"] in eq_dups)
                    dup_rows.append(dict(b))
                    canonical[str(c["objectid"])] = dict(c)

            dist_fix_items = []
            if dist_issues:
                d_oids = sorted({int(i["entity_id"]) for i in dist_issues})
                cur_d = await boundary_batch(s, d_oids)
                for di in dist_issues:
                    b = cur_d.get(di["entity_id"])
                    if not b or int(b["ac_no"]) != ac_no or b["fingerprint"] != di["details"]["fingerprint"]:
                        raise HTTPException(409, f"Boundary #{di['entity_id']} changed since audit")
                    dist_fix_items.append({"row": dict(b), "target_district_code": int(di["details"]["target_district_code"])})

            deleted_oids = sorted(set(retire_oids + blank_oids + [r["objectid"] for r in dup_rows]))
            resolved_oids = sorted(set(deleted_oids + [x["row"]["objectid"] for x in dist_fix_items] + (transfer_bundle["transfer_oids"] if transfer_bundle else [])))
            extra_resolved = []
            if resolved_oids:
                extra_resolved = [
                    str(r["issue_id"])
                    for r in await rows(
                        s,
                        "SELECT issue_id FROM gis_integrity_issues WHERE audit_id=:audit AND entity_type='boundary' AND entity_id=ANY(:ids)",
                        audit=request.audit_id,
                        ids=resolved_oids,
                    )
                ]
            all_resolved = sorted(set(issue_ids + extra_resolved))
            for bi in blank_items:
                canonical[str(bi["target"]["objectid"])] = bi["target"]

            snapshot = {
                "before": before,
                "rows": dup_rows,
                "canonical": canonical,
                "entity_ids": deleted_oids or [int(selected[0]["entity_id"])],
                "deleted_objectids": deleted_oids,
                "transfer": transfer_bundle,
                "blank_items": blank_items,
                "district_fixes": dist_fix_items,
                "resolved_issue_ids": all_resolved,
                "retained": await retained(s, ac_no, kind, deleted_oids, None),
            }

            geoms = transfer_bundle["geoms"] if transfer_bundle else None
            before_geojson = None
            after_geojson = None
            if geoms:
                before_geojson = {
                    "type": "FeatureCollection",
                    "features": [
                        {"type": "Feature", "properties": {"ac_no": ac_no, "name": f"AC {ac_no} (before)", "role": "original"}, "geometry": json.loads(geoms["ac_before_geojson"])},
                        {"type": "Feature", "properties": {"ac_no": transfer_bundle["target_ac_no"], "name": f"AC {transfer_bundle['target_ac_no']} (before)", "role": "canonical"}, "geometry": json.loads(geoms["target_before_geojson"])},
                        {"type": "Feature", "properties": {"ac_no": ac_no, "name": f"Transfer ({geoms['transfer_km2']:.2f} km²)", "role": "transfer"}, "geometry": json.loads(geoms["transfer_geojson"])},
                    ],
                }
                after_geojson = {
                    "type": "FeatureCollection",
                    "features": [
                        {"type": "Feature", "properties": {"ac_no": ac_no, "name": f"AC {ac_no} (after)", "role": "canonical"}, "geometry": json.loads(geoms["ac_after_geojson"])},
                        {"type": "Feature", "properties": {"ac_no": transfer_bundle["target_ac_no"], "name": f"AC {transfer_bundle['target_ac_no']} (after)", "role": "target_after"}, "geometry": json.loads(geoms["target_after_geojson"])},
                    ],
                }

            affected_count = len(deleted_oids) + len(dist_fix_items) + (2 if transfer_bundle else 0)
            summary = {
                "kind": kind,
                "affected_records": affected_count,
                "same_ac_copies": 0,
                "cross_ac_copies": 0,
                "boundaries_before": before["boundaries"]["count"],
                "boundaries_after": before["boundaries"]["count"] - len(deleted_oids),
                "blank_rows_repaired": len(blank_items),
                "links_migrated": sum(len(bi["links_to_insert"]) for bi in blank_items),
                "district_codes_fixed": len(dist_fix_items),
                "transfer_ac_no": transfer_bundle["target_ac_no"] if transfer_bundle else None,
                "transfer_area_km2": round(float(geoms["transfer_km2"]), 4) if geoms else 0.0,
                "outside_discrepancy_km2": round(float(geoms["outside_discrepancy_km2"]), 4) if geoms else 0.0,
                "border_sliver_km2": round(float(geoms["border_sliver_km2"]), 4) if geoms else 0.0,
                "ac_area_before_km2": round(float(geoms["ac_before_km2"]), 4) if geoms else None,
                "ac_area_after_km2": round(float(geoms["ac_after_km2"]), 4) if geoms else None,
                "outside_before_km2": round(float(geoms["outside_before_km2"]), 4) if geoms else None,
                "outside_after_km2": round(float(geoms["outside_after_km2"]), 4) if geoms else None,
                "target_ac_area_before_km2": round(float(geoms["target_before_km2"]), 4) if geoms else None,
                "target_ac_area_after_km2": round(float(geoms["target_after_km2"]), 4) if geoms else None,
                "before_geojson": before_geojson,
                "after_geojson": after_geojson,
                "historical_elections": before["elections"],
                "canonical_polygons_preserved": True,
                "geometry_changes": bool(transfer_bundle),
                "source_reassignment": bool(dist_fix_items),
                "manual_evidence": request.reason,
                "village_id": None,
                "entity_id": None,
                "before_link": None,
                "after_link": None,
            }
        elif kind in NEW_PLAN_KINDS_SET:
            snapshot, summary, proposal_doc, impact_doc, plan_eligibility, plan_risk, plan_status = await _preview_new_kind(
                s,
                plan_id=plan_id,
                ac_no=ac_no,
                kind=kind,
                audit_id=request.audit_id,
                selected=selected,
                issue_ids=issue_ids,
                before=before,
                request=request,
            )
        else:
            raise HTTPException(422, f"Unsupported correction kind: {kind}")

    if not proposal_doc and kind not in NEW_PLAN_KINDS_SET:
        proposal_doc = build_proposal_payload(
            proposal_kind=kind,
            affected_issue_ids=issue_ids,
            affected_entity_ids=snapshot.get("entity_ids", []),
            expected_changes={"affected_records": summary.get("affected_records", 0)},
            eligibility=plan_eligibility,  # type: ignore[arg-type]
            risk=plan_risk,  # type: ignore[arg-type]
            rollback_capable=True,
        )
    if not impact_doc and kind not in NEW_PLAN_KINDS_SET:
        impact_doc = build_impact_report(
            plan_id=plan_id,
            ac_no=ac_no,
            before_metrics={"boundaries_count": before["boundaries"]["count"]},
            after_metrics={"boundaries_count": summary.get("boundaries_after", before["boundaries"]["count"])},
            topology_ok=True,
            election_totals_preserved=True,
        )

    checksum = plan_digest(ac_no, kind, issue_ids, snapshot, request.reason)
    async with runtime.transaction() as s:
        plan = (
            await s.execute(
                insert(P)
                .values(
                    plan_id=plan_id,
                    audit_id=request.audit_id,
                    ac_no=ac_no,
                    kind=kind,
                    status=plan_status,
                    digest=checksum,
                    issue_ids=issue_ids,
                    snapshot=snapshot,
                    preview=summary,
                    proposal=proposal_doc,
                    impact=impact_doc,
                    eligibility=plan_eligibility,
                    risk=plan_risk,
                    investigation_id=getattr(request, "investigation_id", None),
                    cluster_id=getattr(request, "cluster_id", None),
                    reason=request.reason,
                    created_by=actor_id(actor),
                )
                .returning(P)
            )
        ).mappings().one()
        await record_admin_audit(
            s,
            acting_root_admin=actor,
            action="GIS_INTEGRITY_PREVIEW",
            entity_type="gis_integrity_plan",
            entity_id=str(plan_id),
            updated_value={"ac_no": ac_no, "kind": kind, "count": summary["affected_records"], "digest": checksum},
            reason=request.reason,
        )
        await _record_repair_history(
            s,
            plan_id=plan_id,
            ac_no=ac_no,
            action="previewed",
            actor=actor,
            reason=request.reason,
            version=plan["version"],
            digest_val=checksum,
            metrics={k: summary.get(k) for k in ("affected_records", "transfer_area_km2", "blank_rows_repaired", "links_migrated")},
        )
        return public_plan(plan)


async def equal_pairs(s, duplicates, sources):
    matches = await rows(
        s,
        """SELECT a.objectid FROM unnest(CAST(:duplicates AS bigint[]),CAST(:sources AS bigint[])) p(duplicate_id,source_id)
      JOIN village_boundaries a ON a.objectid=p.duplicate_id JOIN village_boundaries b ON b.objectid=p.source_id
      WHERE CASE WHEN ST_IsValid(a.gis_object) AND ST_IsValid(b.gis_object)
        THEN ST_Equals(a.gis_object,b.gis_object) AND NOT ST_IsEmpty(a.gis_object) ELSE false END""",
        duplicates=duplicates,
        sources=sources,
    )
    return {r["objectid"] for r in matches}


async def verify_redundant(s, b, c, evidence, ac_no, deps, geometry_verified=None):
    if not b or not c or b["ac_no"] != ac_no or b["objectid"] == c["objectid"] or not c["valid"] or c["empty"]:
        raise HTTPException(409, "Duplicate/source identity no longer matches the selected AC")
    original = b["original"]
    if (
        b["fingerprint"] != evidence["fingerprint"]
        or b["version"] != evidence["version"]
        or c["fingerprint"] != evidence["canonical_fingerprint"]
        or c["version"] != evidence["canonical_version"]
    ):
        raise HTTPException(409, "Boundary or canonical source changed; run a fresh audit")
    if (
        not PLACEHOLDER.fullmatch(b["name"] or "")
        or PLACEHOLDER.fullmatch(c["name"] or "")
        or str(original["source_properties"].get("polygon_object_id")) != str(c["objectid"])
        or b["village_id"] is not None
        or b["vil_lgd"] is not None
        or original["alternate_name"] is not None
    ):
        raise HTTPException(409, "Record is not an independently verified redundant placeholder")
    equal = (
        geometry_verified
        if geometry_verified is not None
        else await s.scalar(
            text(
                "SELECT ST_Equals(a.gis_object,b.gis_object) AND ST_IsValid(a.gis_object) AND NOT ST_IsEmpty(a.gis_object) "
                "FROM village_boundaries a,village_boundaries b WHERE a.objectid=:a AND b.objectid=:b"
            ),
            {"a": b["objectid"], "b": c["objectid"]},
        )
    )
    if not equal or deps.get(b["objectid"]):
        raise HTTPException(409, "Geometry or dependency checks do not permit deletion")


async def _pre_validate_new_kind(s, plan, cur_base: dict) -> dict:
    """Validate NEW_PLAN_KINDS snapshot freshness and CorrectionEligibility before approval."""
    ac_no = int(plan["ac_no"])
    kind = plan["kind"]
    snap = plan["snapshot"]
    stale_reasons: list[str] = []

    if plan.get("eligibility") != "executable":
        stale_reasons.append(f"Plan eligibility is '{plan.get('eligibility')}' (must be 'executable')")
    prop_elig = (plan.get("proposal") or {}).get("eligibility")
    if prop_elig is not None and prop_elig != "executable":
        stale_reasons.append(f"Proposal eligibility is '{prop_elig}' (must be 'executable')")

    if cur_base != snap["before"]:
        stale_reasons.append(f"AC {ac_no} source/election data changed since preview")

    geom_valid = True
    for item in snap.get("repair_items", []):
        oid = int(item["objectid"])
        live = await fetch_village_boundary_state(s, oid)
        if not live or live["row_fingerprint"] != item["before_state"]["row_fingerprint"]:
            stale_reasons.append(f"Boundary #{oid} modified since preview")
        if not item.get("target_ewkb_hex"):
            geom_valid = False
            stale_reasons.append(f"Boundary #{oid} lacks verified target geometry")

    for item in snap.get("lgd_items", []):
        oid = int(item["objectid"])
        live = await fetch_village_boundary_state(s, oid)
        if not live or live["row_fingerprint"] != item["before_state"]["row_fingerprint"]:
            stale_reasons.append(f"Boundary #{oid} modified since preview")

    orphan = snap.get("orphan_item")
    if orphan and orphan.get("orphan_kind") == "missing_village_row" and orphan.get("before_state"):
        oid = int(orphan["entity_id"])
        live = await fetch_village_boundary_state(s, oid)
        if not live or live["row_fingerprint"] != orphan["before_state"]["row_fingerprint"]:
            stale_reasons.append(f"Boundary #{oid} modified since preview")

    for bi in snap.get("batch_items", []):
        if bi.get("before_state"):
            oid = int(bi["objectid"] if "objectid" in bi else bi["entity_id"])
            live = await fetch_village_boundary_state(s, oid)
            if not live or live["row_fingerprint"] != bi["before_state"]["row_fingerprint"]:
                stale_reasons.append(f"Batch boundary #{oid} modified since preview")

    ok = (not stale_reasons) and geom_valid
    return {
        "pre_approval_valid": ok,
        "stale_detected": bool(stale_reasons),
        "stale_reasons": stale_reasons,
        "geometry_srid_valid": geom_valid,
        "fk_dependencies_clear": True,
        "historical_results_unchanged": cur_base["elections"] == snap["before"]["elections"],
        "area_conservation_check": True,
        "eligibility_ok": plan.get("eligibility") == "executable",
        "kind": kind,
        "checked_at": utcnow().isoformat(),
    }


async def pre_validate_snapshot(s, plan) -> dict:
    """Validate draft/approved plan invariants before approval or on explicit validate call."""
    ac_no = int(plan["ac_no"])
    snap = plan["snapshot"]
    cur_base = await baseline(s, ac_no)
    if plan["kind"] in NEW_PLAN_KINDS_SET:
        return await _pre_validate_new_kind(s, plan, cur_base)
    stale_reasons: list[str] = []
    if cur_base["elections"] != snap["before"]["elections"]:
        stale_reasons.append("Historical elections baseline changed since plan preview")

    cur_ac = await ac_snapshot(s, ac_no)
    geom_valid = bool(cur_ac and cur_ac["valid"] and int(cur_ac["srid"] or 0) == 4326)
    transfer = snap.get("transfer")
    if transfer:
        if not cur_ac or cur_ac["fingerprint"] != transfer["ac_before"]["fingerprint"]:
            stale_reasons.append(f"AC {ac_no} geometry changed concurrently since preview")
        cur_target = await ac_snapshot(s, int(transfer["target_ac_no"]))
        if not cur_target or cur_target["fingerprint"] != transfer["target_before"]["fingerprint"]:
            stale_reasons.append(f"Target AC {transfer['target_ac_no']} geometry changed concurrently since preview")
        geom_valid = geom_valid and bool(cur_target and cur_target["valid"] and int(cur_target["srid"] or 0) == 4326)
        t_base = await baseline(s, int(transfer["target_ac_no"]))
        if t_base["elections"] != transfer["target_baseline_before"]["elections"]:
            stale_reasons.append(f"Target AC {transfer['target_ac_no']} election baseline changed since preview")

    blank_oid_set = {int(bi["row"]["objectid"]) for bi in snap.get("blank_items", [])} | {
        int(bi["row"]["objectid"]) for bi in snap.get("orphan_blank_items", [])
    }
    del_ids = snap.get("deleted_objectids", [])
    deps_now = await dependencies(s, del_ids) if del_ids else {}
    fk_clear = not any(
        (
            [d for d in dlist if d.get("table") != "village_boundary_village_links"]
            if int(oid) in blank_oid_set
            else dlist
        )
        for oid, dlist in deps_now.items()
    )
    if not fk_clear:
        stale_reasons.append("New FK/booth dependencies detected on boundary rows scheduled for retirement")

    preview_meta = plan["preview"] or {}
    area_check = True
    if transfer and preview_meta.get("ac_area_before_km2") is not None:
        a_before = float(preview_meta["ac_area_before_km2"])
        a_after = float(preview_meta["ac_area_after_km2"])
        t_before = float(preview_meta["target_ac_area_before_km2"])
        t_after = float(preview_meta["target_ac_area_after_km2"])
        area_check = abs((a_before + t_before) - (a_after + t_after)) < 0.05

    ok = (not stale_reasons) and geom_valid and fk_clear and area_check
    return {
        "pre_approval_valid": ok,
        "stale_detected": bool(stale_reasons),
        "stale_reasons": stale_reasons,
        "geometry_srid_valid": geom_valid,
        "fk_dependencies_clear": fk_clear,
        "historical_results_unchanged": cur_base["elections"] == snap["before"]["elections"],
        "area_conservation_check": area_check,
        "checked_at": utcnow().isoformat(),
    }


async def approve(s, actor, plan_id, request):
    plan = await scoped_plan(s, plan_id, request.ac_no, lock=True)
    if plan["kind"] in NEW_PLAN_KINDS_SET or plan.get("eligibility") is not None:
        assert_executable_eligibility(plan.get("eligibility"), context=f"Plan {plan_id}")
    prop_elig = (plan.get("proposal") or {}).get("eligibility")
    if prop_elig is not None:
        assert_executable_eligibility(prop_elig, context=f"Plan {plan_id} proposal")
    if plan["status"] == "approved" and plan["digest"] == request.digest:
        return public_plan(plan)
    if plan["status"] != "draft" or plan["version"] != request.expected_version or plan["digest"] != request.digest:
        raise HTTPException(409, "Plan changed; review the current preview")
    if request.confirmation != f"APPLY AC {plan['ac_no']}":
        raise HTTPException(422, "Type the exact selected AC approval phrase")
    pre_report = await pre_validate_snapshot(s, plan)
    if not pre_report["pre_approval_valid"]:
        raise HTTPException(409, "; ".join(pre_report["stale_reasons"]) or "Pre-approval validation failed")
    approved_ts = utcnow()
    row = (
        await s.execute(
            update(P)
            .where(P.c.plan_id == plan_id)
            .values(
                status="approved",
                version=plan["version"] + 1,
                approved_by=actor_id(actor),
                approved_at=approved_ts,
                approval_expires_at=approved_ts + timedelta(minutes=15),
                validation={**plan["validation"], "pre_approval": pre_report},
            )
            .returning(P)
        )
    ).mappings().one()
    await record_admin_audit(
        s,
        acting_root_admin=actor,
        action="GIS_INTEGRITY_APPROVE",
        entity_type="gis_integrity_plan",
        entity_id=str(plan_id),
        updated_value={"ac_no": plan["ac_no"], "digest": plan["digest"]},
        reason=request.reason,
    )
    await _record_repair_history(
        s,
        plan_id=plan_id,
        ac_no=int(plan["ac_no"]),
        action="approved",
        actor=actor,
        reason=request.reason,
        version=row["version"],
        digest_val=plan["digest"],
        validation_summary=pre_report,
    )
    return public_plan(row)


async def reject(s, actor, plan_id, request):
    plan = await scoped_plan(s, plan_id, request.ac_no, lock=True)
    if plan["status"] not in ("draft", "approved") or plan["version"] != request.expected_version:
        raise HTTPException(409, "Only draft or approved plans at current version can be rejected")
    row = (
        await s.execute(
            update(P)
            .where(P.c.plan_id == plan_id)
            .values(
                status="rejected",
                version=plan["version"] + 1,
                rejected_by=actor_id(actor),
                rejected_at=utcnow(),
                rejection_reason=request.reason,
            )
            .returning(P)
        )
    ).mappings().one()
    await record_admin_audit(
        s,
        acting_root_admin=actor,
        action="GIS_INTEGRITY_REJECT",
        entity_type="gis_integrity_plan",
        entity_id=str(plan_id),
        updated_value={"ac_no": plan["ac_no"], "digest": plan["digest"]},
        reason=request.reason,
    )
    await _record_repair_history(
        s,
        plan_id=plan_id,
        ac_no=int(plan["ac_no"]),
        action="rejected",
        actor=actor,
        reason=request.reason,
        version=row["version"],
        digest_val=plan["digest"],
    )
    return public_plan(row)


async def lock_scope(s, ac_no, snapshot):
    transfer = snapshot.get("transfer")
    lock_acs = sorted({int(ac_no)} | ({int(transfer["target_ac_no"])} if transfer else set()))
    for lock_ac in lock_acs:
        if not await s.scalar(text("SELECT pg_try_advisory_xact_lock(17497,:ac)"), {"ac": lock_ac}):
            raise HTTPException(409, "A correction or GIS edit is already running for this AC")
    await s.execute(text("SET LOCAL lock_timeout='5s'"))
    await s.execute(text("SET LOCAL statement_timeout='60s'"))
    await s.execute(text("SET LOCAL row_security=off"))
    for lock_ac in lock_acs:
        await rows(s, "SELECT ac_no FROM ac WHERE ac_no=:ac FOR UPDATE", ac=lock_ac)
    source_ids = [int(x) for x in snapshot.get("canonical", {})] + [
        int(x) for x in snapshot.get("canonical_source_oids", [])
    ]
    await rows(
        s,
        "SELECT objectid FROM village_boundaries WHERE ac_no=ANY(:acs) OR objectid=ANY(:ids) ORDER BY objectid FOR UPDATE",
        acs=lock_acs,
        ids=source_ids or [-1],
    )
    for table, key in (("villages", "village_id"), ("polling_stations", "ps_id"), ("election_booths", "booth_id")):
        await rows(s, f"SELECT {key} FROM {table} WHERE ac_no=ANY(:acs) ORDER BY {key} FOR UPDATE", acs=lock_acs)
    await rows(
        s,
        "SELECT br.booth_id FROM booth_results br JOIN election_booths eb USING(booth_id) WHERE eb.ac_no=ANY(:acs) ORDER BY br.booth_id FOR UPDATE OF br",
        acs=lock_acs,
    )
    custom = await s.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM pg_trigger "
            "WHERE tgrelid=ANY(ARRAY['public.ac'::regclass,'public.village_boundaries'::regclass,"
            "'public.election_booths'::regclass,'public.village_boundary_village_links'::regclass]) "
            "AND NOT tgisinternal)"
        )
    )
    if custom:
        raise HTTPException(409, "Unreviewed source-table trigger; investigate before applying corrections")


def verify_digest(plan):
    if plan_digest(plan["ac_no"], plan["kind"], plan["issue_ids"], plan["snapshot"], plan["reason"]) != plan["digest"]:
        raise HTTPException(409, "Recoverable snapshot or plan was modified after review")


async def _record_ac_version(s, ac_snap: dict, *, change_type: str, reason: str, plan_id: UUID, actor: dict):
    next_ver = int(ac_snap["version"] or 0) + 1
    orig = ac_snap["original"]
    await s.execute(
        insert(ACV).values(
            ac_no=int(ac_snap["ac_no"]),
            version_no=next_ver,
            name=orig["name"],
            district_code=orig["district_code"],
            geojson_name=orig.get("geojson_name"),
            geojson_properties=orig.get("geojson_properties") or {},
            gis_boundary=text(f"ST_GeomFromEWKB(decode('{orig['gis_boundary']}','hex'))"),
            change_type=change_type,
            reason=reason,
            plan_id=plan_id,
            acting_root_admin_id=actor_id(actor),
            acting_username=actor.get("username"),
        )
    )


async def _apply_repair_item(
    s,
    *,
    ac_no: int,
    item: dict,
    change_type: str,
    plan_id: UUID,
    actor: dict,
    reason: str,
) -> dict:
    oid = int(item["objectid"])
    live = await fetch_village_boundary_state(s, oid)
    if not live or int(live["ac_no"]) != ac_no or live["row_fingerprint"] != item["before_state"]["row_fingerprint"]:
        raise HTTPException(409, f"Boundary #{oid} changed since preview; repair refused")
    target_ewkb = item.get("target_ewkb_hex")
    if not target_ewkb:
        raise HTTPException(409, f"Boundary #{oid} has no executable target geometry")
    base = await ensure_village_baseline_version(s, oid, plan_id=plan_id, actor=actor)
    res = await s.execute(
        text(
            "UPDATE public.village_boundaries SET gis_object = ST_GeomFromEWKB(decode(:ewkb, 'hex')) "
            "WHERE objectid = :oid AND ac_no = :ac"
        ),
        {"ewkb": target_ewkb, "oid": oid, "ac": ac_no},
    )
    if res.rowcount != 1:
        raise HTTPException(409, f"Failed to update boundary #{oid}")
    post = await fetch_village_boundary_state(s, oid)
    if (
        not post
        or not post["valid"]
        or post["empty"]
        or int(post["srid"] or 0) != 4326
        or post["geometry_fingerprint"] != item["after_geometry_fingerprint"]
    ):
        raise HTTPException(409, f"Post-repair geometry verification failed on boundary #{oid}")
    post_ver = await record_village_boundary_version(
        s,
        post,
        change_type=change_type,
        reason=reason,
        plan_id=plan_id,
        actor=actor,
        validation_outcome={
            "before_metrics": item.get("before_metrics") or {},
            "after_metrics": item.get("after_metrics") or {},
            "area_delta_m2": item.get("area_delta_m2"),
        },
        previous_metadata=geometry_metadata_from_state(base["state"]),
        updated_metadata=geometry_metadata_from_state(post),
    )
    return {
        "restore_version_no": base["baseline_version_no"],
        "applied_version_no": post_ver["version_no"],
    }


async def _apply_lgd_item(s, *, ac_no: int, item: dict, plan_id: UUID, actor: dict, reason: str) -> dict:
    oid = int(item["objectid"])
    live = await fetch_village_boundary_state(s, oid)
    if not live or int(live["ac_no"]) != ac_no or live["row_fingerprint"] != item["before_state"]["row_fingerprint"]:
        raise HTTPException(409, f"Boundary #{oid} changed since preview; LGD fix refused")
    base = await ensure_village_baseline_version(s, oid, plan_id=plan_id, actor=actor)
    res = await s.execute(
        text("UPDATE public.village_boundaries SET vil_lgd = :lgd WHERE objectid = :oid AND ac_no = :ac"),
        {"lgd": int(item["target_vil_lgd"]), "oid": oid, "ac": ac_no},
    )
    if res.rowcount != 1:
        raise HTTPException(409, f"Failed to update vil_lgd on boundary #{oid}")
    post = await fetch_village_boundary_state(s, oid)
    if not post or int(post.get("vil_lgd") or 0) != int(item["target_vil_lgd"]):
        raise HTTPException(409, f"Post-update LGD verification failed on boundary #{oid}")
    post_ver = await record_village_boundary_version(
        s,
        post,
        change_type="repair_apply",
        reason=reason,
        plan_id=plan_id,
        actor=actor,
        validation_outcome={"old_vil_lgd": item.get("old_vil_lgd"), "new_vil_lgd": int(item["target_vil_lgd"])},
        previous_metadata=geometry_metadata_from_state(base["state"]),
        updated_metadata=geometry_metadata_from_state(post),
    )
    return {
        "restore_version_no": base["baseline_version_no"],
        "applied_version_no": post_ver["version_no"],
    }


async def _apply_orphan_item(s, *, ac_no: int, item: dict, plan_id: UUID, actor: dict, reason: str) -> dict | None:
    okind = item["orphan_kind"]
    action = item["action"]
    ent_id = int(item["entity_id"])
    tvid = item.get("target_village_id")
    svid = item.get("source_village_id")

    if tvid is not None:
        v = await one(
            s,
            "SELECT md5(row_to_json(v)::text) AS fingerprint, ac_no, name FROM public.villages v WHERE village_id=:vid",
            vid=int(tvid),
        )
        expected_fp = (item.get("target_village") or {}).get("fingerprint")
        if not v or int(v["ac_no"]) != ac_no or (expected_fp and v["fingerprint"] != expected_fp):
            raise HTTPException(409, f"Target village #{tvid} changed or out of AC {ac_no} scope")

    if okind == "dangling_link":
        if action == "relink":
            res = await s.execute(
                text(
                    "UPDATE public.village_boundary_village_links l SET village_id = :tvid "
                    "FROM public.village_boundaries b "
                    "WHERE l.boundary_objectid = b.objectid AND b.ac_no = :ac "
                    "AND l.boundary_objectid = :oid AND l.village_id = :svid"
                ),
                {"tvid": int(tvid), "ac": ac_no, "oid": ent_id, "svid": int(svid)},
            )
        else:
            booths_cnt = int(
                await s.scalar(
                    text("SELECT count(*) FROM public.election_booths WHERE ac_no=:ac AND village_id=:vid"),
                    {"ac": ac_no, "vid": int(svid)},
                )
                or 0
            )
            if booths_cnt > 0:
                raise HTTPException(409, "Historical booths reference dangling village_id; removal refused")
            res = await s.execute(
                text(
                    "DELETE FROM public.village_boundary_village_links l USING public.village_boundaries b "
                    "WHERE l.boundary_objectid = b.objectid AND b.ac_no = :ac "
                    "AND l.boundary_objectid = :oid AND l.village_id = :svid"
                ),
                {"ac": ac_no, "oid": ent_id, "svid": int(svid)},
            )
        if res.rowcount != 1:
            raise HTTPException(409, "Dangling link changed concurrently; apply refused")
        return None

    if okind == "missing_village_row":
        live = await fetch_village_boundary_state(s, ent_id)
        if not live or int(live["ac_no"]) != ac_no or live["row_fingerprint"] != item["before_state"]["row_fingerprint"]:
            raise HTTPException(409, f"Boundary #{ent_id} changed concurrently")
        if action == "clear":
            old_vid = item["before_state"].get("village_id")
            booths_cnt = int(
                await s.scalar(
                    text("SELECT count(*) FROM public.election_booths WHERE ac_no=:ac AND village_id=:vid"),
                    {"ac": ac_no, "vid": int(old_vid or -1)},
                )
                or 0
            )
            if booths_cnt > 0:
                raise HTTPException(409, "Historical booths depend on village_id; clear refused")
        base = await ensure_village_baseline_version(s, ent_id, plan_id=plan_id, actor=actor)
        new_vid = int(tvid) if action == "relink" else None
        res = await s.execute(
            text("UPDATE public.village_boundaries SET village_id = :tvid WHERE objectid = :oid AND ac_no = :ac"),
            {"tvid": new_vid, "oid": ent_id, "ac": ac_no},
        )
        if res.rowcount != 1:
            raise HTTPException(409, f"Failed to update village_id on boundary #{ent_id}")
        post = await fetch_village_boundary_state(s, ent_id)
        post_ver = await record_village_boundary_version(
            s,
            post,
            change_type="repair_apply",
            reason=reason,
            plan_id=plan_id,
            actor=actor,
            validation_outcome={"orphan_kind": okind, "action": action, "new_village_id": new_vid},
            previous_metadata=geometry_metadata_from_state(base["state"]),
            updated_metadata=geometry_metadata_from_state(post),
        )
        return {
            "objectid": ent_id,
            "restore_version_no": base["baseline_version_no"],
            "applied_version_no": post_ver["version_no"],
        }

    if okind == "booth_village_link":
        old_vid = (item.get("old_booth") or {}).get("village_id")
        res = await s.execute(
            text(
                "UPDATE public.election_booths SET village_id = :tvid "
                "WHERE booth_id = :bid AND ac_no = :ac "
                "AND village_id IS NOT DISTINCT FROM CAST(:old AS bigint)"
            ),
            {"tvid": int(tvid), "bid": ent_id, "ac": ac_no, "old": old_vid},
        )
        if res.rowcount != 1:
            raise HTTPException(409, f"Election booth #{ent_id} changed concurrently")
        return None

    if okind == "boundary_village_link":
        vname = (item.get("target_village") or {}).get("name") or ""
        res = await s.execute(
            text(
                "INSERT INTO public.village_boundary_village_links(boundary_objectid, village_id, source_csv_labels, source_election_years, match_method) "
                "SELECT objectid, :tvid, ARRAY[:vname]::text[], ARRAY[]::integer[], 'gis_integrity_manual_review' "
                "FROM public.village_boundaries WHERE objectid = :oid AND ac_no = :ac"
            ),
            {"tvid": int(tvid), "vname": vname, "oid": ent_id, "ac": ac_no},
        )
        if res.rowcount != 1:
            raise HTTPException(409, f"Boundary #{ent_id} missing or already linked")
        return None

    raise HTTPException(409, f"Unsupported orphan_kind '{okind}'")


async def _rollback_orphan_item(
    s,
    *,
    ac_no: int,
    item: dict,
    plan_id: UUID,
    actor: dict,
    reason: str,
    village_versions: dict,
    allow_conflict_res: bool,
    conflict_note: str | None,
) -> None:
    okind = item["orphan_kind"]
    action = item["action"]
    ent_id = int(item["entity_id"])
    tvid = item.get("target_village_id")
    svid = item.get("source_village_id")

    if okind == "dangling_link":
        if action == "relink":
            res = await s.execute(
                text(
                    "UPDATE public.village_boundary_village_links l SET village_id = :svid "
                    "FROM public.village_boundaries b "
                    "WHERE l.boundary_objectid = b.objectid AND b.ac_no = :ac "
                    "AND l.boundary_objectid = :oid AND l.village_id = :tvid"
                ),
                {"svid": int(svid), "ac": ac_no, "oid": ent_id, "tvid": int(tvid)},
            )
            if res.rowcount != 1:
                raise HTTPException(409, "Relinked boundary link changed concurrently; rollback refused")
        else:
            old_l = item.get("old_link")
            if not old_l:
                raise HTTPException(409, "Original link snapshot missing; rollback refused")
            await s.execute(
                text(
                    "INSERT INTO public.village_boundary_village_links"
                    "(boundary_objectid, village_id, source_csv_labels, source_election_years, match_method, created_at) "
                    "VALUES (:oid, :vid, :labels, :years, :mm, COALESCE(:cat, now())) "
                    "ON CONFLICT (boundary_objectid, village_id) DO NOTHING"
                ),
                {
                    "oid": int(old_l["boundary_objectid"]),
                    "vid": int(old_l["village_id"]),
                    "labels": old_l["source_csv_labels"],
                    "years": old_l["source_election_years"],
                    "mm": old_l["match_method"],
                    "cat": datetime.fromisoformat(old_l["created_at"]) if isinstance(old_l.get("created_at"), str) else old_l.get("created_at"),
                },
            )
        return

    if okind == "missing_village_row":
        vinfo = village_versions.get(str(ent_id))
        if not vinfo:
            raise HTTPException(409, f"Missing version metadata for boundary #{ent_id}; rollback refused")
        await rollback_village_boundary_to_version(
            s,
            ent_id,
            restore_version_no=int(vinfo["restore_version_no"]),
            expected_applied_version_no=int(vinfo["applied_version_no"]),
            plan_id=plan_id,
            actor=actor,
            reason=reason,
            allow_conflict_resolution=allow_conflict_res,
            conflict_resolution_note=conflict_note,
        )
        return

    if okind == "booth_village_link":
        old_vid = (item.get("old_booth") or {}).get("village_id")
        res = await s.execute(
            text(
                "UPDATE public.election_booths SET village_id = CAST(:old AS bigint) "
                "WHERE booth_id = :bid AND ac_no = :ac AND village_id = :tvid"
            ),
            {"old": old_vid, "bid": ent_id, "ac": ac_no, "tvid": int(tvid)},
        )
        if res.rowcount != 1:
            raise HTTPException(409, f"Booth #{ent_id} assignment changed concurrently; rollback refused")
        return

    if okind == "boundary_village_link":
        res = await s.execute(
            text(
                "DELETE FROM public.village_boundary_village_links l USING public.village_boundaries b "
                "WHERE l.boundary_objectid = b.objectid AND b.ac_no = :ac "
                "AND l.boundary_objectid = :oid AND l.village_id = :tvid AND l.match_method = 'gis_integrity_manual_review'"
            ),
            {"ac": ac_no, "oid": ent_id, "tvid": int(tvid)},
        )
        if res.rowcount != 1:
            raise HTTPException(409, f"Inserted boundary link #{ent_id} changed concurrently; rollback refused")
        return


async def _execute_new_kind(s, *, plan: dict, ac_no: int, kind: str, snap: dict, plan_id: UUID, actor: dict, request) -> dict:
    village_versions: dict[str, dict] = {}
    if kind in ("geometry_repair", "srid_normalization", "village_boundary_replace"):
        change_type = kind if kind in ("geometry_repair", "srid_normalization") else "repair_apply"
        for item in snap.get("repair_items", []):
            vinfo = await _apply_repair_item(
                s, ac_no=ac_no, item=item, change_type=change_type, plan_id=plan_id, actor=actor, reason=request.reason
            )
            village_versions[str(item["objectid"])] = vinfo
    elif kind == "lgd_association_fix":
        for item in snap.get("lgd_items", []):
            vinfo = await _apply_lgd_item(s, ac_no=ac_no, item=item, plan_id=plan_id, actor=actor, reason=request.reason)
            village_versions[str(item["objectid"])] = vinfo
    elif kind == "orphan_relationship_fix":
        vinfo = await _apply_orphan_item(
            s, ac_no=ac_no, item=snap["orphan_item"], plan_id=plan_id, actor=actor, reason=request.reason
        )
        if vinfo:
            village_versions[str(vinfo["objectid"])] = {
                "restore_version_no": vinfo["restore_version_no"],
                "applied_version_no": vinfo["applied_version_no"],
            }
    elif kind == "typed_batch_correction":
        for bi in snap.get("batch_items", []):
            sk = bi["sub_kind"]
            if sk in ("geometry_repair", "srid_normalization", "village_boundary_replace"):
                ct = sk if sk in ("geometry_repair", "srid_normalization") else "repair_apply"
                vinfo = await _apply_repair_item(
                    s, ac_no=ac_no, item=bi, change_type=ct, plan_id=plan_id, actor=actor, reason=request.reason
                )
                village_versions[str(bi["objectid"])] = vinfo
            elif sk == "lgd_association_fix":
                vinfo = await _apply_lgd_item(s, ac_no=ac_no, item=bi, plan_id=plan_id, actor=actor, reason=request.reason)
                village_versions[str(bi["objectid"])] = vinfo
            elif sk == "orphan_relationship_fix":
                vinfo = await _apply_orphan_item(
                    s, ac_no=ac_no, item=bi, plan_id=plan_id, actor=actor, reason=request.reason
                )
                if vinfo:
                    village_versions[str(vinfo["objectid"])] = {
                        "restore_version_no": vinfo["restore_version_no"],
                        "applied_version_no": vinfo["applied_version_no"],
                    }
            elif sk == "duplicate_cleanup":
                cand_oid = int(bi["objectid"])
                canon_oid = int(bi["canonical_oid"])
                cur_map = await boundary_batch(s, [cand_oid, canon_oid])
                cur_b = cur_map.get(cand_oid)
                cur_c = cur_map.get(canon_oid)
                exp_b = bi["before_row"]
                exp_c = bi["canonical_row"]
                if (
                    not cur_b
                    or not cur_c
                    or cur_b["fingerprint"] != exp_b["fingerprint"]
                    or cur_c["fingerprint"] != exp_c["fingerprint"]
                ):
                    raise HTTPException(409, f"Batch duplicate #{cand_oid} or canonical #{canon_oid} changed concurrently")
                deps_now = await dependencies(s, [cand_oid])
                if deps_now.get(cand_oid):
                    raise HTTPException(409, f"Dependencies block batch duplicate retirement of #{cand_oid}")
                deleted = await s.execute(
                    text("DELETE FROM public.village_boundaries WHERE ac_no=:ac AND objectid=:oid"),
                    {"ac": ac_no, "oid": cand_oid},
                )
                if deleted.rowcount != 1:
                    raise HTTPException(409, f"Failed to retire duplicate boundary #{cand_oid}")
            else:
                raise HTTPException(409, f"Unsupported batch sub_kind '{sk}'")
    return {"village_versions": village_versions}


async def _rollback_new_kind(
    s,
    *,
    plan: dict,
    ac_no: int,
    kind: str,
    snap: dict,
    plan_id: UUID,
    actor: dict,
    request,
    allow_conflict_res: bool,
    conflict_note: str | None,
) -> None:
    village_versions = (plan.get("validation") or {}).get("village_versions") or {}
    if kind in ("geometry_repair", "srid_normalization", "village_boundary_replace", "lgd_association_fix"):
        for oid_str, vinfo in village_versions.items():
            await rollback_village_boundary_to_version(
                s,
                int(oid_str),
                restore_version_no=int(vinfo["restore_version_no"]),
                expected_applied_version_no=int(vinfo["applied_version_no"]),
                plan_id=plan_id,
                actor=actor,
                reason=request.reason,
                allow_conflict_resolution=allow_conflict_res,
                conflict_resolution_note=conflict_note,
            )
    elif kind == "orphan_relationship_fix":
        await _rollback_orphan_item(
            s,
            ac_no=ac_no,
            item=snap["orphan_item"],
            plan_id=plan_id,
            actor=actor,
            reason=request.reason,
            village_versions=village_versions,
            allow_conflict_res=allow_conflict_res,
            conflict_note=conflict_note,
        )
    elif kind == "typed_batch_correction":
        for bi in reversed(snap.get("batch_items", [])):
            sk = bi["sub_kind"]
            if sk in ("geometry_repair", "srid_normalization", "village_boundary_replace", "lgd_association_fix"):
                oid_str = str(bi["objectid"])
                vinfo = village_versions.get(oid_str)
                if not vinfo:
                    raise HTTPException(409, f"Missing version metadata for batch boundary #{oid_str}")
                await rollback_village_boundary_to_version(
                    s,
                    int(oid_str),
                    restore_version_no=int(vinfo["restore_version_no"]),
                    expected_applied_version_no=int(vinfo["applied_version_no"]),
                    plan_id=plan_id,
                    actor=actor,
                    reason=request.reason,
                    allow_conflict_resolution=allow_conflict_res,
                    conflict_resolution_note=conflict_note,
                )
            elif sk == "orphan_relationship_fix":
                await _rollback_orphan_item(
                    s,
                    ac_no=ac_no,
                    item=bi,
                    plan_id=plan_id,
                    actor=actor,
                    reason=request.reason,
                    village_versions=village_versions,
                    allow_conflict_res=allow_conflict_res,
                    conflict_note=conflict_note,
                )
            elif sk == "duplicate_cleanup":
                orig_row = bi["before_row"]["original"]
                oid = int(orig_row["objectid"])
                if await one(s, "SELECT 1 FROM public.village_boundaries WHERE objectid=:oid", oid=oid):
                    raise HTTPException(409, f"Rollback object ID collision on #{oid}; nothing overwritten")
                await s.execute(
                    text(
                        "INSERT INTO public.village_boundaries "
                        "SELECT * FROM jsonb_populate_recordset(NULL::public.village_boundaries, CAST(:records AS jsonb))"
                    ),
                    {"records": json.dumps([orig_row])},
                )


async def execute(s, actor, plan_id, request, rollback=False):
    plan = await scoped_plan(s, plan_id, request.ac_no, lock=True)
    if (not rollback and plan["status"] == "applied") or (rollback and plan["status"] == "rolled_back"):
        return {**public_plan(plan), "idempotent": True}
    if plan["version"] != request.expected_version or plan["status"] != ("applied" if rollback else "approved"):
        raise HTTPException(409, "Plan is stale or has not been explicitly approved")
    if not rollback and (plan["kind"] in NEW_PLAN_KINDS_SET or plan.get("eligibility") is not None):
        assert_executable_eligibility(plan.get("eligibility"), context=f"Plan {plan_id}")
        prop_elig = (plan.get("proposal") or {}).get("eligibility")
        if prop_elig is not None:
            assert_executable_eligibility(prop_elig, context=f"Plan {plan_id} proposal")
    if rollback and request.confirmation != f"ROLLBACK AC {plan['ac_no']}":
        raise HTTPException(422, "Type the exact rollback AC phrase")
    if not rollback and (plan["approved_at"] is None or utcnow() - plan["approved_at"] > timedelta(minutes=15)):
        raise HTTPException(409, "Approval expired; create and review a fresh preview")
    verify_digest(plan)
    snap, kind, ac_no = plan["snapshot"], plan["kind"], plan["ac_no"]
    await lock_scope(s, ac_no, snap)
    allow_conflict_res = bool(
        getattr(request, "allow_version_conflict_resolution", False)
        or getattr(request, "allow_conflict_resolution", False)
    )
    conflict_note = getattr(request, "conflict_resolution_note", None) or (
        request.reason if allow_conflict_res else None
    )
    current = await baseline(s, ac_no)
    expected = plan["validation"]["after"] if rollback else snap["before"]
    if not (rollback and kind in NEW_PLAN_KINDS_SET and allow_conflict_res):
        if current != expected:
            raise HTTPException(409, "AC source/election data changed since the reviewed state; correction refused")
    elif current["elections"] != snap["before"]["elections"]:
        raise HTTPException(409, "Historical elections changed since reviewed state; rollback refused")

    transfer = snap.get("transfer")
    if transfer:
        target_ac = int(transfer["target_ac_no"])
        cur_target_base = await baseline(s, target_ac)
        exp_target_base = plan["validation"]["target_after"] if rollback else transfer["target_baseline_before"]
        if cur_target_base != exp_target_base:
            raise HTTPException(409, f"Target AC {target_ac} data changed since the reviewed state; correction refused")

    ids = snap["entity_ids"]
    village_id = snap.get("village", {}).get("village_id")

    if kind == "duplicate_cleanup":
        current_rows = await boundary_batch(s, ids + [int(x) for x in snap["canonical"]])
        for expected_source in snap["canonical"].values():
            source = current_rows.get(expected_source["objectid"])
            if not source or source["fingerprint"] != expected_source["fingerprint"] or source["version"] != expected_source["version"]:
                raise HTTPException(409, "Canonical source polygon changed; correction refused")
        if rollback:
            if await one(s, "SELECT 1 FROM village_boundaries WHERE objectid=ANY(:ids) LIMIT 1", ids=ids):
                raise HTTPException(409, "Rollback object ID collision; nothing overwritten")
            if any(b["original"]["ac_no"] != ac_no for b in snap["rows"]):
                raise HTTPException(409, "Snapshot contains an out-of-scope row")
            await s.execute(
                text(
                    "INSERT INTO public.village_boundaries SELECT * FROM jsonb_populate_recordset(NULL::public.village_boundaries,CAST(:records AS jsonb))"
                ),
                {"records": json.dumps([b["original"] for b in snap["rows"]])},
            )
            restored = await boundary_batch(s, ids)
            if any(restored[b["objectid"]]["fingerprint"] != b["fingerprint"] for b in snap["rows"]):
                raise HTTPException(409, "Restored row differs from recoverable snapshot")
        else:
            open_issues = await rows(
                s,
                "SELECT issue_id FROM gis_integrity_issues WHERE audit_id=:audit AND issue_id=ANY(:ids) AND eligible=true AND status='open'",
                audit=plan["audit_id"],
                ids=[UUID(x) for x in plan["issue_ids"]],
            )
            if len(open_issues) != len(plan["issue_ids"]):
                raise HTTPException(409, "Issue review or eligibility changed after preview; create a fresh plan")
            deps = await dependencies(s, ids)
            source_ids = [int(b["original"]["source_properties"]["polygon_object_id"]) for b in snap["rows"]]
            equal_ids = await equal_pairs(s, ids, source_ids)
            for b in snap["rows"]:
                c = snap["canonical"][str(b["original"]["source_properties"]["polygon_object_id"])]
                evidence = dict(
                    fingerprint=b["fingerprint"],
                    version=b["version"],
                    canonical_fingerprint=c["fingerprint"],
                    canonical_version=c["version"],
                )
                await verify_redundant(s, current_rows.get(b["objectid"]), current_rows.get(c["objectid"]), evidence, ac_no, deps, b["objectid"] in equal_ids)
            deleted = await s.execute(text("DELETE FROM village_boundaries WHERE ac_no=:ac AND objectid=ANY(:ids)"), {"ac": ac_no, "ids": ids})
            if deleted.rowcount != len(ids):
                raise HTTPException(409, "Affected row count changed")

    elif kind == "orphan_blank_boundary_retire":
        deleted_oids = snap.get("deleted_objectids", [])
        orphan_items = snap.get("orphan_blank_items", [])
        if rollback:
            restore_rows = [bi["row"]["original"] for bi in orphan_items]
            if restore_rows:
                restore_oids = [int(r["objectid"]) for r in restore_rows]
                if await one(s, "SELECT 1 FROM village_boundaries WHERE objectid=ANY(:ids) LIMIT 1", ids=restore_oids):
                    raise HTTPException(409, "Rollback object ID collision; nothing overwritten")
                await s.execute(
                    text(
                        "INSERT INTO public.village_boundaries SELECT * FROM jsonb_populate_recordset(NULL::public.village_boundaries,CAST(:records AS jsonb))"
                    ),
                    {"records": json.dumps(restore_rows)},
                )
            for bi in orphan_items:
                for old_l in bi.get("old_links", []):
                    await s.execute(
                        text(
                            "INSERT INTO public.village_boundary_village_links(boundary_objectid, village_id, source_csv_labels, source_election_years, match_method, created_at) "
                            "VALUES (:oid, :vid, :labels, :years, :mm, COALESCE(:cat, now())) ON CONFLICT (boundary_objectid, village_id) DO NOTHING"
                        ),
                        {
                            "oid": int(old_l["boundary_objectid"]),
                            "vid": int(old_l["village_id"]),
                            "labels": old_l["source_csv_labels"],
                            "years": old_l["source_election_years"],
                            "mm": old_l["match_method"],
                            "cat": datetime.fromisoformat(old_l["created_at"]) if isinstance(old_l.get("created_at"), str) else old_l.get("created_at"),
                        },
                    )
        else:
            open_issues = await rows(
                s,
                "SELECT issue_id FROM gis_integrity_issues WHERE audit_id=:audit AND issue_id=ANY(:ids) AND eligible=false AND status='open'",
                audit=plan["audit_id"],
                ids=[UUID(x) for x in plan["issue_ids"]],
            )
            if len(open_issues) != len(plan["issue_ids"]):
                raise HTTPException(409, "Issue review or eligibility changed after preview; create a fresh plan")
            await _verify_orphan_blank_retire_issues(
                s,
                ac_no,
                [
                    {
                        "entity_id": int(bi["row"]["objectid"]),
                        "details": {"fingerprint": bi["row"]["fingerprint"]},
                    }
                    for bi in orphan_items
                ],
            )
            for bi in orphan_items:
                oid = int(bi["row"]["objectid"])
                await s.execute(text("DELETE FROM public.village_boundary_village_links WHERE boundary_objectid=:oid"), {"oid": oid})
            if deleted_oids:
                deps_now = await dependencies(s, deleted_oids)
                if any(deps_now.values()):
                    raise HTTPException(409, "New dependencies detected on blank boundary rows; aborted")
                deleted = await s.execute(
                    text("DELETE FROM public.village_boundaries WHERE ac_no=:ac AND objectid=ANY(:ids)"),
                    {"ac": ac_no, "ids": deleted_oids},
                )
                if deleted.rowcount != len(deleted_oids):
                    raise HTTPException(409, "Affected boundary row count changed")

    elif kind in ("boundary_village_link", "booth_village_link"):
        village = await one(s, "SELECT md5(row_to_json(v)::text) fingerprint,ac_no FROM villages v WHERE village_id=:id", id=village_id)
        if not village or village["ac_no"] != ac_no or village["fingerprint"] != snap["village"]["fingerprint"]:
            raise HTTPException(409, "Reviewed village identity changed")
        if kind == "boundary_village_link":
            if rollback:
                changed = await s.execute(
                    text(
                        "DELETE FROM village_boundary_village_links l USING village_boundaries b "
                        "WHERE l.boundary_objectid=b.objectid AND b.ac_no=:ac AND l.boundary_objectid=:id "
                        "AND l.village_id=:v AND l.match_method='gis_integrity_manual_review'"
                    ),
                    {"ac": ac_no, "id": ids[0], "v": village_id},
                )
            else:
                changed = await s.execute(
                    text(
                        "INSERT INTO village_boundary_village_links(boundary_objectid,village_id,source_csv_labels,source_election_years,match_method) "
                        "SELECT objectid,:v,ARRAY[:name]::text[],ARRAY[]::integer[],'gis_integrity_manual_review' "
                        "FROM village_boundaries WHERE objectid=:id AND ac_no=:ac"
                    ),
                    {"v": village_id, "name": snap["village"]["name"], "id": ids[0], "ac": ac_no},
                )
        else:
            changed = await s.execute(
                text(
                    "UPDATE election_booths SET village_id=:new WHERE booth_id=:id AND ac_no=:ac "
                    "AND village_id IS NOT DISTINCT FROM CAST(:old AS bigint)"
                ),
                {"new": None if rollback else village_id, "old": village_id if rollback else None, "id": ids[0], "ac": ac_no},
            )
        if changed.rowcount != 1:
            raise HTTPException(409, "Manual relationship changed; no overwrite permitted")

    elif kind in NEW_PLAN_KINDS_SET:
        new_kind_exec_meta: dict = {}
        if rollback:
            await _rollback_new_kind(
                s,
                plan=plan,
                ac_no=ac_no,
                kind=kind,
                snap=snap,
                plan_id=plan_id,
                actor=actor,
                request=request,
                allow_conflict_res=allow_conflict_res,
                conflict_note=conflict_note,
            )
        else:
            open_issues = await rows(
                s,
                "SELECT issue_id FROM gis_integrity_issues WHERE audit_id=:audit AND issue_id=ANY(:ids) AND status='open'",
                audit=plan["audit_id"],
                ids=[UUID(x) for x in plan["issue_ids"]],
            )
            if len(open_issues) != len(plan["issue_ids"]):
                raise HTTPException(409, "Issue status changed after preview; create a fresh plan")
            new_kind_exec_meta = await _execute_new_kind(
                s, plan=plan, ac_no=ac_no, kind=kind, snap=snap, plan_id=plan_id, actor=actor, request=request
            )

    else:
        # ac_boundary_transfer / blank_name_repair / district_assignment_fix / composite_ac_repair
        deleted_oids = snap.get("deleted_objectids", [])
        blank_items = snap.get("blank_items", [])
        dist_fixes = snap.get("district_fixes", [])
        dup_rows = snap.get("rows", [])

        if rollback:
            # 1. Restore deleted village_boundaries rows (if any)
            restore_rows = []
            if transfer and transfer.get("transfer_rows") and any(r["objectid"] in deleted_oids for r in transfer["transfer_rows"]):
                restore_rows.extend([r["original"] for r in transfer["transfer_rows"] if r["objectid"] in deleted_oids])
            restore_rows.extend([bi["row"]["original"] for bi in blank_items])
            restore_rows.extend([r["original"] for r in dup_rows])
            if restore_rows:
                restore_oids = [int(r["objectid"]) for r in restore_rows]
                if await one(s, "SELECT 1 FROM village_boundaries WHERE objectid=ANY(:ids) LIMIT 1", ids=restore_oids):
                    raise HTTPException(409, "Rollback object ID collision; nothing overwritten")
                await s.execute(
                    text("INSERT INTO public.village_boundaries SELECT * FROM jsonb_populate_recordset(NULL::public.village_boundaries,CAST(:records AS jsonb))"),
                    {"records": json.dumps(restore_rows)},
                )
            # 2. Undo migrated links and restore original links on blank-name boundaries
            for bi in blank_items:
                tid = int(bi["target"]["objectid"])
                for ins in bi["links_to_insert"]:
                    await s.execute(
                        text("DELETE FROM public.village_boundary_village_links WHERE boundary_objectid=:tid AND village_id=:vid"),
                        {"tid": tid, "vid": int(ins["village_id"])},
                    )
                for old_l in bi["old_links"]:
                    await s.execute(
                        text(
                            "INSERT INTO public.village_boundary_village_links(boundary_objectid, village_id, source_csv_labels, source_election_years, match_method, created_at) "
                            "VALUES (:oid, :vid, :labels, :years, :mm, COALESCE(:cat, now())) ON CONFLICT (boundary_objectid, village_id) DO NOTHING"
                        ),
                        {
                            "oid": int(old_l["boundary_objectid"]),
                            "vid": int(old_l["village_id"]),
                            "labels": old_l["source_csv_labels"],
                            "years": old_l["source_election_years"],
                            "mm": old_l["match_method"],
                            "cat": datetime.fromisoformat(old_l["created_at"]) if isinstance(old_l.get("created_at"), str) else old_l.get("created_at"),
                        },
                    )
            # 3. Restore district codes (if any)
            for df in dist_fixes:
                orig_b = df["row"]["original"]
                await s.execute(
                    text("UPDATE public.village_boundaries SET district_code=:d WHERE objectid=:oid AND ac_no=:ac"),
                    {"d": int(orig_b["district_code"]), "oid": int(orig_b["objectid"]), "ac": ac_no},
                )
            # 4. Restore AC boundaries (if transfer)
            if transfer:
                for ac_key in ("ac_before", "target_before"):
                    ac_snap = transfer[ac_key]
                    cur_snap = await ac_snapshot(s, int(ac_snap["ac_no"]))
                    await _record_ac_version(s, cur_snap, change_type="repair_rollback", reason=request.reason, plan_id=plan_id, actor=actor)
                    await s.execute(
                        text("UPDATE public.ac SET gis_boundary = ST_GeomFromEWKB(decode(:ewkb, 'hex')) WHERE ac_no=:ac"),
                        {"ewkb": ac_snap["original"]["gis_boundary"], "ac": int(ac_snap["ac_no"])},
                    )
        else:
            open_issues = await rows(
                s,
                "SELECT issue_id FROM gis_integrity_issues WHERE audit_id=:audit AND issue_id=ANY(:ids) AND eligible=true AND status='open'",
                audit=plan["audit_id"],
                ids=[UUID(x) for x in plan["issue_ids"]],
            )
            if len(open_issues) != len(plan["issue_ids"]):
                raise HTTPException(409, "Issue review or eligibility changed after preview; create a fresh plan")

            # 1. Verify canonical rows unchanged
            cur_canon = await boundary_batch(s, [int(x) for x in snap.get("canonical", {})])
            for cid_str, expected_c in snap.get("canonical", {}).items():
                cur_c = cur_canon.get(int(cid_str))
                if not cur_c or cur_c["fingerprint"] != expected_c["fingerprint"] or cur_c["version"] != expected_c["version"]:
                    raise HTTPException(409, "Canonical boundary changed since preview; correction refused")

            # 2. Apply AC boundary transfer if present
            if transfer:
                target_ac = int(transfer["target_ac_no"])
                cur_ac = await ac_snapshot(s, ac_no)
                cur_target = await ac_snapshot(s, target_ac)
                if cur_ac["fingerprint"] != transfer["ac_before"]["fingerprint"] or cur_target["fingerprint"] != transfer["target_before"]["fingerprint"]:
                    raise HTTPException(409, "Source or target AC geometry changed since preview; correction refused")
                await _record_ac_version(s, cur_ac, change_type="baseline", reason="Pre-repair snapshot", plan_id=plan_id, actor=actor)
                await _record_ac_version(s, cur_target, change_type="baseline", reason="Pre-repair snapshot", plan_id=plan_id, actor=actor)
                await s.execute(
                    text("UPDATE public.ac SET gis_boundary = ST_GeomFromEWKB(decode(:ewkb, 'hex')) WHERE ac_no=:ac"),
                    {"ewkb": transfer["geoms"]["ac_after_ewkb"], "ac": ac_no},
                )
                await s.execute(
                    text("UPDATE public.ac SET gis_boundary = ST_GeomFromEWKB(decode(:ewkb, 'hex')) WHERE ac_no=:ac"),
                    {"ewkb": transfer["geoms"]["target_after_ewkb"], "ac": target_ac},
                )
                post_ac = await ac_snapshot(s, ac_no)
                post_target = await ac_snapshot(s, target_ac)
                await _record_ac_version(s, post_ac, change_type="repair_apply", reason=request.reason, plan_id=plan_id, actor=actor)
                await _record_ac_version(s, post_target, change_type="repair_apply", reason=request.reason, plan_id=plan_id, actor=actor)

                # Verify no new neighbor overlaps were introduced
                ov_after = await _neighbor_overlap_map(s, ac_no)
                for n_ac, km2 in ov_after.items():
                    if n_ac != target_ac and km2 > transfer["neighbor_overlaps_before"].get(n_ac, 0.0) + 0.01:
                        raise HTTPException(409, f"Repair introduced overlap ({km2} km²) with neighboring AC {n_ac}; aborted")
                t_ov_after = await _neighbor_overlap_map(s, target_ac)
                for n_ac, km2 in t_ov_after.items():
                    if n_ac != ac_no and km2 > transfer["target_neighbor_overlaps_before"].get(n_ac, 0.0) + 0.01:
                        raise HTTPException(409, f"Repair introduced overlap ({km2} km²) between target AC {target_ac} and AC {n_ac}; aborted")

            # 3. Migrate links on blank-name items before deleting blank rows
            for bi in blank_items:
                tid = int(bi["target"]["objectid"])
                oid = int(bi["row"]["objectid"])
                for ins in bi["links_to_insert"]:
                    await s.execute(
                        text(
                            "INSERT INTO public.village_boundary_village_links(boundary_objectid, village_id, source_csv_labels, source_election_years, match_method) "
                            "VALUES (:tid, :vid, :labels, :years, :mm) ON CONFLICT (boundary_objectid, village_id) DO NOTHING"
                        ),
                        {
                            "tid": tid,
                            "vid": int(ins["village_id"]),
                            "labels": ins["source_csv_labels"],
                            "years": ins["source_election_years"],
                            "mm": ins["match_method"] or "gis_integrity_blank_migration",
                        },
                    )
                await s.execute(text("DELETE FROM public.village_boundary_village_links WHERE boundary_objectid=:oid"), {"oid": oid})

            # 4. Delete retired/duplicate/blank boundaries
            if deleted_oids:
                deps_now = await dependencies(s, deleted_oids)
                if any(deps_now.values()):
                    raise HTTPException(409, "New dependencies detected on target boundary rows; aborted")
                deleted = await s.execute(
                    text("DELETE FROM public.village_boundaries WHERE ac_no=:ac AND objectid=ANY(:ids)"),
                    {"ac": ac_no, "ids": deleted_oids},
                )
                if deleted.rowcount != len(deleted_oids):
                    raise HTTPException(409, "Affected boundary row count changed")

            # 5. Apply district assignment fixes (if any)
            for df in dist_fixes:
                b_oid = int(df["row"]["objectid"])
                await s.execute(
                    text("UPDATE public.village_boundaries SET district_code=:d WHERE objectid=:oid AND ac_no=:ac"),
                    {"d": int(df["target_district_code"]), "oid": b_oid, "ac": ac_no},
                )

    after = await baseline(s, ac_no)
    target_after = await baseline(s, int(transfer["target_ac_no"])) if transfer else None
    if rollback:
        if kind in NEW_PLAN_KINDS_SET:
            if allow_conflict_res:
                valid = after["elections"] == snap["before"]["elections"]
            else:
                valid = all(
                    after[k] == snap["before"][k]
                    for k in snap["before"]
                    if k != "versions"
                )
        else:
            valid = after == snap["before"] and (not transfer or target_after == transfer["target_baseline_before"])
    else:
        if kind in NEW_PLAN_KINDS_SET:
            b_ids = snap.get("boundary_ids") if kind == "typed_batch_correction" else (
                [int(snap["orphan_item"]["entity_id"])]
                if kind == "orphan_relationship_fix" and snap["orphan_item"]["orphan_kind"] == "missing_village_row"
                else ([] if kind == "orphan_relationship_fix" else ids)
            )
            eb_ids = snap.get("booth_ids") if kind == "typed_batch_correction" else (
                [int(snap["orphan_item"]["entity_id"])]
                if kind == "orphan_relationship_fix" and snap["orphan_item"]["orphan_kind"] == "booth_village_link"
                else []
            )
            lp = [tuple(p) for p in snap.get("link_pairs", [])] if kind == "typed_batch_correction" else (
                [
                    p
                    for p in (
                        (int(snap["orphan_item"]["entity_id"]), int(snap["orphan_item"]["source_village_id"]))
                        if kind == "orphan_relationship_fix"
                        and snap["orphan_item"]["orphan_kind"] == "dangling_link"
                        and snap["orphan_item"].get("source_village_id") is not None
                        else None,
                        (int(snap["orphan_item"]["entity_id"]), int(snap["orphan_item"]["target_village_id"]))
                        if kind == "orphan_relationship_fix"
                        and snap["orphan_item"]["orphan_kind"] in ("dangling_link", "boundary_village_link")
                        and snap["orphan_item"].get("target_village_id") is not None
                        else None,
                    )
                    if p is not None
                ]
                if kind == "orphan_relationship_fix"
                else []
            )
            valid = _preserved_for_kind(snap["before"], after, kind) and (
                await _retained_new_kind(s, ac_no, boundary_ids=b_ids, booth_ids=eb_ids, link_pairs=lp) == snap["retained"]
            )
        else:
            del_ids = (
                snap.get("deleted_objectids", ids)
                if kind in (
                    "blank_name_repair",
                    "orphan_blank_boundary_retire",
                    "composite_ac_repair",
                    "ac_boundary_transfer",
                    "district_assignment_fix",
                )
                else ids
            )
            valid = preserved(snap["before"], after, kind) and await retained(s, ac_no, kind, del_ids, village_id) == snap["retained"]
            if transfer:
                valid = valid and all(
                    transfer["target_baseline_before"][k] == target_after[k]
                    for k in transfer["target_baseline_before"]
                    if k != "ac"
                )
    if not valid:
        raise HTTPException(409, "Post-correction preservation checks failed; transaction rolled back")

    elections_ok = after["elections"] == snap["before"]["elections"]
    if transfer and target_after:
        elections_ok = elections_ok and (target_after["elections"] == transfer["target_baseline_before"]["elections"])

    report = {
        **plan["validation"],
        **({"village_versions": new_kind_exec_meta["village_versions"]} if kind in NEW_PLAN_KINDS_SET and not rollback and new_kind_exec_meta.get("village_versions") else {}),
        "after": plan["validation"].get("after", after),
        **({"target_after": plan["validation"].get("target_after", target_after)} if transfer else {}),
        "historical_results_unchanged": elections_ok,
        "protected_rows_unchanged": True,
        "rollback_validated": rollback,
        "checked_at": utcnow().isoformat(),
    }
    updated_impact = {
        **(plan.get("impact") or {}),
        "election_totals_preserved": elections_ok,
        "topology_ok": valid,
    }
    row = (
        await s.execute(
            update(P)
            .where(P.c.plan_id == plan_id)
            .values(
                status="rolled_back" if rollback else "applied",
                version=plan["version"] + 1,
                validation=report,
                impact=updated_impact,
                **({"rolled_back_at": utcnow()} if rollback else {"applied_at": utcnow()}),
            )
            .returning(P)
        )
    ).mappings().one()
    await s.execute(
        update(I)
        .where(I.c.audit_id == plan["audit_id"], I.c.issue_id.in_([UUID(x) for x in snap["resolved_issue_ids"]]))
        .values(status="open" if rollback else "resolved")
    )
    await record_admin_audit(
        s,
        acting_root_admin=actor,
        action="GIS_INTEGRITY_ROLLBACK" if rollback else "GIS_INTEGRITY_APPLY",
        entity_type="gis_integrity_plan",
        entity_id=str(plan_id),
        updated_value={"ac_no": ac_no, "kind": kind, "affected": plan["preview"]["affected_records"], "validated": True},
        reason=request.reason,
    )
    await _record_repair_history(
        s,
        plan_id=plan_id,
        ac_no=ac_no,
        action="rolled_back" if rollback else "applied",
        actor=actor,
        reason=request.reason,
        version=row["version"],
        digest_val=plan["digest"],
        validation_summary={"historical_results_unchanged": elections_ok, "rollback_validated": rollback},
        metrics={"affected_records": plan["preview"].get("affected_records", 0)},
    )

    # P1.9 — after successful apply (not rollback), enqueue affected-scope re-audit.
    if not rollback:
        from .queue import get_queue_adapter

        prior_audit_id = plan["audit_id"]
        job = await get_queue_adapter().enqueue(
            s,
            requested_by=actor_id(actor),
            scope_type="post_correction",
            ac_no=ac_no,
            idempotency_key=f"post_correction:{plan_id}",
            priority=50,
            payload={
                "parent_plan_id": str(plan_id),
                "prior_audit_id": str(prior_audit_id),
                "trigger_source": "post_correction",
            },
        )
        out = public_plan(row)
        out["post_correction_job"] = {
            "job_id": job.get("job_id"),
            "deduplicated": bool(job.get("deduplicated")),
            "scope_type": "post_correction",
            "ac_no": ac_no,
        }
        return out

    return public_plan(row)


async def validate(runtime, plan_id, ac_no, actor=None):
    is_pre = False
    async with runtime.read_only_session() as s:
        await s.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        plan = await scoped_plan(s, plan_id, ac_no)
        if plan["status"] in ("draft", "approved"):
            is_pre = True
            report = await pre_validate_snapshot(s, plan)
        elif plan["status"] in ("applied", "rolled_back"):
            state = await baseline(s, ac_no)
            expected = plan["snapshot"]["before"] if plan["status"] == "rolled_back" else plan["validation"]["after"]
            if plan["status"] == "rolled_back" and plan["kind"] in NEW_PLAN_KINDS_SET:
                matches = all(state[k] == expected[k] for k in expected if k != "versions") and (
                    state["versions"]["count"] >= expected["versions"]["count"]
                )
            else:
                matches = state == expected
            elections_ok = state["elections"] == plan["snapshot"]["before"]["elections"]
            transfer = plan["snapshot"].get("transfer")
            if transfer:
                t_state = await baseline(s, int(transfer["target_ac_no"]))
                t_exp = transfer["target_baseline_before"] if plan["status"] == "rolled_back" else plan["validation"]["target_after"]
                matches = matches and (t_state == t_exp)
                elections_ok = elections_ok and (t_state["elections"] == transfer["target_baseline_before"]["elections"])
            report = {
                "matches_committed_state": matches,
                "historical_results_unchanged": elections_ok,
                "elections": state["elections"],
                "checked_at": utcnow().isoformat(),
            }
        else:
            raise HTTPException(409, f"Cannot validate plan in status '{plan['status']}'")
    async with runtime.transaction() as s:
        current = await scoped_plan(s, plan_id, ac_no, lock=True)
        if current["version"] != plan["version"]:
            raise HTTPException(409, "Plan changed while validating; retry")
        new_validation = (
            {**current["validation"], "pre_approval": report, "last_check": report}
            if is_pre
            else {**current["validation"], "last_check": report}
        )
        await s.execute(update(P).where(P.c.plan_id == plan_id).values(validation=new_validation))
        if actor is not None:
            await _record_repair_history(
                s,
                plan_id=plan_id,
                ac_no=ac_no,
                action="validated",
                actor=actor,
                reason="Pre-approval invariant validation" if is_pre else "Post-commit preservation & state validation",
                version=current["version"],
                digest_val=current["digest"],
                validation_summary=report,
            )
    return report
