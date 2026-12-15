"""Frozen shared contracts for GIS Integrity P2–P7.

Lead-owned. Workstream agents MUST import these types/constants and MUST NOT
edit this file. Integration requests for contract changes go to the lead only.
"""
from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Severity / category / classification
# ---------------------------------------------------------------------------

IssueSeverity = Literal["error", "warning", "info"]

IssueCategory = Literal[
    "geometry",
    "topology",
    "relationship",
    "assignment",
    "duplicate",
    "coverage",
    "historical",
    "classification",
    "provenance",
    "other",
]

ISSUE_CLASSIFICATIONS: tuple[str, ...] = (
    "valid_cross_district_boundary",
    "incorrect_ac_geometry",
    "incorrect_district_geometry",
    "incorrect_village_mapping",
    "boundary_source_version_mismatch",
    "requires_manual_verification",
    "duplicate_or_blank_record",
    "missing_relationship",
    "invalid_geometry",
    "spatial_topology_defect",
    "lgd_code_conflict",
    "confirmed_topology_gap",
    "suspected_topology_gap",
    "incomplete_source_coverage",
    "potential_legitimate_gap",
    "sliver_geometry",
    "polling_station_spatial_discrepancy",
    "village_polygon_overlap",
    "orphan_gis_relationship",
    # P2–P7 additions
    "boundary_version_inconsistency",
    "election_year_boundary_mismatch",
    "historical_association_conflict",
    "rural_urban_classification_conflict",
    "admin_entity_classification_conflict",
    "source_provenance_mismatch",
    "insufficient_evidence",
)

IssueClassification = Literal[
    "valid_cross_district_boundary",
    "incorrect_ac_geometry",
    "incorrect_district_geometry",
    "incorrect_village_mapping",
    "boundary_source_version_mismatch",
    "requires_manual_verification",
    "duplicate_or_blank_record",
    "missing_relationship",
    "invalid_geometry",
    "spatial_topology_defect",
    "lgd_code_conflict",
    "confirmed_topology_gap",
    "suspected_topology_gap",
    "incomplete_source_coverage",
    "potential_legitimate_gap",
    "sliver_geometry",
    "polling_station_spatial_discrepancy",
    "village_polygon_overlap",
    "orphan_gis_relationship",
    "boundary_version_inconsistency",
    "election_year_boundary_mismatch",
    "historical_association_conflict",
    "rural_urban_classification_conflict",
    "admin_entity_classification_conflict",
    "source_provenance_mismatch",
    "insufficient_evidence",
]

# ---------------------------------------------------------------------------
# Exception taxonomy (verified exceptions only suppress after Root Admin verify)
# ---------------------------------------------------------------------------

EXCEPTION_TYPES: tuple[str, ...] = (
    "valid_cross_district_boundary",
    "shared_municipal_boundary",
    "delimitation_enclave",
    "water_body",
    "incomplete_source_coverage",
    "legitimate_containment",
    # P2–P7
    "confirmed_geographic_defect",
    "verified_enclave",
    "verified_water_body",
    "legitimate_shared_geometry",
    "historical_boundary_difference",
    "administrative_classification_difference",
    "insufficient_evidence",
)

ExceptionType = Literal[
    "valid_cross_district_boundary",
    "shared_municipal_boundary",
    "delimitation_enclave",
    "water_body",
    "incomplete_source_coverage",
    "legitimate_containment",
    "confirmed_geographic_defect",
    "verified_enclave",
    "verified_water_body",
    "legitimate_shared_geometry",
    "historical_boundary_difference",
    "administrative_classification_difference",
    "insufficient_evidence",
]

# ---------------------------------------------------------------------------
# Plan kinds (extend existing; keep backward compatible)
# ---------------------------------------------------------------------------

EXISTING_PLAN_KINDS: tuple[str, ...] = (
    "duplicate_cleanup",
    "boundary_village_link",
    "booth_village_link",
    "ac_boundary_transfer",
    "district_assignment_fix",
    "blank_name_repair",
    "orphan_blank_boundary_retire",
    "composite_ac_repair",
)

NEW_PLAN_KINDS: tuple[str, ...] = (
    "geometry_repair",
    "srid_normalization",
    "orphan_relationship_fix",
    "lgd_association_fix",
    "village_boundary_replace",
    "typed_batch_correction",
)

PLAN_KINDS: tuple[str, ...] = EXISTING_PLAN_KINDS + NEW_PLAN_KINDS

PlanKind = Literal[
    "duplicate_cleanup",
    "boundary_village_link",
    "booth_village_link",
    "ac_boundary_transfer",
    "district_assignment_fix",
    "blank_name_repair",
    "orphan_blank_boundary_retire",
    "composite_ac_repair",
    "geometry_repair",
    "srid_normalization",
    "orphan_relationship_fix",
    "lgd_association_fix",
    "village_boundary_replace",
    "typed_batch_correction",
]

# Extended plan lifecycle (DB may keep coarse status; detailed phase in snapshot/validation)
PlanStatus = Literal[
    "draft",
    "previewed",
    "validated",
    "awaiting_approval",
    "approved",
    "rejected",
    "applying",
    "applied",
    "re_auditing",
    "resolved",
    "review_required",
    "failed",
    "cancelled",
    "rolled_back",
]

