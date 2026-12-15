"""Deterministic spatial correction engine for GIS Integrity P2–P7.

All spatial repairs and association fixes are strictly deterministic,
evidence-gated, and reversible:
- ``ST_MakeValid`` repairs preserve polygonal types and reject unexplained area/topology changes.
- SRID normalization only runs when verified CRS provenance exists; CRS is never guessed.
- Duplicate resolution beyond placeholder ``Locality-N`` never authorizes delete/merge on IoU alone
  and always preserves dependencies.
- Gap/overlap issues emit ``manual_review`` unless authoritative evidence supports an exact action.
- AI confidence never authorizes execution; eligibility strictly uses ``CorrectionEligibility``.
"""
from __future__ import annotations

import json
import math
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import text

from .boundary_versioning import (
    compute_geometry_fingerprint,
    fetch_village_boundary_state,
    geometry_metadata_from_state,
)
from .common import PLACEHOLDER, ac_snapshot, dependencies, one, rows
from .contracts import (
    CorrectionEligibility,
    CorrectionImpactReport,
    CorrectionProposalPayload,
    PlanKind,
    RiskClass,
)
from .detection_config import DETECTION_CONFIG

VALID_ELIGIBILITIES: frozenset[str] = frozenset(
    {"executable", "preview_only", "manual_review", "insufficient_evidence", "blocked"}
)
AUTHORITATIVE_TRUST_LEVELS: frozenset[str] = frozenset({"authoritative", "verified_internal"})

MAX_REPAIR_AREA_DELTA_PCT = 5.0
MAX_REPAIR_AREA_DELTA_M2 = 50_000.0
MAX_REPAIR_NEW_OVERLAP_M2 = 10.0
MAX_SRID_DISTANCE_FROM_AC_M = 50_000.0

_SINGLE_BATCH_KINDS: frozenset[str] = frozenset(
    {
        "geometry_repair",
        "srid_normalization",
        "orphan_relationship_fix",
        "lgd_association_fix",
        "village_boundary_replace",
        "duplicate_cleanup",
        "blank_name_repair",
        "district_assignment_fix",
        "boundary_village_link",
        "booth_village_link",
    }
)


def assert_executable_eligibility(eligibility: str | None, *, context: str = "correction plan") -> None:
    """Enforce that only ``executable`` eligibility may proceed to approval/apply."""
    if eligibility not in VALID_ELIGIBILITIES:
        raise HTTPException(409, f"Invalid eligibility '{eligibility}' on {context}")
    if eligibility != "executable":
        raise HTTPException(
            409,
            f"{context} has eligibility '{eligibility}' and cannot be executed automatically",
        )


def resolve_eligibility(
    *,
    deterministic_ok: bool,
    blocked: bool = False,
    insufficient_evidence: bool = False,
    preview_only: bool = False,
    manual_review_required: bool = False,
    ai_confidence: Any = None,  # intentionally unused — AI confidence never authorizes
) -> CorrectionEligibility:
    """Compute CorrectionEligibility from deterministic checks only (AI confidence is ignored)."""
    _ = ai_confidence
    if blocked:
        return "blocked"
    if insufficient_evidence:
        return "insufficient_evidence"
    if manual_review_required or not deterministic_ok:
        return "manual_review"
    if preview_only:
        return "preview_only"
    return "executable"


def has_verified_evidence(
    evidence_refs: list[dict[str, Any]] | None,
    *,
    require_authoritative: bool = False,
) -> bool:
    """Check whether at least one evidence ref is authoritative (or verified_internal)."""
    if not evidence_refs:
        return False
    allowed = {"authoritative"} if require_authoritative else AUTHORITATIVE_TRUST_LEVELS
    return any(
        isinstance(ev, dict) and ev.get("trust_level") in allowed and bool(ev.get("evidence_id"))
        for ev in evidence_refs
    )


def build_impact_report(
    *,
    plan_id: UUID | None,
    ac_no: int,
    before_metrics: dict[str, Any],
    after_metrics: dict[str, Any],
    area_delta_m2: float | None = None,
    topology_ok: bool | None = None,
    election_totals_preserved: bool | None = None,
    dependency_impact: dict[str, Any] | None = None,
    rejection_reasons: list[str] | None = None,
) -> dict[str, Any]:
    """Build a CorrectionImpactReport-validated dictionary."""
    report = CorrectionImpactReport(
        plan_id=plan_id or uuid4(),
        ac_no=int(ac_no),
        before_metrics=before_metrics,
        after_metrics=after_metrics,
        area_delta_m2=round(float(area_delta_m2), 4) if area_delta_m2 is not None else None,
        topology_ok=topology_ok,
        election_totals_preserved=election_totals_preserved,
        dependency_impact=dependency_impact or {},
        rejection_reasons=list(rejection_reasons or [])[:50],
    )
    return report.model_dump(mode="json")


def build_proposal_payload(
    *,
    proposal_kind: PlanKind,
    affected_issue_ids: list[UUID | str],
    affected_entity_ids: list[int],
    supporting_evidence_ids: list[str] | None = None,
    source_geometry_versions: dict[str, Any] | None = None,
    source_record_versions: dict[str, Any] | None = None,
    expected_changes: dict[str, Any] | None = None,
    eligibility: CorrectionEligibility,
    risk: RiskClass,
    validation_requirements: list[str] | None = None,
    manual_review_requirements: list[str] | None = None,
    rollback_capable: bool = True,
    investigation_path: str = "deterministic",
    confidence_note: str | None = None,
) -> dict[str, Any]:
    """Build a CorrectionProposalPayload-validated dictionary."""
    payload = CorrectionProposalPayload(
        proposal_kind=proposal_kind,
        affected_issue_ids=[UUID(str(x)) for x in affected_issue_ids],
        affected_entity_ids=[int(x) for x in affected_entity_ids],
        supporting_evidence_ids=[str(x) for x in (supporting_evidence_ids or [])],
        source_geometry_versions=source_geometry_versions or {},
        source_record_versions=source_record_versions or {},
        expected_changes=expected_changes or {},
        eligibility=eligibility,
        risk=risk,
        validation_requirements=list(validation_requirements or []),
        manual_review_requirements=list(manual_review_requirements or []),
        rollback_capable=rollback_capable,
        investigation_path=investigation_path,  # type: ignore[arg-type]
        confidence_note=confidence_note,
    )
    return payload.model_dump(mode="json")


async def _new_neighbor_overlap_m2(
    session,
    *,
    ac_no: int,
    objectid: int,
    candidate_ewkb_hex: str,
) -> float:
    """Measure maximum/total positive overlap area introduced against peer polygons in AC."""
    val = await session.scalar(
        text(
            """
            WITH cand AS (
                SELECT ST_GeomFromEWKB(decode(:ewkb, 'hex')) AS geom
            )
            SELECT COALESCE(SUM(
                GREATEST(
                    0.0,
                    ST_Area(ST_CollectionExtract(ST_Intersection(cand.geom, ST_MakeValid(p.gis_object)), 3)::geography)
                    - COALESCE((
                        SELECT ST_Area(ST_CollectionExtract(ST_Intersection(
                            ST_CollectionExtract(ST_MakeValid(orig.gis_object), 3),
                            ST_CollectionExtract(ST_MakeValid(p.gis_object), 3)
                        ), 3)::geography)
                        FROM public.village_boundaries orig
                        WHERE orig.objectid = :oid AND ST_IsValid(orig.gis_object)
                    ), 0.0)
                )
            ), 0.0)
            FROM cand
            JOIN public.village_boundaries p
              ON p.ac_no = :ac
             AND p.objectid <> :oid
             AND p.gis_object IS NOT NULL
             AND p.gis_object && cand.geom
             AND ST_Intersects(cand.geom, ST_MakeValid(p.gis_object))
            """
        ),
        {"ewkb": candidate_ewkb_hex, "ac": int(ac_no), "oid": int(objectid)},
    )
    return float(val or 0.0)


