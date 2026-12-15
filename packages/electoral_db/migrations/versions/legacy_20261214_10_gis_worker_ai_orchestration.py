"""Durable GIS worker job orchestration, AI audit runs, evidence, verified exceptions & repair history."""
from alembic import op

revision = "legacy_20261214_10"
down_revision = "legacy_20261214_09"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")

    # Allow plan rejection tracking in gis_integrity_plans
    op.execute("ALTER TABLE public.gis_integrity_plans ADD COLUMN rejected_by BIGINT")
    op.execute("ALTER TABLE public.gis_integrity_plans ADD COLUMN rejected_at TIMESTAMP WITH TIME ZONE")
    op.execute("ALTER TABLE public.gis_integrity_plans ADD COLUMN rejection_reason TEXT")
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD CONSTRAINT gis_integrity_plans_rejector_fkey "
        "FOREIGN KEY(rejected_by) REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT"
    )
    op.execute("ALTER TABLE public.gis_integrity_plans DROP CONSTRAINT gis_integrity_plans_status_check")
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD CONSTRAINT gis_integrity_plans_status_check "
        "CHECK (status IN ('draft','approved','rejected','applied','rolled_back'))"
    )

    op.execute("""
CREATE TABLE public.gis_jobs (
	job_id UUID NOT NULL,
	correlation_id UUID NOT NULL,
	parent_job_id UUID,
	scope_type TEXT NOT NULL,
	ac_no BIGINT,
	district_code BIGINT,
	audit_id UUID,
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
	retain_until TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (job_id),
	CONSTRAINT gis_jobs_parent_fkey FOREIGN KEY(parent_job_id) REFERENCES gis_jobs (job_id) ON DELETE RESTRICT,
	CONSTRAINT gis_jobs_ac_fkey FOREIGN KEY(ac_no) REFERENCES ac (ac_no) ON DELETE RESTRICT,
	CONSTRAINT gis_jobs_district_fkey FOREIGN KEY(district_code) REFERENCES districts (district_code) ON DELETE RESTRICT,
	CONSTRAINT gis_jobs_audit_fkey FOREIGN KEY(audit_id) REFERENCES gis_integrity_audits (audit_id) ON DELETE SET NULL,
	CONSTRAINT gis_jobs_actor_fkey FOREIGN KEY(requested_by) REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT,
	CONSTRAINT gis_jobs_scope_check CHECK (scope_type IN ('ac','district','bulk_flagged','bulk_all')),
	CONSTRAINT gis_jobs_priority_check CHECK (priority BETWEEN 1 AND 1000),
	CONSTRAINT gis_jobs_ai_mode_check CHECK (ai_mode IN ('deterministic','hybrid','full_ai')),
	CONSTRAINT gis_jobs_ai_provider_check CHECK (ai_provider IS NULL OR ai_provider IN ('gemini','openai')),
	CONSTRAINT gis_jobs_status_check CHECK (status IN ('queued','running','completed','failed','cancelled')),
	CONSTRAINT gis_jobs_attempt_check CHECK (attempt >= 0),
	CONSTRAINT gis_jobs_max_attempts_check CHECK (max_attempts BETWEEN 1 AND 10),
	CONSTRAINT gis_jobs_fencing_check CHECK (fencing_token >= 0),
	CONSTRAINT gis_jobs_progress_check CHECK (progress BETWEEN 0 AND 100)
)
    """)
    op.execute("CREATE INDEX idx_gis_jobs_claim ON public.gis_jobs (status, priority, next_run_at, created_at)")
    op.execute("CREATE INDEX idx_gis_jobs_parent ON public.gis_jobs (parent_job_id)")
    op.execute("CREATE INDEX idx_gis_jobs_correlation ON public.gis_jobs (correlation_id)")
    op.execute("CREATE UNIQUE INDEX uq_gis_jobs_idempotency ON public.gis_jobs (idempotency_key) WHERE idempotency_key IS NOT NULL AND status IN ('queued','running')")

    op.execute("""
CREATE TABLE public.gis_worker_heartbeats (
	worker_id TEXT NOT NULL,
	hostname TEXT NOT NULL,
	pid INTEGER NOT NULL,
	queue_backend TEXT DEFAULT 'postgres' NOT NULL,
	status TEXT DEFAULT 'online' NOT NULL,
	max_spatial_concurrency INTEGER DEFAULT '2' NOT NULL,
	max_db_concurrency INTEGER DEFAULT '4' NOT NULL,
	max_ai_concurrency INTEGER DEFAULT '3' NOT NULL,
	active_jobs INTEGER DEFAULT '0' NOT NULL,
	rss_mb NUMERIC(10, 2),
	cpu_pct NUMERIC(6, 2),
	started_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	last_heartbeat_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	metadata JSONB DEFAULT '{}'::jsonb NOT NULL,
	PRIMARY KEY (worker_id),
	CONSTRAINT gis_worker_heartbeats_status_check CHECK (status IN ('online','draining','stopped'))
)
    """)

    op.execute("""
CREATE TABLE public.gis_evidence (
	evidence_id UUID NOT NULL,
	audit_id UUID,
	issue_id UUID,
	ac_no BIGINT,
	source_type TEXT NOT NULL,
	source_ref TEXT NOT NULL,
	source_version TEXT,
	trust_level TEXT DEFAULT 'verified_internal' NOT NULL,
	retrieved_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	record_ids JSONB DEFAULT '[]'::jsonb NOT NULL,
	payload JSONB DEFAULT '{}'::jsonb NOT NULL,
	checksum TEXT NOT NULL,
	PRIMARY KEY (evidence_id),
	CONSTRAINT gis_evidence_audit_fkey FOREIGN KEY(audit_id) REFERENCES gis_integrity_audits (audit_id) ON DELETE RESTRICT,
	CONSTRAINT gis_evidence_issue_fkey FOREIGN KEY(issue_id) REFERENCES gis_integrity_issues (issue_id) ON DELETE RESTRICT,
	CONSTRAINT gis_evidence_ac_fkey FOREIGN KEY(ac_no) REFERENCES ac (ac_no) ON DELETE RESTRICT,
	CONSTRAINT gis_evidence_source_type_check CHECK (source_type IN ('delimitation_record','lgd_mapping','official_admin_geography','original_geometry_source','historical_mapping','db_relationship','aggregate_integrity_check')),
	CONSTRAINT gis_evidence_trust_check CHECK (trust_level IN ('authoritative','verified_internal','untrusted_external'))
)
    """)
    op.execute("CREATE INDEX idx_gis_evidence_audit_issue ON public.gis_evidence (audit_id, issue_id)")
    op.execute("CREATE INDEX idx_gis_evidence_ac ON public.gis_evidence (ac_no, source_type)")

    op.execute("""
CREATE TABLE public.gis_ai_runs (
	ai_run_id UUID NOT NULL,
	job_id UUID,
	audit_id UUID,
	issue_id UUID,
	provider TEXT NOT NULL,
	model TEXT NOT NULL,
	mode TEXT NOT NULL,
	status TEXT NOT NULL,
	prompt_tokens INTEGER DEFAULT '0' NOT NULL,
	completion_tokens INTEGER DEFAULT '0' NOT NULL,
	total_tokens INTEGER DEFAULT '0' NOT NULL,
	estimated_cost_usd NUMERIC(12, 6),
	latency_ms INTEGER DEFAULT '0' NOT NULL,
	evidence_ids JSONB DEFAULT '[]'::jsonb NOT NULL,
	structured_output JSONB,
	validation_errors JSONB DEFAULT '[]'::jsonb NOT NULL,
	error TEXT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	retain_until TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (ai_run_id),
	CONSTRAINT gis_ai_runs_job_fkey FOREIGN KEY(job_id) REFERENCES gis_jobs (job_id) ON DELETE RESTRICT,
	CONSTRAINT gis_ai_runs_audit_fkey FOREIGN KEY(audit_id) REFERENCES gis_integrity_audits (audit_id) ON DELETE RESTRICT,
	CONSTRAINT gis_ai_runs_issue_fkey FOREIGN KEY(issue_id) REFERENCES gis_integrity_issues (issue_id) ON DELETE RESTRICT,
	CONSTRAINT gis_ai_runs_provider_check CHECK (provider IN ('gemini','openai')),
	CONSTRAINT gis_ai_runs_mode_check CHECK (mode IN ('deterministic','hybrid','full_ai')),
	CONSTRAINT gis_ai_runs_status_check CHECK (status IN ('completed','failed','rejected','skipped')),
	CONSTRAINT gis_ai_runs_nonneg_check CHECK (prompt_tokens >= 0 AND completion_tokens >= 0 AND total_tokens >= 0 AND latency_ms >= 0)
)
    """)
    op.execute("CREATE INDEX idx_gis_ai_runs_audit ON public.gis_ai_runs (audit_id, created_at)")
    op.execute("CREATE INDEX idx_gis_ai_runs_job ON public.gis_ai_runs (job_id)")

    op.execute("""
CREATE TABLE public.gis_verified_exceptions (
	exception_id UUID NOT NULL,
	ac_no BIGINT NOT NULL,
	district_code BIGINT NOT NULL,
	exception_type TEXT DEFAULT 'valid_cross_district_boundary' NOT NULL,
	ac_geometry_fingerprint TEXT NOT NULL,
	district_geometry_fingerprint TEXT NOT NULL,
	area_km2 NUMERIC(12, 4) NOT NULL,
	evidence_refs JSONB DEFAULT '[]'::jsonb NOT NULL,
	reason TEXT NOT NULL,
	approved_by BIGINT NOT NULL,
	active BOOLEAN DEFAULT true NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	revoked_at TIMESTAMP WITH TIME ZONE,
	revoked_by BIGINT,
	PRIMARY KEY (exception_id),
	CONSTRAINT gis_verified_exceptions_ac_fkey FOREIGN KEY(ac_no) REFERENCES ac (ac_no) ON DELETE RESTRICT,
	CONSTRAINT gis_verified_exceptions_dist_fkey FOREIGN KEY(district_code) REFERENCES districts (district_code) ON DELETE RESTRICT,
	CONSTRAINT gis_verified_exceptions_approver_fkey FOREIGN KEY(approved_by) REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT,
	CONSTRAINT gis_verified_exceptions_revoker_fkey FOREIGN KEY(revoked_by) REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT,
	CONSTRAINT gis_verified_exceptions_type_check CHECK (exception_type IN ('valid_cross_district_boundary','shared_municipal_boundary','delimitation_enclave'))
)
    """)
    op.execute("CREATE INDEX idx_gis_verified_exceptions_ac_active ON public.gis_verified_exceptions (ac_no, active)")

    op.execute("""
CREATE TABLE public.gis_repair_history (
	history_id UUID NOT NULL,
	plan_id UUID NOT NULL,
	ac_no BIGINT NOT NULL,
	action TEXT NOT NULL,
	actor_id BIGINT NOT NULL,
	reason TEXT NOT NULL,
	plan_version INTEGER NOT NULL,
	plan_digest TEXT NOT NULL,
	validation_summary JSONB DEFAULT '{}'::jsonb NOT NULL,
	metrics JSONB DEFAULT '{}'::jsonb NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (history_id),
	CONSTRAINT gis_repair_history_plan_fkey FOREIGN KEY(plan_id) REFERENCES gis_integrity_plans (plan_id) ON DELETE RESTRICT,
	CONSTRAINT gis_repair_history_ac_fkey FOREIGN KEY(ac_no) REFERENCES ac (ac_no) ON DELETE RESTRICT,
	CONSTRAINT gis_repair_history_actor_fkey FOREIGN KEY(actor_id) REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT,
	CONSTRAINT gis_repair_history_action_check CHECK (action IN ('previewed','approved','rejected','applied','rolled_back','validated')),
	CONSTRAINT gis_repair_history_version_check CHECK (plan_version >= 1)
)
    """)
    op.execute("CREATE INDEX idx_gis_repair_history_plan ON public.gis_repair_history (plan_id, created_at)")
    op.execute("CREATE INDEX idx_gis_repair_history_ac ON public.gis_repair_history (ac_no, created_at)")

    for tbl in (
        "gis_jobs",
        "gis_worker_heartbeats",
        "gis_evidence",
        "gis_ai_runs",
        "gis_verified_exceptions",
        "gis_repair_history",
    ):
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY")


