"""Job dispatch outbox + dispatch_generation for Redis/BullMQ relay (PG remains authoritative)."""
from alembic import op

revision = "legacy_20261215_03"
down_revision = "legacy_20261215_02"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """
        ALTER TABLE public.gis_jobs
        ADD COLUMN IF NOT EXISTS dispatch_generation BIGINT NOT NULL DEFAULT 1
        """
    )
    op.execute(
        """
        ALTER TABLE public.polling_identity_jobs
        ADD COLUMN IF NOT EXISTS dispatch_generation BIGINT NOT NULL DEFAULT 1
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS public.job_dispatch_outbox (
            outbox_id UUID PRIMARY KEY,
            job_id UUID NOT NULL,
            domain TEXT NOT NULL,
            dispatch_generation BIGINT NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            published_at TIMESTAMP WITH TIME ZONE,
            publish_attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            CONSTRAINT job_dispatch_outbox_domain_check
                CHECK (domain IN ('gis', 'polling_identity')),
            CONSTRAINT job_dispatch_outbox_generation_positive
                CHECK (dispatch_generation >= 1),
            CONSTRAINT uq_job_dispatch_outbox_job_generation
                UNIQUE (job_id, dispatch_generation)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_job_dispatch_outbox_unpublished
        ON public.job_dispatch_outbox (created_at)
        WHERE published_at IS NULL
        """
    )


def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE IF EXISTS public.job_dispatch_outbox")
    op.execute("ALTER TABLE public.polling_identity_jobs DROP COLUMN IF EXISTS dispatch_generation")
    op.execute("ALTER TABLE public.gis_jobs DROP COLUMN IF EXISTS dispatch_generation")