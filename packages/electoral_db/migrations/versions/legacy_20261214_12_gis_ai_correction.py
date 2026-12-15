"""P2–P7 GIS Integrity: clusters, investigations, extended plans/exceptions, village version linkage."""
from alembic import op

revision = "legacy_20261214_12"
down_revision = "legacy_20261214_11"
branch_labels = None
depends_on = None

_CLASSIFICATIONS = (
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
)

_EXCEPTION_TYPES = (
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
)

_PLAN_KINDS = (
    "duplicate_cleanup",
    "boundary_village_link",
    "booth_village_link",
    "ac_boundary_transfer",
    "district_assignment_fix",
    "blank_name_repair",
    "composite_ac_repair",
    "geometry_repair",
    "srid_normalization",
    "orphan_relationship_fix",
    "lgd_association_fix",
    "village_boundary_replace",
    "typed_batch_correction",
)

_PLAN_STATUSES = (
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

_PREV_CLASSIFICATIONS = (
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
)

_PREV_EXCEPTIONS = (
    "valid_cross_district_boundary",
    "shared_municipal_boundary",
    "delimitation_enclave",
    "water_body",
    "incomplete_source_coverage",
    "legitimate_containment",
)

_PREV_PLAN_KINDS = (
    "duplicate_cleanup",
    "boundary_village_link",
    "booth_village_link",
    "ac_boundary_transfer",
    "district_assignment_fix",
    "blank_name_repair",
    "composite_ac_repair",
)


def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")

    # --- Issue classifications ---
    class_list = ",".join(f"'{c}'" for c in _CLASSIFICATIONS)
    op.execute("ALTER TABLE public.gis_integrity_issues DROP CONSTRAINT IF EXISTS gis_integrity_issues_classification_check")
    op.execute(
        f"ALTER TABLE public.gis_integrity_issues "
        f"ADD CONSTRAINT gis_integrity_issues_classification_check "
        f"CHECK (classification IN ({class_list}))"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_issues "
        "ADD COLUMN IF NOT EXISTS cluster_id TEXT"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_issues "
        "ADD COLUMN IF NOT EXISTS investigation_status TEXT"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_gis_integrity_issues_cluster "
        "ON public.gis_integrity_issues (audit_id, cluster_id)"
    )

    # --- Exception taxonomy + scoping ---
    exc_list = ",".join(f"'{c}'" for c in _EXCEPTION_TYPES)
    op.execute(
        "ALTER TABLE public.gis_verified_exceptions DROP CONSTRAINT IF EXISTS gis_verified_exceptions_type_check"
    )
    op.execute(
        f"ALTER TABLE public.gis_verified_exceptions "
        f"ADD CONSTRAINT gis_verified_exceptions_type_check "
        f"CHECK (exception_type IN ({exc_list}))"
    )
    op.execute(
        "ALTER TABLE public.gis_verified_exceptions "
        "ADD COLUMN IF NOT EXISTS entity_type TEXT"
    )
    op.execute(
        "ALTER TABLE public.gis_verified_exceptions "
        "ADD COLUMN IF NOT EXISTS entity_id BIGINT"
    )
    op.execute(
        "ALTER TABLE public.gis_verified_exceptions "
        "ADD COLUMN IF NOT EXISTS geometry_fingerprint TEXT"
    )
    op.execute(
        "ALTER TABLE public.gis_verified_exceptions "
        "ADD COLUMN IF NOT EXISTS source_version TEXT"
    )
    op.execute(
        "ALTER TABLE public.gis_verified_exceptions "
        "ADD COLUMN IF NOT EXISTS supporting_evidence_ids JSONB NOT NULL DEFAULT '[]'::jsonb"
    )

    # --- Plan kinds / statuses ---
    kind_list = ",".join(f"'{c}'" for c in _PLAN_KINDS)
    op.execute("ALTER TABLE public.gis_integrity_plans DROP CONSTRAINT IF EXISTS gis_integrity_plans_kind_check")
    op.execute(
        f"ALTER TABLE public.gis_integrity_plans "
        f"ADD CONSTRAINT gis_integrity_plans_kind_check "
        f"CHECK (kind IN ({kind_list}))"
    )
    status_list = ",".join(f"'{c}'" for c in _PLAN_STATUSES)
    op.execute("ALTER TABLE public.gis_integrity_plans DROP CONSTRAINT IF EXISTS gis_integrity_plans_status_check")
    op.execute(
        f"ALTER TABLE public.gis_integrity_plans "
        f"ADD CONSTRAINT gis_integrity_plans_status_check "
        f"CHECK (status IN ({status_list}))"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD COLUMN IF NOT EXISTS proposal JSONB NOT NULL DEFAULT '{}'::jsonb"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD COLUMN IF NOT EXISTS impact JSONB NOT NULL DEFAULT '{}'::jsonb"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD COLUMN IF NOT EXISTS eligibility TEXT"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD COLUMN IF NOT EXISTS risk TEXT"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD COLUMN IF NOT EXISTS investigation_id UUID"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD COLUMN IF NOT EXISTS cluster_id TEXT"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD COLUMN IF NOT EXISTS approval_expires_at TIMESTAMP WITH TIME ZONE"
    )

    # --- Job scopes for investigation ---
    op.execute("ALTER TABLE public.gis_jobs DROP CONSTRAINT IF EXISTS gis_jobs_scope_check")
    op.execute(
        "ALTER TABLE public.gis_jobs "
        "ADD CONSTRAINT gis_jobs_scope_check "
        "CHECK (scope_type IN ('ac','district','bulk_flagged','bulk_all','post_correction',"
        "'investigation','cluster_investigation'))"
    )

    # --- Village boundary versions: plan + fingerprint linkage ---
    op.execute(
        "ALTER TABLE public.village_boundary_versions "
        "ADD COLUMN IF NOT EXISTS plan_id UUID"
    )
    op.execute(
        "ALTER TABLE public.village_boundary_versions "
        "ADD COLUMN IF NOT EXISTS geometry_fingerprint TEXT"
    )
    op.execute(
        "ALTER TABLE public.village_boundary_versions "
        "ADD COLUMN IF NOT EXISTS validation_outcome JSONB NOT NULL DEFAULT '{}'::jsonb"
    )
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'village_boundary_versions_plan_fkey'
          ) THEN
            ALTER TABLE public.village_boundary_versions
              ADD CONSTRAINT village_boundary_versions_plan_fkey
              FOREIGN KEY (plan_id) REFERENCES public.gis_integrity_plans(plan_id)
              ON DELETE SET NULL;
          END IF;
        END $$;
        """
    )
    op.execute(
        "ALTER TABLE public.village_boundary_versions DROP CONSTRAINT IF EXISTS village_boundary_versions_change_type_check"
    )
    op.execute(
        "ALTER TABLE public.village_boundary_versions "
        "ADD CONSTRAINT village_boundary_versions_change_type_check "
        "CHECK (change_type IN ("
        "'create','update','rollback','import','split','merge',"
        "'repair_apply','repair_rollback','geometry_repair','srid_normalization'"
        "))"
    )

    # --- Anomaly clusters ---
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS public.gis_anomaly_clusters (
          cluster_id TEXT PRIMARY KEY,
          audit_id UUID NOT NULL,
          ac_no BIGINT NOT NULL,
          strategy TEXT NOT NULL,
          issue_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
          issue_fingerprints JSONB NOT NULL DEFAULT '[]'::jsonb,
          entity_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
          probable_root_causes JSONB NOT NULL DEFAULT '[]'::jsonb,
          severity TEXT NOT NULL DEFAULT 'warning',
          classification TEXT,
          evidence_fingerprint TEXT NOT NULL,
          summary TEXT NOT NULL DEFAULT '',
          details JSONB NOT NULL DEFAULT '{}'::jsonb,
          created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
          CONSTRAINT gis_anomaly_clusters_audit_fkey
            FOREIGN KEY (audit_id) REFERENCES public.gis_integrity_audits(audit_id) ON DELETE CASCADE,
          CONSTRAINT gis_anomaly_clusters_ac_fkey
            FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no) ON DELETE RESTRICT,
          CONSTRAINT gis_anomaly_clusters_severity_check
            CHECK (severity IN ('error','warning','info')),
          CONSTRAINT gis_anomaly_clusters_strategy_check
            CHECK (strategy IN (
              'shared_entities','geometry_relationship','shared_provenance',
              'repeated_pattern','overlap_connected_component','common_root_cause'
            ))
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_gis_anomaly_clusters_audit "
        "ON public.gis_anomaly_clusters (audit_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_gis_anomaly_clusters_ac "
        "ON public.gis_anomaly_clusters (ac_no, created_at)"
    )

    # --- Investigations ---
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS public.gis_investigations (
          investigation_id UUID PRIMARY KEY,
          audit_id UUID NOT NULL,
          ac_no BIGINT NOT NULL,
          job_id UUID,
          cluster_id TEXT,
          issue_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
          path TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'queued',
          evidence_fingerprint TEXT NOT NULL,
          config_fingerprint TEXT NOT NULL DEFAULT '',
          result JSONB NOT NULL DEFAULT '{}'::jsonb,
          proposal JSONB NOT NULL DEFAULT '{}'::jsonb,
          missing_evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
          ai_run_id UUID,
          error TEXT,
          requested_by BIGINT NOT NULL,
          created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
          started_at TIMESTAMP WITH TIME ZONE,
          finished_at TIMESTAMP WITH TIME ZONE,
          CONSTRAINT gis_investigations_audit_fkey
            FOREIGN KEY (audit_id) REFERENCES public.gis_integrity_audits(audit_id) ON DELETE RESTRICT,
          CONSTRAINT gis_investigations_ac_fkey
            FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no) ON DELETE RESTRICT,
          CONSTRAINT gis_investigations_job_fkey
            FOREIGN KEY (job_id) REFERENCES public.gis_jobs(job_id) ON DELETE SET NULL,
          CONSTRAINT gis_investigations_actor_fkey
            FOREIGN KEY (requested_by) REFERENCES public.root_admins(root_admin_id) ON DELETE RESTRICT,
          CONSTRAINT gis_investigations_path_check
            CHECK (path IN ('deterministic','ai_assisted','manual_review')),
          CONSTRAINT gis_investigations_status_check
            CHECK (status IN ('queued','running','completed','failed','cancelled','cached'))
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_gis_investigations_audit "
        "ON public.gis_investigations (audit_id, created_at)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_gis_investigations_cache "
        "ON public.gis_investigations (evidence_fingerprint, config_fingerprint) "
        "WHERE status IN ('completed','cached')"
    )

    # Link plans.investigation_id after table exists
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'gis_integrity_plans_investigation_fkey'
          ) THEN
            ALTER TABLE public.gis_integrity_plans
              ADD CONSTRAINT gis_integrity_plans_investigation_fkey
              FOREIGN KEY (investigation_id) REFERENCES public.gis_investigations(investigation_id)
              ON DELETE SET NULL;
          END IF;
        END $$;
        """
    )

    # Evidence source types for spatial/historical packs
    op.execute("ALTER TABLE public.gis_evidence DROP CONSTRAINT IF EXISTS gis_evidence_source_type_check")
    op.execute(
        "ALTER TABLE public.gis_evidence "
        "ADD CONSTRAINT gis_evidence_source_type_check "
        "CHECK (source_type IN ("
        "'delimitation_record','lgd_mapping','official_admin_geography',"
        "'original_geometry_source','historical_mapping','db_relationship',"
        "'aggregate_integrity_check','spatial_topology','geometry_metrics',"
        "'boundary_version','election_association','classification_record',"
        "'cluster_aggregate'"
        "))"
    )

    # AI run statuses for cached/cancelled
    op.execute("ALTER TABLE public.gis_ai_runs DROP CONSTRAINT IF EXISTS gis_ai_runs_status_check")
    op.execute(
        "ALTER TABLE public.gis_ai_runs "
        "ADD CONSTRAINT gis_ai_runs_status_check "
        "CHECK (status IN ('completed','failed','rejected','skipped','cancelled','cached'))"
    )
    op.execute(
        "ALTER TABLE public.gis_ai_runs "
        "ADD COLUMN IF NOT EXISTS cluster_id TEXT"
    )
    op.execute(
        "ALTER TABLE public.gis_ai_runs "
        "ADD COLUMN IF NOT EXISTS investigation_id UUID"
    )


