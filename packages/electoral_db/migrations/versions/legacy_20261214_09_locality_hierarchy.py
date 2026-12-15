"""Treat villages as localities; link polling_stations to villages.

Adds:
- villages.locality_type (village|city_town|ward|area|unknown), default unknown
- polling_stations.village_id nullable FK → villages(village_id)
"""
from alembic import op
import sqlalchemy as sa

revision = "legacy_20261214_09"
down_revision = "legacy_20261214_08"
branch_labels = None
depends_on = None

_LOCALITY_TYPES = "'village','city_town','ward','area','unknown'"


def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '15s'")

    op.execute(
        "ALTER TABLE public.villages "
        "ADD COLUMN locality_type TEXT DEFAULT 'unknown' NOT NULL"
    )
    op.execute(
        f"ALTER TABLE public.villages "
        f"ADD CONSTRAINT villages_locality_type_check "
        f"CHECK (locality_type IN ({_LOCALITY_TYPES}))"
    )

    op.execute(
        "ALTER TABLE public.polling_stations "
        "ADD COLUMN village_id BIGINT"
    )
    op.execute(
        "ALTER TABLE public.polling_stations "
        "ADD CONSTRAINT polling_stations_village_id_fkey "
        "FOREIGN KEY (village_id) REFERENCES public.villages(village_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_stations_village "
        "ON public.polling_stations(village_id)"
    )


def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '15s'")

    op.execute("DROP INDEX IF EXISTS public.idx_stations_village")
    op.execute(
        "ALTER TABLE public.polling_stations "
        "DROP CONSTRAINT IF EXISTS polling_stations_village_id_fkey"
    )
    op.execute("ALTER TABLE public.polling_stations DROP COLUMN IF EXISTS village_id")

    op.execute(
        "ALTER TABLE public.villages "
        "DROP CONSTRAINT IF EXISTS villages_locality_type_check"
    )
    op.execute("ALTER TABLE public.villages DROP COLUMN IF EXISTS locality_type")
