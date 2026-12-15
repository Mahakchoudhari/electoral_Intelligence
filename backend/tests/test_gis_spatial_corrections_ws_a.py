"""Unit tests for Workstream A spatial correction engine & boundary versioning (mocked DB)."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.root_admin.services.gis_integrity import boundary_versioning, corrections, spatial_corrections  # noqa: E402
from app.root_admin.services.gis_integrity.contracts import (  # noqa: E402
    CorrectionImpactReport,
    CorrectionProposalPayload,
    NEW_PLAN_KINDS,
)


def _sample_state(objectid: int = 101, *, srid: int = 4326, valid: bool = True, area_m2: float = 1000.0):
    return {
        "objectid": objectid,
        "village_id": None,
        "ac_no": 11,
        "district_code": 133,
        "vil_lgd": 123456,
        "name": "Test Village",
        "alternate_name": None,
        "source_properties": {},
        "row_fingerprint": f"rowfp-{objectid}",
        "gis_object_ewkb": "0106000020e6100000",
        "geojson": '{"type":"MultiPolygon","coordinates":[[[[77.0,28.0],[77.1,28.0],[77.1,28.1],[77.0,28.1],[77.0,28.0]]]]}',
        "valid": valid,
        "validity_reason": "Valid Geometry" if valid else "Self-intersection",
        "empty": False,
        "srid": srid,
        "geom_type": "MULTIPOLYGON",
        "npoints": 5,
        "num_geometries": 1,
        "area_m2": area_m2,
        "perimeter_m": 120.0,
        "current_version_no": 1,
        "geometry_fingerprint": f"geomfp-{objectid}",
    }


class SpatialCorrectionsUnitTests(unittest.TestCase):
    def test_ai_confidence_never_authorizes_eligibility(self):
        elig = spatial_corrections.resolve_eligibility(
            deterministic_ok=False,
            manual_review_required=True,
            ai_confidence=0.9999,
        )
        self.assertEqual(elig, "manual_review")
        with self.assertRaises(HTTPException) as ctx:
            spatial_corrections.assert_executable_eligibility(elig, context="test plan")
        self.assertEqual(ctx.exception.status_code, 409)

        for non_exec in ("preview_only", "manual_review", "insufficient_evidence", "blocked"):
            with self.assertRaises(HTTPException):
                spatial_corrections.assert_executable_eligibility(non_exec)
        spatial_corrections.assert_executable_eligibility("executable")

    def test_impact_report_matches_contract(self):
        rep = spatial_corrections.build_impact_report(
            plan_id=uuid4(),
            ac_no=11,
            before_metrics={"area_m2": 1000.0},
            after_metrics={"area_m2": 1005.0},
            area_delta_m2=5.0,
            topology_ok=True,
            election_totals_preserved=True,
            dependency_impact={"boundary_ids": [101]},
            rejection_reasons=[],
        )
        validated = CorrectionImpactReport(**rep)
        self.assertEqual(validated.ac_no, 11)
        self.assertTrue(validated.topology_ok)
        self.assertTrue(validated.election_totals_preserved)

    def test_geometry_repair_rejects_unexplained_area_change(self):
        state = _sample_state(101, valid=False, area_m2=1000.0)
        cand = {
            "ewkb_hex": "0106000020e6100000ff",
            "geojson": state["geojson"],
            "valid": True,
            "validity_reason": "Valid Geometry",
            "empty": False,
            "srid": 4326,
            "geom_type": "MULTIPOLYGON",
            "npoints": 5,
            "num_geometries": 1,
            "area_m2": 1500.0,  # +50% change exceeds 5% threshold
            "perimeter_m": 130.0,
        }
        with (
            patch.object(spatial_corrections, "fetch_village_boundary_state", AsyncMock(return_value=state)),
            patch.object(spatial_corrections, "one", AsyncMock(return_value=cand)),
            patch.object(spatial_corrections, "_new_neighbor_overlap_m2", AsyncMock(return_value=0.0)),
        ):
            res = asyncio.run(
                spatial_corrections.evaluate_geometry_repair(SimpleNamespace(), ac_no=11, objectid=101)
            )
        self.assertEqual(res["eligibility"], "manual_review")
        self.assertFalse(res["topology_ok"])
        self.assertTrue(any("Unexplained area change" in r for r in res["rejection_reasons"]))
        CorrectionProposalPayload(**res["proposal"])

    def test_srid_normalization_refuses_missing_provenance(self):
        state = _sample_state(102, srid=0, area_m2=None)
        with patch.object(spatial_corrections, "fetch_village_boundary_state", AsyncMock(return_value=state)):
            res = asyncio.run(
                spatial_corrections.evaluate_srid_normalization(
                    SimpleNamespace(), ac_no=11, objectid=102, provenance=None
                )
            )
        self.assertEqual(res["eligibility"], "insufficient_evidence")
        self.assertIsNone(res["normalized_ewkb_hex"])
        self.assertTrue(any("never be guessed" in r for r in res["rejection_reasons"]))

    def test_duplicate_iou_alone_never_authorizes_delete(self):
        cand = _sample_state(201, valid=True)
        canon = _sample_state(202, valid=True)
        cand["name"] = "Village Alpha"
        canon["name"] = "Village Beta"
        cand["vil_lgd"] = None
        canon["vil_lgd"] = None
        cmp_row = {"raw_equal": False, "valid_equal": False, "a_m2": 1000.0, "b_m2": 1000.0, "inter_m2": 995.0}
        with (
            patch.object(spatial_corrections, "fetch_village_boundary_state", AsyncMock(side_effect=[cand, canon])),
            patch.object(spatial_corrections, "one", AsyncMock(return_value=cmp_row)),
            patch.object(spatial_corrections, "dependencies", AsyncMock(return_value={201: []})),
            patch.object(spatial_corrections, "rows", AsyncMock(return_value=[])),
        ):
            res = asyncio.run(
                spatial_corrections.evaluate_duplicate_candidate(
                    SimpleNamespace(), ac_no=11, candidate_oid=201, canonical_oid=202
                )
            )
        self.assertEqual(res["match_kind"], "near_identical")
        self.assertEqual(res["eligibility"], "manual_review")
        self.assertTrue(any("IoU" in r for r in res["rejection_reasons"]))

    def test_gap_overlap_without_authoritative_evidence_is_not_executable(self):
        issue = {
            "issue_id": uuid4(),
            "category": "boundary_gaps",
            "entity_id": 11,
            "details": {"uncovered_km2": 1.2},
        }
        prop = asyncio.run(
            spatial_corrections.assess_gap_or_overlap_proposal(
                SimpleNamespace(), ac_no=11, issue=issue, evidence_refs=[]
            )
        )
        self.assertEqual(prop["eligibility"], "insufficient_evidence")
        self.assertFalse(prop["rollback_capable"])

    def test_typed_batch_detects_entity_conflicts(self):
        state = _sample_state(301, valid=False, area_m2=1000.0)
        cand_geom = {
            "ewkb_hex": "0106000020e6100000aa",
            "geojson": state["geojson"],
            "valid": True,
            "validity_reason": "Valid Geometry",
            "empty": False,
            "srid": 4326,
            "geom_type": "MULTIPOLYGON",
            "npoints": 5,
            "num_geometries": 1,
            "area_m2": 1002.0,
            "perimeter_m": 120.0,
        }
        ev = [{"evidence_id": "ev-1", "trust_level": "authoritative", "source_type": "lgd_mapping"}]
        items = [
            {"kind": "geometry_repair", "objectid": 301, "evidence_refs": ev},
            {"kind": "lgd_association_fix", "objectid": 301, "target_vil_lgd": 999888, "evidence_refs": ev},
        ]
        with (
            patch.object(spatial_corrections, "fetch_village_boundary_state", AsyncMock(return_value=state)),
            patch.object(spatial_corrections, "one", AsyncMock(return_value=cand_geom)),
            patch.object(spatial_corrections, "_new_neighbor_overlap_m2", AsyncMock(return_value=0.0)),
            patch.object(spatial_corrections, "rows", AsyncMock(return_value=[])),
        ):
            batch = asyncio.run(
                spatial_corrections.validate_typed_batch_proposals(SimpleNamespace(), ac_no=11, items=items)
            )
        self.assertFalse(batch["valid"])
        self.assertEqual(batch["eligibility"], "manual_review")
        self.assertTrue(any("Conflicting operations" in c for c in batch["conflicts"]))

    def test_boundary_version_rollback_refuses_intervening_versions_without_resolution(self):
        newer = [{"version_no": 3, "change_type": "update", "plan_id": None, "geometry_fingerprint": "fp3", "acting_username": "other", "created_at": None}]
        applied = {"version_no": 2, "geometry_fingerprint": "fp2", "change_type": "geometry_repair", "plan_id": str(uuid4())}
        live = _sample_state(401)
        live["geometry_fingerprint"] = "fp3"
        with (
            patch.object(boundary_versioning, "rows", AsyncMock(return_value=newer)),
            patch.object(boundary_versioning, "one", AsyncMock(return_value=applied)),
            patch.object(boundary_versioning, "fetch_village_boundary_state", AsyncMock(return_value=live)),
        ):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(
                    boundary_versioning.check_village_rollback_conflicts(
                        SimpleNamespace(), 401, expected_applied_version_no=2
                    )
                )
            self.assertEqual(ctx.exception.status_code, 409)

            report = asyncio.run(
                boundary_versioning.check_village_rollback_conflicts(
                    SimpleNamespace(),
                    401,
                    expected_applied_version_no=2,
                    allow_conflict_resolution=True,
                    conflict_resolution_note="Root Admin reviewed intervening update v3 and authorized restore.",
                )
            )
            self.assertTrue(report["has_conflicts"])
            self.assertTrue(report["resolution_authorized"])

    def test_new_plan_kinds_wired_in_corrections_registry(self):
        for kind in NEW_PLAN_KINDS:
            self.assertIn(kind, corrections.NEW_PLAN_KINDS_SET)
            self.assertIn(kind, corrections.NEW_PLAN_ALLOWED_BASELINE)
