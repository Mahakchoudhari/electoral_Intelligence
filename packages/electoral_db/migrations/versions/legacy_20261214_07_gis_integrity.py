"""Persistent, AC-scoped Root Admin GIS integrity workflow. No source-data correction."""
from alembic import op

revision = "legacy_20261214_07"
down_revision = "legacy_20261211_06"
branch_labels = None
depends_on = None

def upgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")
    # This index is part of revision 01's canonical schema; repair an adopted gap.
    # It remains on downgrade because it does not belong to the integrity tables.
    op.execute("CREATE INDEX IF NOT EXISTS idx_stations_ac ON public.polling_stations(ac_no)")
    op.execute("""
CREATE TABLE public.gis_integrity_audits (
	audit_id UUID NOT NULL, 
	ac_no BIGINT NOT NULL, 
	requested_by BIGINT NOT NULL, 
	status TEXT DEFAULT 'queued' NOT NULL, 
	progress INTEGER DEFAULT '0' NOT NULL, 
	phase TEXT DEFAULT 'Queued' NOT NULL, 
	summary JSONB DEFAULT '{}'::jsonb NOT NULL, 
	baseline JSONB DEFAULT '{}'::jsonb NOT NULL, 
	error TEXT, 
	lease_id UUID, 
	heartbeat_at TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	finished_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (audit_id), 
	CONSTRAINT gis_integrity_audits_actor_fkey FOREIGN KEY(requested_by) REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT, 
	CONSTRAINT gis_integrity_audits_ac_fkey FOREIGN KEY(ac_no) REFERENCES ac (ac_no) ON DELETE RESTRICT, 
	CONSTRAINT gis_integrity_audits_progress_check CHECK (progress BETWEEN 0 AND 100), 
	CONSTRAINT gis_integrity_audits_status_check CHECK (status IN ('queued','running','completed','failed'))
)

    """)
    op.execute('CREATE INDEX idx_gis_integrity_audits_ac_created ON public.gis_integrity_audits (ac_no, created_at)')
    op.execute("CREATE UNIQUE INDEX uq_gis_integrity_active_ac ON public.gis_integrity_audits (ac_no) WHERE status IN ('queued','running')")
    op.execute("""
CREATE TABLE public.gis_integrity_issues (
	issue_id UUID NOT NULL, 
	audit_id UUID NOT NULL, 
	category TEXT NOT NULL, 
	severity TEXT NOT NULL, 
	entity_type TEXT NOT NULL, 
	entity_id BIGINT NOT NULL, 
	label TEXT NOT NULL, 
	eligible BOOLEAN DEFAULT false NOT NULL, 
	status TEXT DEFAULT 'open' NOT NULL, 
	details JSONB NOT NULL, 
	PRIMARY KEY (issue_id), 
	CONSTRAINT gis_integrity_issues_severity_check CHECK (severity IN ('error','warning','info')), 
	CONSTRAINT gis_integrity_issues_status_check CHECK (status IN ('open','resolved')), 
	CONSTRAINT gis_integrity_issues_audit_fkey FOREIGN KEY(audit_id) REFERENCES gis_integrity_audits (audit_id) ON DELETE RESTRICT
)

    """)
    op.execute('CREATE INDEX idx_gis_integrity_issues_audit_category ON public.gis_integrity_issues (audit_id, category, status)')
    op.execute("""
CREATE TABLE public.gis_integrity_plans (
	plan_id UUID NOT NULL, 
	audit_id UUID NOT NULL, 
	ac_no BIGINT NOT NULL, 
	kind TEXT NOT NULL, 
	status TEXT DEFAULT 'draft' NOT NULL, 
	version INTEGER DEFAULT '1' NOT NULL, 
	digest TEXT NOT NULL, 
	issue_ids JSONB NOT NULL, 
	snapshot JSONB NOT NULL, 
	preview JSONB NOT NULL, 
	validation JSONB DEFAULT '{}'::jsonb NOT NULL, 
	reason TEXT NOT NULL, 
	created_by BIGINT NOT NULL, 
	approved_by BIGINT, 
	approved_at TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	applied_at TIMESTAMP WITH TIME ZONE, 
	rolled_back_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (plan_id), 
	CONSTRAINT gis_integrity_plans_kind_check CHECK (kind IN ('duplicate_cleanup','boundary_village_link','booth_village_link')), 
	CONSTRAINT gis_integrity_plans_approver_fkey FOREIGN KEY(approved_by) REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT, 
	CONSTRAINT gis_integrity_plans_creator_fkey FOREIGN KEY(created_by) REFERENCES root_admins (root_admin_id) ON DELETE RESTRICT, 
	CONSTRAINT gis_integrity_plans_status_check CHECK (status IN ('draft','approved','applied','rolled_back')), 
	CONSTRAINT gis_integrity_plans_ac_fkey FOREIGN KEY(ac_no) REFERENCES ac (ac_no) ON DELETE RESTRICT, 
	CONSTRAINT gis_integrity_plans_audit_fkey FOREIGN KEY(audit_id) REFERENCES gis_integrity_audits (audit_id) ON DELETE RESTRICT, 
	CONSTRAINT gis_integrity_plans_version_check CHECK (version >= 1)
)

    """)
    op.execute('CREATE INDEX idx_gis_integrity_plans_ac_created ON public.gis_integrity_plans (ac_no, created_at)')
    op.execute("ALTER TABLE public.gis_integrity_audits ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.gis_integrity_issues ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.gis_integrity_plans ENABLE ROW LEVEL SECURITY")

def downgrade():
    op.execute("SET LOCAL search_path=public,pg_catalog")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL row_security = off")
    op.execute("LOCK TABLE public.gis_integrity_audits, public.gis_integrity_issues, public.gis_integrity_plans IN ACCESS EXCLUSIVE MODE")
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT 1 FROM public.gis_integrity_audits)
         OR EXISTS(SELECT 1 FROM public.gis_integrity_plans)
         OR EXISTS(SELECT 1 FROM public.gis_integrity_issues) THEN
        RAISE EXCEPTION 'Refusing to discard persistent GIS history; archive through a separately approved procedure';
      END IF;
    END $$""")
    op.execute("DROP TABLE public.gis_integrity_plans RESTRICT")
    op.execute("DROP TABLE public.gis_integrity_issues RESTRICT")
    op.execute("DROP TABLE public.gis_integrity_audits RESTRICT")
