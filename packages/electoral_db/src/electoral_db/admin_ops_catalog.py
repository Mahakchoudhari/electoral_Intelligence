"""Root Admin operations tables — incremental, independent of the frozen legacy baseline."""

import sqlalchemy as sa
from geoalchemy2 import Geometry
from sqlalchemy import BIGINT, BOOLEAN, INTEGER, TEXT, TIMESTAMP
from sqlalchemy.dialects.postgresql import JSONB

metadata = sa.MetaData()


VILLAGE_BOUNDARY_VERSIONS_TABLE = sa.Table(
    "village_boundary_versions",
    metadata,
    sa.Column(
        "version_id",
        BIGINT(),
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
    sa.Column("objectid", BIGINT(), nullable=False),
    sa.Column("version_no", INTEGER(), nullable=False),
    sa.Column("village_id", BIGINT(), nullable=True),
    sa.Column("ac_no", BIGINT(), nullable=False),
    sa.Column("district_code", INTEGER(), nullable=False),
    sa.Column("vil_lgd", BIGINT(), nullable=True),
    sa.Column("name", TEXT(), nullable=False),
    sa.Column("alternate_name", TEXT(), nullable=True),
    sa.Column(
        "gis_object",
        Geometry(geometry_type="MULTIPOLYGON", srid=4326, dimension=2, spatial_index=False),
        nullable=False,
    ),
    sa.Column("source_properties", JSONB(), nullable=False),
    sa.Column("change_type", TEXT(), nullable=False),
    sa.Column("reason", TEXT(), nullable=True),
    sa.Column("acting_root_admin_id", BIGINT(), nullable=True),
    sa.Column("acting_username", TEXT(), nullable=True),
    sa.Column(
        "created_at",
        TIMESTAMP(timezone=True),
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
    sa.UniqueConstraint("objectid", "version_no", name="uq_village_boundary_versions_objectid_version"),
    sa.CheckConstraint(
        "change_type IN ('create', 'update', 'rollback', 'import', 'split', 'merge')",
        name="village_boundary_versions_change_type_check",
    ),
    sa.CheckConstraint("version_no >= 1", name="village_boundary_versions_version_no_check"),
)
VILLAGE_BOUNDARY_VERSIONS_TABLE.append_constraint(
    sa.Index(
        "idx_village_boundary_versions_objectid_created",
        VILLAGE_BOUNDARY_VERSIONS_TABLE.c["objectid"],
        VILLAGE_BOUNDARY_VERSIONS_TABLE.c["created_at"],
        unique=False,
    )
)
VILLAGE_BOUNDARY_VERSIONS_TABLE.append_constraint(
    sa.Index(
        "village_boundary_versions_gis_object_gix",
        VILLAGE_BOUNDARY_VERSIONS_TABLE.c["gis_object"],
        unique=False,
        postgresql_using="gist",
    )
)


URBAN_WARDS_TABLE = sa.Table(
    "urban_wards",
    metadata,
    sa.Column(
        "ward_id",
        BIGINT(),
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
    sa.Column("district_code", INTEGER(), nullable=False),
    sa.Column("ac_no", BIGINT(), nullable=True),
    sa.Column("ward_code", TEXT(), nullable=True),
    sa.Column("ward_name", TEXT(), nullable=False),
    sa.Column("ward_name_hi", TEXT(), nullable=True),
    sa.Column(
        "gis_boundary",
        Geometry(geometry_type="MULTIPOLYGON", srid=4326, dimension=2, spatial_index=False),
        nullable=True,
    ),
    sa.Column("is_active", BOOLEAN(), server_default=sa.text("true"), nullable=False),
    sa.Column(
        "created_at",
        TIMESTAMP(timezone=True),
        server_default=sa.text("now()"),
        nullable=False,
    ),
    sa.Column(
        "updated_at",
        TIMESTAMP(timezone=True),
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
    sa.UniqueConstraint("district_code", "ward_code", name="uq_urban_wards_district_ward_code"),
)
URBAN_WARDS_TABLE.append_constraint(
    sa.Index("idx_urban_wards_district_code", URBAN_WARDS_TABLE.c["district_code"], unique=False)
)
URBAN_WARDS_TABLE.append_constraint(
    sa.Index("idx_urban_wards_ac_no", URBAN_WARDS_TABLE.c["ac_no"], unique=False)
)
URBAN_WARDS_TABLE.append_constraint(
    sa.Index(
        "urban_wards_gis_boundary_gix",
        URBAN_WARDS_TABLE.c["gis_boundary"],
        unique=False,
        postgresql_using="gist",
    )
)


BOOTH_RESULT_CORRECTIONS_TABLE = sa.Table(
    "booth_result_corrections",
    metadata,
    sa.Column(
        "correction_id",
        BIGINT(),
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
    sa.Column("booth_id", BIGINT(), nullable=False),
    sa.Column("field_name", TEXT(), nullable=False),
    sa.Column("previous_value", JSONB(), nullable=True),
    sa.Column("new_value", JSONB(), nullable=True),
    sa.Column("reason", TEXT(), nullable=False),
    sa.Column("acting_root_admin_id", BIGINT(), nullable=False),
    sa.Column("acting_username", TEXT(), nullable=False),
    sa.Column(
        "created_at",
        TIMESTAMP(timezone=True),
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
    sa.CheckConstraint("length(btrim(reason)) > 0", name="booth_result_corrections_reason_check"),
    sa.CheckConstraint("length(btrim(field_name)) > 0", name="booth_result_corrections_field_name_check"),
)
BOOTH_RESULT_CORRECTIONS_TABLE.append_constraint(
    sa.Index(
        "idx_booth_result_corrections_booth_id_created",
        BOOTH_RESULT_CORRECTIONS_TABLE.c["booth_id"],
        BOOTH_RESULT_CORRECTIONS_TABLE.c["created_at"],
        unique=False,
    )
)


DATA_QUALITY_RESOLUTIONS_TABLE = sa.Table(
    "data_quality_resolutions",
    metadata,
    sa.Column(
        "resolution_id",
        BIGINT(),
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
    sa.Column("issue_key", TEXT(), nullable=False),
    sa.Column("issue_type", TEXT(), nullable=False),
    sa.Column("entity_type", TEXT(), nullable=True),
    sa.Column("entity_id", TEXT(), nullable=True),
    sa.Column("status", TEXT(), server_default=sa.text("'resolved'"), nullable=False),
    sa.Column("resolution_note", TEXT(), nullable=True),
    sa.Column("acting_root_admin_id", BIGINT(), nullable=False),
    sa.Column("acting_username", TEXT(), nullable=False),
    sa.Column(
        "resolved_at",
        TIMESTAMP(timezone=True),
        server_default=sa.text("now()"),
        nullable=False,
    ),
    sa.Column(
        "created_at",
        TIMESTAMP(timezone=True),
        server_default=sa.text("now()"),
        nullable=False,
    ),
    sa.Column(
        "updated_at",
        TIMESTAMP(timezone=True),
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
DATA_QUALITY_RESOLUTIONS_TABLE.append_constraint(
    sa.Index(
        "idx_data_quality_resolutions_status_updated",
        DATA_QUALITY_RESOLUTIONS_TABLE.c["status"],
        DATA_QUALITY_RESOLUTIONS_TABLE.c["updated_at"],
        unique=False,
    )
)
DATA_QUALITY_RESOLUTIONS_TABLE.append_constraint(
    sa.Index(
        "idx_data_quality_resolutions_entity",
        DATA_QUALITY_RESOLUTIONS_TABLE.c["entity_type"],
        DATA_QUALITY_RESOLUTIONS_TABLE.c["entity_id"],
        unique=False,
    )
)
