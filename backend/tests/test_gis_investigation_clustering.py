"""Unit tests for deterministic GIS anomaly clustering & AC18-scale connected components."""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.root_admin.services.gis_integrity.clustering import (  # noqa: E402
    build_and_persist_clusters,
    cluster_issues,
    persist_clusters,
)
from app.root_admin.services.gis_integrity.contracts import AnomalyCluster  # noqa: E402


def _mk_issue(
    *,
    category: str,
    severity: str = "warning",
    entity_type: str = "boundary",
    entity_id: int = 1,
    classification: str = "requires_manual_verification",
    details: dict | None = None,
    fingerprint: str | None = None,
    eligible: bool = False,
) -> dict:
    iid = uuid4()
    fp = fingerprint or f"{iid.hex}00000000"[:40]
    return {
        "issue_id": iid,
        "category": category,
        "severity": severity,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "label": f"{category} #{entity_id}",
        "eligible": eligible,
        "status": "open",
        "classification": classification,
        "details": {"fingerprint": fp, **(details or {})},
        "fingerprint": fp,
    }


class GisClusteringTests(unittest.TestCase):
    def test_all_six_clustering_strategies_and_fingerprint_preservation(self):
        audit_id = uuid4()
        issues = [
            # 1. Overlap connected component (100-101 and 101-102 form one component; 200-201 forms another)
            _mk_issue(
                category="village_geometry_overlap",
                severity="warning",
                entity_id=100,
                classification="village_polygon_overlap",
                details={"a_objectid": 100, "b_objectid": 101, "iou": 0.25, "relation": "partial_overlap"},
            ),
            _mk_issue(
                category="village_geometry_overlap",
                severity="error",
                entity_id=101,
                classification="duplicate_or_blank_record",
                details={"a_objectid": 101, "b_objectid": 102, "iou": 0.99, "relation": "exact_duplicate"},
            ),
            _mk_issue(
                category="village_geometry_overlap",
                severity="warning",
                entity_id=200,
                classification="village_polygon_overlap",
                details={"a_objectid": 200, "b_objectid": 201, "iou": 0.12, "relation": "minor_overlap"},
            ),
            # 2. Geometry relationship (same target_ac_no)
            _mk_issue(
                category="ac_territory_transfer_candidate",
                severity="error",
                entity_type="ac",
                entity_id=11,
                classification="incorrect_ac_geometry",
                details={"target_ac_no": 11, "boundary_objectids": [301]},
            ),
            _mk_issue(
                category="incorrect_ac_assignment",
                severity="error",
                entity_id=301,
                classification="incorrect_village_mapping",
                details={"target_ac_no": 11},
            ),
            # 3. Shared provenance
            _mk_issue(
                category="source_provenance_mismatch",
                severity="warning",
                entity_id=401,
                classification="source_provenance_mismatch",
                details={"source_provenance": {"source": "census_2011", "year_stat": "2011_c"}},
            ),
            _mk_issue(
                category="source_provenance_mismatch",
                severity="warning",
                entity_id=402,
                classification="source_provenance_mismatch",
                details={"source_provenance": {"source": "census_2011", "year_stat": "2011_c"}},
            ),
            # 4. Shared entities
            _mk_issue(
                category="invalid_geometry",
                severity="error",
                entity_id=501,
                classification="invalid_geometry",
                details={"canonical_id": 999},
            ),
            _mk_issue(
                category="boundary_without_village",
                severity="warning",
                entity_id=502,
                classification="requires_manual_verification",
                details={"canonical_id": 999},
            ),
            # 5. Common root cause
            _mk_issue(
                category="orphan_gis_relationship",
                severity="error",
                entity_id=601,
                classification="orphan_gis_relationship",
                details={"orphan_kind": "dangling_link"},
            ),
            _mk_issue(
                category="orphan_gis_relationship",
                severity="error",
                entity_id=602,
                classification="orphan_gis_relationship",
                details={"orphan_kind": "dangling_link"},
            ),
            # 6. Repeated pattern
            _mk_issue(
                category="village_without_boundary",
                severity="warning",
                entity_type="village",
                entity_id=701,
                classification="missing_relationship",
            ),
            _mk_issue(
                category="village_without_boundary",
                severity="warning",
                entity_type="village",
                entity_id=702,
                classification="missing_relationship",
            ),
        ]

        clusters = cluster_issues(audit_id, 18, issues)
        strategies = {c["strategy"] for c in clusters}
        self.assertEqual(
            strategies,
            {
                "overlap_connected_component",
                "geometry_relationship",
                "shared_provenance",
                "shared_entities",
                "common_root_cause",
                "repeated_pattern",
            },
        )

        # Every input issue fingerprint is preserved across the clusters
        all_preserved_fps = {fp for c in clusters for fp in c["issue_fingerprints"]}
        expected_fps = {i["fingerprint"] for i in issues}
        self.assertEqual(all_preserved_fps, expected_fps)

        # Verify contract model compatibility
        for c in clusters:
            model = AnomalyCluster(
                cluster_id=c["cluster_id"],
                audit_id=c["audit_id"],
                ac_no=c["ac_no"],
                strategy=c["strategy"],
                issue_ids=c["issue_ids"],
                issue_fingerprints=c["issue_fingerprints"],
                entity_ids=c["entity_ids"],
                probable_root_causes=c["probable_root_causes"],
                severity=c["severity"],
                classification=c["classification"],
                evidence_fingerprint=c["evidence_fingerprint"],
                summary=c["summary"],
            )
            self.assertEqual(len(model.issue_ids), len(model.issue_fingerprints))

    def test_ac18_dense_overlap_scale_3000_issues(self):
        audit_id = uuid4()
        # Simulate AC18 with 3,000 overlap pairs across 60 components of 50 edges each
        issues = []
        for comp in range(60):
            base = comp * 100
            for edge in range(50):
                a_id = base + edge
                b_id = base + edge + 1
                issues.append(
                    _mk_issue(
                        category="village_geometry_overlap",
                        severity="warning",
                        entity_id=a_id,
                        classification="village_polygon_overlap",
                        details={"a_objectid": a_id, "b_objectid": b_id, "iou": 0.15, "relation": "partial_overlap"},
                    )
                )

        t0 = time.perf_counter()
        clusters = cluster_issues(audit_id, 18, issues, max_cluster_size=500)
        elapsed = time.perf_counter() - t0

        self.assertLess(elapsed, 2.0)
        self.assertEqual(len(clusters), 60)
        self.assertTrue(all(c["strategy"] == "overlap_connected_component" for c in clusters))
        self.assertEqual(sum(len(c["issue_ids"]) for c in clusters), 3000)


class GisClusteringPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_persist_and_build_clusters_updates_issue_cluster_id(self):
        audit_id = uuid4()
        issues = [
            _mk_issue(
                category="village_geometry_overlap",
                entity_id=10,
                classification="village_polygon_overlap",
                details={"a_objectid": 10, "b_objectid": 11, "iou": 0.2, "relation": "partial_overlap"},
            ),
            _mk_issue(
                category="village_geometry_overlap",
                entity_id=11,
                classification="village_polygon_overlap",
                details={"a_objectid": 11, "b_objectid": 12, "iou": 0.2, "relation": "partial_overlap"},
            ),
        ]
        session = AsyncMock()
        clusters = cluster_issues(audit_id, 18, issues)
        persisted = await persist_clusters(session, audit_id=audit_id, ac_no=18, clusters=clusters)
        self.assertEqual(len(persisted), 1)
        # Expect: clear cluster_id, delete old clusters, insert new cluster, update issue cluster_id
        self.assertGreaterEqual(session.execute.await_count, 4)

        # build_and_persist_clusters with explicit issues
        session2 = AsyncMock()
        built = await build_and_persist_clusters(session2, audit_id=audit_id, ac_no=18, issues=issues)
        self.assertEqual(len(built), 1)
        self.assertEqual(built[0]["cluster_id"], persisted[0]["cluster_id"])


if __name__ == "__main__":
    unittest.main()
