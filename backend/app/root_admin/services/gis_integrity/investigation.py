"""Investigation orchestrator (deterministic / ai_assisted / manual_review) for GIS Integrity P2–P7.

Provides:
- Deterministic rule-based proposals (no LLM) when verified evidence is sufficient
- AI-assisted bounded evidence-pack reasoning with strict output & evidence validation
- Manual-review fallback explaining missing evidence without fabricating corrections
- Caching keyed by (evidence_fingerprint, config_fingerprint) matching uq_gis_investigations_cache
- Configurable concurrency, token bounds, dedupe, timeouts, retries, cooperative cancellation,
  cost metrics, failure isolation, and idempotent job execution
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import insert, text, update
from sqlalchemy.exc import IntegrityError

from electoral_db.models import GIS_AI_RUNS_TABLE as AR, GIS_INVESTIGATIONS_TABLE as INV
from .ai_providers import (
    AiCallResult,
    AiModeName,
    AiProviderFactory,
    AiProviderName,
    AiReasoningOutput,
    redact_secrets,
)
from .common import one, rows, serialize
from .contracts import (
    CorrectionProposalPayload,
    InvestigationPath,
    PlanKind,
    RiskClass,
)
from .queue import JobCancelledError
from .reasoning import (
    _SYSTEM_PROMPT,
    _build_cluster_user_prompt,
    _build_user_prompt,
    apply_exception_non_suppression_policy,
    build_cluster_evidence_pack,
    check_text_safety,
    gather_and_persist_issue_evidence,
    investigate_cluster_with_ai,
    validate_ai_output,
)

_PROMPT_SCHEMA_VERSION = "p2p7-inv-v1"

_TRUST_WEIGHT = {"authoritative": 2, "verified_internal": 1, "untrusted_external": 0}

_ACTION_TO_PLAN_KIND: dict[str, PlanKind] = {
    "transfer_territory": "ac_boundary_transfer",
    "retire_duplicate": "duplicate_cleanup",
    "repair_blank_name": "blank_name_repair",
    "fix_district_assignment": "district_assignment_fix",
    "relink_village": "boundary_village_link",
    "geometry_make_valid": "geometry_repair",
    "normalize_srid": "srid_normalization",
    "fix_orphan_link": "orphan_relationship_fix",
    "correct_lgd_association": "lgd_association_fix",
    "replace_village_boundary": "village_boundary_replace",
    "propose_typed_batch": "typed_batch_correction",
}

_ROLLBACK_CAPABLE_KINDS = frozenset(
    {
        "duplicate_cleanup",
        "blank_name_repair",
        "ac_boundary_transfer",
        "district_assignment_fix",
        "composite_ac_repair",
        "geometry_repair",
        "srid_normalization",
        "village_boundary_replace",
        "typed_batch_correction",
    }
)


@dataclass(frozen=True)
class InvestigationConfig:
    max_concurrency: int = 3
    max_prompt_chars: int = 16000
    max_output_tokens: int = 1200
    max_evidence_items: int = 40
    max_issues_per_pack: int = 40
    timeout_seconds: float = 30.0
    max_retries: int = 2
    cache_enabled: bool = True

    @classmethod
    def from_env(cls) -> "InvestigationConfig":
        return cls(
            max_concurrency=max(1, min(16, int(os.getenv("GIS_INVESTIGATION_MAX_CONCURRENCY", "3") or "3"))),
            max_prompt_chars=max(2000, min(60000, int(os.getenv("GIS_INVESTIGATION_MAX_PROMPT_CHARS", "16000") or "16000"))),
            max_output_tokens=max(256, min(8192, int(os.getenv("GIS_INVESTIGATION_MAX_OUTPUT_TOKENS", "1200") or "1200"))),
            max_evidence_items=max(5, min(100, int(os.getenv("GIS_INVESTIGATION_MAX_EVIDENCE_ITEMS", "40") or "40"))),
            max_issues_per_pack=max(5, min(200, int(os.getenv("GIS_INVESTIGATION_MAX_ISSUES_PER_PACK", "40") or "40"))),
            timeout_seconds=max(3.0, min(120.0, float(os.getenv("GIS_INVESTIGATION_TIMEOUT_SECONDS", "30") or "30"))),
            max_retries=max(0, min(5, int(os.getenv("GIS_INVESTIGATION_MAX_RETRIES", "2") or "2"))),
            cache_enabled=os.getenv("GIS_INVESTIGATION_CACHE_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on"),
        )


def compute_evidence_fingerprint(
    ac_no: int,
    issues: list[dict[str, Any]],
    evidence_by_issue: dict[str, list[dict[str, Any]]],
    *,
    cluster: dict[str, Any] | None = None,
) -> str:
    """Deterministic fingerprint over target issues, classifications, and evidence checksums."""
    issue_sigs = sorted(
        f"{i.get('fingerprint') or i['issue_id']}:{i.get('category')}:{i.get('classification')}:{bool(i.get('eligible'))}"
        for i in issues
    )
    ev_sigs: list[str] = []
    for i in issues:
        for ev in evidence_by_issue.get(str(i["issue_id"]), []):
            ev_sigs.append(f"{ev.get('source_type')}:{ev.get('trust_level')}:{ev.get('checksum') or ''}")
    ev_sigs = sorted(set(ev_sigs))
    payload = {
        "ac_no": int(ac_no),
        "cluster_strategy": cluster.get("strategy") if cluster else None,
        "cluster_ev_fp": cluster.get("evidence_fingerprint") if cluster else None,
        "issues": issue_sigs,
        "evidence": ev_sigs,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def compute_config_fingerprint(
    *,
    ai_mode: str,
    ai_provider: str | None,
    ai_model: str | None,
    path_hint: str | None,
    cfg: InvestigationConfig,
) -> str:
    payload = {
        "v": _PROMPT_SCHEMA_VERSION,
        "ai_mode": ai_mode,
        "ai_provider": ai_provider,
        "ai_model": ai_model,
        "path_hint": path_hint,
        "max_prompt_chars": cfg.max_prompt_chars,
        "max_output_tokens": cfg.max_output_tokens,
        "max_evidence_items": cfg.max_evidence_items,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _dedupe_issue_ids(issue_ids: list[Any]) -> list[UUID]:
    seen: set[UUID] = set()
    out: list[UUID] = []
    for raw in issue_ids:
        uid = raw if isinstance(raw, UUID) else UUID(str(raw))
        if uid not in seen:
            seen.add(uid)
            out.append(uid)
    return out


def _verified_evidence_ids(issues: list[dict[str, Any]], evidence_by_issue: dict[str, list[dict[str, Any]]]) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()
    for iss in issues:
        for ev in evidence_by_issue.get(str(iss["issue_id"]), []):
            if ev.get("trust_level") in ("authoritative", "verified_internal"):
                eid = str(ev["evidence_id"])
                if eid not in seen:
                    seen.add(eid)
                    ids.append(eid)
    return ids[:200]


def _collect_versions(issues: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    geom_versions: dict[str, Any] = {}
    rec_versions: dict[str, Any] = {}
    for iss in issues[:200]:
        details = iss.get("details") or {}
        if not isinstance(details, dict):
            continue
        eid = str(iss.get("entity_id"))
        if details.get("ac_fingerprint"):
            geom_versions[f"ac:{iss.get('entity_id')}"] = details["ac_fingerprint"]
        if details.get("fingerprint"):
            rec_versions[f"{iss.get('entity_type')}:{eid}"] = details["fingerprint"]
        if details.get("version") is not None:
            geom_versions[f"vb:{eid}:version"] = details["version"]
    return geom_versions, rec_versions


def _extract_entity_ids(issues: list[dict[str, Any]]) -> list[int]:
    out: set[int] = set()
    for iss in issues:
        if iss.get("entity_id") is not None:
            out.add(int(iss["entity_id"]))
        details = iss.get("details") or {}
        if isinstance(details, dict):
            for k in ("a_objectid", "b_objectid", "canonical_id", "canonical_target_id", "village_id", "boundary_objectid", "target_ac_no", "target_district_code"):
                v = details.get(k)
                if isinstance(v, int):
                    out.add(v)
            for oid in (details.get("boundary_objectids") or [])[:100]:
                if isinstance(oid, int):
                    out.add(oid)
    return sorted(out)[:5000]


def _missing_evidence_for_issues(issues: list[dict[str, Any]], *, extra_reason: str | None = None) -> list[str]:
    missing: list[str] = []
    for iss in issues[:50]:
        cat = str(iss.get("category") or "")
        cls = str(iss.get("classification") or "")
        details = iss.get("details") or {}
        if isinstance(details, dict):
            for m in details.get("missing_evidence") or []:
                missing.append(str(m))
        if cat == "boundary_gaps" or cls in ("suspected_topology_gap", "incomplete_source_coverage", "potential_legitimate_gap"):
            missing.append("Authoritative village/cadastral coverage confirmation for uncovered AC area (auto-fill prohibited)")
        elif cat == "sliver_polygon" or cls == "sliver_geometry":
            missing.append("Verified cadastral survey confirming whether sliver is an artifact or valid parcel (auto-delete prohibited)")
        elif cat == "polling_station_spatial" or cls == "polling_station_spatial_discrepancy":
            missing.append("Returning Officer field verification of polling station coordinates and village assignment (auto-relocate prohibited)")
        elif cat == "village_geometry_overlap" or cls == "village_polygon_overlap":
            missing.append("Authoritative LGD/Revenue boundary confirmation resolving overlap (IoU-only deletion prohibited)")
        elif cat == "blank_name_boundary":
            missing.append("Single canonical named polygon with matching Vill_LGD in the same AC without blocking dependencies")
        elif cat in ("cross_ac_duplicate", "same_ac_duplicate", "unresolved_placeholder"):
            missing.append("Verified non-placeholder canonical boundary match with zero blocking FK/audit references")
        elif cat == "district_ac_mismatch":
            missing.append("Official ECI delimitation order or Root Admin verified cross-district exception")
        elif cls in (
            "boundary_version_inconsistency",
            "election_year_boundary_mismatch",
            "historical_association_conflict",
            "rural_urban_classification_conflict",
            "admin_entity_classification_conflict",
            "source_provenance_mismatch",
            "insufficient_evidence",
        ):
            missing.append(f"Authoritative historical/administrative source record for {cls}")
        else:
            missing.append(f"Verified administrative/spatial evidence for {cat or cls}")
    if extra_reason:
        missing.append(extra_reason)
    return list(dict.fromkeys(missing))[:30]


def attempt_deterministic_proposal(
    issues: list[dict[str, Any]],
    evidence_by_issue: dict[str, list[dict[str, Any]]],
) -> CorrectionProposalPayload | None:
    """Build a typed CorrectionProposalPayload without LLM when verified evidence is sufficient."""
    if not issues:
        return None
    verified_ev = _verified_evidence_ids(issues, evidence_by_issue)
    if not verified_ev:
        return None

    # Single or homogeneous group rules
    cats = {str(i.get("category") or "") for i in issues}
    classes = {str(i.get("classification") or "") for i in issues}
    geom_versions, rec_versions = _collect_versions(issues)
    issue_uuids = [UUID(str(i["issue_id"])) for i in issues[:500]]
    entity_ids = _extract_entity_ids(issues)

    # 1. Verified blank_name_boundary batch/single
    if cats == {"blank_name_boundary"} and all(bool(i.get("eligible")) and (i.get("details") or {}).get("canonical_target_id") for i in issues):
        return CorrectionProposalPayload(
            proposal_kind="blank_name_repair",
            affected_issue_ids=issue_uuids,
            affected_entity_ids=entity_ids,
            supporting_evidence_ids=verified_ev,
            source_geometry_versions=geom_versions,
            source_record_versions=rec_versions,
            expected_changes={
                "operation": "retire_verified_blank_boundaries_and_relink",
                "count": len(issue_uuids),
                "target_ids": [int((i.get("details") or {})["canonical_target_id"]) for i in issues[:50]],
            },
            eligibility="executable",
            risk="low",
            validation_requirements=["no_non_link_fk_dependencies", "lgd_match_verified", "post_repair_audit"],
            manual_review_requirements=["Root Admin plan preview, validate, and explicit approval required"],
            rollback_capable=True,
            investigation_path="deterministic",
            confidence_note="All selected blank-name boundaries have verified single-canonical Vill_LGD matches in the same AC.",
        )

    # 2. Verified exact/canonical duplicates
    if cats <= {"cross_ac_duplicate", "same_ac_duplicate"} and all(
        bool(i.get("eligible")) and (i.get("details") or {}).get("canonical_verified") and (i.get("details") or {}).get("canonical_id")
        for i in issues
    ):
        return CorrectionProposalPayload(
            proposal_kind="duplicate_cleanup",
            affected_issue_ids=issue_uuids,
            affected_entity_ids=entity_ids,
            supporting_evidence_ids=verified_ev,
            source_geometry_versions=geom_versions,
            source_record_versions=rec_versions,
            expected_changes={
                "operation": "retire_verified_placeholder_duplicates",
                "count": len(issue_uuids),
                "canonical_ids": sorted({int((i.get("details") or {})["canonical_id"]) for i in issues[:50]}),
            },
            eligibility="executable",
            risk="low",
            validation_requirements=["st_equals_canonical", "zero_blocking_dependencies", "election_totals_preserved"],
            manual_review_requirements=["Root Admin plan preview, validate, and explicit approval required"],
            rollback_capable=True,
            investigation_path="deterministic",
            confidence_note="Placeholder duplicates match verified non-placeholder canonical geometries with zero dependencies.",
        )

    # 3. Verified AC territory transfer candidate
    if cats == {"ac_territory_transfer_candidate"} and len(issues) == 1 and bool(issues[0].get("eligible")):
        d = issues[0].get("details") or {}
        if d.get("target_ac_no") and d.get("boundary_objectids"):
            return CorrectionProposalPayload(
                proposal_kind="ac_boundary_transfer",
                affected_issue_ids=issue_uuids,
                affected_entity_ids=entity_ids,
                supporting_evidence_ids=verified_ev,
                source_geometry_versions=geom_versions,
                source_record_versions=rec_versions,
                expected_changes={
                    "operation": "transfer_verified_enclave_territory",
                    "from_ac_no": d.get("ac_no"),
                    "target_ac_no": d.get("target_ac_no"),
                    "transfer_area_km2": d.get("transfer_area_km2"),
                    "boundary_objectids": d.get("boundary_objectids"),
                },
                eligibility="executable",
                risk="medium",
                validation_requirements=["union_conservation", "after_ac_valid_nonempty", "election_totals_preserved"],
                manual_review_requirements=["Root Admin confirmation phrase and post-transfer re-audit required"],
                rollback_capable=True,
                investigation_path="deterministic",
                confidence_note="LGD-verified target AC territory with valid post-transfer AC geometries.",
            )

    # 4. Verified district assignment fix (never for valid_cross_district_boundary!)
    if cats == {"district_ac_mismatch"} and all(
        bool(i.get("eligible"))
        and i.get("classification") == "incorrect_district_geometry"
        and (i.get("details") or {}).get("target_district_code") is not None
        for i in issues
    ):
        return CorrectionProposalPayload(
            proposal_kind="district_assignment_fix",
            affected_issue_ids=issue_uuids,
            affected_entity_ids=entity_ids,
            supporting_evidence_ids=verified_ev,
            source_geometry_versions=geom_versions,
            source_record_versions=rec_versions,
            expected_changes={
                "operation": "align_boundary_district_code_with_ac_and_source_lgd",
                "count": len(issue_uuids),
            },
            eligibility="executable",
            risk="low",
            validation_requirements=["source_dist_lgd_matches_ac_district", "outside_district_under_threshold"],
            manual_review_requirements=["Root Admin preview and approval required"],
            rollback_capable=True,
            investigation_path="deterministic",
            confidence_note="Source Dist_LGD matches AC district and geometry lies within AC district.",
        )

    # 5. Composite AC repair (transfer + verified blanks/duplicates)
    if cats <= {"ac_territory_transfer_candidate", "blank_name_boundary", "cross_ac_duplicate", "same_ac_duplicate"} and any(
        c == "ac_territory_transfer_candidate" for c in cats
    ) and all(bool(i.get("eligible")) for i in issues):
        return CorrectionProposalPayload(
            proposal_kind="composite_ac_repair",
            affected_issue_ids=issue_uuids,
            affected_entity_ids=entity_ids,
            supporting_evidence_ids=verified_ev,
            source_geometry_versions=geom_versions,
            source_record_versions=rec_versions,
            expected_changes={"operation": "composite_ac_transfer_and_duplicate_cleanup", "count": len(issue_uuids)},
            eligibility="executable",
            risk="medium",
            validation_requirements=["union_conservation", "zero_blocking_dependencies", "election_totals_preserved"],
            manual_review_requirements=["Root Admin composite plan preview, validate, and explicit approval required"],
            rollback_capable=True,
            investigation_path="deterministic",
            confidence_note="All issues in composite set are deterministically verified and eligible.",
        )

    # 6. Invalid geometry repair (preview_only: ST_MakeValid candidate)
    if (cats == {"invalid_geometry"} or classes == {"invalid_geometry"}) and all(
        i.get("entity_type") == "boundary" and (i.get("details") or {}).get("srid") in (None, 4326) for i in issues
    ):
        return CorrectionProposalPayload(
            proposal_kind="geometry_repair",
            affected_issue_ids=issue_uuids,
            affected_entity_ids=entity_ids,
            supporting_evidence_ids=verified_ev,
            source_geometry_versions=geom_versions,
            source_record_versions=rec_versions,
            expected_changes={"operation": "make_valid_boundary_geometry", "count": len(issue_uuids)},
            eligibility="preview_only",
            risk="medium",
            validation_requirements=["postgis_st_isvalid", "area_delta_within_tolerance", "no_overlap_regression"],
            manual_review_requirements=["Inspect before/after area delta and validity reason in preview"],
            rollback_capable=True,
            investigation_path="deterministic",
            confidence_note="Deterministic ST_MakeValid repair candidate requiring Root Admin preview validation.",
        )

    # 7. SRID normalization (when non-4326 SRID detected)
    if all(
        ((i.get("details") or {}).get("srid") not in (None, 4326))
        or ("incorrect_srid" in ((i.get("details") or {}).get("problems") or []))
        for i in issues
    ):
        return CorrectionProposalPayload(
            proposal_kind="srid_normalization",
            affected_issue_ids=issue_uuids,
            affected_entity_ids=entity_ids,
            supporting_evidence_ids=verified_ev,
            source_geometry_versions=geom_versions,
            source_record_versions=rec_versions,
            expected_changes={"operation": "normalize_srid_to_4326", "count": len(issue_uuids)},
            eligibility="preview_only",
            risk="low",
            validation_requirements=["st_srid_4326", "postgis_st_isvalid", "bounds_within_state"],
            manual_review_requirements=["Verify transformed coordinates match AC bounding box"],
            rollback_capable=True,
            investigation_path="deterministic",
            confidence_note="Non-4326 SRID detected; deterministic normalization to EPSG:4326 available for preview.",
        )

    # 8. Orphan relationship fix
    if cats == {"orphan_gis_relationship"}:
        return CorrectionProposalPayload(
            proposal_kind="orphan_relationship_fix",
            affected_issue_ids=issue_uuids,
            affected_entity_ids=entity_ids,
            supporting_evidence_ids=verified_ev,
            source_geometry_versions=geom_versions,
            source_record_versions=rec_versions,
            expected_changes={"operation": "cleanup_or_relink_orphan_boundary_reference", "count": len(issue_uuids)},
            eligibility="preview_only",
            risk="medium",
            validation_requirements=["fk_referential_integrity", "election_booths_unimpacted"],
            manual_review_requirements=["Confirm whether dangling link should be removed or relinked"],
            rollback_capable=False,
            investigation_path="deterministic",
            confidence_note="Dangling FK/link detected with verified DB relationship evidence.",
        )

    return None


def _select_path(
    *,
    path_hint: str | None,
    ai_mode: str,
    issues: list[dict[str, Any]],
    deterministic_proposal: CorrectionProposalPayload | None,
) -> InvestigationPath:
    if path_hint in ("deterministic", "ai_assisted", "manual_review"):
        if path_hint == "deterministic":
            return "deterministic" if deterministic_proposal is not None else "manual_review"
        return path_hint  # type: ignore[return-value]

    if deterministic_proposal is not None and ai_mode != "full_ai":
        return "deterministic"

    if ai_mode == "deterministic":
        return "manual_review"

    # Never invoke AI only to guess on purely insufficient_evidence AC missing-history markers
    if all(i.get("classification") == "insufficient_evidence" for i in issues):
        return "manual_review"

    return "ai_assisted"


def _build_ai_proposal(
    parsed: AiReasoningOutput,
    *,
    issues: list[dict[str, Any]],
    evidence_by_issue: dict[str, list[dict[str, Any]]],
    verified_exception_present: bool,
) -> tuple[CorrectionProposalPayload | None, list[str]]:
    """Convert validated AI output into a safe non-executable (preview_only/manual_review) proposal."""
    if parsed.requires_manual_verification or parsed.proposed_action_type in ("manual_verification", "no_action", "register_cross_district_exception"):
        return None, list(parsed.unresolved_evidence or [])

    plan_kind = _ACTION_TO_PLAN_KIND.get(parsed.proposed_action_type)
    if not plan_kind:
        return None, list(parsed.unresolved_evidence or [])

    # Verify at least one cited evidence_id is authoritative or verified_internal
    ev_lookup: dict[str, dict[str, Any]] = {}
    for iss in issues:
        for ev in evidence_by_issue.get(str(iss["issue_id"]), []):
            ev_lookup[str(ev["evidence_id"])] = ev

    cited_trust = [_TRUST_WEIGHT.get(str((ev_lookup.get(eid) or {}).get("trust_level") or ""), 0) for eid in parsed.referenced_evidence_ids]
    if not any(w >= 1 for w in cited_trust):
        return None, [
            *list(parsed.unresolved_evidence or []),
            "AI referenced only untrusted_external metadata; authoritative or verified_internal evidence required.",
        ]

    # Safety check on summary text before storing
    if check_text_safety(parsed.reasoning_summary):
        return None, ["Rejected unsafe text directives in AI summary."]

    geom_versions, rec_versions = _collect_versions(issues)
    risk: RiskClass = "medium" if plan_kind in ("ac_boundary_transfer", "village_boundary_replace", "typed_batch_correction") else "low"
    # AI confidence NEVER authorizes apply -> always preview_only at highest!
    return (
        CorrectionProposalPayload(
            proposal_kind=plan_kind,
            affected_issue_ids=[UUID(str(i["issue_id"])) for i in issues[:500]],
            affected_entity_ids=_extract_entity_ids(issues),
            supporting_evidence_ids=list(parsed.referenced_evidence_ids[:200]),
            source_geometry_versions=geom_versions,
            source_record_versions=rec_versions,
            expected_changes={
                "proposed_action_type": parsed.proposed_action_type,
                "proposed_classification": parsed.proposed_classification,
                "issue_count": len(issues),
                "ai_verified_evidence_count": sum(1 for w in cited_trust if w >= 1),
            },
            eligibility="preview_only",
            risk=risk,
            validation_requirements=["root_admin_preview_validation", "postgis_topology_and_totals_check"],
            manual_review_requirements=[
                "AI-assisted proposal requires Root Admin review, preview, validate, and explicit approval",
                *(["Verify potential exception; never auto-suppress"] if parsed.potential_exception_type and not verified_exception_present else []),
            ],
            rollback_capable=plan_kind in _ROLLBACK_CAPABLE_KINDS,
            investigation_path="ai_assisted",
            confidence_note=parsed.reasoning_summary[:1000],
        ),
        list(parsed.unresolved_evidence or []),
    )


async def _check_not_cancelled(session, job_id: UUID | None) -> None:
    if job_id is None:
        return
    cancelled = await session.scalar(
        text("SELECT cancel_requested FROM public.gis_jobs WHERE job_id = :jid"),
        {"jid": job_id},
    )
    if cancelled:
        raise JobCancelledError(f"Cancellation requested on gis_job {job_id}")


async def _lookup_cached_investigation(
    session,
    *,
    evidence_fingerprint: str,
    config_fingerprint: str,
) -> dict[str, Any] | None:
    row = await one(
        session,
        """
        SELECT * FROM public.gis_investigations
        WHERE evidence_fingerprint = :efp
          AND config_fingerprint = :cfp
          AND status IN ('completed', 'cached')
        ORDER BY created_at DESC
        LIMIT 1
        """,
        efp=evidence_fingerprint,
        cfp=config_fingerprint,
    )
    return dict(row) if row else None


async def run_investigation_job(
    *,
    runtime,
    job_id,
    audit_id,          # UUID
    ac_no: int,
    cluster_id: str | None = None,
    issue_ids: list | None = None,   # UUIDs
    path_hint: str | None = None,
    scope_type: str = "investigation",   # "investigation" | "cluster_investigation"
    ai_mode: str = "hybrid",
    ai_provider: str | None = None,
    ai_model: str | None = None,
    factory: AiProviderFactory | None = None,
    progress=None,     # async (value: int, phase: str) -> None
    db_sem=None,       # asyncio.Semaphore
    config: InvestigationConfig | None = None,
) -> dict[str, Any]:
    """Execute an idempotent, cached, failure-isolated GIS investigation job."""
    cfg = config or InvestigationConfig.from_env()
    ai_factory = factory or AiProviderFactory()
    sem = db_sem if db_sem is not None else contextlib.nullcontext()
    audit_uuid = audit_id if isinstance(audit_id, UUID) else UUID(str(audit_id))
    job_uuid = (job_id if isinstance(job_id, UUID) else UUID(str(job_id))) if job_id is not None else None
    deduped_issue_ids = _dedupe_issue_ids(issue_ids or [])

    async def _prog(val: int, phase: str) -> None:
        if progress is not None:
            await progress(val, phase)

    await _prog(15, "Loading audit issues, cluster & normalized evidence")

    # Step 1 (short TX): Idempotency check, load issues/cluster, ensure evidence, check cache, create running row
    cluster_row: dict[str, Any] | None = None
    issues: list[dict[str, Any]] = []
    evidence_by_issue: dict[str, list[dict[str, Any]]] = {}
    verified_exception_present = False
    requested_by: int = 0
    investigation_id = uuid4()

    async with sem, runtime.transaction() as s:
        await _check_not_cancelled(s, job_uuid)

        # Idempotent job check: if job_id already produced a completed investigation, return it
        if job_uuid is not None:
            existing_job_inv = await one(
                s,
                """
                SELECT * FROM public.gis_investigations
                WHERE job_id = :jid AND status IN ('completed', 'cached')
                ORDER BY created_at DESC LIMIT 1
                """,
                jid=job_uuid,
            )
            if existing_job_inv:
                return {
                    "audit_id": str(audit_uuid),
                    "investigation_id": str(existing_job_inv["investigation_id"]),
                    "cluster_id": existing_job_inv.get("cluster_id"),
                    "path": existing_job_inv["path"],
                    "status": existing_job_inv["status"],
                    "cached": True,
                    "idempotent_replay": True,
                    "proposal": existing_job_inv.get("proposal") or {},
                    "missing_evidence": existing_job_inv.get("missing_evidence") or [],
                    "result": existing_job_inv.get("result") or {},
                }
            job_actor = await s.scalar(text("SELECT requested_by FROM public.gis_jobs WHERE job_id = :jid"), {"jid": job_uuid})
            if job_actor is not None:
                requested_by = int(job_actor)

        if not requested_by:
            audit_actor = await s.scalar(
                text("SELECT requested_by FROM public.gis_integrity_audits WHERE audit_id = :aid"),
                {"aid": audit_uuid},
            )
            if audit_actor is None:
                raise ValueError(f"Audit {audit_uuid} not found")
            requested_by = int(audit_actor)

        if cluster_id:
            clu = await one(
                s,
                "SELECT * FROM public.gis_anomaly_clusters WHERE cluster_id = :cid AND audit_id = :aid AND ac_no = :ac",
                cid=cluster_id,
                aid=audit_uuid,
                ac=ac_no,
            )
            if not clu:
                raise ValueError(f"Cluster {cluster_id} not found for audit {audit_uuid} / AC {ac_no}")
            cluster_row = dict(clu)
            if not deduped_issue_ids:
                deduped_issue_ids = _dedupe_issue_ids(clu["issue_ids"] or [])

        if deduped_issue_ids:
            loaded = await rows(
                s,
                """
                SELECT * FROM public.gis_integrity_issues
                WHERE audit_id = :aid AND issue_id = ANY(:ids)
                ORDER BY issue_id
                """,
                aid=audit_uuid,
                ids=deduped_issue_ids,
            )
            issues = [dict(r) for r in loaded]
        elif cluster_id:
            loaded = await rows(
                s,
                """
                SELECT * FROM public.gis_integrity_issues
                WHERE audit_id = :aid AND cluster_id = :cid
                ORDER BY issue_id
                """,
                aid=audit_uuid,
                cid=cluster_id,
            )
            issues = [dict(r) for r in loaded]

        if not issues:
            raise ValueError("No matching audited issues found for investigation")

        evidence_by_issue = await gather_and_persist_issue_evidence(s, audit_id=audit_uuid, ac_no=ac_no, issues=issues)

        exc_cnt = await s.scalar(
            text("SELECT count(*) FROM public.gis_verified_exceptions WHERE ac_no = :ac AND active = true"),
            {"ac": ac_no},
        )
        verified_exception_present = bool(exc_cnt and int(exc_cnt) > 0)

        ev_fp = compute_evidence_fingerprint(ac_no, issues, evidence_by_issue, cluster=cluster_row)
        cfg_fp = compute_config_fingerprint(
            ai_mode=ai_mode,
            ai_provider=ai_provider,
            ai_model=ai_model,
            path_hint=path_hint,
            cfg=cfg,
        )

        if cfg.cache_enabled:
            cached_row = await _lookup_cached_investigation(s, evidence_fingerprint=ev_fp, config_fingerprint=cfg_fp)
            if cached_row is not None:
                target_uuids = [UUID(str(i["issue_id"])) for i in issues]
                await s.execute(
                    text(
                        "UPDATE public.gis_integrity_issues SET investigation_status = 'cached' "
                        "WHERE audit_id = :aid AND issue_id = ANY(:ids)"
                    ),
                    {"aid": audit_uuid, "ids": target_uuids},
                )
                return {
                    "audit_id": str(audit_uuid),
                    "investigation_id": str(cached_row["investigation_id"]),
                    "cluster_id": cluster_id,
                    "path": cached_row["path"],
                    "status": "cached",
                    "cached": True,
                    "evidence_fingerprint": ev_fp,
                    "config_fingerprint": cfg_fp,
                    "proposal": cached_row.get("proposal") or {},
                    "missing_evidence": cached_row.get("missing_evidence") or [],
                    "result": cached_row.get("result") or {},
                    "cost_metrics": {
                        "ai_calls": 0,
                        "cache_hits": 1,
                        "prompt_tokens": 0,
                        "completion_tokens": 0,
                        "total_tokens": 0,
                        "estimated_cost_usd": 0.0,
                        "latency_ms": 0,
                    },
                    "issue_count": len(issues),
                }

        det_proposal = attempt_deterministic_proposal(issues, evidence_by_issue)
        chosen_path = _select_path(
            path_hint=path_hint,
            ai_mode=ai_mode,
            issues=issues,
            deterministic_proposal=det_proposal,
        )

        await s.execute(
            insert(INV).values(
                investigation_id=investigation_id,
                audit_id=audit_uuid,
                ac_no=ac_no,
                job_id=job_uuid,
                cluster_id=cluster_id,
                issue_ids=[str(i["issue_id"]) for i in issues],
                path=chosen_path,
                status="running",
                evidence_fingerprint=ev_fp,
                config_fingerprint=cfg_fp,
                requested_by=requested_by,
                started_at=text("now()"),
            )
        )

    await _prog(45, f"Executing {chosen_path} investigation")

    # Step 2 (NO open DB transaction): execute selected path
    final_path: InvestigationPath = chosen_path
    proposal_payload: CorrectionProposalPayload | None = None
    missing_evidence: list[str] = []
    result_body: dict[str, Any] = {}
    ai_run_row: dict[str, Any] | None = None
    ai_run_id: UUID | None = None
    cost_metrics = {
        "ai_calls": 0,
        "cache_hits": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "estimated_cost_usd": 0.0,
        "latency_ms": 0,
    }

    try:
        if chosen_path == "deterministic" and det_proposal is not None:
            proposal_payload = det_proposal
            result_body = {
                "path": "deterministic",
                "proposal_kind": det_proposal.proposal_kind,
                "eligibility": det_proposal.eligibility,
                "risk": det_proposal.risk,
                "summary": det_proposal.confidence_note,
                "auto_suppressed": False,
                "issue_count": len(issues),
            }
        elif chosen_path == "ai_assisted":
            if not ai_factory.config.enabled:
                final_path = "manual_review"
                missing_evidence = _missing_evidence_for_issues(
                    issues,
                    extra_reason="AI reasoning disabled (GIS_AI_ENABLED=false); manual verification required.",
                )
                result_body = {
                    "path": "manual_review",
                    "downgraded_from": "ai_assisted",
                    "reason": "AI reasoning disabled; deterministic audit remains unaffected.",
                    "auto_suppressed": False,
                }
            else:
                # Use cluster-level pack when multiple issues or cluster_id is present (never 1 LLM call per issue)
                is_cluster_pack = bool(cluster_row is not None or len(issues) > 1 or scope_type == "cluster_investigation")
                synthetic_cluster = cluster_row or {
                    "cluster_id": cluster_id or f"batch_{investigation_id.hex[:12]}",
                    "ac_no": ac_no,
                    "strategy": "shared_entities",
                    "entity_ids": _extract_entity_ids(issues),
                    "probable_root_causes": sorted({str(i.get("classification") or "") for i in issues})[:10],
                }
                if is_cluster_pack:
                    res, ev_ids, val_errors = await investigate_cluster_with_ai(
                        synthetic_cluster,
                        issues,
                        evidence_by_issue,
                        factory=ai_factory,
                        provider=ai_provider,  # type: ignore[arg-type]
                        model=ai_model,
                        max_prompt_chars=cfg.max_prompt_chars,
                        max_output_tokens=cfg.max_output_tokens,
                        timeout_seconds=cfg.timeout_seconds,
                        max_retries=cfg.max_retries,
                        has_verified_exception=verified_exception_present,
                    )
                else:
                    iss0 = issues[0]
                    ev_rows = evidence_by_issue.get(str(iss0["issue_id"]), [])[: cfg.max_evidence_items]
                    ev_ids = [str(e["evidence_id"]) for e in ev_rows]
                    prompt = _build_user_prompt(iss0, ev_rows)
                    res = await ai_factory.invoke_with_retry(
                        _SYSTEM_PROMPT,
                        prompt,
                        provider=ai_provider,  # type: ignore[arg-type]
                        model=ai_model,
                        max_retries=cfg.max_retries,
                        max_output_tokens=cfg.max_output_tokens,
                        timeout_seconds=cfg.timeout_seconds,
                    )
                    val_errors = (
                        validate_ai_output(
                            res.parsed,
                            expected_finding_id=str(iss0["issue_id"]),
                            valid_evidence_ids=set(ev_ids),
                            has_verified_exception=verified_exception_present,
                        )
                        if res.ok and res.parsed is not None
                        else []
                    )

                ai_run_id = uuid4()
                cost_metrics["ai_calls"] = 1
                cost_metrics["prompt_tokens"] = res.prompt_tokens
                cost_metrics["completion_tokens"] = res.completion_tokens
                cost_metrics["total_tokens"] = res.total_tokens
                cost_metrics["estimated_cost_usd"] = round(float(res.estimated_cost_usd or 0.0), 6)
                cost_metrics["latency_ms"] = res.latency_ms

                ai_status = "failed"
                structured_out: dict[str, Any] | None = None
                err = res.error

                if res.ok and res.parsed is not None:
                    if val_errors:
                        ai_status = "rejected"
                        err = "; ".join(val_errors)
                        final_path = "manual_review"
                        missing_evidence = _missing_evidence_for_issues(
                            issues,
                            extra_reason=f"AI output rejected by safety/evidence validator: {err[:300]}",
                        )
                        result_body = {
                            "path": "manual_review",
                            "downgraded_from": "ai_assisted",
                            "validation_errors": val_errors,
                            "auto_suppressed": False,
                        }
                    else:
                        ai_status = "completed"
                        structured_out = apply_exception_non_suppression_policy(
                            res.parsed.model_dump(),
                            verified_exception_present=verified_exception_present,
                        )
                        proposal_payload, extra_unresolved = _build_ai_proposal(
                            res.parsed,
                            issues=issues,
                            evidence_by_issue=evidence_by_issue,
                            verified_exception_present=verified_exception_present,
                        )
                        if proposal_payload is None:
                            final_path = "manual_review"
                            missing_evidence = _missing_evidence_for_issues(
                                issues,
                                extra_reason="; ".join(extra_unresolved) if extra_unresolved else None,
                            )
                        else:
                            missing_evidence = extra_unresolved
                        result_body = {
                            "path": final_path,
                            "ai_analysis": structured_out,
                            "auto_suppressed": False,
                            "issue_count": len(issues),
                        }
                else:
                    # Failure isolation: AI error downgrades cleanly to manual_review
                    final_path = "manual_review"
                    safe_err = redact_secrets(err or "AI provider call failed")
                    missing_evidence = _missing_evidence_for_issues(
                        issues,
                        extra_reason=f"AI investigation failed ({safe_err[:250]}); manual verification required.",
                    )
                    result_body = {
                        "path": "manual_review",
                        "downgraded_from": "ai_assisted",
                        "ai_error": safe_err,
                        "auto_suppressed": False,
                    }

                ai_run_row = {
                    "ai_run_id": ai_run_id,
                    "job_id": job_uuid,
                    "audit_id": audit_uuid,
                    "issue_id": UUID(str(issues[0]["issue_id"])) if issues else None,
                    "cluster_id": cluster_id,
                    "investigation_id": investigation_id,
                    "provider": res.provider,
                    "model": res.model,
                    "mode": ai_mode,
                    "status": ai_status,
                    "prompt_tokens": res.prompt_tokens,
                    "completion_tokens": res.completion_tokens,
                    "total_tokens": res.total_tokens,
                    "estimated_cost_usd": res.estimated_cost_usd,
                    "latency_ms": res.latency_ms,
                    "evidence_ids": ev_ids,
                    "structured_output": structured_out,
                    "validation_errors": val_errors,
                    "error": redact_secrets(err) if err else None,
                }
        else:
            final_path = "manual_review"
            missing_evidence = _missing_evidence_for_issues(issues)
            result_body = {
                "path": "manual_review",
                "reason": "Sufficient authoritative/deterministic evidence is not available; correction cannot be fabricated.",
                "manual_review_requirements": missing_evidence,
                "auto_suppressed": False,
                "issue_count": len(issues),
            }

        await _prog(85, "Persisting investigation findings")

        proposal_dict = proposal_payload.model_dump(mode="json") if proposal_payload is not None else {}
        result_body["cost_metrics"] = cost_metrics

        async with sem, runtime.transaction() as s:
            await _check_not_cancelled(s, job_uuid)
            if ai_run_row is not None:
                await s.execute(insert(AR), [ai_run_row])

            try:
                await s.execute(
                    update(INV)
                    .where(INV.c.investigation_id == investigation_id)
                    .values(
                        path=final_path,
                        status="completed",
                        result=result_body,
                        proposal=proposal_dict,
                        missing_evidence=missing_evidence,
                        ai_run_id=ai_run_id,
                        finished_at=text("now()"),
                    )
                )
            except IntegrityError:
                # Concurrent investigation won the cache unique index; return the cached winner cleanly.
                await s.execute(
                    text("DELETE FROM public.gis_investigations WHERE investigation_id = :iid"),
                    {"iid": investigation_id},
                )
                winner = await _lookup_cached_investigation(s, evidence_fingerprint=ev_fp, config_fingerprint=cfg_fp)
                if winner is not None:
                    return {
                        "audit_id": str(audit_uuid),
                        "investigation_id": str(winner["investigation_id"]),
                        "cluster_id": cluster_id,
                        "path": winner["path"],
                        "status": "cached",
                        "cached": True,
                        "proposal": winner.get("proposal") or {},
                        "missing_evidence": winner.get("missing_evidence") or [],
                        "result": winner.get("result") or {},
                        "cost_metrics": cost_metrics,
                        "issue_count": len(issues),
                    }
                raise

            inv_issue_status = "manual_review" if final_path == "manual_review" else "completed"
            await s.execute(
                text(
                    "UPDATE public.gis_integrity_issues SET investigation_status = :st "
                    "WHERE audit_id = :aid AND issue_id = ANY(:ids)"
                ),
                {"st": inv_issue_status, "aid": audit_uuid, "ids": [UUID(str(i["issue_id"])) for i in issues]},
            )

        return {
            "audit_id": str(audit_uuid),
            "investigation_id": str(investigation_id),
            "cluster_id": cluster_id,
            "path": final_path,
            "status": "completed",
            "cached": False,
            "evidence_fingerprint": ev_fp,
            "config_fingerprint": cfg_fp,
            "proposal": proposal_dict,
            "missing_evidence": missing_evidence,
            "result": result_body,
            "cost_metrics": cost_metrics,
            "issue_count": len(issues),
        }
    except (JobCancelledError, asyncio.CancelledError) as exc:
        async with sem, runtime.transaction() as s:
            await s.execute(
                update(INV)
                .where(INV.c.investigation_id == investigation_id)
                .values(status="cancelled", error=str(exc)[:500], finished_at=text("now()"))
            )
        raise
    except Exception as exc:
        async with sem, runtime.transaction() as s:
            await s.execute(
                update(INV)
                .where(INV.c.investigation_id == investigation_id)
                .values(status="failed", error=redact_secrets(f"{type(exc).__name__}: {exc}"), finished_at=text("now()"))
            )
        raise


async def run_batch_investigations(
    *,
    runtime,
    audit_id: UUID,
    ac_no: int,
    requests: list[dict[str, Any]],
    ai_mode: str = "hybrid",
    ai_provider: str | None = None,
    ai_model: str | None = None,
    factory: AiProviderFactory | None = None,
    db_sem: asyncio.Semaphore | None = None,
    config: InvestigationConfig | None = None,
) -> dict[str, Any]:
    """Run multiple cluster/issue investigations with bounded concurrency and per-item failure isolation."""
    cfg = config or InvestigationConfig.from_env()
    inv_sem = asyncio.Semaphore(cfg.max_concurrency)
    ai_factory = factory or AiProviderFactory()

    async def _one_req(req: dict[str, Any]) -> dict[str, Any]:
        async with inv_sem:
            try:
                res = await run_investigation_job(
                    runtime=runtime,
                    job_id=req.get("job_id"),
                    audit_id=audit_id,
                    ac_no=ac_no,
                    cluster_id=req.get("cluster_id"),
                    issue_ids=req.get("issue_ids") or [],
                    path_hint=req.get("path_hint"),
                    scope_type=req.get("scope_type") or ("cluster_investigation" if req.get("cluster_id") else "investigation"),
                    ai_mode=ai_mode,
                    ai_provider=ai_provider,
                    ai_model=ai_model,
                    factory=ai_factory,
                    db_sem=db_sem,
                    config=cfg,
                )
                return {"ok": True, **res}
            except Exception as exc:  # noqa: BLE001 — isolate failure per investigation unit
                return {
                    "ok": False,
                    "cluster_id": req.get("cluster_id"),
                    "error": redact_secrets(f"{type(exc).__name__}: {exc}"),
                }

    results = await asyncio.gather(*(_one_req(r) for r in requests))
    total_tokens = sum((r.get("cost_metrics") or {}).get("total_tokens", 0) for r in results)
    total_cost = round(sum(float((r.get("cost_metrics") or {}).get("estimated_cost_usd", 0.0)) for r in results), 6)
    return {
        "audit_id": str(audit_id),
        "ac_no": ac_no,
        "total": len(requests),
        "succeeded": sum(1 for r in results if r.get("ok")),
        "failed": sum(1 for r in results if not r.get("ok")),
        "cached": sum(1 for r in results if r.get("cached")),
        "total_tokens": total_tokens,
        "estimated_cost_usd": total_cost,
        "items": results,
    }
