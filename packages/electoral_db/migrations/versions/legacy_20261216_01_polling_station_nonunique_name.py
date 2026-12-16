"""Polling stations: drop AC-wide unique station name constraint and add village-aware lookup index."""
from alembic import op

revision = "legacy_20261216_01"
down_revision = "legacy_20261215_06"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute(
        "ALTER TABLE public.polling_stations "
        "DROP CONSTRAINT IF EXISTS uq_polling_station_ac_name"
    )
    op.execute("DROP INDEX IF EXISTS public.uq_polling_station_ac_name")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_polling_stations_ac_village_norm_name "
        "ON public.polling_stations USING btree (ac_no, village_id, lower(btrim(name)))"
    )


def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("DROP INDEX IF EXISTS public.idx_polling_stations_ac_village_norm_name")
    op.execute(
        "ALTER TABLE public.polling_stations "
        "ADD CONSTRAINT uq_polling_station_ac_name UNIQUE (ac_no, name)"
    )
