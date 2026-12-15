"""Unit tests for GIS investigation engine, caching, paths, safety regexes & exception non-suppression."""
from __future__ import annotations

import asyncio
import contextlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.root_admin.services.gis_integrity.ai_providers import (  # noqa: E402
    AiCallResult,
    AiConfig,
    AiProviderFactory,
    AiReasoningOutput,
    ClusterAiReasoningOutput,
)
from app.root_admin.services.gis_integrity.contracts import (  # noqa: E402
    AI_PROPOSED_ACTIONS,
    ISSUE_CLASSIFICATIONS,
    CorrectionProposalPayload,
)
from app.root_admin.services.gis_integrity.investigation import (  # noqa: E402
    InvestigationConfig,
    attempt_deterministic_proposal,
    compute_config_fingerprint,
    compute_evidence_fingerprint,
    run_batch_investigations,
    run_investigation_job,
)
from app.root_admin.services.gis_integrity.reasoning import (  # noqa: E402
    apply_exception_non_suppression_policy,
    build_cluster_evidence_pack,
    check_text_safety,
    validate_ai_output,
)


class _DummyMappingResult:
    def __init__(self, rows=None, scalar_val=None):
        self._rows = rows or []
        self._scalar = scalar_val

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        return self._scalar


class _FakeRuntime:
    def __init__(self, handler):
        self._handler = handler
        self.queries: list[str] = []

    @contextlib.asynccontextmanager
    async def transaction(self):
        runtime = self

        class _Sess:
            async def execute(self, stmt, params=None):
                sql_str = str(stmt)
                runtime.queries.append(sql_str)
                return runtime._handler(sql_str, params)

            async def scalar(self, stmt, params=None):
                sql_str = str(stmt)
                runtime.queries.append(sql_str)
                return runtime._handler(sql_str, params).scalar()

        yield _Sess()


