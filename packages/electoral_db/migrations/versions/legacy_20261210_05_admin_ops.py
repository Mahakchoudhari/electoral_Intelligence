"""Root Admin shared ops foundation: GIS versions, wards, imports, corrections, DQ, audit entity keys."""
from alembic import op
import sqlalchemy as sa
from geoalchemy2 import Geometry
from sqlalchemy.dialects.postgresql import JSONB

revision = "legacy_20261210_05"
down_revision = "legacy_20261210_04"
branch_labels = None
depends_on = None


def upgrade():
    from electoral_db.legacy_baseline import identity

    identity(op.get_bind(), write=True)

    # --- GIS: objectid allocator for create flows (column stays non-identity) ---
    op.execute(
        """
        CREATE SEQUENCE IF NOT EXISTS public.village_boundaries_objectid_seq
            AS bigint INCREMENT BY 1 MINVALUE 1 NO MAXVALUE START WITH 1 CACHE 1 NO CYCLE
        """
    )
    op.execute(
        """
        SELECT setval(
            'public.village_boundaries_objectid_seq',
            GREATEST(COALESCE((SELECT MAX(objectid) FROM public.village_boundaries), 1), 1),
            true
        )
        """
    )

    # --- GIS boundary version history ---
    op.create_table(
        "village_boundary_versions",
        sa.Column(
            "version_id",
            sa.BIGINT(),
            sa.Identity(
                always=False,
                start=1,
                increment=1,
                minvalue=1,
                maxvalue=9223372036854775807,
                cache=1,
                cycle=False,
            ),
            nullable=False,
        ),
        sa.Column("objectid", sa.BIGINT(), nullable=False),
        sa.Column("version_no", sa.INTEGER(), nullable=False),
        sa.Column("village_id", sa.BIGINT(), nullable=True),
        sa.Column("ac_no", sa.BIGINT(), nullable=False),
        sa.Column("district_code", sa.INTEGER(), nullable=False),
        sa.Column("vil_lgd", sa.BIGINT(), nullable=True),
        sa.Column("name", sa.TEXT(), nullable=False),
        sa.Column("alternate_name", sa.TEXT(), nullable=True),
        sa.Column(
            "gis_object",
            Geometry(geometry_type="MULTIPOLYGON", srid=4326, dimension=2, spatial_index=False),
            nullable=False,
        ),
        sa.Column("source_properties", JSONB(), nullable=False),
        sa.Column("change_type", sa.TEXT(), nullable=False),
        sa.Column("reason", sa.TEXT(), nullable=True),
        sa.Column("acting_root_admin_id", sa.BIGINT(), nullable=True),
        sa.Column("acting_username", sa.TEXT(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("version_id", name="village_boundary_versions_pkey"),
        sa.ForeignKeyConstraint(
            ["objectid"],
            ["village_boundaries.objectid"],
            name="village_boundary_versions_objectid_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["acting_root_admin_id"],
            ["root_admins.root_admin_id"],
            name="village_boundary_versions_acting_root_admin_id_fkey",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "objectid",
            "version_no",
            name="uq_village_boundary_versions_objectid_version",
        ),
        sa.CheckConstraint(
            "change_type IN ('create', 'update', 'rollback', 'import', 'split', 'merge')",
            name="village_boundary_versions_change_type_check",
        ),
        sa.CheckConstraint(
            "version_no >= 1",
            name="village_boundary_versions_version_no_check",
        ),
    )
    op.create_index(
        "idx_village_boundary_versions_objectid_created",
        "village_boundary_versions",
        ["objectid", "created_at"],
        unique=False,
    )
    op.execute(
        "CREATE INDEX village_boundary_versions_gis_object_gix "
        "ON public.village_boundary_versions USING gist (gis_object)"
    )

    # --- Urban wards ---
    op.create_table(
        "urban_wards",
        sa.Column(
            "ward_id",
            sa.BIGINT(),
            sa.Identity(
                always=False,
                start=1,
                increment=1,
                minvalue=1,
                maxvalue=9223372036854775807,
                cache=1,
                cycle=False,
            ),
            nullable=False,
        ),
        sa.Column("district_code", sa.INTEGER(), nullable=False),
        sa.Column("ac_no", sa.BIGINT(), nullable=True),
        sa.Column("ward_code", sa.TEXT(), nullable=True),
        sa.Column("ward_name", sa.TEXT(), nullable=False),
        sa.Column("ward_name_hi", sa.TEXT(), nullable=True),
        sa.Column(
            "gis_boundary",
            Geometry(geometry_type="MULTIPOLYGON", srid=4326, dimension=2, spatial_index=False),
            nullable=True,
        ),
        sa.Column("is_active", sa.BOOLEAN(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("ward_id", name="urban_wards_pkey"),
        sa.ForeignKeyConstraint(
            ["district_code"],
            ["districts.district_code"],
            name="urban_wards_district_code_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["ac_no"],
            ["ac.ac_no"],
            name="urban_wards_ac_no_fkey",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "district_code",
            "ward_code",
            name="uq_urban_wards_district_ward_code",
        ),
    )
    op.create_index("idx_urban_wards_district_code", "urban_wards", ["district_code"], unique=False)
    op.create_index("idx_urban_wards_ac_no", "urban_wards", ["ac_no"], unique=False)
    op.execute(
        "CREATE INDEX urban_wards_gis_boundary_gix "
        "ON public.urban_wards USING gist (gis_boundary)"
    )

    # --- Import batch lifecycle / commit tracking (expand-contract) ---
    op.add_column("import_batches", sa.Column("source_filename", sa.TEXT(), nullable=True))
    op.add_column("import_batches", sa.Column("total_rows", sa.INTEGER(), nullable=True))
    op.add_column("import_batches", sa.Column("valid_rows", sa.INTEGER(), nullable=True))
    op.add_column("import_batches", sa.Column("error_rows", sa.INTEGER(), nullable=True))
    op.add_column("import_batches", sa.Column("warning_rows", sa.INTEGER(), nullable=True))
    op.add_column("import_batches", sa.Column("error_summary", JSONB(), nullable=True))
    op.add_column("import_batches", sa.Column("notes", sa.TEXT(), nullable=True))
    op.add_column(
        "import_batches",
        sa.Column("committed_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "import_batches",
        sa.Column("committed_by_root_admin_id", sa.BIGINT(), nullable=True),
    )
    op.add_column(
        "import_batches",
        sa.Column("aborted_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "import_batches",
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_foreign_key(
        "import_batches_committed_by_root_admin_id_fkey",
        "import_batches",
        "root_admins",
        ["committed_by_root_admin_id"],
        ["root_admin_id"],
        ondelete="SET NULL",
    )
    op.drop_constraint("import_batches_status_check", "import_batches", type_="check")
    op.create_check_constraint(
        "import_batches_status_check",
        "import_batches",
        "status = ANY (ARRAY["
        "'loading'::text, 'validated'::text, 'staging_review'::text, "
        "'completed'::text, 'completed_with_warnings'::text, 'committed'::text, "
        "'failed'::text, 'aborted'::text"
        "])",
    )
    op.create_check_constraint(
        "import_batches_total_rows_check",
        "import_batches",
        "total_rows IS NULL OR total_rows >= 0",
    )
    op.create_check_constraint(
        "import_batches_valid_rows_check",
        "import_batches",
        "valid_rows IS NULL OR valid_rows >= 0",
    )
    op.create_check_constraint(
        "import_batches_error_rows_check",
        "import_batches",
        "error_rows IS NULL OR error_rows >= 0",
    )
    op.create_check_constraint(
        "import_batches_warning_rows_check",
        "import_batches",
        "warning_rows IS NULL OR warning_rows >= 0",
    )

    # --- Controlled booth result corrections (append-only provenance) ---
    op.create_table(
        "booth_result_corrections",
        sa.Column(
            "correction_id",
            sa.BIGINT(),
            sa.Identity(
                always=False,
                start=1,
                increment=1,
                minvalue=1,
                maxvalue=9223372036854775807,
                cache=1,
                cycle=False,
            ),
            nullable=False,
        ),
        sa.Column("booth_id", sa.BIGINT(), nullable=False),
        sa.Column("field_name", sa.TEXT(), nullable=False),
        sa.Column("previous_value", JSONB(), nullable=True),
        sa.Column("new_value", JSONB(), nullable=True),
        sa.Column("reason", sa.TEXT(), nullable=False),
        sa.Column("acting_root_admin_id", sa.BIGINT(), nullable=False),
        sa.Column("acting_username", sa.TEXT(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("correction_id", name="booth_result_corrections_pkey"),
        sa.ForeignKeyConstraint(
            ["booth_id"],
            ["booth_results.booth_id"],
            name="booth_result_corrections_booth_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["acting_root_admin_id"],
            ["root_admins.root_admin_id"],
            name="booth_result_corrections_acting_root_admin_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "length(btrim(reason)) > 0",
            name="booth_result_corrections_reason_check",
        ),
        sa.CheckConstraint(
            "length(btrim(field_name)) > 0",
            name="booth_result_corrections_field_name_check",
        ),
    )
    op.create_index(
        "idx_booth_result_corrections_booth_id_created",
        "booth_result_corrections",
        ["booth_id", "created_at"],
        unique=False,
    )

    # --- Data quality resolution records ---
    op.create_table(
        "data_quality_resolutions",
        sa.Column(
            "resolution_id",
            sa.BIGINT(),
            sa.Identity(
                always=False,
                start=1,
                increment=1,
                minvalue=1,
                maxvalue=9223372036854775807,
                cache=1,
                cycle=False,
            ),
            nullable=False,
        ),
        sa.Column("issue_key", sa.TEXT(), nullable=False),
        sa.Column("issue_type", sa.TEXT(), nullable=False),
        sa.Column("entity_type", sa.TEXT(), nullable=True),
        sa.Column("entity_id", sa.TEXT(), nullable=True),
        sa.Column("status", sa.TEXT(), server_default=sa.text("'resolved'"), nullable=False),
        sa.Column("resolution_note", sa.TEXT(), nullable=True),
        sa.Column("acting_root_admin_id", sa.BIGINT(), nullable=False),
        sa.Column("acting_username", sa.TEXT(), nullable=False),
        sa.Column(
            "resolved_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("resolution_id", name="data_quality_resolutions_pkey"),
        sa.ForeignKeyConstraint(
            ["acting_root_admin_id"],
            ["root_admins.root_admin_id"],
            name="data_quality_resolutions_acting_root_admin_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("issue_key", name="uq_data_quality_resolutions_issue_key"),
        sa.CheckConstraint(
            "status IN ('open', 'resolved', 'wont_fix', 'reopened')",
            name="data_quality_resolutions_status_check",
        ),
    )
    op.create_index(
        "idx_data_quality_resolutions_status_updated",
        "data_quality_resolutions",
        ["status", "updated_at"],
        unique=False,
    )
    op.create_index(
        "idx_data_quality_resolutions_entity",
        "data_quality_resolutions",
        ["entity_type", "entity_id"],
        unique=False,
    )

    # --- Persistent admin auditing: typed entity keys on existing audit table ---
    op.add_column("root_admin_audit_logs", sa.Column("entity_type", sa.TEXT(), nullable=True))
    op.add_column("root_admin_audit_logs", sa.Column("entity_id", sa.TEXT(), nullable=True))
    op.create_index(
        "idx_root_admin_audit_logs_entity",
        "root_admin_audit_logs",
        ["entity_type", "entity_id"],
        unique=False,
    )

    for table in (
        "village_boundary_versions",
        "urban_wards",
        "booth_result_corrections",
        "data_quality_resolutions",
    ):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")


def downgrade():
    op.drop_index("idx_root_admin_audit_logs_entity", table_name="root_admin_audit_logs")
    op.drop_column("root_admin_audit_logs", "entity_id")
    op.drop_column("root_admin_audit_logs", "entity_type")

    op.drop_index("idx_data_quality_resolutions_entity", table_name="data_quality_resolutions")
    op.drop_index(
        "idx_data_quality_resolutions_status_updated",
        table_name="data_quality_resolutions",
    )
    op.drop_table("data_quality_resolutions")

    op.drop_index(
        "idx_booth_result_corrections_booth_id_created",
        table_name="booth_result_corrections",
    )
    op.drop_table("booth_result_corrections")

    op.drop_constraint("import_batches_warning_rows_check", "import_batches", type_="check")
    op.drop_constraint("import_batches_error_rows_check", "import_batches", type_="check")
    op.drop_constraint("import_batches_valid_rows_check", "import_batches", type_="check")
    op.drop_constraint("import_batches_total_rows_check", "import_batches", type_="check")
    op.drop_constraint("import_batches_status_check", "import_batches", type_="check")
    # Fail closed if expanded statuses were used — refuse silent data loss on downgrade.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM public.import_batches
                WHERE status NOT IN ('loading', 'validated', 'completed', 'failed')
            ) THEN
                RAISE EXCEPTION
                    'Cannot downgrade legacy_20261210_05: import_batches has expanded statuses';
            END IF;
        END $$;
        """
    )
    op.create_check_constraint(
        "import_batches_status_check",
        "import_batches",
        "status = ANY (ARRAY["
        "'loading'::text, 'validated'::text, 'completed'::text, 'failed'::text"
        "])",
    )
    op.drop_constraint(
        "import_batches_committed_by_root_admin_id_fkey",
        "import_batches",
        type_="foreignkey",
    )
    op.drop_column("import_batches", "updated_at")
    op.drop_column("import_batches", "aborted_at")
    op.drop_column("import_batches", "committed_by_root_admin_id")
    op.drop_column("import_batches", "committed_at")
    op.drop_column("import_batches", "notes")
    op.drop_column("import_batches", "error_summary")
    op.drop_column("import_batches", "warning_rows")
    op.drop_column("import_batches", "error_rows")
    op.drop_column("import_batches", "valid_rows")
    op.drop_column("import_batches", "total_rows")
    op.drop_column("import_batches", "source_filename")

    op.execute("DROP INDEX IF EXISTS public.urban_wards_gis_boundary_gix")
    op.drop_index("idx_urban_wards_ac_no", table_name="urban_wards")
    op.drop_index("idx_urban_wards_district_code", table_name="urban_wards")
    op.drop_table("urban_wards")

    op.execute("DROP INDEX IF EXISTS public.village_boundary_versions_gis_object_gix")
    op.drop_index(
        "idx_village_boundary_versions_objectid_created",
        table_name="village_boundary_versions",
    )
    op.drop_table("village_boundary_versions")

    op.execute("DROP SEQUENCE IF EXISTS public.village_boundaries_objectid_seq")
