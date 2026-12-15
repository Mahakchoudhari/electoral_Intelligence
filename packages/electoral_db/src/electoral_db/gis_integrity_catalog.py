"""Persistent GIS integrity workflow; source geography and results remain unchanged."""
import sqlalchemy as sa
from geoalchemy2 import Geometry
from sqlalchemy.dialects.postgresql import JSONB, UUID

metadata = sa.MetaData()

AUDITS = sa.Table(
    "gis_integrity_audits", metadata,
    sa.Column("audit_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("ac_no", sa.BigInteger(), nullable=False),
    sa.Column("requested_by", sa.BigInteger(), nullable=False),
    sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
    sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("phase", sa.Text(), nullable=False, server_default="Queued"),
    sa.Column("summary", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("baseline", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("error", sa.Text()),
    sa.Column("lease_id", UUID(as_uuid=True)),
    sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("finished_at", sa.DateTime(timezone=True)),
    sa.Column("parent_plan_id", UUID(as_uuid=True)),
    sa.Column("trigger_source", sa.Text(), nullable=False, server_default="manual"),
    sa.Column("comparison", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.ForeignKeyConstraint(["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="gis_integrity_audits_ac_fkey"),
    sa.ForeignKeyConstraint(["requested_by"], ["root_admins.root_admin_id"], ondelete="RESTRICT", name="gis_integrity_audits_actor_fkey"),
    sa.ForeignKeyConstraint(
        ["parent_plan_id"],
        ["gis_integrity_plans.plan_id"],
        ondelete="SET NULL",
        name="gis_integrity_audits_parent_plan_fkey",
        use_alter=True,
    ),
    sa.CheckConstraint("status IN ('queued','running','completed','failed')", name="gis_integrity_audits_status_check"),
    sa.CheckConstraint("progress BETWEEN 0 AND 100", name="gis_integrity_audits_progress_check"),
    sa.CheckConstraint(
        "trigger_source IN ('manual','job','post_correction','retry')",
        name="gis_integrity_audits_trigger_check",
    ),
)
sa.Index("idx_gis_integrity_audits_ac_created", AUDITS.c.ac_no, AUDITS.c.created_at)
sa.Index("uq_gis_integrity_active_ac", AUDITS.c.ac_no, unique=True,
         postgresql_where=sa.text("status IN ('queued','running')"))

ISSUES = sa.Table(
    "gis_integrity_issues", metadata,
    sa.Column("issue_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("audit_id", UUID(as_uuid=True), nullable=False),
    sa.Column("category", sa.Text(), nullable=False),
    sa.Column("severity", sa.Text(), nullable=False),
    sa.Column("entity_type", sa.Text(), nullable=False),
    sa.Column("entity_id", sa.BigInteger(), nullable=False),
    sa.Column("label", sa.Text(), nullable=False),
    sa.Column("eligible", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    sa.Column("status", sa.Text(), nullable=False, server_default="open"),
    sa.Column("classification", sa.Text(), nullable=False, server_default="requires_manual_verification"),
    sa.Column("details", JSONB(), nullable=False),
    sa.Column("fingerprint", sa.Text()),
    sa.Column("cluster_id", sa.Text()),
    sa.Column("investigation_status", sa.Text()),
    sa.ForeignKeyConstraint(["audit_id"], ["gis_integrity_audits.audit_id"], ondelete="RESTRICT", name="gis_integrity_issues_audit_fkey"),
    sa.CheckConstraint("severity IN ('error','warning','info')", name="gis_integrity_issues_severity_check"),
    sa.CheckConstraint("status IN ('open','resolved')", name="gis_integrity_issues_status_check"),
    sa.CheckConstraint(
        "classification IN ('valid_cross_district_boundary','incorrect_ac_geometry',"
        "'incorrect_district_geometry','incorrect_village_mapping',"
        "'boundary_source_version_mismatch','requires_manual_verification',"
        "'duplicate_or_blank_record','missing_relationship','invalid_geometry',"
        "'spatial_topology_defect','lgd_code_conflict',"
        "'confirmed_topology_gap','suspected_topology_gap','incomplete_source_coverage',"
        "'potential_legitimate_gap','sliver_geometry','polling_station_spatial_discrepancy',"
        "'village_polygon_overlap','orphan_gis_relationship',"
        "'boundary_version_inconsistency','election_year_boundary_mismatch',"
        "'historical_association_conflict','rural_urban_classification_conflict',"
        "'admin_entity_classification_conflict','source_provenance_mismatch',"
        "'insufficient_evidence')",
        name="gis_integrity_issues_classification_check",
    ),
)
sa.Index("idx_gis_integrity_issues_audit_category", ISSUES.c.audit_id, ISSUES.c.category, ISSUES.c.status)
sa.Index("idx_gis_integrity_issues_audit_class", ISSUES.c.audit_id, ISSUES.c.classification, ISSUES.c.status)
sa.Index("idx_gis_integrity_issues_audit_fingerprint", ISSUES.c.audit_id, ISSUES.c.fingerprint)
sa.Index("idx_gis_integrity_issues_cluster", ISSUES.c.audit_id, ISSUES.c.cluster_id)

PLANS = sa.Table(
    "gis_integrity_plans", metadata,
    sa.Column("plan_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("audit_id", UUID(as_uuid=True), nullable=False),
    sa.Column("ac_no", sa.BigInteger(), nullable=False),
    sa.Column("kind", sa.Text(), nullable=False),
    sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
    sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    sa.Column("digest", sa.Text(), nullable=False),
    sa.Column("issue_ids", JSONB(), nullable=False),
    sa.Column("snapshot", JSONB(), nullable=False),
    sa.Column("preview", JSONB(), nullable=False),
    sa.Column("validation", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("proposal", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("impact", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("eligibility", sa.Text()),
    sa.Column("risk", sa.Text()),
    sa.Column("investigation_id", UUID(as_uuid=True)),
    sa.Column("cluster_id", sa.Text()),
    sa.Column("approval_expires_at", sa.DateTime(timezone=True)),
    sa.Column("reason", sa.Text(), nullable=False),
    sa.Column("created_by", sa.BigInteger(), nullable=False),
    sa.Column("approved_by", sa.BigInteger()),
    sa.Column("approved_at", sa.DateTime(timezone=True)),
    sa.Column("rejected_by", sa.BigInteger()),
    sa.Column("rejected_at", sa.DateTime(timezone=True)),
    sa.Column("rejection_reason", sa.Text()),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("applied_at", sa.DateTime(timezone=True)),
    sa.Column("rolled_back_at", sa.DateTime(timezone=True)),
    sa.ForeignKeyConstraint(["audit_id"], ["gis_integrity_audits.audit_id"], ondelete="RESTRICT", name="gis_integrity_plans_audit_fkey"),
    sa.ForeignKeyConstraint(["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="gis_integrity_plans_ac_fkey"),
    sa.ForeignKeyConstraint(["created_by"], ["root_admins.root_admin_id"], ondelete="RESTRICT", name="gis_integrity_plans_creator_fkey"),
    sa.ForeignKeyConstraint(["approved_by"], ["root_admins.root_admin_id"], ondelete="RESTRICT", name="gis_integrity_plans_approver_fkey"),
    sa.ForeignKeyConstraint(["rejected_by"], ["root_admins.root_admin_id"], ondelete="RESTRICT", name="gis_integrity_plans_rejector_fkey"),
    sa.CheckConstraint(
        "kind IN ('duplicate_cleanup','boundary_village_link','booth_village_link',"
        "'ac_boundary_transfer','district_assignment_fix','blank_name_repair','composite_ac_repair',"
        "'geometry_repair','srid_normalization','orphan_relationship_fix','lgd_association_fix',"
        "'village_boundary_replace','typed_batch_correction')",
        name="gis_integrity_plans_kind_check",
    ),
    sa.CheckConstraint(
        "status IN ('draft','previewed','validated','awaiting_approval','approved','rejected',"
        "'applying','applied','re_auditing','resolved','review_required','failed','cancelled','rolled_back')",
        name="gis_integrity_plans_status_check",
    ),
    sa.CheckConstraint("version >= 1", name="gis_integrity_plans_version_check"),
)
sa.Index("idx_gis_integrity_plans_ac_created", PLANS.c.ac_no, PLANS.c.created_at)

AC_BOUNDARY_VERSIONS = sa.Table(
    "ac_boundary_versions", metadata,
    sa.Column(
        "version_id",
        sa.BigInteger(),
        sa.Identity(
            always=False,
            start=1,
            increment=1,
            minvalue=1,
            maxvalue=9223372036854775807,
            cache=1,
            cycle=False,
        ),
        primary_key=True,
    ),
    sa.Column("ac_no", sa.BigInteger(), nullable=False),
    sa.Column("version_no", sa.Integer(), nullable=False),
    sa.Column("name", sa.Text(), nullable=False),
    sa.Column("district_code", sa.Integer(), nullable=True),
    sa.Column("geojson_name", sa.Text(), nullable=True),
    sa.Column("geojson_properties", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column(
        "gis_boundary",
        Geometry(geometry_type="MULTIPOLYGON", srid=4326, dimension=2, spatial_index=False),
        nullable=False,
    ),
    sa.Column("change_type", sa.Text(), nullable=False),
    sa.Column("reason", sa.Text(), nullable=True),
    sa.Column("plan_id", UUID(as_uuid=True), nullable=True),
    sa.Column("acting_root_admin_id", sa.BigInteger(), nullable=True),
    sa.Column("acting_username", sa.Text(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.ForeignKeyConstraint(["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="ac_boundary_versions_ac_fkey"),
    sa.ForeignKeyConstraint(["district_code"], ["districts.district_code"], ondelete="RESTRICT", name="ac_boundary_versions_district_fkey"),
    sa.ForeignKeyConstraint(["plan_id"], ["gis_integrity_plans.plan_id"], ondelete="RESTRICT", name="ac_boundary_versions_plan_fkey"),
    sa.ForeignKeyConstraint(["acting_root_admin_id"], ["root_admins.root_admin_id"], ondelete="RESTRICT", name="ac_boundary_versions_actor_fkey"),
    sa.CheckConstraint("version_no >= 1", name="ac_boundary_versions_version_check"),
    sa.CheckConstraint(
        "change_type IN ('baseline','repair_apply','repair_rollback','manual_edit')",
        name="ac_boundary_versions_change_type_check",
    ),
)
sa.Index("idx_ac_boundary_versions_ac_ver", AC_BOUNDARY_VERSIONS.c.ac_no, AC_BOUNDARY_VERSIONS.c.version_no)

GIS_JOBS = sa.Table(
    "gis_jobs", metadata,
    sa.Column("job_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("correlation_id", UUID(as_uuid=True), nullable=False),
    sa.Column("parent_job_id", UUID(as_uuid=True), nullable=True),
    sa.Column("scope_type", sa.Text(), nullable=False),
    sa.Column("ac_no", sa.BigInteger(), nullable=True),
    sa.Column("district_code", sa.BigInteger(), nullable=True),
    sa.Column("audit_id", UUID(as_uuid=True), nullable=True),
    sa.Column("idempotency_key", sa.Text(), nullable=True),
    sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
    sa.Column("ai_mode", sa.Text(), nullable=False, server_default="hybrid"),
    sa.Column("ai_provider", sa.Text(), nullable=True),
    sa.Column("ai_model", sa.Text(), nullable=True),
    sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
    sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
    sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("fencing_token", sa.BigInteger(), nullable=False, server_default="0"),
    sa.Column("lease_id", UUID(as_uuid=True), nullable=True),
    sa.Column("worker_id", sa.Text(), nullable=True),
    sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("phase", sa.Text(), nullable=False, server_default="Queued"),
    sa.Column("payload", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("result", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("error", sa.Text(), nullable=True),
    sa.Column("requested_by", sa.BigInteger(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("retain_until", sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(["parent_job_id"], ["gis_jobs.job_id"], ondelete="RESTRICT", name="gis_jobs_parent_fkey"),
    sa.ForeignKeyConstraint(["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="gis_jobs_ac_fkey"),
    sa.ForeignKeyConstraint(["district_code"], ["districts.district_code"], ondelete="RESTRICT", name="gis_jobs_district_fkey"),
    sa.ForeignKeyConstraint(["audit_id"], ["gis_integrity_audits.audit_id"], ondelete="SET NULL", name="gis_jobs_audit_fkey"),
    sa.ForeignKeyConstraint(["requested_by"], ["root_admins.root_admin_id"], ondelete="RESTRICT", name="gis_jobs_actor_fkey"),
    sa.CheckConstraint(
        "scope_type IN ('ac','district','bulk_flagged','bulk_all','post_correction',"
        "'investigation','cluster_investigation')",
        name="gis_jobs_scope_check",
    ),
    sa.CheckConstraint("priority BETWEEN 1 AND 1000", name="gis_jobs_priority_check"),
    sa.CheckConstraint("ai_mode IN ('deterministic','hybrid','full_ai')", name="gis_jobs_ai_mode_check"),
    sa.CheckConstraint("ai_provider IS NULL OR ai_provider IN ('gemini','openai')", name="gis_jobs_ai_provider_check"),
    sa.CheckConstraint("status IN ('queued','running','completed','failed','cancelled')", name="gis_jobs_status_check"),
    sa.CheckConstraint("attempt >= 0", name="gis_jobs_attempt_check"),
    sa.CheckConstraint("max_attempts BETWEEN 1 AND 10", name="gis_jobs_max_attempts_check"),
    sa.CheckConstraint("fencing_token >= 0", name="gis_jobs_fencing_check"),
    sa.CheckConstraint("progress BETWEEN 0 AND 100", name="gis_jobs_progress_check"),
)
sa.Index("idx_gis_jobs_claim", GIS_JOBS.c.status, GIS_JOBS.c.priority, GIS_JOBS.c.next_run_at, GIS_JOBS.c.created_at)
sa.Index("idx_gis_jobs_parent", GIS_JOBS.c.parent_job_id)
sa.Index("idx_gis_jobs_correlation", GIS_JOBS.c.correlation_id)
sa.Index("uq_gis_jobs_idempotency", GIS_JOBS.c.idempotency_key, unique=True,
         postgresql_where=sa.text("idempotency_key IS NOT NULL AND status IN ('queued','running')"))

GIS_WORKER_HEARTBEATS = sa.Table(
    "gis_worker_heartbeats", metadata,
    sa.Column("worker_id", sa.Text(), primary_key=True),
    sa.Column("hostname", sa.Text(), nullable=False),
    sa.Column("pid", sa.Integer(), nullable=False),
    sa.Column("queue_backend", sa.Text(), nullable=False, server_default="postgres"),
    sa.Column("status", sa.Text(), nullable=False, server_default="online"),
    sa.Column("max_spatial_concurrency", sa.Integer(), nullable=False, server_default="2"),
    sa.Column("max_db_concurrency", sa.Integer(), nullable=False, server_default="4"),
    sa.Column("max_ai_concurrency", sa.Integer(), nullable=False, server_default="3"),
    sa.Column("active_jobs", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("rss_mb", sa.Numeric(10, 2), nullable=True),
    sa.Column("cpu_pct", sa.Numeric(6, 2), nullable=True),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("metadata", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.CheckConstraint("status IN ('online','draining','stopped')", name="gis_worker_heartbeats_status_check"),
)

GIS_EVIDENCE = sa.Table(
    "gis_evidence", metadata,
    sa.Column("evidence_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("audit_id", UUID(as_uuid=True), nullable=True),
    sa.Column("issue_id", UUID(as_uuid=True), nullable=True),
    sa.Column("ac_no", sa.BigInteger(), nullable=True),
    sa.Column("source_type", sa.Text(), nullable=False),
    sa.Column("source_ref", sa.Text(), nullable=False),
    sa.Column("source_version", sa.Text(), nullable=True),
    sa.Column("trust_level", sa.Text(), nullable=False, server_default="verified_internal"),
    sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("record_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("payload", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("checksum", sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(["audit_id"], ["gis_integrity_audits.audit_id"], ondelete="RESTRICT", name="gis_evidence_audit_fkey"),
    sa.ForeignKeyConstraint(["issue_id"], ["gis_integrity_issues.issue_id"], ondelete="RESTRICT", name="gis_evidence_issue_fkey"),
    sa.ForeignKeyConstraint(["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="gis_evidence_ac_fkey"),
    sa.CheckConstraint(
        "source_type IN ('delimitation_record','lgd_mapping','official_admin_geography',"
        "'original_geometry_source','historical_mapping','db_relationship','aggregate_integrity_check',"
        "'spatial_topology','geometry_metrics','boundary_version','election_association',"
        "'classification_record','cluster_aggregate')",
        name="gis_evidence_source_type_check",
    ),
    sa.CheckConstraint("trust_level IN ('authoritative','verified_internal','untrusted_external')", name="gis_evidence_trust_check"),
)
sa.Index("idx_gis_evidence_audit_issue", GIS_EVIDENCE.c.audit_id, GIS_EVIDENCE.c.issue_id)
sa.Index("idx_gis_evidence_ac", GIS_EVIDENCE.c.ac_no, GIS_EVIDENCE.c.source_type)

GIS_AI_RUNS = sa.Table(
    "gis_ai_runs", metadata,
    sa.Column("ai_run_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("job_id", UUID(as_uuid=True), nullable=True),
    sa.Column("audit_id", UUID(as_uuid=True), nullable=True),
    sa.Column("issue_id", UUID(as_uuid=True), nullable=True),
    sa.Column("provider", sa.Text(), nullable=False),
    sa.Column("model", sa.Text(), nullable=False),
    sa.Column("mode", sa.Text(), nullable=False),
    sa.Column("status", sa.Text(), nullable=False),
    sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("estimated_cost_usd", sa.Numeric(12, 6), nullable=True),
    sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("evidence_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("structured_output", JSONB(), nullable=True),
    sa.Column("validation_errors", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("error", sa.Text(), nullable=True),
    sa.Column("cluster_id", sa.Text(), nullable=True),
    sa.Column("investigation_id", UUID(as_uuid=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("retain_until", sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(["job_id"], ["gis_jobs.job_id"], ondelete="RESTRICT", name="gis_ai_runs_job_fkey"),
    sa.ForeignKeyConstraint(["audit_id"], ["gis_integrity_audits.audit_id"], ondelete="RESTRICT", name="gis_ai_runs_audit_fkey"),
    sa.ForeignKeyConstraint(["issue_id"], ["gis_integrity_issues.issue_id"], ondelete="RESTRICT", name="gis_ai_runs_issue_fkey"),
    sa.CheckConstraint("provider IN ('gemini','openai')", name="gis_ai_runs_provider_check"),
    sa.CheckConstraint("mode IN ('deterministic','hybrid','full_ai')", name="gis_ai_runs_mode_check"),
    sa.CheckConstraint(
        "status IN ('completed','failed','rejected','skipped','cancelled','cached')",
        name="gis_ai_runs_status_check",
    ),
    sa.CheckConstraint("prompt_tokens >= 0 AND completion_tokens >= 0 AND total_tokens >= 0 AND latency_ms >= 0", name="gis_ai_runs_nonneg_check"),
)
sa.Index("idx_gis_ai_runs_audit", GIS_AI_RUNS.c.audit_id, GIS_AI_RUNS.c.created_at)
sa.Index("idx_gis_ai_runs_job", GIS_AI_RUNS.c.job_id)

GIS_VERIFIED_EXCEPTIONS = sa.Table(
    "gis_verified_exceptions", metadata,
    sa.Column("exception_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("ac_no", sa.BigInteger(), nullable=False),
    sa.Column("district_code", sa.BigInteger(), nullable=False),
    sa.Column("exception_type", sa.Text(), nullable=False, server_default="valid_cross_district_boundary"),
    sa.Column("ac_geometry_fingerprint", sa.Text(), nullable=False),
    sa.Column("district_geometry_fingerprint", sa.Text(), nullable=False),
    sa.Column("entity_type", sa.Text()),
    sa.Column("entity_id", sa.BigInteger()),
    sa.Column("geometry_fingerprint", sa.Text()),
    sa.Column("source_version", sa.Text()),
    sa.Column("supporting_evidence_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("area_km2", sa.Numeric(12, 4), nullable=False),
    sa.Column("evidence_refs", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("reason", sa.Text(), nullable=False),
    sa.Column("approved_by", sa.BigInteger(), nullable=False),
    sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("revoked_by", sa.BigInteger(), nullable=True),
    sa.ForeignKeyConstraint(["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="gis_verified_exceptions_ac_fkey"),
    sa.ForeignKeyConstraint(["district_code"], ["districts.district_code"], ondelete="RESTRICT", name="gis_verified_exceptions_dist_fkey"),
    sa.ForeignKeyConstraint(["approved_by"], ["root_admins.root_admin_id"], ondelete="RESTRICT", name="gis_verified_exceptions_approver_fkey"),
    sa.ForeignKeyConstraint(["revoked_by"], ["root_admins.root_admin_id"], ondelete="RESTRICT", name="gis_verified_exceptions_revoker_fkey"),
    sa.CheckConstraint(
        "exception_type IN ('valid_cross_district_boundary','shared_municipal_boundary',"
        "'delimitation_enclave','water_body','incomplete_source_coverage','legitimate_containment',"
        "'confirmed_geographic_defect','verified_enclave','verified_water_body',"
        "'legitimate_shared_geometry','historical_boundary_difference',"
        "'administrative_classification_difference','insufficient_evidence')",
        name="gis_verified_exceptions_type_check",
    ),
)
sa.Index("idx_gis_verified_exceptions_ac_active", GIS_VERIFIED_EXCEPTIONS.c.ac_no, GIS_VERIFIED_EXCEPTIONS.c.active)

GIS_ANOMALY_CLUSTERS = sa.Table(
    "gis_anomaly_clusters", metadata,
    sa.Column("cluster_id", sa.Text(), primary_key=True),
    sa.Column("audit_id", UUID(as_uuid=True), nullable=False),
    sa.Column("ac_no", sa.BigInteger(), nullable=False),
    sa.Column("strategy", sa.Text(), nullable=False),
    sa.Column("issue_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("issue_fingerprints", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("entity_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("probable_root_causes", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("severity", sa.Text(), nullable=False, server_default="warning"),
    sa.Column("classification", sa.Text()),
    sa.Column("evidence_fingerprint", sa.Text(), nullable=False),
    sa.Column("summary", sa.Text(), nullable=False, server_default=""),
    sa.Column("details", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.ForeignKeyConstraint(["audit_id"], ["gis_integrity_audits.audit_id"], ondelete="CASCADE", name="gis_anomaly_clusters_audit_fkey"),
    sa.ForeignKeyConstraint(["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="gis_anomaly_clusters_ac_fkey"),
    sa.CheckConstraint("severity IN ('error','warning','info')", name="gis_anomaly_clusters_severity_check"),
    sa.CheckConstraint(
        "strategy IN ('shared_entities','geometry_relationship','shared_provenance',"
        "'repeated_pattern','overlap_connected_component','common_root_cause')",
        name="gis_anomaly_clusters_strategy_check",
    ),
)
sa.Index("idx_gis_anomaly_clusters_audit", GIS_ANOMALY_CLUSTERS.c.audit_id, GIS_ANOMALY_CLUSTERS.c.created_at)
sa.Index("idx_gis_anomaly_clusters_ac", GIS_ANOMALY_CLUSTERS.c.ac_no, GIS_ANOMALY_CLUSTERS.c.created_at)

GIS_INVESTIGATIONS = sa.Table(
    "gis_investigations", metadata,
    sa.Column("investigation_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("audit_id", UUID(as_uuid=True), nullable=False),
    sa.Column("ac_no", sa.BigInteger(), nullable=False),
    sa.Column("job_id", UUID(as_uuid=True)),
    sa.Column("cluster_id", sa.Text()),
    sa.Column("issue_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("path", sa.Text(), nullable=False),
    sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
    sa.Column("evidence_fingerprint", sa.Text(), nullable=False),
    sa.Column("config_fingerprint", sa.Text(), nullable=False, server_default=""),
    sa.Column("result", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("proposal", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("missing_evidence", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("ai_run_id", UUID(as_uuid=True)),
    sa.Column("error", sa.Text()),
    sa.Column("requested_by", sa.BigInteger(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("started_at", sa.DateTime(timezone=True)),
    sa.Column("finished_at", sa.DateTime(timezone=True)),
    sa.ForeignKeyConstraint(["audit_id"], ["gis_integrity_audits.audit_id"], ondelete="RESTRICT", name="gis_investigations_audit_fkey"),
    sa.ForeignKeyConstraint(["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="gis_investigations_ac_fkey"),
    sa.ForeignKeyConstraint(["job_id"], ["gis_jobs.job_id"], ondelete="SET NULL", name="gis_investigations_job_fkey"),
    sa.ForeignKeyConstraint(["requested_by"], ["root_admins.root_admin_id"], ondelete="RESTRICT", name="gis_investigations_actor_fkey"),
    sa.CheckConstraint("path IN ('deterministic','ai_assisted','manual_review')", name="gis_investigations_path_check"),
    sa.CheckConstraint(
        "status IN ('queued','running','completed','failed','cancelled','cached')",
        name="gis_investigations_status_check",
    ),
)
sa.Index("idx_gis_investigations_audit", GIS_INVESTIGATIONS.c.audit_id, GIS_INVESTIGATIONS.c.created_at)
sa.Index(
    "uq_gis_investigations_cache",
    GIS_INVESTIGATIONS.c.evidence_fingerprint,
    GIS_INVESTIGATIONS.c.config_fingerprint,
    unique=True,
    postgresql_where=sa.text("status IN ('completed','cached')"),
)
# Plans.investigation_id FK is created after gis_investigations exists (migration _12).
PLANS.append_constraint(
    sa.ForeignKeyConstraint(
        ["investigation_id"],
        ["gis_investigations.investigation_id"],
        ondelete="SET NULL",
        name="gis_integrity_plans_investigation_fkey",
    )
)

GIS_REPAIR_HISTORY = sa.Table(
    "gis_repair_history", metadata,
    sa.Column("history_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("plan_id", UUID(as_uuid=True), nullable=False),
    sa.Column("ac_no", sa.BigInteger(), nullable=False),
    sa.Column("action", sa.Text(), nullable=False),
    sa.Column("actor_id", sa.BigInteger(), nullable=False),
    sa.Column("reason", sa.Text(), nullable=False),
    sa.Column("plan_version", sa.Integer(), nullable=False),
    sa.Column("plan_digest", sa.Text(), nullable=False),
    sa.Column("validation_summary", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("metrics", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.ForeignKeyConstraint(["plan_id"], ["gis_integrity_plans.plan_id"], ondelete="RESTRICT", name="gis_repair_history_plan_fkey"),
    sa.ForeignKeyConstraint(["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="gis_repair_history_ac_fkey"),
    sa.ForeignKeyConstraint(["actor_id"], ["root_admins.root_admin_id"], ondelete="RESTRICT", name="gis_repair_history_actor_fkey"),
    sa.CheckConstraint("action IN ('previewed','approved','rejected','applied','rolled_back','validated')", name="gis_repair_history_action_check"),
    sa.CheckConstraint("plan_version >= 1", name="gis_repair_history_version_check"),
)
sa.Index("idx_gis_repair_history_plan", GIS_REPAIR_HISTORY.c.plan_id, GIS_REPAIR_HISTORY.c.created_at)
sa.Index("idx_gis_repair_history_ac", GIS_REPAIR_HISTORY.c.ac_no, GIS_REPAIR_HISTORY.c.created_at)