def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL row_security = off")
    op.execute(
        "LOCK TABLE public.gis_repair_history, public.gis_verified_exceptions, "
        "public.gis_ai_runs, public.gis_evidence, public.gis_worker_heartbeats, "
        "public.gis_jobs, public.gis_integrity_plans IN ACCESS EXCLUSIVE MODE"
    )

    op.execute("DROP TABLE IF EXISTS public.gis_repair_history")
    op.execute("DROP TABLE IF EXISTS public.gis_verified_exceptions")
    op.execute("DROP TABLE IF EXISTS public.gis_ai_runs")
    op.execute("DROP TABLE IF EXISTS public.gis_evidence")
    op.execute("DROP TABLE IF EXISTS public.gis_worker_heartbeats")
    op.execute("DROP TABLE IF EXISTS public.gis_jobs")

    op.execute("UPDATE public.gis_integrity_plans SET status='draft' WHERE status='rejected'")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP CONSTRAINT IF EXISTS gis_integrity_plans_status_check")
    op.execute(
        "ALTER TABLE public.gis_integrity_plans "
        "ADD CONSTRAINT gis_integrity_plans_status_check "
        "CHECK (status IN ('draft','approved','applied','rolled_back'))"
    )
    op.execute("ALTER TABLE public.gis_integrity_plans DROP CONSTRAINT IF EXISTS gis_integrity_plans_rejector_fkey")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP COLUMN IF EXISTS rejection_reason")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP COLUMN IF EXISTS rejected_at")
    op.execute("ALTER TABLE public.gis_integrity_plans DROP COLUMN IF EXISTS rejected_by")