async def evaluate_geometry_repair(
    session,
    *,
    ac_no: int,
    objectid: int,
    issue_ids: list[UUID | str] | None = None,
    evidence_refs: list[dict[str, Any]] | None = None,
    max_area_delta_pct: float = MAX_REPAIR_AREA_DELTA_PCT,
    max_area_delta_m2: float = MAX_REPAIR_AREA_DELTA_M2,
    max_new_overlap_m2: float = MAX_REPAIR_NEW_OVERLAP_M2,
) -> dict[str, Any]:
    """Evaluate ``ST_MakeValid`` polygonal repair with before/after topology checks.

    Rejects repairs that collapse geometry, change polygonal type, exceed area
    preservation thresholds, or introduce new overlaps with neighbor boundaries.
    """
    state = await fetch_village_boundary_state(session, objectid)
    if not state or int(state["ac_no"]) != int(ac_no):
        raise HTTPException(409, f"Boundary #{objectid} not found in AC {ac_no}")

    before_meta = geometry_metadata_from_state(state)
    rejection_reasons: list[str] = []

    if state["srid"] != 4326:
        rejection_reasons.append(
            f"Boundary SRID is {state['srid']} (expected 4326); run verified srid_normalization first"
        )
        elig: CorrectionEligibility = "manual_review"
        return {
            "kind": "geometry_repair",
            "objectid": int(objectid),
            "ac_no": int(ac_no),
            "eligibility": elig,
            "risk": "high",
            "state": state,
            "before_metrics": before_meta,
            "after_metrics": {},
            "area_delta_m2": None,
            "topology_ok": False,
            "repaired_ewkb_hex": None,
            "before_geojson": json.loads(state["geojson"]) if state.get("geojson") else None,
            "after_geojson": None,
            "rejection_reasons": rejection_reasons,
            "proposal": build_proposal_payload(
                proposal_kind="geometry_repair",
                affected_issue_ids=issue_ids or [uuid4()],
                affected_entity_ids=[int(objectid)],
                supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
                source_geometry_versions={str(objectid): state["current_version_no"]},
                source_record_versions={str(objectid): state["row_fingerprint"]},
                eligibility=elig,
                risk="high",
                manual_review_requirements=rejection_reasons,
                rollback_capable=False,
            ),
        }

    if bool(state["valid"]) and not bool(state["empty"]) and str(state.get("geom_type") or "").upper() in ("MULTIPOLYGON", "POLYGON"):
        rejection_reasons.append("Boundary geometry is already valid and non-empty; no repair needed")
        elig = "preview_only"
        return {
            "kind": "geometry_repair",
            "objectid": int(objectid),
            "ac_no": int(ac_no),
            "eligibility": elig,
            "risk": "low",
            "state": state,
            "before_metrics": before_meta,
            "after_metrics": before_meta,
            "area_delta_m2": 0.0,
            "topology_ok": True,
            "repaired_ewkb_hex": state["gis_object_ewkb"],
            "before_geojson": json.loads(state["geojson"]) if state.get("geojson") else None,
            "after_geojson": json.loads(state["geojson"]) if state.get("geojson") else None,
            "rejection_reasons": rejection_reasons,
            "proposal": build_proposal_payload(
                proposal_kind="geometry_repair",
                affected_issue_ids=issue_ids or [uuid4()],
                affected_entity_ids=[int(objectid)],
                supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
                source_geometry_versions={str(objectid): state["current_version_no"]},
                source_record_versions={str(objectid): state["row_fingerprint"]},
                eligibility=elig,
                risk="low",
                manual_review_requirements=rejection_reasons,
                rollback_capable=True,
            ),
        }

    cand = await one(
        session,
        """
        WITH repaired AS (
            SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(b.gis_object), 3)) AS geom
            FROM public.village_boundaries b
            WHERE b.objectid = :oid
        )
        SELECT encode(ST_AsEWKB(geom), 'hex') AS ewkb_hex,
               ST_AsGeoJSON(geom) AS geojson,
               ST_IsValid(geom) AS valid,
               ST_IsValidReason(geom) AS validity_reason,
               ST_IsEmpty(geom) AS empty,
               ST_SRID(geom) AS srid,
               GeometryType(geom) AS geom_type,
               ST_NPoints(geom) AS npoints,
               ST_NumGeometries(geom) AS num_geometries,
               CASE WHEN NOT ST_IsEmpty(geom) AND ST_SRID(geom) = 4326
                    THEN ST_Area(geom::geography) ELSE 0.0 END AS area_m2,
               CASE WHEN NOT ST_IsEmpty(geom) AND ST_SRID(geom) = 4326
                    THEN ST_Perimeter(geom::geography) ELSE 0.0 END AS perimeter_m
        FROM repaired
        """,
        oid=int(objectid),
    )
    if not cand or not cand["ewkb_hex"]:
        raise HTTPException(409, f"Unable to compute ST_MakeValid candidate for boundary #{objectid}")

    before_area = float(state.get("area_m2") or 0.0)
    after_area = float(cand["area_m2"] or 0.0)
    area_delta_m2 = after_area - before_area
    area_delta_pct = (abs(area_delta_m2) / before_area * 100.0) if before_area > 0 else None

    if not bool(cand["valid"]) or bool(cand["empty"]) or after_area <= 0.0:
        rejection_reasons.append(f"ST_MakeValid output invalid or empty ({cand['validity_reason']})")
    if str(cand["geom_type"] or "").upper() not in ("MULTIPOLYGON", "POLYGON"):
        rejection_reasons.append(f"Polygonal type lost during repair: got {cand['geom_type']}")
    if int(cand["npoints"] or 0) < 4:
        rejection_reasons.append("Repaired polygon collapsed below 4 vertices")
    if before_area <= 0.0:
        rejection_reasons.append("Pre-repair area is 0 or non-measurable; cannot verify area preservation")
    elif (area_delta_pct is not None and area_delta_pct > max_area_delta_pct) or abs(area_delta_m2) > max_area_delta_m2:
        rejection_reasons.append(
            f"Unexplained area change ({area_delta_m2:+.2f} m², {area_delta_pct:.2f}%) exceeds threshold"
        )

    before_parts = int(state.get("num_geometries") or 1)
    after_parts = int(cand["num_geometries"] or 0)
    if after_parts > max(before_parts * 3, 10):
        rejection_reasons.append(
            f"Unexpected polygon fragmentation during repair ({before_parts} -> {after_parts} parts)"
        )

    new_overlap_m2 = 0.0
    if bool(cand["valid"]) and not bool(cand["empty"]):
        new_overlap_m2 = await _new_neighbor_overlap_m2(
            session, ac_no=ac_no, objectid=objectid, candidate_ewkb_hex=cand["ewkb_hex"]
        )
        if new_overlap_m2 > max_new_overlap_m2:
            rejection_reasons.append(
                f"Repaired geometry introduces {new_overlap_m2:.2f} m² new overlap with neighboring boundaries"
            )

    topology_ok = len(rejection_reasons) == 0
    after_fp = compute_geometry_fingerprint(cand["ewkb_hex"], srid=cand["srid"])
    after_meta = {
        "objectid": int(objectid),
        "srid": int(cand["srid"] or 0),
        "geom_type": cand["geom_type"],
        "valid": bool(cand["valid"]),
        "validity_reason": cand["validity_reason"],
        "empty": bool(cand["empty"]),
        "npoints": int(cand["npoints"] or 0),
        "num_geometries": after_parts,
        "area_m2": round(after_area, 4),
        "perimeter_m": round(float(cand["perimeter_m"] or 0.0), 4),
        "area_delta_pct": round(area_delta_pct, 4) if area_delta_pct is not None else None,
        "new_neighbor_overlap_m2": round(new_overlap_m2, 4),
        "geometry_fingerprint": after_fp,
    }

    elig = resolve_eligibility(
        deterministic_ok=topology_ok,
        manual_review_required=not topology_ok,
    )
    risk: RiskClass = "low" if topology_ok and (area_delta_pct or 0.0) < 0.5 else ("medium" if topology_ok else "high")
    return {
        "kind": "geometry_repair",
        "objectid": int(objectid),
        "ac_no": int(ac_no),
        "eligibility": elig,
        "risk": risk,
        "state": state,
        "before_metrics": before_meta,
        "after_metrics": after_meta,
        "area_delta_m2": round(area_delta_m2, 4),
        "topology_ok": topology_ok,
        "repaired_ewkb_hex": cand["ewkb_hex"],
        "after_geometry_fingerprint": after_fp,
        "before_geojson": json.loads(state["geojson"]) if state.get("geojson") else None,
        "after_geojson": json.loads(cand["geojson"]) if cand.get("geojson") else None,
        "rejection_reasons": rejection_reasons,
        "proposal": build_proposal_payload(
            proposal_kind="geometry_repair",
            affected_issue_ids=issue_ids or [uuid4()],
            affected_entity_ids=[int(objectid)],
            supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
            source_geometry_versions={str(objectid): state["current_version_no"]},
            source_record_versions={str(objectid): state["row_fingerprint"]},
            expected_changes={
                "operation": "ST_MakeValid_polygonal_preserve",
                "before_validity_reason": state.get("validity_reason"),
                "after_geometry_fingerprint": after_fp,
                "area_delta_m2": round(area_delta_m2, 4),
            },
            eligibility=elig,
            risk=risk,
            validation_requirements=["polygonal_type_preserved", "area_delta_within_threshold", "no_new_neighbor_overlap"],
            manual_review_requirements=rejection_reasons,
            rollback_capable=True,
        ),
    }


