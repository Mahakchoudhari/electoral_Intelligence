"""Polling Identity job queue and typed proposals — separate from GIS geometry repairs."""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

metadata = sa.MetaData()

_PROPOSAL_KINDS = (
    "normalize_station_name",
    "set_booth_name",
    "link_station_locality",
    "link_booth_locality",
    "set_locality_type",
    "merge_duplicate_station",
    "investigate_village_conflict",
    "unresolved_encoding",
)

_PROPOSAL_STATUSES = (
    "draft",
    "approved",
    "rejected",
    "applied",
    "rolled_back",
    "superseded",
)

JOBS = sa.Table(
    "polling_identity_jobs",
    metadata,
    sa.Column("job_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("correlation_id", UUID(as_uuid=True), nullable=False),
    sa.Column("parent_job_id", UUID(as_uuid=True), nullable=True),
    sa.Column("scope_type", sa.Text(), nullable=False),
    sa.Column("ac_no", sa.BigInteger(), nullable=True),
    sa.Column("district_code", sa.BigInteger(), nullable=True),
    sa.Column("idempotency_key", sa.Text(), nullable=True),
    sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
    sa.Column("ai_mode", sa.Text(), nullable=False, server_default="hybrid"),
    sa.Column("ai_provider", sa.Text(), nullable=True),
    sa.Column("ai_model", sa.Text(), nullable=True),
    sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
    sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
    sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("fencing_token", sa.BigInteger(), nullable=False, server_default="0"),
    sa.Column("lease_id", UUID(as_uuid=True), nullable=True),
    sa.Column("worker_id", sa.Text(), nullable=True),
    sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("phase", sa.Text(), nullable=False, server_default="Queued"),
    sa.Column("payload", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("result", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("error", sa.Text(), nullable=True),
    sa.Column("requested_by", sa.BigInteger(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(
        ["parent_job_id"],
        ["polling_identity_jobs.job_id"],
        ondelete="RESTRICT",
        name="polling_identity_jobs_parent_fkey",
    ),
    sa.ForeignKeyConstraint(["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="polling_identity_jobs_ac_fkey"),
    sa.ForeignKeyConstraint(
        ["district_code"],
        ["districts.district_code"],
        ondelete="RESTRICT",
        name="polling_identity_jobs_district_fkey",
    ),
    sa.ForeignKeyConstraint(
        ["requested_by"],
        ["root_admins.root_admin_id"],
        ondelete="RESTRICT",
        name="polling_identity_jobs_actor_fkey",
    ),
    sa.CheckConstraint("scope_type IN ('ac','district')", name="polling_identity_jobs_scope_check"),
    sa.CheckConstraint("priority BETWEEN 1 AND 1000", name="polling_identity_jobs_priority_check"),
    sa.CheckConstraint(
        "ai_mode IN ('deterministic','hybrid','full_ai')",
        name="polling_identity_jobs_ai_mode_check",
    ),
    sa.CheckConstraint(
        "ai_provider IS NULL OR ai_provider IN ('gemini','openai')",
        name="polling_identity_jobs_ai_provider_check",
    ),
    sa.CheckConstraint(
        "status IN ('queued','running','completed','failed','cancelled')",
        name="polling_identity_jobs_status_check",
    ),
    sa.CheckConstraint("attempt >= 0", name="polling_identity_jobs_attempt_check"),
    sa.CheckConstraint("max_attempts BETWEEN 1 AND 10", name="polling_identity_jobs_max_attempts_check"),
    sa.CheckConstraint("fencing_token >= 0", name="polling_identity_jobs_fencing_check"),
    sa.CheckConstraint("progress BETWEEN 0 AND 100", name="polling_identity_jobs_progress_check"),
)
sa.Index(
    "idx_polling_identity_jobs_claim",
    JOBS.c.status,
    JOBS.c.priority,
    JOBS.c.next_run_at,
    JOBS.c.created_at,
)
sa.Index("idx_polling_identity_jobs_parent", JOBS.c.parent_job_id)
sa.Index("idx_polling_identity_jobs_correlation", JOBS.c.correlation_id)
sa.Index(
    "uq_polling_identity_jobs_idempotency",
    JOBS.c.idempotency_key,
    unique=True,
    postgresql_where=sa.text("idempotency_key IS NOT NULL AND status IN ('queued','running')"),
)

PROPOSALS = sa.Table(
    "polling_identity_proposals",
    metadata,
    sa.Column("proposal_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("job_id", UUID(as_uuid=True), nullable=False),
    sa.Column("ac_no", sa.BigInteger(), nullable=False),
    sa.Column("kind", sa.Text(), nullable=False),
    sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
    sa.Column("ps_id", sa.BigInteger(), nullable=True),
    sa.Column("booth_id", sa.BigInteger(), nullable=True),
    sa.Column("village_id", sa.BigInteger(), nullable=True),
    sa.Column("correction_identity", sa.Text(), nullable=True),
    sa.Column("superseded_by", UUID(as_uuid=True), nullable=True),
    sa.Column("confidence", sa.Numeric(5, 4), nullable=False, server_default="0"),
    sa.Column("source", sa.Text(), nullable=False, server_default="deterministic"),
    sa.Column("evidence", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("preview", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("snapshot", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("reason", sa.Text(), nullable=False, server_default=""),
    sa.Column("created_by", sa.BigInteger(), nullable=False),
    sa.Column("approved_by", sa.BigInteger(), nullable=True),
    sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("rejected_by", sa.BigInteger(), nullable=True),
    sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("rolled_back_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.ForeignKeyConstraint(
        ["job_id"],
        ["polling_identity_jobs.job_id"],
        ondelete="RESTRICT",
        name="polling_identity_proposals_job_fkey",
    ),
    sa.ForeignKeyConstraint(
        ["ac_no"], ["ac.ac_no"], ondelete="RESTRICT", name="polling_identity_proposals_ac_fkey"
    ),
    sa.ForeignKeyConstraint(
        ["ps_id"],
        ["polling_stations.ps_id"],
        ondelete="SET NULL",
        name="polling_identity_proposals_ps_fkey",
    ),
    sa.ForeignKeyConstraint(
        ["booth_id"],
        ["election_booths.booth_id"],
        ondelete="SET NULL",
        name="polling_identity_proposals_booth_fkey",
    ),
    sa.ForeignKeyConstraint(
        ["village_id"],
        ["villages.village_id"],
        ondelete="SET NULL",
        name="polling_identity_proposals_village_fkey",
    ),
    sa.ForeignKeyConstraint(
        ["created_by"],
        ["root_admins.root_admin_id"],
        ondelete="RESTRICT",
        name="polling_identity_proposals_creator_fkey",
    ),
    sa.ForeignKeyConstraint(
        ["approved_by"],
        ["root_admins.root_admin_id"],
        ondelete="RESTRICT",
        name="polling_identity_proposals_approver_fkey",
    ),
    sa.ForeignKeyConstraint(
        ["rejected_by"],
        ["root_admins.root_admin_id"],
        ondelete="RESTRICT",
        name="polling_identity_proposals_rejector_fkey",
    ),
    sa.CheckConstraint(
        "kind IN (" + ",".join(f"'{k}'" for k in _PROPOSAL_KINDS) + ")",
        name="polling_identity_proposals_kind_check",
    ),
    sa.CheckConstraint(
        "status IN (" + ",".join(f"'{s}'" for s in _PROPOSAL_STATUSES) + ")",
        name="polling_identity_proposals_status_check",
    ),
    sa.CheckConstraint(
        "source IN ('deterministic','ai','hybrid','manual','script_decode')",
        name="polling_identity_proposals_source_check",
    ),
    sa.CheckConstraint("confidence >= 0 AND confidence <= 1", name="polling_identity_proposals_confidence_check"),
)
sa.Index("idx_polling_identity_proposals_job", PROPOSALS.c.job_id, PROPOSALS.c.status)
sa.Index("idx_polling_identity_proposals_ac", PROPOSALS.c.ac_no, PROPOSALS.c.created_at)
