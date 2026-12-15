"""Add election_booths.booth_name and Polling Identity jobs/proposals tables."""
from alembic import op

revision = "legacy_20261215_01"
down_revision = "legacy_20261214_12"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")

    op.execute(
        "ALTER TABLE public.election_booths "
        "ADD COLUMN IF NOT EXISTS booth_name TEXT"
    )

    op.execute("""
CREATE TABLE IF NOT EXISTS public.polling_identity_jobs (
	job_id UUID NOT NULL,
	correlation_id UUID NOT NULL,
	parent_job_id UUID,
	scope_type TEXT NOT NULL,
	ac_no BIGINT,
	district_code BIGINT,
	idempotency_key TEXT,
	priority INTEGER DEFAULT '100' NOT NULL,
	ai_mode TEXT DEFAULT 'hybrid' NOT NULL,
	ai_provider TEXT,
	ai_model TEXT,
	status TEXT DEFAULT 'queued' NOT NULL,
	cancel_requested BOOLEAN DEFAULT false NOT NULL,
	attempt INTEGER DEFAULT '0' NOT NULL,
	max_attempts INTEGER DEFAULT '3' NOT NULL,
	next_run_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	fencing_token BIGINT DEFAULT '0' NOT NULL,
	lease_id UUID,
	worker_id TEXT,
	heartbeat_at TIMESTAMP WITH TIME ZONE,
	lease_expires_at TIMESTAMP WITH TIME ZONE,
	progress INTEGER DEFAULT '0' NOT NULL,
	phase TEXT DEFAULT 'Queued' NOT NULL,
	payload JSONB DEFAULT '{}'::jsonb NOT NULL,
	result JSONB DEFAULT '{}'::jsonb NOT NULL,
	error TEXT,
	requested_by BIGINT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	started_at TIMESTAMP WITH TIME ZONE,
	finished_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (job_id),
	CONSTRAINT polling_identity_jobs_parent_fkey FOREIGN KEY(parent_job_id)
		REFERENCES polling_identity_jobs (job_id) ON DELETE RESTRICT,
	CONSTRAINT polling_identity_jobs_ac_fkey FOREIGN KEY(ac_no)
		REFERENCES ac (ac_no) ON DELETE RESTRICT,
	CONSTRAINT polling_identity_jobs_district_fkey FOREIGN KEY(district_code)
		REFERENCES districts (district_code) ON DELETE RESTRICT,
	CONSTRAINT polling_identity_jobs_actor_fkey FOREIGN KEY(requested_by)
		REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT,
	CONSTRAINT polling_identity_jobs_scope_check CHECK (scope_type IN ('ac','district')),
	CONSTRAINT polling_identity_jobs_priority_check CHECK (priority BETWEEN 1 AND 1000),
	CONSTRAINT polling_identity_jobs_ai_mode_check
		CHECK (ai_mode IN ('deterministic','hybrid','full_ai')),
	CONSTRAINT polling_identity_jobs_ai_provider_check
		CHECK (ai_provider IS NULL OR ai_provider IN ('gemini','openai')),
	CONSTRAINT polling_identity_jobs_status_check
		CHECK (status IN ('queued','running','completed','failed','cancelled')),
	CONSTRAINT polling_identity_jobs_attempt_check CHECK (attempt >= 0),
	CONSTRAINT polling_identity_jobs_max_attempts_check CHECK (max_attempts BETWEEN 1 AND 10),
	CONSTRAINT polling_identity_jobs_fencing_check CHECK (fencing_token >= 0),
	CONSTRAINT polling_identity_jobs_progress_check CHECK (progress BETWEEN 0 AND 100)
)
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_polling_identity_jobs_claim "
        "ON public.polling_identity_jobs (status, priority, next_run_at, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_polling_identity_jobs_parent "
        "ON public.polling_identity_jobs (parent_job_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_polling_identity_jobs_correlation "
        "ON public.polling_identity_jobs (correlation_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_polling_identity_jobs_idempotency "
        "ON public.polling_identity_jobs (idempotency_key) "
        "WHERE idempotency_key IS NOT NULL AND status IN ('queued','running')"
    )

    op.execute("""
CREATE TABLE IF NOT EXISTS public.polling_identity_proposals (
	proposal_id UUID NOT NULL,
	job_id UUID NOT NULL,
	ac_no BIGINT NOT NULL,
	kind TEXT NOT NULL,
	status TEXT DEFAULT 'draft' NOT NULL,
	ps_id BIGINT,
	booth_id BIGINT,
	village_id BIGINT,
	confidence NUMERIC(5, 4) DEFAULT '0' NOT NULL,
	source TEXT DEFAULT 'deterministic' NOT NULL,
	evidence JSONB DEFAULT '{}'::jsonb NOT NULL,
	preview JSONB DEFAULT '{}'::jsonb NOT NULL,
	snapshot JSONB DEFAULT '{}'::jsonb NOT NULL,
	reason TEXT DEFAULT '' NOT NULL,
	created_by BIGINT NOT NULL,
	approved_by BIGINT,
	approved_at TIMESTAMP WITH TIME ZONE,
	rejected_by BIGINT,
	rejected_at TIMESTAMP WITH TIME ZONE,
	applied_at TIMESTAMP WITH TIME ZONE,
	rolled_back_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (proposal_id),
	CONSTRAINT polling_identity_proposals_job_fkey FOREIGN KEY(job_id)
		REFERENCES polling_identity_jobs (job_id) ON DELETE RESTRICT,
	CONSTRAINT polling_identity_proposals_ac_fkey FOREIGN KEY(ac_no)
		REFERENCES ac (ac_no) ON DELETE RESTRICT,
	CONSTRAINT polling_identity_proposals_ps_fkey FOREIGN KEY(ps_id)
		REFERENCES polling_stations (ps_id) ON DELETE SET NULL,
	CONSTRAINT polling_identity_proposals_booth_fkey FOREIGN KEY(booth_id)
		REFERENCES election_booths (booth_id) ON DELETE SET NULL,
	CONSTRAINT polling_identity_proposals_village_fkey FOREIGN KEY(village_id)
		REFERENCES villages (village_id) ON DELETE SET NULL,
	CONSTRAINT polling_identity_proposals_creator_fkey FOREIGN KEY(created_by)
		REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT,
	CONSTRAINT polling_identity_proposals_approver_fkey FOREIGN KEY(approved_by)
		REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT,
	CONSTRAINT polling_identity_proposals_rejector_fkey FOREIGN KEY(rejected_by)
		REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT,
	CONSTRAINT polling_identity_proposals_kind_check CHECK (kind IN (
		'normalize_station_name','set_booth_name','link_station_locality',
		'set_locality_type','merge_duplicate_station'
	)),
	CONSTRAINT polling_identity_proposals_status_check CHECK (status IN (
		'draft','approved','rejected','applied','rolled_back'
	)),
	CONSTRAINT polling_identity_proposals_source_check CHECK (source IN (
		'deterministic','ai','hybrid','manual'
	)),
	CONSTRAINT polling_identity_proposals_confidence_check
		CHECK (confidence >= 0 AND confidence <= 1)
)
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_polling_identity_proposals_job "
        "ON public.polling_identity_proposals (job_id, status)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_polling_identity_proposals_ac "
        "ON public.polling_identity_proposals (ac_no, created_at)"
    )


def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE IF EXISTS public.polling_identity_proposals")
    op.execute("DROP TABLE IF EXISTS public.polling_identity_jobs")
    op.execute("ALTER TABLE public.election_booths DROP COLUMN IF EXISTS booth_name")