async def evaluate_srid_normalization(
    session,
    *,
    ac_no: int,
    objectid: int,
    provenance: dict[str, Any] | None = None,
    issue_ids: list[UUID | str] | None = None,
    evidence_refs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Normalize boundary SRID to 4326 ONLY when verified CRS provenance exists.

    Never guesses a CRS from coordinates alone. Requires an explicit verified
    ``source_srid`` backed by authoritative or verified_internal provenance.
    """
    state = await fetch_village_boundary_state(session, objectid)
    if not state or int(state["ac_no"]) != int(ac_no):
        raise HTTPException(409, f"Boundary #{objectid} not found in AC {ac_no}")

    before_meta = geometry_metadata_from_state(state)
    prov = provenance or {}
    rejection_reasons: list[str] = []

    current_srid = int(state["srid"] or 0)
    raw_src_srid = prov.get("source_srid")
    trust = prov.get("trust_level")
    verified_flag = prov.get("verified") is True
    source_ref = str(prov.get("source_ref") or "").strip()

    if current_srid == 4326:
        rejection_reasons.append("Boundary already uses SRID 4326")
        elig: CorrectionEligibility = "preview_only"
        return {
            "kind": "srid_normalization",
            "objectid": int(objectid),
            "ac_no": int(ac_no),
            "eligibility": elig,
            "risk": "low",
            "state": state,
            "before_metrics": before_meta,
            "after_metrics": before_meta,
            "area_delta_m2": 0.0,
            "topology_ok": bool(state["valid"]),
            "normalized_ewkb_hex": state["gis_object_ewkb"],
            "rejection_reasons": rejection_reasons,
            "proposal": build_proposal_payload(
                proposal_kind="srid_normalization",
                affected_issue_ids=issue_ids or [uuid4()],
                affected_entity_ids=[int(objectid)],
                supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
                source_geometry_versions={str(objectid): state["current_version_no"]},
                source_record_versions={str(objectid): state["row_fingerprint"]},
                eligibility=elig,
                risk="low",
                manual_review_requirements=rejection_reasons,
                rollback_capable=True,
            ),
        }

    # Check CRS provenance strictly — never guess CRS
    if raw_src_srid is None or not str(raw_src_srid).lstrip("-").isdigit():
        rejection_reasons.append("Missing verified source_srid provenance; CRS will never be guessed")
    if trust not in AUTHORITATIVE_TRUST_LEVELS or not verified_flag or not source_ref:
        rejection_reasons.append(
            "CRS normalization requires verified=True with authoritative or verified_internal provenance and source_ref"
        )
    if evidence_refs is not None and len(evidence_refs) > 0 and not has_verified_evidence(evidence_refs):
        rejection_reasons.append("Provided evidence_refs lack authoritative or verified_internal trust_level")

    if rejection_reasons:
        elig = "insufficient_evidence"
        return {
            "kind": "srid_normalization",
            "objectid": int(objectid),
            "ac_no": int(ac_no),
            "eligibility": elig,
            "risk": "blocked",
            "state": state,
            "before_metrics": before_meta,
            "after_metrics": {},
            "area_delta_m2": None,
            "topology_ok": False,
            "normalized_ewkb_hex": None,
            "rejection_reasons": rejection_reasons,
            "proposal": build_proposal_payload(
                proposal_kind="srid_normalization",
                affected_issue_ids=issue_ids or [uuid4()],
                affected_entity_ids=[int(objectid)],
                supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
                source_geometry_versions={str(objectid): state["current_version_no"]},
                source_record_versions={str(objectid): state["row_fingerprint"]},
                eligibility=elig,
                risk="blocked",
                manual_review_requirements=rejection_reasons,
                rollback_capable=False,
            ),
        }

    source_srid = int(raw_src_srid)
    if current_srid != 0 and current_srid != source_srid:
        rejection_reasons.append(
            f"Conflicting CRS provenance: geometry has SRID {current_srid} but provenance declares {source_srid}"
        )
    srid_exists = await session.scalar(
        text("SELECT EXISTS(SELECT 1 FROM public.spatial_ref_sys WHERE srid = :srid)"),
        {"srid": source_srid},
    )
    if not srid_exists:
        rejection_reasons.append(f"Declared source_srid {source_srid} is not registered in spatial_ref_sys")

    if rejection_reasons:
        elig = "manual_review"
        return {
            "kind": "srid_normalization",
            "objectid": int(objectid),
            "ac_no": int(ac_no),
            "eligibility": elig,
            "risk": "high",
            "state": state,
            "before_metrics": before_meta,
            "after_metrics": {},
            "area_delta_m2": None,
            "topology_ok": False,
            "normalized_ewkb_hex": None,
            "rejection_reasons": rejection_reasons,
            "proposal": build_proposal_payload(
                proposal_kind="srid_normalization",
                affected_issue_ids=issue_ids or [uuid4()],
                affected_entity_ids=[int(objectid)],
                supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
                source_geometry_versions={str(objectid): state["current_version_no"]},
                source_record_versions={str(objectid): state["row_fingerprint"]},
                eligibility=elig,
                risk="high",
                manual_review_requirements=rejection_reasons,
                rollback_capable=False,
            ),
        }

    # Execute ST_SetSRID / ST_Transform preview in read-only SQL
    if source_srid == 4326:
        expr_sql = "ST_Multi(ST_CollectionExtract(ST_SetSRID(b.gis_object, 4326), 3))"
    elif current_srid == 0:
        expr_sql = "ST_Multi(ST_CollectionExtract(ST_Transform(ST_SetSRID(b.gis_object, :src_srid), 4326), 3))"
    else:
        expr_sql = "ST_Multi(ST_CollectionExtract(ST_Transform(b.gis_object, 4326), 3))"

    cand = await one(
        session,
        f"""
        WITH norm AS (
            SELECT {expr_sql} AS geom
            FROM public.village_boundaries b
            WHERE b.objectid = :oid
        )
        SELECT encode(ST_AsEWKB(geom), 'hex') AS ewkb_hex,
               ST_AsGeoJSON(geom) AS geojson,
               ST_IsValid(geom) AS valid,
               ST_IsValidReason(geom) AS validity_reason,
               ST_IsEmpty(geom) AS empty,
               ST_SRID(geom) AS srid,
               GeometryType(geom) AS geom_type,
               ST_NPoints(geom) AS npoints,
               ST_XMin(geom) AS xmin,
               ST_XMax(geom) AS xmax,
               ST_YMin(geom) AS ymin,
               ST_YMax(geom) AS ymax,
               CASE WHEN NOT ST_IsEmpty(geom) AND ST_SRID(geom) = 4326
                    THEN ST_Area(geom::geography) ELSE 0.0 END AS area_m2,
               (
                 SELECT CASE WHEN a.gis_boundary IS NOT NULL AND ST_IsValid(a.gis_boundary) AND NOT ST_IsEmpty(geom)
                             THEN ST_Distance(geom::geography, a.gis_boundary::geography)
                             ELSE NULL END
                 FROM public.ac a WHERE a.ac_no = :ac
               ) AS distance_to_ac_m
        FROM norm
        """,
        oid=int(objectid),
        src_srid=source_srid,
        ac=int(ac_no),
    )

    if not cand or not cand["ewkb_hex"]:
        rejection_reasons.append("CRS normalization produced null geometry")
    else:
        if not bool(cand["valid"]) or bool(cand["empty"]):
            rejection_reasons.append(f"Normalized geometry is invalid or empty ({cand['validity_reason']})")
        if int(cand["srid"] or 0) != 4326:
            rejection_reasons.append(f"Normalized SRID is {cand['srid']}, expected 4326")
        if str(cand["geom_type"] or "").upper() not in ("MULTIPOLYGON", "POLYGON"):
            rejection_reasons.append(f"Polygonal type lost during CRS normalization ({cand['geom_type']})")
        xmin, xmax = float(cand["xmin"] or 0), float(cand["xmax"] or 0)
        ymin, ymax = float(cand["ymin"] or 0), float(cand["ymax"] or 0)
        if not (-180.0 <= xmin <= 180.0 and -180.0 <= xmax <= 180.0 and -90.0 <= ymin <= 90.0 and -90.0 <= ymax <= 90.0):
            rejection_reasons.append("Normalized WGS84 coordinates fall outside [-180,180] x [-90,90]")
        dist_m = cand.get("distance_to_ac_m")
        if dist_m is not None and float(dist_m) > MAX_SRID_DISTANCE_FROM_AC_M:
            rejection_reasons.append(
                f"Normalized geometry lies {float(dist_m):.1f} m from AC {ac_no}; provenance likely wrong"
            )

    ok = len(rejection_reasons) == 0
    elig = resolve_eligibility(deterministic_ok=ok, manual_review_required=not ok)
    risk: RiskClass = "medium" if ok else "high"
    after_area = float(cand["area_m2"] or 0.0) if cand else 0.0
    after_fp = compute_geometry_fingerprint(cand["ewkb_hex"], srid=4326) if cand and cand.get("ewkb_hex") else None
    after_meta = (
        {
            "objectid": int(objectid),
            "srid": int(cand["srid"] or 0),
            "geom_type": cand["geom_type"],
            "valid": bool(cand["valid"]),
            "empty": bool(cand["empty"]),
            "npoints": int(cand["npoints"] or 0),
            "area_m2": round(after_area, 4),
            "distance_to_ac_m": round(float(cand["distance_to_ac_m"]), 2) if cand.get("distance_to_ac_m") is not None else None,
            "source_srid": source_srid,
            "provenance_source_ref": source_ref,
            "geometry_fingerprint": after_fp,
        }
        if cand
        else {}
    )

    return {
        "kind": "srid_normalization",
        "objectid": int(objectid),
        "ac_no": int(ac_no),
        "source_srid": source_srid,
        "provenance": prov,
        "eligibility": elig,
        "risk": risk,
        "state": state,
        "before_metrics": before_meta,
        "after_metrics": after_meta,
        "area_delta_m2": None,
        "topology_ok": ok,
        "normalized_ewkb_hex": cand["ewkb_hex"] if cand else None,
        "after_geometry_fingerprint": after_fp,
        "before_geojson": json.loads(state["geojson"]) if state.get("geojson") else None,
        "after_geojson": json.loads(cand["geojson"]) if cand and cand.get("geojson") else None,
        "rejection_reasons": rejection_reasons,
        "proposal": build_proposal_payload(
            proposal_kind="srid_normalization",
            affected_issue_ids=issue_ids or [uuid4()],
            affected_entity_ids=[int(objectid)],
            supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
            source_geometry_versions={str(objectid): state["current_version_no"]},
            source_record_versions={str(objectid): state["row_fingerprint"]},
            expected_changes={
                "operation": "ST_SetSRID" if source_srid == 4326 else "ST_Transform",
                "from_srid": current_srid,
                "verified_source_srid": source_srid,
                "to_srid": 4326,
                "provenance_source_ref": source_ref,
                "after_geometry_fingerprint": after_fp,
            },
            eligibility=elig,
            risk=risk,
            validation_requirements=["verified_crs_provenance", "spatial_ref_sys_registered", "wgs84_bounds_near_ac"],
            manual_review_requirements=rejection_reasons,
            rollback_capable=True,
        ),
    }


async def evaluate_duplicate_candidate(
    session,
    *,
    ac_no: int,
    candidate_oid: int,
    canonical_oid: int,
    evidence_refs: list[dict[str, Any]] | None = None,
    near_identical_iou: float | None = None,
) -> dict[str, Any]:
    """Evaluate exact and near-identical duplicate candidates beyond placeholder Locality-N.

    Enforces two invariants:
    1. IoU / geometric overlap alone NEVER authorizes delete or merge.
    2. All FK / link / election dependencies must be preserved or block deletion.
    """
    iou_threshold = float(near_identical_iou or DETECTION_CONFIG.overlap.near_identical_iou)
    cand = await fetch_village_boundary_state(session, candidate_oid)
    canon = await fetch_village_boundary_state(session, canonical_oid)
    if not cand or not canon or int(cand["ac_no"]) != int(ac_no):
        raise HTTPException(409, f"Duplicate candidate #{candidate_oid} or canonical #{canonical_oid} invalid for AC {ac_no}")
    if int(candidate_oid) == int(canonical_oid):
        raise HTTPException(409, "Candidate and canonical boundary cannot be the same objectid")

    geom_cmp = await one(
        session,
        """
        WITH a AS (SELECT ST_MakeValid(gis_object) AS g, gis_object AS raw FROM public.village_boundaries WHERE objectid = :a),
             b AS (SELECT ST_MakeValid(gis_object) AS g, gis_object AS raw FROM public.village_boundaries WHERE objectid = :b)
        SELECT ST_Equals(a.raw, b.raw) AS raw_equal,
               ST_Equals(a.g, b.g) AS valid_equal,
               ST_Area(a.g::geography) AS a_m2,
               ST_Area(b.g::geography) AS b_m2,
               ST_Area(ST_CollectionExtract(ST_Intersection(a.g, b.g), 3)::geography) AS inter_m2
        FROM a, b
        """,
        a=int(candidate_oid),
        b=int(canonical_oid),
    )
    a_m2 = float(geom_cmp["a_m2"] or 0.0) if geom_cmp else 0.0
    b_m2 = float(geom_cmp["b_m2"] or 0.0) if geom_cmp else 0.0
    inter_m2 = float(geom_cmp["inter_m2"] or 0.0) if geom_cmp else 0.0
    union_m2 = a_m2 + b_m2 - inter_m2
    iou = (inter_m2 / union_m2) if union_m2 > 0 else (1.0 if geom_cmp and geom_cmp["valid_equal"] else 0.0)
    is_exact = bool(geom_cmp and geom_cmp["raw_equal"])
    is_near = bool(not is_exact and iou >= iou_threshold)

    deps = await dependencies(session, [int(candidate_oid)])
    cand_deps = deps.get(int(candidate_oid), [])
    link_rows = await rows(
        session,
        "SELECT village_id FROM public.village_boundary_village_links WHERE boundary_objectid = :oid ORDER BY village_id",
        oid=int(candidate_oid),
    )
    linked_vids = [int(r["village_id"]) for r in link_rows]

    # Identity corroboration checks (IoU alone must NOT authorize)
    is_placeholder = bool(PLACEHOLDER.fullmatch(cand.get("name") or ""))
    canon_placeholder = bool(PLACEHOLDER.fullmatch(canon.get("name") or ""))
    src_props = cand.get("source_properties") or {}
    points_to_canonical = str(src_props.get("polygon_object_id") or "") == str(canonical_oid)
    same_lgd = (
        cand.get("vil_lgd") is not None
        and canon.get("vil_lgd") is not None
        and int(cand["vil_lgd"]) == int(canon["vil_lgd"])
    )
    same_name = (
        bool((cand.get("name") or "").strip())
        and (cand.get("name") or "").strip().lower() == (canon.get("name") or "").strip().lower()
    )
    verified_ev = has_verified_evidence(evidence_refs)

    identity_corroborated = bool(
        (is_placeholder and points_to_canonical and not canon_placeholder)
        or (same_lgd and verified_ev)
        or (same_name and verified_ev and (cand.get("village_id") in (None, canon.get("village_id"))))
    )

    rejection_reasons: list[str] = []
    if not (is_exact or is_near):
        rejection_reasons.append(f"Polygons are neither exact nor near-identical duplicates (IoU={iou:.4f})")
    if not canon.get("valid") or canon.get("empty"):
        rejection_reasons.append("Canonical target boundary is invalid or empty")
    if canon_placeholder:
        rejection_reasons.append("Canonical target cannot be an unresolved placeholder Locality-N")
    if not identity_corroborated:
        rejection_reasons.append(
            "IoU/spatial overlap alone cannot authorize duplicate deletion or merge without corroborated identity evidence"
        )
    if cand_deps or cand.get("village_id") is not None or linked_vids:
        rejection_reasons.append(
            "Candidate boundary has active dependencies, village_id, or village links that must be preserved"
        )

    blocked = bool(cand_deps or cand.get("village_id") is not None or linked_vids)
    elig = resolve_eligibility(
        deterministic_ok=(is_exact or is_near) and identity_corroborated and not blocked and bool(canon.get("valid")),
        blocked=blocked and identity_corroborated,
        manual_review_required=not identity_corroborated or not (is_exact or is_near),
    )

    return {
        "candidate_oid": int(candidate_oid),
        "canonical_oid": int(canonical_oid),
        "match_kind": "exact_duplicate" if is_exact else ("near_identical" if is_near else "non_duplicate"),
        "iou": round(iou, 6),
        "intersection_m2": round(inter_m2, 2),
        "identity_corroborated": identity_corroborated,
        "dependencies": cand_deps,
        "linked_village_ids": linked_vids,
        "direct_village_id": cand.get("village_id"),
        "eligibility": elig,
        "rejection_reasons": rejection_reasons,
    }


async def evaluate_village_boundary_replace(
    session,
    *,
    ac_no: int,
    objectid: int,
    canonical_source_oid: int | None = None,
    replacement_geojson: dict[str, Any] | None = None,
    evidence_refs: list[dict[str, Any]] | None = None,
    issue_ids: list[UUID | str] | None = None,
    allow_major_area_change: bool = False,
) -> dict[str, Any]:
    """Replace village_boundaries.gis_object while preserving identity, village links, and booths."""
    state = await fetch_village_boundary_state(session, objectid)
    if not state or int(state["ac_no"]) != int(ac_no):
        raise HTTPException(409, f"Village boundary #{objectid} not found in AC {ac_no}")

    before_meta = geometry_metadata_from_state(state)
    rejection_reasons: list[str] = []

    if not has_verified_evidence(evidence_refs, require_authoritative=False):
        rejection_reasons.append(
            "Boundary geometry replacement requires authoritative or verified_internal evidence_refs"
        )

    if canonical_source_oid is not None:
        src = await fetch_village_boundary_state(session, int(canonical_source_oid))
        if not src or not src.get("valid") or src.get("empty") or int(src.get("srid") or 0) != 4326:
            rejection_reasons.append(f"Canonical source boundary #{canonical_source_oid} is missing or invalid SRID 4326")
            cand = None
        else:
            cand = {
                "ewkb_hex": src["gis_object_ewkb"],
                "geojson": src["geojson"],
                "valid": src["valid"],
                "empty": src["empty"],
                "srid": src["srid"],
                "geom_type": src["geom_type"],
                "npoints": src["npoints"],
                "area_m2": src["area_m2"],
            }
    elif replacement_geojson is not None:
        if not has_verified_evidence(evidence_refs, require_authoritative=True):
            rejection_reasons.append(
                "External replacement GeoJSON requires authoritative trust_level evidence"
            )
        geom_str = json.dumps(replacement_geojson, separators=(",", ":"))
        cand_row = await one(
            session,
            """
            WITH g AS (
                SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(:gj), 4326)), 3)) AS geom
            )
            SELECT encode(ST_AsEWKB(geom), 'hex') AS ewkb_hex,
                   ST_AsGeoJSON(geom) AS geojson,
                   ST_IsValid(geom) AS valid,
                   ST_IsEmpty(geom) AS empty,
                   ST_SRID(geom) AS srid,
                   GeometryType(geom) AS geom_type,
                   ST_NPoints(geom) AS npoints,
                   CASE WHEN NOT ST_IsEmpty(geom) THEN ST_Area(geom::geography) ELSE 0.0 END AS area_m2
            FROM g
            """,
            gj=geom_str,
        )
        cand = dict(cand_row) if cand_row else None
    else:
        cand = None
        rejection_reasons.append("Either canonical_source_oid or verified replacement_geojson is required")

    before_area = float(state.get("area_m2") or 0.0)
    after_area = float(cand["area_m2"] or 0.0) if cand else 0.0
    area_delta_m2 = (after_area - before_area) if cand else None
    if cand:
        if not bool(cand["valid"]) or bool(cand["empty"]) or int(cand["srid"] or 0) != 4326:
            rejection_reasons.append("Replacement geometry failed validity/non-empty/SRID-4326 check")
        if str(cand["geom_type"] or "").upper() not in ("MULTIPOLYGON", "POLYGON"):
            rejection_reasons.append(f"Replacement geometry is not polygonal ({cand['geom_type']})")
        if before_area > 0 and not allow_major_area_change:
            pct = abs(after_area - before_area) / before_area * 100.0
            if pct > 25.0:
                rejection_reasons.append(
                    f"Replacement changes area by {pct:.2f}% without explicit major-change authorization"
                )
        if bool(cand["valid"]) and not bool(cand["empty"]):
            new_ov = await _new_neighbor_overlap_m2(
                session, ac_no=ac_no, objectid=objectid, candidate_ewkb_hex=cand["ewkb_hex"]
            )
            if new_ov > MAX_REPAIR_NEW_OVERLAP_M2:
                rejection_reasons.append(
                    f"Replacement introduces {new_ov:.2f} m² new overlap with neighboring AC boundaries"
                )

    ok = len(rejection_reasons) == 0
    elig = resolve_eligibility(
        deterministic_ok=ok,
        insufficient_evidence=not has_verified_evidence(evidence_refs),
        manual_review_required=not ok,
    )
    risk: RiskClass = "medium" if ok else "high"
    after_fp = compute_geometry_fingerprint(cand["ewkb_hex"], srid=4326) if cand and cand.get("ewkb_hex") else None
    after_meta = (
        {
            "objectid": int(objectid),
            "srid": int(cand["srid"] or 0),
            "geom_type": cand["geom_type"],
            "valid": bool(cand["valid"]),
            "empty": bool(cand["empty"]),
            "npoints": int(cand["npoints"] or 0),
            "area_m2": round(after_area, 4),
            "geometry_fingerprint": after_fp,
        }
        if cand
        else {}
    )

    return {
        "kind": "village_boundary_replace",
        "objectid": int(objectid),
        "ac_no": int(ac_no),
        "canonical_source_oid": int(canonical_source_oid) if canonical_source_oid is not None else None,
        "eligibility": elig,
        "risk": risk,
        "state": state,
        "before_metrics": before_meta,
        "after_metrics": after_meta,
        "area_delta_m2": round(float(area_delta_m2), 4) if area_delta_m2 is not None else None,
        "topology_ok": ok,
        "replacement_ewkb_hex": cand["ewkb_hex"] if cand else None,
        "after_geometry_fingerprint": after_fp,
        "before_geojson": json.loads(state["geojson"]) if state.get("geojson") else None,
        "after_geojson": json.loads(cand["geojson"]) if cand and cand.get("geojson") else None,
        "rejection_reasons": rejection_reasons,
        "proposal": build_proposal_payload(
            proposal_kind="village_boundary_replace",
            affected_issue_ids=issue_ids or [uuid4()],
            affected_entity_ids=[int(objectid)],
            supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
            source_geometry_versions={str(objectid): state["current_version_no"]},
            source_record_versions={str(objectid): state["row_fingerprint"]},
            expected_changes={
                "operation": "replace_village_boundary_geometry",
                "canonical_source_oid": canonical_source_oid,
                "after_geometry_fingerprint": after_fp,
                "preserves_village_links_and_booths": True,
            },
            eligibility=elig,
            risk=risk,
            validation_requirements=["authoritative_geometry_provenance", "polygonal_valid_4326", "no_new_neighbor_overlap"],
            manual_review_requirements=rejection_reasons,
            rollback_capable=True,
        ),
    }


async def evaluate_orphan_relationship_fix(
    session,
    *,
    ac_no: int,
    orphan_kind: str,
    entity_id: int,
    target_village_id: int | None = None,
    source_village_id: int | None = None,
    action: str = "relink",
    evidence_refs: list[dict[str, Any]] | None = None,
    issue_ids: list[UUID | str] | None = None,
) -> dict[str, Any]:
    """Evaluate orphan / association repair for boundary↔village and booth↔village.

    Preserves historical election relationships (``election_booths`` / ``booth_results``).
    Never invents villages or overwrites valid existing booth-village assignments.
    """
    rejection_reasons: list[str] = []
    before_metrics: dict[str, Any] = {"orphan_kind": orphan_kind, "entity_id": int(entity_id), "action": action}
    after_metrics: dict[str, Any] = {}
    affected_booths = 0

    target_village = None
    if target_village_id is not None:
        target_village = await one(
            session,
            "SELECT village_id, ac_no, name, village_code, md5(row_to_json(v)::text) AS fingerprint "
            "FROM public.villages v WHERE village_id = :vid",
            vid=int(target_village_id),
        )
        if not target_village:
            rejection_reasons.append(f"Target village #{target_village_id} does not exist")
        elif int(target_village["ac_no"]) != int(ac_no):
            rejection_reasons.append(
                f"Target village #{target_village_id} belongs to AC {target_village['ac_no']}, not AC {ac_no}"
            )

    if orphan_kind == "dangling_link":
        if source_village_id is None:
            rejection_reasons.append("source_village_id is required for dangling_link repair")
        link = await one(
            session,
            """
            SELECT l.boundary_objectid, l.village_id, l.source_csv_labels, l.source_election_years, l.match_method,
                   b.ac_no AS boundary_ac, v.village_id AS existing_village_id, v.ac_no AS village_ac
            FROM public.village_boundary_village_links l
            JOIN public.village_boundaries b ON b.objectid = l.boundary_objectid
            LEFT JOIN public.villages v ON v.village_id = l.village_id
            WHERE l.boundary_objectid = :oid AND l.village_id = :vid
            """,
            oid=int(entity_id),
            vid=int(source_village_id or -1),
        )
        if not link or int(link["boundary_ac"]) != int(ac_no):
            raise HTTPException(409, f"Boundary link ({entity_id}, {source_village_id}) not found in AC {ac_no}")
        if link["existing_village_id"] is not None and int(link["village_ac"]) == int(ac_no):
            rejection_reasons.append("Link points to an existing same-AC village; not an orphan")
        booths_cnt = int(
            await session.scalar(
                text("SELECT count(*) FROM public.election_booths WHERE ac_no = :ac AND village_id = :vid"),
                {"ac": int(ac_no), "vid": int(source_village_id)},
            )
            or 0
        )
        affected_booths = booths_cnt
        before_metrics.update({"source_village_id": source_village_id, "booths_referencing_source_village": booths_cnt})

        if action == "relink":
            if target_village_id is None:
                rejection_reasons.append("target_village_id is required to relink dangling_link")
            elif not has_verified_evidence(evidence_refs):
                rejection_reasons.append("Relinking dangling boundary↔village link requires verified evidence")
            else:
                dup = await one(
                    session,
                    "SELECT 1 FROM public.village_boundary_village_links WHERE boundary_objectid=:oid AND village_id=:tvid",
                    oid=int(entity_id),
                    tvid=int(target_village_id),
                )
                if dup:
                    rejection_reasons.append(f"Boundary #{entity_id} is already linked to village #{target_village_id}")
            after_metrics = {"boundary_objectid": int(entity_id), "village_id": target_village_id, "action": "relink"}
        elif action == "remove_dangling_link":
            if booths_cnt > 0:
                rejection_reasons.append(
                    f"{booths_cnt} election_booths in AC {ac_no} reference village #{source_village_id}; cannot delete link"
                )
            if not has_verified_evidence(evidence_refs):
                rejection_reasons.append("Removing a dangling link requires authoritative or verified_internal evidence")
            after_metrics = {"boundary_objectid": int(entity_id), "removed_village_id": source_village_id, "action": "remove"}
        else:
            rejection_reasons.append(f"Unsupported dangling_link action '{action}'")

    elif orphan_kind == "missing_village_row":
        b = await fetch_village_boundary_state(session, entity_id)
        if not b or int(b["ac_no"]) != int(ac_no):
            raise HTTPException(409, f"Boundary #{entity_id} not found in AC {ac_no}")
        old_vid = b.get("village_id")
        v_row = None
        if old_vid is not None:
            v_row = await one(session, "SELECT village_id, ac_no FROM public.villages WHERE village_id = :vid", vid=int(old_vid))
        if v_row and int(v_row["ac_no"]) == int(ac_no):
            rejection_reasons.append("Boundary village_id already points to a valid same-AC village")
        booths_cnt = int(
            await session.scalar(
                text("SELECT count(*) FROM public.election_booths WHERE ac_no = :ac AND village_id = :vid"),
                {"ac": int(ac_no), "vid": int(old_vid or -1)},
            )
            or 0
        )
        affected_booths = booths_cnt
        before_metrics.update({"old_village_id": old_vid, "booths_referencing_old_village": booths_cnt})
        if action == "relink":
            if target_village_id is None:
                rejection_reasons.append("target_village_id is required to relink boundary.village_id")
            if not has_verified_evidence(evidence_refs):
                rejection_reasons.append("Relinking boundary.village_id requires verified evidence")
        elif action == "clear":
            if booths_cnt > 0:
                rejection_reasons.append(
                    f"Historical booths ({booths_cnt}) reference village #{old_vid}; cannot clear without relinking"
                )
            if not has_verified_evidence(evidence_refs):
                rejection_reasons.append("Clearing orphan village_id requires verified evidence")
        else:
            rejection_reasons.append(f"Unsupported missing_village_row action '{action}'")
        after_metrics = {"boundary_objectid": int(entity_id), "village_id": target_village_id if action == "relink" else None}

    elif orphan_kind == "booth_village_link":
        booth = await one(
            session,
            "SELECT booth_id, ac_no, election_id, booth_no, village_id, md5(row_to_json(eb)::text) AS fingerprint "
            "FROM public.election_booths eb WHERE booth_id = :bid AND ac_no = :ac",
            bid=int(entity_id),
            ac=int(ac_no),
        )
        if not booth:
            raise HTTPException(409, f"Election booth #{entity_id} not found in AC {ac_no}")
        if booth["village_id"] is not None:
            existing_v = await one(
                session, "SELECT village_id, ac_no FROM public.villages WHERE village_id = :vid", vid=int(booth["village_id"])
            )
            if existing_v and int(existing_v["ac_no"]) == int(ac_no):
                rejection_reasons.append("Booth already has a valid same-AC village_id; never overwrite existing assignment")
        if target_village_id is None:
            rejection_reasons.append("target_village_id is required for booth_village_link")
        if not has_verified_evidence(evidence_refs):
            rejection_reasons.append("Linking an election booth to a village requires verified evidence")
        affected_booths = 1
        before_metrics.update({"booth_id": int(entity_id), "old_village_id": booth["village_id"]})
        after_metrics = {"booth_id": int(entity_id), "new_village_id": target_village_id}

    elif orphan_kind == "boundary_village_link":
        b = await fetch_village_boundary_state(session, entity_id)
        if not b or int(b["ac_no"]) != int(ac_no):
            raise HTTPException(409, f"Boundary #{entity_id} not found in AC {ac_no}")
        if PLACEHOLDER.fullmatch(b.get("name") or ""):
            rejection_reasons.append("Resolve generated placeholder identity before linking a village")
        if target_village_id is None:
            rejection_reasons.append("target_village_id is required for boundary_village_link")
        else:
            existing_link = await one(
                session,
                "SELECT 1 FROM public.village_boundary_village_links WHERE boundary_objectid=:oid AND village_id=:vid",
                oid=int(entity_id),
                vid=int(target_village_id),
            )
            if existing_link or b.get("village_id") == int(target_village_id):
                rejection_reasons.append(f"Boundary #{entity_id} is already linked to village #{target_village_id}")
        if not has_verified_evidence(evidence_refs):
            rejection_reasons.append("Linking a boundary to a village requires verified evidence")
        before_metrics.update({"boundary_objectid": int(entity_id), "existing_village_id": b.get("village_id")})
        after_metrics = {"boundary_objectid": int(entity_id), "linked_village_id": target_village_id}

    else:
        rejection_reasons.append(f"Unsupported orphan_kind '{orphan_kind}'")

    ok = len(rejection_reasons) == 0
    elig = resolve_eligibility(
        deterministic_ok=ok,
        insufficient_evidence=bool(evidence_refs is not None and not has_verified_evidence(evidence_refs)),
        manual_review_required=not ok,
    )
    risk: RiskClass = "low" if ok else "high"
    return {
        "kind": "orphan_relationship_fix",
        "orphan_kind": orphan_kind,
        "entity_id": int(entity_id),
        "ac_no": int(ac_no),
        "action": action,
        "source_village_id": source_village_id,
        "target_village_id": target_village_id,
        "target_village": dict(target_village) if target_village else None,
        "eligibility": elig,
        "risk": risk,
        "before_metrics": before_metrics,
        "after_metrics": after_metrics,
        "dependency_impact": {"historical_booths_referenced": affected_booths, "election_totals_preserved": True},
        "rejection_reasons": rejection_reasons,
        "proposal": build_proposal_payload(
            proposal_kind="orphan_relationship_fix",
            affected_issue_ids=issue_ids or [uuid4()],
            affected_entity_ids=[int(entity_id)],
            supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
            expected_changes=after_metrics,
            eligibility=elig,
            risk=risk,
            validation_requirements=["same_ac_village_verified", "historical_booths_preserved"],
            manual_review_requirements=rejection_reasons,
            rollback_capable=True,
        ),
    }


async def evaluate_lgd_association_fix(
    session,
    *,
    ac_no: int,
    objectid: int,
    target_vil_lgd: int,
    evidence_refs: list[dict[str, Any]] | None = None,
    issue_ids: list[UUID | str] | None = None,
) -> dict[str, Any]:
    """Evaluate updating ``village_boundaries.vil_lgd`` using verified LGD provenance.

    Untrusted ``source_properties.Vill_LGD`` alone never authorizes a change;
    conflicts with peer boundaries or linked village codes downgrade to ``manual_review``.
    """
    state = await fetch_village_boundary_state(session, objectid)
    if not state or int(state["ac_no"]) != int(ac_no):
        raise HTTPException(409, f"Boundary #{objectid} not found in AC {ac_no}")

    rejection_reasons: list[str] = []
    if int(target_vil_lgd) <= 0:
        rejection_reasons.append("target_vil_lgd must be a positive integer")
    if not has_verified_evidence(evidence_refs):
        rejection_reasons.append("LGD association fix requires authoritative or verified_internal LGD evidence")

    if state.get("vil_lgd") is not None and int(state["vil_lgd"]) == int(target_vil_lgd):
        rejection_reasons.append(f"Boundary #{objectid} already has vil_lgd={target_vil_lgd}")

    # Check same-AC LGD collision with non-placeholder boundaries
    same_ac_peers = await rows(
        session,
        """
        SELECT objectid, name, village_id
        FROM public.village_boundaries
        WHERE ac_no = :ac AND vil_lgd = :lgd AND objectid <> :oid
        ORDER BY objectid
        """,
        ac=int(ac_no),
        lgd=int(target_vil_lgd),
        oid=int(objectid),
    )
    non_placeholder_peers = [r for r in same_ac_peers if not PLACEHOLDER.fullmatch(r["name"] or "")]
    if non_placeholder_peers:
        peer_ids = [int(r["objectid"]) for r in non_placeholder_peers]
        rejection_reasons.append(
            f"Target vil_lgd={target_vil_lgd} conflicts with named boundary(s) {peer_ids} in AC {ac_no}"
        )

    # Check linked village_code consistency if present
    if state.get("village_id") is not None:
        v_code = await session.scalar(
            text("SELECT village_code FROM public.villages WHERE village_id = :vid"),
            {"vid": int(state["village_id"])},
        )
        if v_code is not None and str(v_code).isdigit() and int(v_code) != int(target_vil_lgd):
            rejection_reasons.append(
                f"Target vil_lgd={target_vil_lgd} contradicts linked village #{state['village_id']} village_code={v_code}"
            )

    ok = len(rejection_reasons) == 0
    elig = resolve_eligibility(
        deterministic_ok=ok,
        insufficient_evidence=not has_verified_evidence(evidence_refs),
        manual_review_required=not ok,
    )
    risk: RiskClass = "low" if ok else "medium"
    before_metrics = {"objectid": int(objectid), "vil_lgd": state.get("vil_lgd"), "village_id": state.get("village_id")}
    after_metrics = {"objectid": int(objectid), "vil_lgd": int(target_vil_lgd), "village_id": state.get("village_id")}

    return {
        "kind": "lgd_association_fix",
        "objectid": int(objectid),
        "ac_no": int(ac_no),
        "old_vil_lgd": state.get("vil_lgd"),
        "target_vil_lgd": int(target_vil_lgd),
        "eligibility": elig,
        "risk": risk,
        "state": state,
        "before_metrics": before_metrics,
        "after_metrics": after_metrics,
        "rejection_reasons": rejection_reasons,
        "proposal": build_proposal_payload(
            proposal_kind="lgd_association_fix",
            affected_issue_ids=issue_ids or [uuid4()],
            affected_entity_ids=[int(objectid)],
            supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
            source_record_versions={str(objectid): state["row_fingerprint"]},
            expected_changes={"old_vil_lgd": state.get("vil_lgd"), "new_vil_lgd": int(target_vil_lgd)},
            eligibility=elig,
            risk=risk,
            validation_requirements=["verified_lgd_evidence", "no_same_ac_lgd_collision", "village_code_consistent"],
            manual_review_requirements=rejection_reasons,
            rollback_capable=True,
        ),
    }


async def assess_gap_or_overlap_proposal(
    session,
    *,
    ac_no: int,
    issue: dict[str, Any],
    evidence_refs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Produce a safe CorrectionProposalPayload for gap/overlap issues.

    Gaps are NEVER auto-filled and overlaps/slivers are NEVER auto-deleted by
    IoU alone. Only authoritative evidence supporting an exact verified action
    yields ``executable``; otherwise ``manual_review`` or ``insufficient_evidence``.
    """
    category = str(issue.get("category") or "")
    details = issue.get("details") or {}
    issue_id = UUID(str(issue["issue_id"])) if issue.get("issue_id") else uuid4()
    entity_id = int(issue.get("entity_id") or 0)

    if category in ("boundary_gaps", "confirmed_topology_gap", "suspected_topology_gap"):
        has_auth = has_verified_evidence(evidence_refs, require_authoritative=True)
        auth_source_oid = details.get("authoritative_replacement_source_oid")
        target_oid = details.get("target_boundary_objectid")
        if has_auth and auth_source_oid and target_oid:
            rep = await evaluate_village_boundary_replace(
                session,
                ac_no=ac_no,
                objectid=int(target_oid),
                canonical_source_oid=int(auth_source_oid),
                evidence_refs=evidence_refs,
                issue_ids=[issue_id],
            )
            return rep["proposal"]
        reqs = [
            "Boundary gaps never auto-assign uncovered land to nearest village",
            "Supply authoritative delimitation/survey geometry or record a verified exception",
        ]
        elig: CorrectionEligibility = "manual_review" if evidence_refs else "insufficient_evidence"
        return build_proposal_payload(
            proposal_kind="village_boundary_replace",
            affected_issue_ids=[issue_id],
            affected_entity_ids=[entity_id] if entity_id > 0 else [],
            supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
            eligibility=elig,
            risk="medium",
            manual_review_requirements=reqs,
            rollback_capable=False,
        )

    if category in ("village_geometry_overlap", "sliver_polygon", "overlapping_ac_polygons"):
        a_id = details.get("a_objectid") or entity_id
        b_id = details.get("b_objectid")
        if category == "village_geometry_overlap" and a_id and b_id and has_verified_evidence(evidence_refs, require_authoritative=True):
            dup_eval = await evaluate_duplicate_candidate(
                session,
                ac_no=ac_no,
                candidate_oid=int(a_id),
                canonical_oid=int(b_id),
                evidence_refs=evidence_refs,
            )
            if dup_eval["eligibility"] == "executable":
                return build_proposal_payload(
                    proposal_kind="duplicate_cleanup",
                    affected_issue_ids=[issue_id],
                    affected_entity_ids=[int(a_id)],
                    supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
                    expected_changes={"retire_duplicate_objectid": int(a_id), "canonical_oid": int(b_id)},
                    eligibility="executable",
                    risk="low",
                    validation_requirements=["corroborated_identity", "zero_dependencies"],
                    rollback_capable=True,
                )
        reqs = [
            "IoU/overlap or sliver metrics alone cannot authorize delete, clip, or merge",
            "Verify whether overlap is a legitimate shared boundary or supply authoritative replacement geometry",
        ]
        elig = "manual_review" if evidence_refs else "insufficient_evidence"
        return build_proposal_payload(
            proposal_kind="village_boundary_replace",
            affected_issue_ids=[issue_id],
            affected_entity_ids=[int(x) for x in (a_id, b_id) if x and int(x) > 0],
            supporting_evidence_ids=[e["evidence_id"] for e in (evidence_refs or []) if e.get("evidence_id")],
            eligibility=elig,
            risk="medium",
            manual_review_requirements=reqs,
            rollback_capable=False,
        )

    return build_proposal_payload(
        proposal_kind="village_boundary_replace",
        affected_issue_ids=[issue_id],
        affected_entity_ids=[entity_id] if entity_id > 0 else [],
        eligibility="manual_review",
        risk="medium",
        manual_review_requirements=["Manual verification required for spatial anomaly"],
        rollback_capable=False,
    )


