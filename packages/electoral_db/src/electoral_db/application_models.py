"""Current legacy-plus-incremental mappings, independent of the frozen baseline."""
import sqlalchemy as sa
from sqlalchemy.ext.automap import automap_base
from .legacy_catalog import metadata as baseline_metadata
from .legacy_models import NAMES as BASE_NAMES, _relationships
from .auth_catalog import metadata as auth_metadata

metadata=sa.MetaData()
for table in baseline_metadata.sorted_tables:
    table.to_metadata(metadata)
for name,typ,default,nullable in [
    ('is_active',sa.Boolean(),sa.text('true'),False),
    ('is_blocked',sa.Boolean(),sa.text('false'),False),
    ('blocked_at',sa.DateTime(timezone=True),None,True),
    ('blocked_reason',sa.Text(),None,True),
    ('must_change_password',sa.Boolean(),sa.text('false'),False),
    ('password_changed_at',sa.DateTime(timezone=True),None,True),
    ('last_login_at',sa.DateTime(timezone=True),None,True),
    ('token_version',sa.Integer(),sa.text('1'),False),
    ('created_at',sa.DateTime(timezone=True),sa.text('now()'),False),
    ('updated_at',sa.DateTime(timezone=True),sa.text('now()'),False),
]:
    metadata.tables['call_centre_user'].append_column(sa.Column(name,typ,server_default=default,nullable=nullable))
for name in ['auth_roles','user_role_assignments','root_admins','root_admin_audit_logs']:
    auth_metadata.tables[name].to_metadata(metadata)
NAMES={**BASE_NAMES,'auth_roles':'AuthRoles','user_role_assignments':'UserRoleAssignments','root_admins':'RootAdmins','root_admin_audit_logs':'RootAdminAuditLogs'}
Base=automap_base(metadata=metadata)
Base.prepare(classname_for_table=lambda base,name,table:NAMES[name],generate_relationship=_relationships)
for name,cls in NAMES.items():
    globals()[cls]=Base.classes[cls]
    globals()[name.upper()+'_TABLE']=metadata.tables[name]
APP_PUBLIC_TABLE_NAMES=MANAGED_TABLE_NAMES=frozenset(NAMES)
EXCLUDED_PUBLIC_TABLE_NAMES=frozenset({'spatial_ref_sys','alembic_version'})
VillageBoundaryCsvMatches=VillageBoundaryCsvMatchReview
VILLAGE_BOUNDARY_CSV_MATCHES_TABLE=VILLAGE_BOUNDARY_CSV_MATCH_REVIEW_TABLE
