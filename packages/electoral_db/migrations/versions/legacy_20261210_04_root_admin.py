"""Separate Root Admin identity/audit foundation; no accounts are provisioned."""
from alembic import op
import sqlalchemy as sa
revision='legacy_20261210_04'
down_revision='legacy_20261210_03'
branch_labels=None
depends_on=None

def upgrade():
    from electoral_db.legacy_baseline import identity
    identity(op.get_bind(),write=True)
    op.create_table(
        "root_admins",
        sa.Column(
            "root_admin_id",
            sa.BIGINT(),
            sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False),
            nullable=False,
        ),
        sa.Column("username", sa.TEXT(), nullable=False),
        sa.Column("hashed_password", sa.TEXT(), nullable=False),
        sa.Column("salt", sa.TEXT(), nullable=False),
        sa.Column("is_active", sa.BOOLEAN(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_blocked", sa.BOOLEAN(), server_default=sa.text("false"), nullable=False),
        sa.Column("must_change_password", sa.BOOLEAN(), server_default=sa.text("false"), nullable=False),
        sa.Column("password_changed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("token_version", sa.INTEGER(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("root_admin_id", name="root_admins_pkey"),
        sa.UniqueConstraint("username", name="root_admins_username_key"),
    )

    op.create_table(
        "root_admin_audit_logs",
        sa.Column(
            "audit_id",
            sa.BIGINT(),
            sa.Identity(
                always=False,
                start=1,
                increment=1,
                minvalue=1,
                maxvalue=9223372036854775807,
                cache=1,
                cycle=False,
            ),
            nullable=False,
        ),
        sa.Column("acting_root_admin_id", sa.BIGINT(), nullable=False),
        sa.Column("acting_username", sa.TEXT(), nullable=False),
        sa.Column("target_user_pid", sa.BIGINT(), nullable=True),
        sa.Column("action", sa.TEXT(), nullable=False),
        sa.Column("outcome", sa.TEXT(), server_default=sa.text("'SUCCESS'"), nullable=False),
        sa.Column("previous_value", sa.JSON(), nullable=True),
        sa.Column("updated_value", sa.JSON(), nullable=True),
        sa.Column("reason", sa.TEXT(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("audit_id", name="root_admin_audit_logs_pkey"),
        sa.ForeignKeyConstraint(
            ["acting_root_admin_id"],
            ["root_admins.root_admin_id"],
            name="root_admin_audit_logs_acting_root_admin_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["target_user_pid"],
            ["call_centre_user.pid"],
            name="root_admin_audit_logs_target_user_pid_fkey",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "outcome IN ('SUCCESS', 'REJECTED')",
            name="root_admin_audit_logs_outcome_check",
        ),
    )
    op.create_index(
        "idx_root_admin_audit_logs_target_user_pid",
        "root_admin_audit_logs",
        ["target_user_pid"],
        unique=False,
    )
    op.create_index(
        "idx_root_admin_audit_logs_created_at",
        "root_admin_audit_logs",
        ["created_at"],
        unique=False,
    )

    op.execute('ALTER TABLE public.root_admins ENABLE ROW LEVEL SECURITY')
    op.execute('ALTER TABLE public.root_admin_audit_logs ENABLE ROW LEVEL SECURITY')

def downgrade():
    op.drop_index('idx_root_admin_audit_logs_created_at',table_name='root_admin_audit_logs')
    op.drop_index('idx_root_admin_audit_logs_target_user_pid',table_name='root_admin_audit_logs')
    op.drop_table('root_admin_audit_logs')
    op.drop_table('root_admins')