# Coarse statuses persisted in gis_integrity_plans.status CHECK (additive)
PLAN_STATUS_DB: tuple[str, ...] = (
    "draft",
    "previewed",
    "validated",
    "awaiting_approval",
    "approved",
    "rejected",
    "applying",
    "applied",
    "re_auditing",
    "resolved",
    "review_required",
    "failed",
    "cancelled",
    "rolled_back",
)

# ---------------------------------------------------------------------------
# Investigation paths / clustering
# ---------------------------------------------------------------------------

InvestigationPath = Literal["deterministic", "ai_assisted", "manual_review"]

InvestigationStatus = Literal[
    "queued",
    "running",
    "completed",
    "failed",
    "cancelled",
    "cached",
]

ClusterStrategy = Literal[
    "shared_entities",
    "geometry_relationship",
    "shared_provenance",
    "repeated_pattern",
    "overlap_connected_component",
    "common_root_cause",
]

JOB_SCOPE_TYPES: tuple[str, ...] = (
    "ac",
    "district",
    "bulk_flagged",
    "bulk_all",
    "post_correction",
    "investigation",
    "cluster_investigation",
)

JobScopeType = Literal[
    "ac",
    "district",
    "bulk_flagged",
    "bulk_all",
    "post_correction",
    "investigation",
    "cluster_investigation",
]

RiskClass = Literal["low", "medium", "high", "blocked"]

CorrectionEligibility = Literal[
    "executable",
    "preview_only",
    "manual_review",
    "insufficient_evidence",
    "blocked",
]

AI_PROPOSED_ACTIONS: tuple[str, ...] = (
    "transfer_territory",
    "retire_duplicate",
    "repair_blank_name",
    "fix_district_assignment",
    "relink_village",
    "register_cross_district_exception",
    "manual_verification",
    "no_action",
    # P2–P7
    "geometry_make_valid",
    "normalize_srid",
    "fix_orphan_link",
    "correct_lgd_association",
    "replace_village_boundary",
    "propose_typed_batch",
)


# ---------------------------------------------------------------------------
# Typed envelopes
# ---------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceRef(_Strict):
    evidence_id: str = Field(min_length=1, max_length=64)
    trust_level: Literal["authoritative", "verified_internal", "untrusted_external"]
    source_type: str = Field(min_length=1, max_length=80)
    checksum: str | None = Field(default=None, max_length=128)


class AnomalyCluster(_Strict):
    cluster_id: str = Field(min_length=8, max_length=128)
    audit_id: UUID
    ac_no: int = Field(gt=0)
    strategy: ClusterStrategy
    issue_ids: list[UUID] = Field(min_length=1, max_length=5000)
    issue_fingerprints: list[str] = Field(default_factory=list, max_length=5000)
    entity_ids: list[int] = Field(default_factory=list, max_length=5000)
    probable_root_causes: list[str] = Field(default_factory=list, max_length=20)
    severity: IssueSeverity = "warning"
    classification: IssueClassification | None = None
    evidence_fingerprint: str = Field(min_length=8, max_length=128)
    summary: str = Field(min_length=1, max_length=2000)


class InvestigationRequest(_Strict):
    audit_id: UUID
    ac_no: int = Field(gt=0)
    issue_ids: list[UUID] = Field(default_factory=list, max_length=500)
    cluster_id: str | None = Field(default=None, max_length=128)
    path_hint: InvestigationPath | None = None
    ai_mode: Literal["deterministic", "hybrid", "full_ai"] = "hybrid"
    ai_provider: Literal["gemini", "openai"] | None = None
    ai_model: str | None = Field(default=None, max_length=120)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class CorrectionProposalPayload(_Strict):
    proposal_kind: PlanKind
    affected_issue_ids: list[UUID] = Field(min_length=1, max_length=500)
    affected_entity_ids: list[int] = Field(default_factory=list, max_length=5000)
    supporting_evidence_ids: list[str] = Field(default_factory=list, max_length=200)
    source_geometry_versions: dict[str, Any] = Field(default_factory=dict)
    source_record_versions: dict[str, Any] = Field(default_factory=dict)
    expected_changes: dict[str, Any] = Field(default_factory=dict)
    eligibility: CorrectionEligibility
    risk: RiskClass
    validation_requirements: list[str] = Field(default_factory=list, max_length=50)
    manual_review_requirements: list[str] = Field(default_factory=list, max_length=50)
    rollback_capable: bool = False
    investigation_path: InvestigationPath
    confidence_note: str | None = Field(default=None, max_length=1000)


class CorrectionImpactReport(_Strict):
    plan_id: UUID
    ac_no: int = Field(gt=0)
    before_metrics: dict[str, Any] = Field(default_factory=dict)
    after_metrics: dict[str, Any] = Field(default_factory=dict)
    area_delta_m2: float | None = None
    topology_ok: bool | None = None
    election_totals_preserved: bool | None = None
    dependency_impact: dict[str, Any] = Field(default_factory=dict)
    rejection_reasons: list[str] = Field(default_factory=list, max_length=50)


class BoundaryVersionSummary(_Strict):
    entity_type: Literal["ac", "village_boundary"]
    entity_id: int = Field(gt=0)
    version_no: int = Field(ge=1)
    change_type: str
    plan_id: UUID | None = None
    geometry_fingerprint: str | None = None
    actor: str | None = None
    created_at: str | None = None
    validation_outcome: dict[str, Any] = Field(default_factory=dict)


class ApiEnvelope(_Strict):
    ok: bool = True
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)