async def validate_typed_batch_proposals(
    session,
    *,
    ac_no: int,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Validate each proposal in a ``typed_batch_correction`` and detect entity/dependency conflicts."""
    if not items:
        raise HTTPException(422, "typed_batch_correction requires at least one sub-proposal item")
    if len(items) > 100:
        raise HTTPException(422, "typed_batch_correction supports at most 100 items per batch")

    validated_items: list[dict[str, Any]] = []
    conflicts: list[str] = []
    seen_targets: dict[tuple[str, int], list[str]] = {}
    retire_oids: set[int] = set()
    mutated_oids: set[int] = set()

    for idx, item in enumerate(items):
        sub_kind = str(item.get("kind") or item.get("proposal_kind") or "")
        if sub_kind not in _SINGLE_BATCH_KINDS:
            raise HTTPException(422, f"Batch item #{idx} has unsupported sub-kind '{sub_kind}'")

        ev_refs = item.get("evidence_refs")
        issue_ids = item.get("issue_ids") or ([item["issue_id"]] if item.get("issue_id") else [])

        if sub_kind == "geometry_repair":
            res = await evaluate_geometry_repair(
                session,
                ac_no=ac_no,
                objectid=int(item["objectid"]),
                issue_ids=issue_ids,
                evidence_refs=ev_refs,
            )
            target_key = ("boundary", int(item["objectid"]))
            mutated_oids.add(int(item["objectid"]))
        elif sub_kind == "srid_normalization":
            res = await evaluate_srid_normalization(
                session,
                ac_no=ac_no,
                objectid=int(item["objectid"]),
                provenance=item.get("provenance"),
                issue_ids=issue_ids,
                evidence_refs=ev_refs,
            )
            target_key = ("boundary", int(item["objectid"]))
            mutated_oids.add(int(item["objectid"]))
        elif sub_kind == "village_boundary_replace":
            res = await evaluate_village_boundary_replace(
                session,
                ac_no=ac_no,
                objectid=int(item["objectid"]),
                canonical_source_oid=item.get("canonical_source_oid"),
                replacement_geojson=item.get("replacement_geojson"),
                evidence_refs=ev_refs,
                issue_ids=issue_ids,
                allow_major_area_change=bool(item.get("allow_major_area_change", False)),
            )
            target_key = ("boundary", int(item["objectid"]))
            mutated_oids.add(int(item["objectid"]))
        elif sub_kind == "lgd_association_fix":
            res = await evaluate_lgd_association_fix(
                session,
                ac_no=ac_no,
                objectid=int(item["objectid"]),
                target_vil_lgd=int(item["target_vil_lgd"]),
                evidence_refs=ev_refs,
                issue_ids=issue_ids,
            )
            target_key = ("boundary", int(item["objectid"]))
            mutated_oids.add(int(item["objectid"]))
        elif sub_kind == "orphan_relationship_fix":
            res = await evaluate_orphan_relationship_fix(
                session,
                ac_no=ac_no,
                orphan_kind=str(item["orphan_kind"]),
                entity_id=int(item["entity_id"]),
                target_village_id=item.get("target_village_id"),
                source_village_id=item.get("source_village_id"),
                action=str(item.get("action") or "relink"),
                evidence_refs=ev_refs,
                issue_ids=issue_ids,
            )
            e_type = "booth" if item.get("orphan_kind") == "booth_village_link" else "boundary"
            target_key = (e_type, int(item["entity_id"]))
        elif sub_kind in ("boundary_village_link", "booth_village_link"):
            ok_kind = "boundary_village_link" if sub_kind == "boundary_village_link" else "booth_village_link"
            res = await evaluate_orphan_relationship_fix(
                session,
                ac_no=ac_no,
                orphan_kind=ok_kind,
                entity_id=int(item["entity_id"]),
                target_village_id=item.get("target_village_id") or item.get("village_id"),
                evidence_refs=ev_refs,
                issue_ids=issue_ids,
            )
            e_type = "booth" if sub_kind == "booth_village_link" else "boundary"
            target_key = (e_type, int(item["entity_id"]))
        elif sub_kind == "duplicate_cleanup":
            res = await evaluate_duplicate_candidate(
                session,
                ac_no=ac_no,
                candidate_oid=int(item["objectid"]),
                canonical_oid=int(item["canonical_oid"]),
                evidence_refs=ev_refs,
            )
            target_key = ("boundary", int(item["objectid"]))
            retire_oids.add(int(item["objectid"]))
        else:
            raise HTTPException(
                422,
                f"Batch item #{idx} sub-kind '{sub_kind}' must use its dedicated batch/single preview builder",
            )

        # Cross-item conflict checks
        prev_ops = seen_targets.setdefault(target_key, [])
        if prev_ops:
            conflicts.append(
                f"Conflicting operations on {target_key[0]} #{target_key[1]}: {prev_ops + [sub_kind]}"
            )
        prev_ops.append(sub_kind)

        if res["eligibility"] != "executable":
            conflicts.append(
                f"Batch item #{idx} ({sub_kind} on {target_key[0]} #{target_key[1]}) has eligibility '{res['eligibility']}': "
                + "; ".join(res.get("rejection_reasons") or ["not executable"])
            )

        validated_items.append({"index": idx, "sub_kind": sub_kind, "result": res})

    both_retire_and_edit = retire_oids & mutated_oids
    if both_retire_and_edit:
        conflicts.append(
            f"Batch attempts both retirement and mutation on boundary IDs: {sorted(both_retire_and_edit)}"
        )

    # Check if two LGD fixes assign the same target_vil_lgd in the same AC
    assigned_lgds: dict[int, list[int]] = {}
    for entry in validated_items:
        if entry["sub_kind"] == "lgd_association_fix":
            r = entry["result"]
            assigned_lgds.setdefault(int(r["target_vil_lgd"]), []).append(int(r["objectid"]))
    for lgd_val, oids in assigned_lgds.items():
        if len(oids) > 1:
            conflicts.append(f"Multiple batch items assign identical vil_lgd={lgd_val} to boundaries {oids}")

    all_ok = len(conflicts) == 0
    return {
        "valid": all_ok,
        "eligibility": "executable" if all_ok else "manual_review",
        "conflicts": conflicts,
        "items": validated_items,
    }
