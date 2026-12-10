"""Central RBAC with explicitly approved conservative legacy access mapping.

Approved policy: caller -> caller/caller; admin -> caller/admin only.
No Analytics assignment and no Root Admin provisioning for legacy accounts.
Unknown roles remain unassigned and fail closed pending human approval.
"""
from alembic import op
import sqlalchemy as sa
revision='legacy_20261210_03'
down_revision='legacy_20261210_02'
branch_labels=None
depends_on=None

def upgrade():
    from electoral_db.legacy_baseline import identity
    identity(op.get_bind(),write=True)
    op.create_table(
        "auth_roles",
        sa.Column(
            "role_id",
            sa.BIGINT(),
            sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False),
            nullable=False,
        ),
        sa.Column("role_name", sa.TEXT(), nullable=False),
        sa.Column("default_portal", sa.TEXT(), nullable=False),
        sa.Column("description", sa.TEXT(), nullable=True),
        sa.Column("is_system", sa.BOOLEAN(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("role_id", name="auth_roles_pkey"),
        sa.UniqueConstraint("role_name", name="auth_roles_role_name_key"),
        sa.CheckConstraint("role_name IN ('admin', 'caller')", name="auth_roles_role_name_check"),
        sa.CheckConstraint("default_portal IN ('analytics', 'caller')", name="auth_roles_default_portal_check"),
    )

    op.create_table(
        "user_role_assignments",
        sa.Column(
            "assignment_id",
            sa.BIGINT(),
            sa.Identity(always=False, start=1, increment=1, minvalue=1, maxvalue=9223372036854775807, cache=1, cycle=False),
            nullable=False,
        ),
        sa.Column("user_pid", sa.BIGINT(), nullable=False),
        sa.Column("role_id", sa.BIGINT(), nullable=False),
        sa.Column("portal", sa.TEXT(), nullable=False),
        sa.Column("is_active", sa.BOOLEAN(), server_default=sa.text("true"), nullable=False),
        sa.Column("assigned_by", sa.TEXT(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("assignment_id", name="user_role_assignments_pkey"),
        sa.ForeignKeyConstraint(["user_pid"], ["call_centre_user.pid"], name="user_role_assignments_user_pid_fkey", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["role_id"], ["auth_roles.role_id"], name="user_role_assignments_role_id_fkey", ondelete="RESTRICT"),
        sa.UniqueConstraint("user_pid", "role_id", "portal", name="uq_user_role_assignment"),
        sa.CheckConstraint("portal IN ('analytics', 'caller')", name="user_role_assignments_portal_check"),
    )
    op.create_index("idx_user_role_assignments_user_pid", "user_role_assignments", ["user_pid"], unique=False)

    op.execute("ALTER TABLE public.auth_roles ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.user_role_assignments ENABLE ROW LEVEL SECURITY")
    op.execute("""INSERT INTO public.auth_roles (role_name,default_portal,description,is_system)
        VALUES ('admin','analytics','Administrator role; access requires explicit portal assignment',true),
               ('caller','caller','Caller interface role',true)""")
    op.execute("""INSERT INTO public.user_role_assignments
        (user_pid,role_id,portal,is_active,assigned_by)
        SELECT u.pid,r.role_id,'caller',true,'approved_legacy_conservative_mapping'
        FROM public.call_centre_user u JOIN public.auth_roles r ON r.role_name=u.role
        WHERE u.role IN ('admin','caller')""")

def downgrade():
    op.drop_index('idx_user_role_assignments_user_pid',table_name='user_role_assignments')
    op.drop_table('user_role_assignments')
    op.drop_table('auth_roles')