class GisInvestigationUnitTests(unittest.TestCase):
    def test_contracts_literals_and_cluster_ai_schema(self):
        ev_id = str(uuid4())
        for cls_name in ISSUE_CLASSIFICATIONS:
            out = AiReasoningOutput(
                finding_id="finding-1",
                proposed_classification=cls_name,  # type: ignore[arg-type]
                referenced_evidence_ids=[ev_id],
                reasoning_summary="Verified against normalized evidence pack for unit validation.",
                proposed_action_type=AI_PROPOSED_ACTIONS[-1],  # type: ignore[arg-type]
                unresolved_evidence=[],
                requires_manual_verification=True,
                potential_exception_type="historical_boundary_difference",
            )
            self.assertEqual(out.proposed_classification, cls_name)

        clu_out = ClusterAiReasoningOutput(
            finding_id="clu_18_ovl_12345678",
            cluster_id="clu_18_ovl_12345678",
            proposed_classification="village_polygon_overlap",
            referenced_evidence_ids=[ev_id],
            reasoning_summary="Overlap connected component shares census provenance.",
            proposed_action_type="manual_verification",
            unresolved_evidence=[],
            requires_manual_verification=True,
            affected_issue_ids=[str(uuid4())],
            potential_exceptions=["legitimate_shared_geometry"],
        )
        self.assertEqual(clu_out.cluster_id, "clu_18_ovl_12345678")

    def test_extended_safety_regexes_and_exception_non_suppression(self):
        self.assertTrue(check_text_safety("Run SELECT * FROM public.village_boundaries;"))
        self.assertTrue(check_text_safety("Execute ST_MakeValid(ST_GeomFromGeoJSON('{}'))"))
        self.assertTrue(check_text_safety('Replace with {"type":"Polygon","coordinates":[[[77,29]]]}'))
        self.assertEqual(check_text_safety("Boundary matches LGD 123456 in official admin table."), [])

        ev_id = str(uuid4())
        bad_no_action = AiReasoningOutput(
            finding_id="iss-1",
            proposed_classification="valid_cross_district_boundary",
            referenced_evidence_ids=[ev_id],
            reasoning_summary="Looks like a potential enclave; suppressing automatically.",
            proposed_action_type="no_action",
            unresolved_evidence=[],
            requires_manual_verification=False,
            potential_exception_type="delimitation_enclave",
        )
        errs = validate_ai_output(bad_no_action, expected_finding_id="iss-1", valid_evidence_ids={ev_id})
        self.assertTrue(any("auto-suppress" in e for e in errs))

        policy_out = apply_exception_non_suppression_policy(
            {
                "proposed_action_type": "register_cross_district_exception",
                "potential_exception_type": "valid_cross_district_boundary",
                "requires_manual_verification": False,
            },
            verified_exception_present=False,
        )
        self.assertFalse(policy_out["auto_suppressed"])
        self.assertTrue(policy_out["exception_requires_admin_verification"])
        self.assertTrue(policy_out["requires_manual_verification"])

    def test_deterministic_proposals_no_llm(self):
        iid = uuid4()
        ev_id = str(uuid4())
        ev_map = {str(iid): [{"evidence_id": ev_id, "trust_level": "verified_internal", "source_type": "lgd_mapping", "checksum": "abc"}]}

        blank_issue = {
            "issue_id": iid,
            "category": "blank_name_boundary",
            "entity_type": "boundary",
            "entity_id": 5001,
            "eligible": True,
            "classification": "duplicate_or_blank_record",
            "details": {"canonical_target_id": 5002, "fingerprint": "f" * 40, "version": 1},
        }
        prop = attempt_deterministic_proposal([blank_issue], ev_map)
        self.assertIsInstance(prop, CorrectionProposalPayload)
        assert prop is not None
        self.assertEqual(prop.proposal_kind, "blank_name_repair")
        self.assertEqual(prop.eligibility, "executable")
        self.assertEqual(prop.investigation_path, "deterministic")
        self.assertTrue(prop.rollback_capable)

        # Invalid geometry -> preview_only geometry_repair
        inv_geom_issue = {
            "issue_id": iid,
            "category": "invalid_geometry",
            "entity_type": "boundary",
            "entity_id": 5003,
            "eligible": False,
            "classification": "invalid_geometry",
            "details": {"srid": 4326, "fingerprint": "g" * 40},
        }
        prop2 = attempt_deterministic_proposal([inv_geom_issue], ev_map)
        assert prop2 is not None
        self.assertEqual(prop2.proposal_kind, "geometry_repair")
        self.assertEqual(prop2.eligibility, "preview_only")

        # Gap -> no deterministic fabrication
        gap_issue = {
            "issue_id": iid,
            "category": "boundary_gaps",
            "entity_type": "ac",
            "entity_id": 18,
            "eligible": False,
            "classification": "suspected_topology_gap",
            "details": {"fingerprint": "h" * 40},
        }
        self.assertIsNone(attempt_deterministic_proposal([gap_issue], ev_map))

    def test_bounded_cluster_evidence_pack_respects_budget(self):
        issues = [
            {
                "issue_id": uuid4(),
                "category": "village_geometry_overlap",
                "severity": "warning",
                "entity_type": "boundary",
                "entity_id": idx,
                "classification": "village_polygon_overlap",
                "eligible": False,
                "fingerprint": f"{idx:040d}",
                "label": f"Overlap {idx}",
            }
            for idx in range(200)
        ]
        ev_map = {
            str(i["issue_id"]): [
                {
                    "evidence_id": str(uuid4()),
                    "source_type": "spatial_topology",
                    "source_ref": f"vb#{i['entity_id']}",
                    "source_version": "v1",
                    "trust_level": "verified_internal",
                    "record_ids": [f"vb:{i['entity_id']}"],
                    "payload": {"blob": "x" * 400, "gis_object": "SHOULD_BE_STRIPPED"},
                    "checksum": f"chk_{i['entity_id']}",
                }
            ]
            for i in issues
        }
        cluster = {"cluster_id": "clu_18_ovl_deadbeef", "ac_no": 18, "strategy": "overlap_connected_component", "entity_ids": list(range(200)), "probable_root_causes": ["overlap"]}
        pack, kept_ids = build_cluster_evidence_pack(cluster, issues, ev_map, max_chars=4000, max_evidence=30, max_issues=30)
        self.assertLessEqual(len(kept_ids), 30)
        self.assertEqual(pack["total_issues"], 200)
        self.assertNotIn("SHOULD_BE_STRIPPED", str(pack))


class GisInvestigationAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_investigation_job_cache_hit_and_manual_review_and_ai_isolation(self):
        audit_id = uuid4()
        job_id = uuid4()
        iid = uuid4()
        ev_id = str(uuid4())
        gap_issue = {
            "issue_id": iid,
            "audit_id": audit_id,
            "category": "boundary_gaps",
            "severity": "warning",
            "entity_type": "ac",
            "entity_id": 18,
            "label": "AC 18 uncovered",
            "eligible": False,
            "status": "open",
            "classification": "suspected_topology_gap",
            "details": {"fingerprint": "a" * 40},
            "fingerprint": "a" * 40,
        }
        ev_rows = [
            {
                "evidence_id": ev_id,
                "audit_id": audit_id,
                "issue_id": iid,
                "ac_no": 18,
                "source_type": "aggregate_integrity_check",
                "source_ref": "audit_check#boundary_gaps:ac:18",
                "source_version": "spatial_v2",
                "trust_level": "verified_internal",
                "record_ids": ["ac:18"],
                "payload": {"uncovered_km2": 1.2},
                "checksum": "chk123",
            }
        ]

        # 1. AI provider failure -> isolates failure and falls back to manual_review (no crash!)
        def handler_ai_fail(sql: str, params):
            if "FROM public.gis_investigations" in sql and "job_id =" in sql:
                return _DummyMappingResult([])
            if "SELECT requested_by FROM public.gis_jobs" in sql:
                return _DummyMappingResult(scalar_val=1)
            if "SELECT cancel_requested" in sql:
                return _DummyMappingResult(scalar_val=False)
            if "FROM public.gis_integrity_issues" in sql and "SELECT" in sql:
                return _DummyMappingResult([gap_issue])
            if "FROM public.ac a" in sql:
                return _DummyMappingResult([{"ac_no": 18, "ac_name": "AC 18", "district_code": 1, "geojson_name": None, "geojson_properties": {}, "district_name": "Dist", "district_lgd": 100, "district_source_props": {}}])
            if "FROM public.gis_evidence" in sql:
                return _DummyMappingResult(ev_rows)
            if "FROM public.gis_verified_exceptions" in sql:
                return _DummyMappingResult(scalar_val=0)
            if "FROM public.gis_investigations" in sql and "evidence_fingerprint" in sql:
                return _DummyMappingResult([])
            return _DummyMappingResult([])

        rt = _FakeRuntime(handler_ai_fail)
        cfg_env = AiConfig(
            enabled=True,
            mode="hybrid",
            default_provider="gemini",
            gemini_model="gemini-2.5-flash",
            openai_model="gpt-4o-mini",
            timeout_seconds=10.0,
            max_concurrency=2,
            fallback_enabled=False,
            gemini_configured=True,
            openai_configured=False,
        )
        factory = AiProviderFactory(cfg_env)
        with patch.object(
            factory,
            "invoke_with_retry",
            AsyncMock(return_value=AiCallResult(provider="gemini", model="gemini-2.5-flash", ok=False, error="503 unavailable")),
        ):
            res = await run_investigation_job(
                runtime=rt,
                job_id=job_id,
                audit_id=audit_id,
                ac_no=18,
                cluster_id=None,
                issue_ids=[iid, iid],  # duplicate issue_ids deduped
                path_hint="ai_assisted",
                scope_type="investigation",
                ai_mode="hybrid",
                ai_provider="gemini",
                ai_model="gemini-2.5-flash",
                factory=factory,
                progress=AsyncMock(),
                db_sem=asyncio.Semaphore(2),
            )
        self.assertEqual(res["path"], "manual_review")
        self.assertEqual(res["proposal"], {})
        self.assertTrue(res["missing_evidence"])
        self.assertEqual(res["issue_count"], 1)

        # 2. Cache hit test
        cached_inv_id = uuid4()

        def handler_cache_hit(sql: str, params):
            if "FROM public.gis_investigations" in sql and "evidence_fingerprint" in sql:
                return _DummyMappingResult(
                    [
                        {
                            "investigation_id": cached_inv_id,
                            "path": "deterministic",
                            "status": "completed",
                            "proposal": {"proposal_kind": "blank_name_repair"},
                            "missing_evidence": [],
                            "result": {"cached_sample": True},
                        }
                    ]
                )
            return handler_ai_fail(sql, params)

        rt2 = _FakeRuntime(handler_cache_hit)
        res_cached = await run_investigation_job(
            runtime=rt2,
            job_id=job_id,
            audit_id=audit_id,
            ac_no=18,
            cluster_id=None,
            issue_ids=[iid],
            path_hint=None,
            scope_type="investigation",
            ai_mode="deterministic",
            ai_provider=None,
            ai_model=None,
            factory=factory,
            progress=AsyncMock(),
            db_sem=asyncio.Semaphore(2),
        )
        self.assertTrue(res_cached["cached"])
        self.assertEqual(res_cached["status"], "cached")
        self.assertEqual(res_cached["investigation_id"], str(cached_inv_id))

        # 3. Untrusted-only evidence AI response -> downgraded to manual_review
        untrusted_ev_id = str(uuid4())
        ev_rows_untrusted = [{**ev_rows[0], "evidence_id": untrusted_ev_id, "trust_level": "untrusted_external"}]

        def handler_untrusted(sql: str, params):
            if "FROM public.gis_evidence" in sql:
                return _DummyMappingResult(ev_rows_untrusted)
            return handler_ai_fail(sql, params)

        rt3 = _FakeRuntime(handler_untrusted)
        ai_ok = AiCallResult(
            provider="gemini",
            model="gemini-2.5-flash",
            ok=True,
            parsed=AiReasoningOutput(
                finding_id=str(iid),
                proposed_classification="incorrect_ac_geometry",
                referenced_evidence_ids=[untrusted_ev_id],
                reasoning_summary="Proposing territory transfer solely from external metadata.",
                proposed_action_type="transfer_territory",
                unresolved_evidence=[],
                requires_manual_verification=False,
            ),
            total_tokens=100,
            estimated_cost_usd=0.0001,
        )
        with patch.object(factory, "invoke_with_retry", AsyncMock(return_value=ai_ok)):
            res_untrusted = await run_investigation_job(
                runtime=rt3,
                job_id=job_id,
                audit_id=audit_id,
                ac_no=18,
                cluster_id=None,
                issue_ids=[iid],
                path_hint="ai_assisted",
                scope_type="investigation",
                ai_mode="hybrid",
                ai_provider="gemini",
                ai_model="gemini-2.5-flash",
                factory=factory,
                progress=AsyncMock(),
                db_sem=asyncio.Semaphore(2),
            )
        self.assertEqual(res_untrusted["path"], "manual_review")
        self.assertEqual(res_untrusted["proposal"], {})

        # 4. Batch investigations isolate per-item exceptions
        with patch(
            "app.root_admin.services.gis_integrity.investigation.run_investigation_job",
            AsyncMock(side_effect=[{"audit_id": str(audit_id), "investigation_id": "1", "cost_metrics": {"total_tokens": 10, "estimated_cost_usd": 0.001}}, RuntimeError("boom")]),
        ):
            batch_res = await run_batch_investigations(
                runtime=rt,
                audit_id=audit_id,
                ac_no=18,
                requests=[{"cluster_id": "c1"}, {"cluster_id": "c2"}],
                config=InvestigationConfig(max_concurrency=2),
            )
        self.assertEqual(batch_res["succeeded"], 1)
        self.assertEqual(batch_res["failed"], 1)
        self.assertEqual(batch_res["total_tokens"], 10)

    def test_fingerprint_determinism(self):
        iid = uuid4()
        issues = [{"issue_id": iid, "category": "c", "classification": "insufficient_evidence", "eligible": False, "fingerprint": "x" * 40}]
        ev = {str(iid): [{"source_type": "official_admin_geography", "trust_level": "authoritative", "checksum": "123"}]}
        f1 = compute_evidence_fingerprint(18, issues, ev)
        f2 = compute_evidence_fingerprint(18, issues, ev)
        self.assertEqual(f1, f2)
        c1 = compute_config_fingerprint(ai_mode="hybrid", ai_provider="gemini", ai_model="gemini-2.5-flash", path_hint=None, cfg=InvestigationConfig())
        c2 = compute_config_fingerprint(ai_mode="deterministic", ai_provider="gemini", ai_model="gemini-2.5-flash", path_hint=None, cfg=InvestigationConfig())
        self.assertNotEqual(c1, c2)

    async def test_preview_new_kind_normalizes_evidence_ref_models(self):
        from app.root_admin.routes.gis_integrity import Preview
        from app.root_admin.services.gis_integrity.contracts import EvidenceRef
        from app.root_admin.services.gis_integrity.corrections import _preview_new_kind

        iid = uuid4()
        ev_id = str(uuid4())
        req = Preview(
            ac_no=18,
            audit_id=uuid4(),
            kind="geometry_repair",
            issue_ids=[iid],
            reason="Regression check for EvidenceRef serialization in proposal preview",
            evidence_refs=[EvidenceRef(evidence_id=ev_id, trust_level="verified_internal", source_type="investigation")],
            allow_preview_only=True,
        )
        fake_state = {
            "objectid": 777,
            "ac_no": 18,
            "district_code": 1,
            "name": "Test",
            "srid": 4326,
            "valid": False,
            "empty": False,
            "row_fingerprint": "r" * 32,
            "geometry_fingerprint": "g" * 32,
            "current_version_no": 1,
        }
        fake_eval = {
            "eligibility": "executable",
            "risk": "low",
            "state": fake_state,
            "repaired_ewkb_hex": "0106",
            "after_geometry_fingerprint": "a" * 32,
            "before_metrics": {},
            "after_metrics": {},
            "area_delta_m2": 0.0,
            "topology_ok": True,
            "before_geojson": None,
            "after_geojson": None,
            "rejection_reasons": [],
        }
        sess = AsyncMock()
        with (
            patch("app.root_admin.services.gis_integrity.corrections._load_issue_evidence_map", AsyncMock(return_value={})),
            patch("app.root_admin.services.gis_integrity.corrections.evaluate_geometry_repair", AsyncMock(return_value=fake_eval)),
            patch("app.root_admin.services.gis_integrity.corrections._retained_new_kind", AsyncMock(return_value={})),
        ):
            _snap, _sum, prop_doc, _imp, elig, _risk, status = await _preview_new_kind(
                sess,
                plan_id=uuid4(),
                ac_no=18,
                kind="geometry_repair",
                audit_id=req.audit_id,
                selected=[{"issue_id": iid, "entity_type": "boundary", "entity_id": 777, "details": {}}],
                issue_ids=[str(iid)],
                before={"boundaries": {"count": 1}, "elections": []},
                request=req,
            )
        self.assertEqual(elig, "executable")
        self.assertEqual(status, "draft")
        self.assertIn(ev_id, prop_doc["supporting_evidence_ids"])

    async def test_worker_failed_investigation_preserves_parent_audit(self):
        worker_root = ROOT / "workers" / "gis_worker"
        if str(worker_root) not in sys.path:
            sys.path.insert(0, str(worker_root))
        from gis_worker.config import WorkerConfig
        from gis_worker.orchestrator import GisWorkerOrchestrator

        rt = _FakeRuntime(lambda _sql, _params: _DummyMappingResult([]))
        q = AsyncMock()
        q.backend_name = "postgres"
        q.heartbeat = AsyncMock(return_value=True)
        q.fail_or_retry = AsyncMock(return_value="failed")
        orch = GisWorkerOrchestrator(rt, config=WorkerConfig.from_env("test-worker"), queue=q)
        job = {
            "job_id": uuid4(),
            "lease_id": uuid4(),
            "fencing_token": 1,
            "correlation_id": uuid4(),
            "scope_type": "cluster_investigation",
            "ac_no": 18,
            "audit_id": uuid4(),
            "payload": {"cluster_id": "clu_18_missing"},
        }
        with patch.object(orch, "_run_investigation_job", AsyncMock(side_effect=ValueError("Cluster not found"))):
            await orch.execute_job(job)
        q.fail_or_retry.assert_awaited_once()
        self.assertFalse(any("gis_integrity_audits" in sql for sql in rt.queries))


if __name__ == "__main__":
    unittest.main()
