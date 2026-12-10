"""Reconstruct the verified legacy application schema without historical data."""
from pathlib import Path
from alembic import op
revision='legacy_20261210_01'
down_revision=None
branch_labels=None
depends_on=None

def upgrade():
    from electoral_db.legacy_baseline import identity, verify
    c=op.get_bind();identity(c,write=True)
    if c.exec_driver_sql("select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and c.relkind in ('r','p') and c.relname not in ('spatial_ref_sys','alembic_version')").scalar():
        raise RuntimeError('Baseline reconstruction requires an empty application schema; use verified adoption for snapshots')
    sql=Path(__file__).resolve().parents[1].joinpath('baseline.sql').read_text()
    c.exec_driver_sql(sql,execution_options={'no_parameters':True})
    verify(c)

def downgrade():
    raise RuntimeError('Baseline removal is intentionally prohibited; use disposable incremental downgrades')