def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")

    op.execute("ALTER TABLE public.gis_integrity_plans DROP CONSTRAINT IF EXISTS gis_integrity_plans_investigation_fkey")
    op.execute("DROP TABLE IF EXISTS public.gis_investigations")
    op.execute("DROP TABLE IF EXISTS public.gis_anomaly_clusters")

    op.execute("ALTER TABLE public.gis_ai_runs DROP COLUMN IF EXISTS investigation_id")
    op.execute("ALTER TABLE public.gis_ai_runs DROP COLUMN IF EXISTS cluster_id")
    op.execute("ALTER TABLE public.gis_ai_runs DROP CONSTRAINT IF EXISTS gis_ai_runs_status_check")
    op.execute(
        "ALTER TABLE public.gis_ai_runs "
        "ADD CONSTRAINT gis_ai_runs_status_check "
        "CHECK (status IN ('completed','failed','rejected','skipped'))"
    )

    op.execute("ALTER TABLE public.gis_evidence DROP CONSTRAINT IF EXISTS gis_evidence_source_type_check")
    op.execute(
        "ALTER TABLE public.gis_evidence "
        "ADD CONSTRAINT gis_evidence_source_type_check "
        "CHECK (source_type IN ("
        "'delimitation_record','lgd_mapping','official_admin_geography',"
        "'original_geometry_source','historical_mapping','db_relationship',"
        "'aggregate_integrity_check'"
        "))"
    )

    op.execute("ALTER TABLE public.village_boundary_versions DROP CONSTRAINT IF EXISTS village_boundary_versions_plan_fkey")
    op.execute("ALTER TABLE public.village_boundary_versions DROP COLUMN IF EXISTS validation_outcome")
    op.execute("ALTER TABLE public.village_boundary_versions DROP COLUMN IF EXISTS geometry_fingerprint")
    op.execute("ALTER TABLE public.village_boundary_versions DROP COLUMN IF EXISTS plan_id")
    op.execute(
        "ALTER TABLE public.village_boundary_versions DROP CONSTRAINT IF EXISTS village_boundary_versions_change_type_check"
    )
    op.execute(
        "ALTER TABLE public.village_boundary_versions "
        "ADD CONSTRAINT village_boundary_versions_change_type_check "
        "CHECK (change_type IN ('create','update','rollback','import','split','merge'))"
    )

    op.execute("ALTER TABLE public.gis_jobs DROP CONSTRAINT IF EXISTS gis_jobs_scope_check")
    op.execute(
        "ALTER TABLE public.gis_jobs "
        "ADD CONSTRAINT gis_jobs_scope_check "
        "CHECK (scope_type IN ('ac','district','bulk_flagged','bulk_all','post_correction'))"
    )

    op.execute("ALTER TABLE public.gis_integrity_plans DROP COLUMN IF EXISTS approval_expires_at")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP COLUMN IF EXISTS cluster_id")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP COLUMN IF EXISTS investigation_id")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP COLUMN IF EXISTS risk")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP COLUMN IF EXISTS eligibility")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP COLUMN IF EXISTS impact")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP COLUMN IF EXISTS proposal")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP CONSTRAINT IF EXISTS gis_integrity_plans_status_check")
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD CONSTRAINT gis_integrity_plans_status_check "
        "CHECK (status IN ('draft','approved','rejected','applied','rolled_back'))"
    )
    prev_kinds = ",".join(f"'{c}'" for c in _PREV_PLAN_KINDS)
    op.execute("ALTER TABLE public.gis_integrity_plans DROP CONSTRAINT IF EXISTS gis_integrity_plans_kind_check")
    op.execute(
        f"ALTER TABLE public.gis_integrity_plans "
        f"ADD CONSTRAINT gis_integrity_plans_kind_check "
        f"CHECK (kind IN ({prev_kinds}))"
    )

    op.execute("ALTER TABLE public.gis_verified_exceptions DROP COLUMN IF EXISTS supporting_evidence_ids")
    op.execute("ALTER TABLE public.gis_verified_exceptions DROP COLUMN IF EXISTS source_version")
    op.execute("ALTER TABLE public.gis_verified_exceptions DROP COLUMN IF EXISTS geometry_fingerprint")
    op.execute("ALTER TABLE public.gis_verified_exceptions DROP COLUMN IF EXISTS entity_id")
    op.execute("ALTER TABLE public.gis_verified_exceptions DROP COLUMN IF EXISTS entity_type")
    prev_exc = ",".join(f"'{c}'" for c in _PREV_EXCEPTIONS)
    op.execute(
        "ALTER TABLE public.gis_verified_exceptions DROP CONSTRAINT IF EXISTS gis_verified_exceptions_type_check"
    )
    op.execute(
        f"ALTER TABLE public.gis_verified_exceptions "
        f"ADD CONSTRAINT gis_verified_exceptions_type_check "
        f"CHECK (exception_type IN ({prev_exc}))"
    )

    op.execute("DROP INDEX IF EXISTS public.idx_gis_integrity_issues_cluster")
    op.execute("ALTER TABLE public.gis_integrity_issues DROP COLUMN IF EXISTS investigation_status")
    op.execute("ALTER TABLE public.gis_integrity_issues DROP COLUMN IF EXISTS cluster_id")
    prev_class = ",".join(f"'{c}'" for c in _PREV_CLASSIFICATIONS)
    op.execute("ALTER TABLE public.gis_integrity_issues DROP CONSTRAINT IF EXISTS gis_integrity_issues_classification_check")
    op.execute(
        f"ALTER TABLE public.gis_integrity_issues "
        f"ADD CONSTRAINT gis_integrity_issues_classification_check "
        f"CHECK (classification IN ({prev_class}))"
    )
