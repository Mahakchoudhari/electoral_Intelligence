"""Auth table definitions reused for the legacy incremental schema, without model-package imports."""

import sqlalchemy as sa
from sqlalchemy import BIGINT, BOOLEAN, INTEGER, TEXT, TIMESTAMP
metadata = sa.MetaData()


AUTH_ROLES_TABLE = sa.Table(
    'auth_roles', metadata,
    sa.Column('role_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('role_name', TEXT(), nullable=False),
    sa.Column('default_portal', TEXT(), nullable=False),
    sa.Column('description', TEXT(), nullable=True),
    sa.Column('is_system', BOOLEAN(), server_default=sa.text('true'), nullable=False),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('role_id', name='auth_roles_pkey'),
    sa.UniqueConstraint('role_name', name='auth_roles_role_name_key'),
    sa.CheckConstraint("role_name IN ('admin', 'caller')", name='auth_roles_role_name_check'),
    sa.CheckConstraint("default_portal IN ('analytics', 'caller')", name='auth_roles_default_portal_check'),
)




USER_ROLE_ASSIGNMENTS_TABLE = sa.Table(
    'user_role_assignments', metadata,
    sa.Column('assignment_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('user_pid', BIGINT(), nullable=False),
    sa.Column('role_id', BIGINT(), nullable=False),
    sa.Column('portal', TEXT(), nullable=False),
    sa.Column('is_active', BOOLEAN(), server_default=sa.text('true'), nullable=False),
    sa.Column('assigned_by', TEXT(), nullable=True),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('assignment_id', name='user_role_assignments_pkey'),
    sa.ForeignKeyConstraint(['user_pid'], ['call_centre_user.pid'], name='user_role_assignments_user_pid_fkey', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['role_id'], ['auth_roles.role_id'], name='user_role_assignments_role_id_fkey', ondelete='RESTRICT'),
    sa.UniqueConstraint('user_pid', 'role_id', 'portal', name='uq_user_role_assignment'),
    sa.CheckConstraint("portal IN ('analytics', 'caller')", name='user_role_assignments_portal_check'),
)
USER_ROLE_ASSIGNMENTS_TABLE.append_constraint(
    sa.Index('idx_user_role_assignments_user_pid', USER_ROLE_ASSIGNMENTS_TABLE.c['user_pid'], unique=False)
)




ROOT_ADMINS_TABLE = sa.Table(
    'root_admins', metadata,
    sa.Column('root_admin_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('username', TEXT(), nullable=False),
    sa.Column('hashed_password', TEXT(), nullable=False),
    sa.Column('salt', TEXT(), nullable=False),
    sa.Column('is_active', BOOLEAN(), server_default=sa.text('true'), nullable=False),
    sa.Column('is_blocked', BOOLEAN(), server_default=sa.text('false'), nullable=False),
    sa.Column('must_change_password', BOOLEAN(), server_default=sa.text('false'), nullable=False),
    sa.Column('password_changed_at', TIMESTAMP(timezone=True), nullable=True),
    sa.Column('last_login_at', TIMESTAMP(timezone=True), nullable=True),
    sa.Column('token_version', INTEGER(), server_default=sa.text('1'), nullable=False),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('root_admin_id', name='root_admins_pkey'),
    sa.UniqueConstraint('username', name='root_admins_username_key'),
)




ROOT_ADMIN_AUDIT_LOGS_TABLE = sa.Table(
    'root_admin_audit_logs', metadata,
    sa.Column('audit_id', BIGINT(), sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False), nullable=False),
    sa.Column('acting_root_admin_id', BIGINT(), nullable=False),
    sa.Column('acting_username', TEXT(), nullable=False),
    sa.Column('target_user_pid', BIGINT(), nullable=True),
    sa.Column('action', TEXT(), nullable=False),
    sa.Column('outcome', TEXT(), server_default=sa.text("'SUCCESS'"), nullable=False),
    sa.Column('previous_value', sa.JSON(), nullable=True),
    sa.Column('updated_value', sa.JSON(), nullable=True),
    sa.Column('reason', TEXT(), nullable=True),
    sa.Column('created_at', TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('audit_id', name='root_admin_audit_logs_pkey'),
    sa.ForeignKeyConstraint(['acting_root_admin_id'], ['root_admins.root_admin_id'], name='root_admin_audit_logs_acting_root_admin_id_fkey', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['target_user_pid'], ['call_centre_user.pid'], name='root_admin_audit_logs_target_user_pid_fkey', ondelete='SET NULL'),
    sa.CheckConstraint("outcome IN ('SUCCESS', 'REJECTED')", name='root_admin_audit_logs_outcome_check'),
)
ROOT_ADMIN_AUDIT_LOGS_TABLE.append_constraint(
    sa.Index('idx_root_admin_audit_logs_target_user_pid', ROOT_ADMIN_AUDIT_LOGS_TABLE.c['target_user_pid'], unique=False)
)
ROOT_ADMIN_AUDIT_LOGS_TABLE.append_constraint(
    sa.Index('idx_root_admin_audit_logs_created_at', ROOT_ADMIN_AUDIT_LOGS_TABLE.c['created_at'], unique=False)
)
