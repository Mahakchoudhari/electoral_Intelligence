"""Current legacy-plus-incremental mappings, independent of the frozen baseline."""
import sqlalchemy as sa
from sqlalchemy.ext.automap import automap_base
from sqlalchemy.dialects.postgresql import JSONB

from .legacy_catalog import metadata as baseline_metadata
from .legacy_models import NAMES as BASE_NAMES, _relationships
from .auth_catalog import metadata as auth_metadata
from .admin_ops_catalog import metadata as admin_ops_metadata
from .gis_integrity_catalog import metadata as gis_integrity_metadata
from .polling_identity_catalog import metadata as polling_identity_metadata

metadata = sa.MetaData()
for table in baseline_metadata.sorted_tables:
    table.to_metadata(metadata)
for _catalog_table in (
    "districts",
    "ac",
    "villages",
    "village_boundaries",
    "polling_stations",
    "election_booths",
    "elections",
    "parties",
    "candidates",
):
    metadata.tables[_catalog_table].append_column(
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False)
    )
for name, typ, default, nullable in [
    ("is_active", sa.Boolean(), sa.text("true"), False),
    ("is_blocked", sa.Boolean(), sa.text("false"), False),
    ("blocked_at", sa.DateTime(timezone=True), None, True),
    ("blocked_reason", sa.Text(), None, True),
    ("must_change_password", sa.Boolean(), sa.text("false"), False),
    ("password_changed_at", sa.DateTime(timezone=True), None, True),
    ("last_login_at", sa.DateTime(timezone=True), None, True),
    ("token_version", sa.Integer(), sa.text("1"), False),
    ("created_at", sa.DateTime(timezone=True), sa.text("now()"), False),
    ("updated_at", sa.DateTime(timezone=True), sa.text("now()"), False),
]:
    metadata.tables["call_centre_user"].append_column(
        sa.Column(name, typ, server_default=default, nullable=nullable)
    )
for name in ["auth_roles", "user_role_assignments", "root_admins", "root_admin_audit_logs"]:
    auth_metadata.tables[name].to_metadata(metadata)

# Expand import_batches for commit/lifecycle tracking (evolutionary; baseline catalog stays frozen).
_import_batches = metadata.tables["import_batches"]
for col in (
    sa.Column("source_filename", sa.Text(), nullable=True),
    sa.Column("total_rows", sa.Integer(), nullable=True),
    sa.Column("valid_rows", sa.Integer(), nullable=True),
    sa.Column("error_rows", sa.Integer(), nullable=True),
    sa.Column("warning_rows", sa.Integer(), nullable=True),
    sa.Column("error_summary", JSONB(), nullable=True),
    sa.Column("notes", sa.Text(), nullable=True),
    sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("committed_by_root_admin_id", sa.BigInteger(), nullable=True),
    sa.Column("aborted_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        server_default=sa.text("now()"),
        nullable=False,
    ),
):
    _import_batches.append_column(col)
_import_batches.append_constraint(
    sa.ForeignKeyConstraint(
        ["committed_by_root_admin_id"],
        ["root_admins.root_admin_id"],
        name="import_batches_committed_by_root_admin_id_fkey",
        ondelete="SET NULL",
    )
)
# Replace frozen status CHECK with expanded lifecycle statuses.
for constraint in list(_import_batches.constraints):
    if getattr(constraint, "name", None) == "import_batches_status_check":
        _import_batches.constraints.remove(constraint)
        break
_import_batches.append_constraint(
    sa.CheckConstraint(
        "status = ANY (ARRAY["
        "'loading'::text, 'validated'::text, 'staging_review'::text, "
        "'completed'::text, 'completed_with_warnings'::text, 'committed'::text, "
        "'failed'::text, 'aborted'::text"
        "])",
        name="import_batches_status_check",
    )
)
for name, expr in (
    ("import_batches_total_rows_check", "total_rows IS NULL OR total_rows >= 0"),
    ("import_batches_valid_rows_check", "valid_rows IS NULL OR valid_rows >= 0"),
    ("import_batches_error_rows_check", "error_rows IS NULL OR error_rows >= 0"),
    ("import_batches_warning_rows_check", "warning_rows IS NULL OR warning_rows >= 0"),
):
    _import_batches.append_constraint(sa.CheckConstraint(expr, name=name))

# Typed entity keys on existing audit table (no duplicate audit infrastructure).
_audit = metadata.tables["root_admin_audit_logs"]
_audit.append_column(sa.Column("entity_type", sa.Text(), nullable=True))
_audit.append_column(sa.Column("entity_id", sa.Text(), nullable=True))
_audit.append_constraint(
    sa.Index(
        "idx_root_admin_audit_logs_entity",
        _audit.c["entity_type"],
        _audit.c["entity_id"],
        unique=False,
    )
)

for name in (
    "village_boundary_versions",
    "booth_result_corrections",
    "data_quality_resolutions",
):
    admin_ops_metadata.tables[name].to_metadata(metadata)

for table in gis_integrity_metadata.tables.values():
    table.to_metadata(metadata)

for table in polling_identity_metadata.tables.values():
    table.to_metadata(metadata)

NAMES = {
    **BASE_NAMES,
    "auth_roles": "AuthRoles",
    "user_role_assignments": "UserRoleAssignments",
    "root_admins": "RootAdmins",
    "root_admin_audit_logs": "RootAdminAuditLogs",
    "village_boundary_versions": "VillageBoundaryVersions",
    "booth_result_corrections": "BoothResultCorrections",
    "data_quality_resolutions": "DataQualityResolutions",
    "gis_integrity_audits": "GisIntegrityAudits",
    "gis_integrity_issues": "GisIntegrityIssues",
    "gis_integrity_plans": "GisIntegrityPlans",
    "ac_boundary_versions": "AcBoundaryVersions",
    "gis_jobs": "GisJobs",
    "gis_worker_heartbeats": "GisWorkerHeartbeats",
    "gis_evidence": "GisEvidence",
    "gis_ai_runs": "GisAiRuns",
    "gis_verified_exceptions": "GisVerifiedExceptions",
    "gis_repair_history": "GisRepairHistory",
    "gis_anomaly_clusters": "GisAnomalyClusters",
    "gis_investigations": "GisInvestigations",
    "polling_identity_jobs": "PollingIdentityJobs",
    "polling_identity_proposals": "PollingIdentityProposals",
}
Base = automap_base(metadata=metadata)
Base.prepare(classname_for_table=lambda base, name, table: NAMES[name], generate_relationship=_relationships)
for name, cls in NAMES.items():
    globals()[cls] = Base.classes[cls]
    globals()[name.upper() + "_TABLE"] = metadata.tables[name]
APP_PUBLIC_TABLE_NAMES = MANAGED_TABLE_NAMES = frozenset(NAMES)
EXCLUDED_PUBLIC_TABLE_NAMES = frozenset({"spatial_ref_sys", "alembic_version"})
VillageBoundaryCsvMatches = VillageBoundaryCsvMatchReview
VILLAGE_BOUNDARY_CSV_MATCHES_TABLE = VILLAGE_BOUNDARY_CSV_MATCH_REVIEW_TABLE
