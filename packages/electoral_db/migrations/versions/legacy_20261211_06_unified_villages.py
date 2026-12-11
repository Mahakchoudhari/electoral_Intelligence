"""Retire the empty ward entity; villages remain the geographic identifier.

Only an empty table without external dependencies may be removed. Historical
revision 05 is immutable; downgrade DDL below preserves its original definition.
"""
from alembic import op
import sqlalchemy as sa
from geoalchemy2 import Geometry

revision = "legacy_20261211_06"
down_revision = "legacy_20261210_05"
branch_labels = None
depends_on = None


def upgrade():
    # Lock precedes emptiness/dependency checks and is held until transaction end.
    # Fail rather than allowing RLS to hide rows from the emptiness check.
    op.execute("SET LOCAL row_security = off")
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.execute("LOCK TABLE public.urban_wards IN ACCESS EXCLUSIVE MODE")
    op.execute(r"""
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM public.urban_wards) THEN
            RAISE EXCEPTION 'Refusing to remove urban_wards: table contains data';
        END IF;
        IF EXISTS (SELECT 1 FROM pg_constraint
                   WHERE confrelid = 'public.urban_wards'::regclass) THEN
            RAISE EXCEPTION 'Refusing to remove urban_wards: incoming foreign keys';
        END IF;
        IF EXISTS (SELECT 1 FROM pg_trigger
                   WHERE tgrelid = 'public.urban_wards'::regclass AND NOT tgisinternal)
           OR EXISTS (SELECT 1 FROM pg_policy
                      WHERE polrelid = 'public.urban_wards'::regclass) THEN
            RAISE EXCEPTION 'Refusing to remove urban_wards: custom triggers or policies';
        END IF;
        IF EXISTS (
            SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname NOT IN ('pg_catalog','information_schema')
              AND p.prosrc ~* '\murban_wards\M'
        ) THEN
            RAISE EXCEPTION 'Refusing to remove urban_wards: function reference';
        END IF;
    END $$
    """)
    # RESTRICT is intentional: PostgreSQL aborts on any unanticipated dependency.
    op.execute("DROP TABLE public.urban_wards RESTRICT")


def downgrade():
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
            ["public.districts.district_code"],
            name="urban_wards_district_code_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["ac_no"],
            ["public.ac.ac_no"],
            name="urban_wards_ac_no_fkey",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "district_code",
            "ward_code",
            name="uq_urban_wards_district_ward_code",
        ),
        schema="public",
    )
    op.create_index("idx_urban_wards_district_code", "urban_wards", ["district_code"], unique=False, schema="public")
    op.create_index("idx_urban_wards_ac_no", "urban_wards", ["ac_no"], unique=False, schema="public")
    op.execute(
        "CREATE INDEX urban_wards_gis_boundary_gix "
        "ON public.urban_wards USING gist (gis_boundary)"
    )


    # Revision 05 enables RLS on all newly introduced operational tables.
    op.execute("ALTER TABLE public.urban_wards ENABLE ROW LEVEL SECURITY")
