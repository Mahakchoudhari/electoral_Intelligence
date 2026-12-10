"""Add only lifecycle fields consumed by the existing centralized auth backend.

Source has no persisted disabled/block state; existing credential/role fields are untouched.
Creation timestamps denote migration initialization for legacy users, not historical dates.
"""
from alembic import op
import sqlalchemy as sa
revision='legacy_20261210_02'
down_revision='legacy_20261210_01'
branch_labels=None
depends_on=None


def upgrade():
    from electoral_db.legacy_baseline import identity
    identity(op.get_bind(),write=True)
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
        op.add_column('call_centre_user',sa.Column(name,typ,server_default=default,nullable=nullable))


def downgrade():
    for name in ['updated_at','created_at','token_version','last_login_at','password_changed_at','must_change_password','blocked_reason','blocked_at','is_blocked','is_active']:
        op.drop_column('call_centre_user',name)
