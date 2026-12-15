"""Polling identity: correction_identity column, superseded status, active unique index."""
from alembic import op

revision = "legacy_20261215_06"
down_revision = "legacy_20261215_05"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    # Wait for app traffic to release row locks (Neon + active Railway replicas).
    op.execute("SET LOCAL lock_timeout = '0'")
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "ADD COLUMN IF NOT EXISTS correction_identity TEXT"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "ADD COLUMN IF NOT EXISTS superseded_by UUID REFERENCES public.polling_identity_proposals(proposal_id) "
        "ON DELETE SET NULL"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "DROP CONSTRAINT IF EXISTS polling_identity_proposals_status_check"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "ADD CONSTRAINT polling_identity_proposals_status_check CHECK (status IN ("
        "'draft','approved','rejected','applied','rolled_back','superseded'"
        "))"
    )
    op.execute("DROP INDEX IF EXISTS public.uq_polling_identity_active_correction")
    from electoral_db.polling_identity_backfill import run_legacy_dedup_upgrade

    conn = op.get_bind()
    run_legacy_dedup_upgrade(conn)
    op.execute(
        "CREATE UNIQUE INDEX uq_polling_identity_active_correction "
        "ON public.polling_identity_proposals (correction_identity) "
        "WHERE correction_identity IS NOT NULL AND status IN ('draft', 'approved')"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_polling_identity_correction_ac "
        "ON public.polling_identity_proposals (ac_no, correction_identity)"
    )


def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("DROP INDEX IF EXISTS public.idx_polling_identity_correction_ac")
    op.execute("DROP INDEX IF EXISTS public.uq_polling_identity_active_correction")
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "DROP CONSTRAINT IF EXISTS polling_identity_proposals_status_check"
    )
    # Rows left as superseded remain; removing status value would violate CHECK if any remain.
    op.execute(
        """
        UPDATE public.polling_identity_proposals
        SET status = 'rejected',
            reason = left(COALESCE(reason, '') || ' | downgrade legacy_20261215_06', 2000)
        WHERE status = 'superseded'
        """
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "ADD CONSTRAINT polling_identity_proposals_status_check CHECK (status IN ("
        "'draft','approved','rejected','applied','rolled_back'"
        "))"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "DROP COLUMN IF EXISTS superseded_by"
    )
    op.execute(
        "ALTER TABLE public.polling_identity_proposals "
        "DROP COLUMN IF EXISTS correction_identity"
    )