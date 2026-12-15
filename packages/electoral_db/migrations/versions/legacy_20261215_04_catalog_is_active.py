"""Polling + election master catalogs: is_active on stations, booths, elections, parties, candidates."""
from alembic import op

revision = "legacy_20261215_05"
down_revision = "legacy_20261215_04"
branch_labels = None
depends_on = None

_TABLES = (
    "polling_stations",
    "election_booths",
    "elections",
    "parties",
    "candidates",
)


def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '15s'")
    for table in _TABLES:
        op.execute(
            f"ALTER TABLE public.{table} "
            f"ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT true NOT NULL"
        )
        op.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_is_active ON public.{table}(is_active)")


def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '15s'")
    for table in reversed(_TABLES):
        op.execute(f"DROP INDEX IF EXISTS public.idx_{table}_is_active")
        op.execute(f"ALTER TABLE public.{table} DROP COLUMN IF EXISTS is_active")