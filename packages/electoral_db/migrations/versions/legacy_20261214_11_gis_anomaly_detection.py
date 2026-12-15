"""Phase 1 GIS anomaly detection: classifications, issue fingerprints, audit linkage, exceptions."""
from alembic import op

revision = "legacy_20261214_11"
down_revision = "legacy_20261214_10"
branch_labels = None
depends_on = None

_NEW_CLASSIFICATIONS = (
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

_NEW_EXCEPTION_TYPES = (
    "valid_cross_district_boundary",
    "shared_municipal_boundary",
    "delimitation_enclave",
    "water_body",
    "incomplete_source_coverage",
    "legitimate_containment",
)


def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")

    op.execute(
        "ALTER TABLE public.gis_integrity_issues "
        "ADD COLUMN IF NOT EXISTS fingerprint TEXT"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_gis_integrity_issues_audit_fingerprint "
        "ON public.gis_integrity_issues (audit_id, fingerprint)"
    )

    op.execute(
        "ALTER TABLE public.gis_integrity_audits "
        "ADD COLUMN IF NOT EXISTS parent_plan_id UUID"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_audits "
        "ADD COLUMN IF NOT EXISTS trigger_source TEXT NOT NULL DEFAULT 'manual'"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_audits "
        "ADD COLUMN IF NOT EXISTS comparison JSONB NOT NULL DEFAULT '{}'::jsonb"
    )
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'gis_integrity_audits_parent_plan_fkey'
          ) THEN
            ALTER TABLE public.gis_integrity_audits
              ADD CONSTRAINT gis_integrity_audits_parent_plan_fkey
              FOREIGN KEY (parent_plan_id) REFERENCES public.gis_integrity_plans(plan_id)
              ON DELETE SET NULL;
          END IF;
        END $$;
        """
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_audits DROP CONSTRAINT IF EXISTS gis_integrity_audits_trigger_check"
    )
    op.execute(
        "ALTER TABLE public.gis_integrity_audits "
        "ADD CONSTRAINT gis_integrity_audits_trigger_check "
        "CHECK (trigger_source IN ('manual','job','post_correction','retry'))"
    )

    class_list = ",".join(f"'{c}'" for c in _NEW_CLASSIFICATIONS)
    op.execute("ALTER TABLE public.gis_integrity_issues DROP CONSTRAINT IF EXISTS gis_integrity_issues_classification_check")
    op.execute(
        f"ALTER TABLE public.gis_integrity_issues "
        f"ADD CONSTRAINT gis_integrity_issues_classification_check "
        f"CHECK (classification IN ({class_list}))"
    )

    exc_list = ",".join(f"'{c}'" for c in _NEW_EXCEPTION_TYPES)
    op.execute(
        "ALTER TABLE public.gis_verified_exceptions DROP CONSTRAINT IF EXISTS gis_verified_exceptions_type_check"
    )
    op.execute(
        f"ALTER TABLE public.gis_verified_exceptions "
        f"ADD CONSTRAINT gis_verified_exceptions_type_check "
        f"CHECK (exception_type IN ({exc_list}))"
    )

    # Allow post_correction scope on jobs (AC-scoped re-audit after apply).
    op.execute("ALTER TABLE public.gis_jobs DROP CONSTRAINT IF EXISTS gis_jobs_scope_check")
    op.execute(
        "ALTER TABLE public.gis_jobs "
        "ADD CONSTRAINT gis_jobs_scope_check "
        "CHECK (scope_type IN ('ac','district','bulk_flagged','bulk_all','post_correction'))"
    )


def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")

    op.execute("ALTER TABLE public.gis_jobs DROP CONSTRAINT IF EXISTS gis_jobs_scope_check")
    op.execute(
        "ALTER TABLE public.gis_jobs "
        "ADD CONSTRAINT gis_jobs_scope_check "
        "CHECK (scope_type IN ('ac','district','bulk_flagged','bulk_all'))"
    )

    old_exc = (
        "'valid_cross_district_boundary','shared_municipal_boundary','delimitation_enclave'"
    )
    op.execute(
        "ALTER TABLE public.gis_verified_exceptions DROP CONSTRAINT IF EXISTS gis_verified_exceptions_type_check"
    )
    op.execute(
        f"ALTER TABLE public.gis_verified_exceptions "
        f"ADD CONSTRAINT gis_verified_exceptions_type_check "
        f"CHECK (exception_type IN ({old_exc}))"
    )

    old_class = (
        "'valid_cross_district_boundary','incorrect_ac_geometry',"
        "'incorrect_district_geometry','incorrect_village_mapping',"
        "'boundary_source_version_mismatch','requires_manual_verification',"
        "'duplicate_or_blank_record','missing_relationship','invalid_geometry',"
        "'spatial_topology_defect','lgd_code_conflict'"
    )
    # Downgrade refuses if newer classifications are present.
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (
            SELECT 1 FROM public.gis_integrity_issues
            WHERE classification NOT IN ({old_class})
          ) THEN
            RAISE EXCEPTION 'Refuse downgrade: newer anomaly classifications present';
          END IF;
        END $$;
        """
    )
    op.execute("ALTER TABLE public.gis_integrity_issues DROP CONSTRAINT IF EXISTS gis_integrity_issues_classification_check")
    op.execute(
        f"ALTER TABLE public.gis_integrity_issues "
        f"ADD CONSTRAINT gis_integrity_issues_classification_check "
        f"CHECK (classification IN ({old_class}))"
    )

    op.execute("ALTER TABLE public.gis_integrity_audits DROP CONSTRAINT IF EXISTS gis_integrity_audits_parent_plan_fkey")
    op.execute("ALTER TABLE public.gis_integrity_audits DROP CONSTRAINT IF EXISTS gis_integrity_audits_trigger_check")
    op.execute("ALTER TABLE public.gis_integrity_audits DROP COLUMN IF EXISTS comparison")
    op.execute("ALTER TABLE public.gis_integrity_audits DROP COLUMN IF EXISTS trigger_source")
    op.execute("ALTER TABLE public.gis_integrity_audits DROP COLUMN IF EXISTS parent_plan_id")
    op.execute("DROP INDEX IF EXISTS public.idx_gis_integrity_issues_audit_fingerprint")
    op.execute("ALTER TABLE public.gis_integrity_issues DROP COLUMN IF EXISTS fingerprint")
