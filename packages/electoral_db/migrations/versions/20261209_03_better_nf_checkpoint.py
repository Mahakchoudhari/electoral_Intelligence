"""Frozen Better NF application checkpoint; validate before recording history.

Revision ID: 20261209_03
Revises: 20261208_02

Fresh schemas are provisioned by the verified lifecycle initializer directly at
this checkpoint. Populated legacy schemas are refused, never dropped/rebuilt.
Externally provisioned Better NF schemas use exact verified adoption.
"""
from pathlib import Path
from alembic import context, op
from electoral_db.migration_lifecycle import initialize_or_validate_checkpoint

revision = '20261209_03'
down_revision = '20261208_02'
branch_labels = None
depends_on = None


def upgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError('Checkpoint transition needs online catalog validation; use the verified initializer for a fresh database. Offline legacy replay remains available through 20261208_02.')
    initialize_or_validate_checkpoint(op.get_bind(), Path(__file__).resolve().parents[1] / 'snapshots')


def downgrade() -> None:
    raise RuntimeError('Better NF checkpoint is not destructively reversible; use a reviewed forward migration.')
