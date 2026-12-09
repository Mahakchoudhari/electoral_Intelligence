"""Adopt the audited application schema without changing it.

Revision ID: 20261208_01
Revises: None
Create Date: 2026-12-08

This revision is intentionally empty. Existing databases must be checked against
the shared metadata before this revision is stamped. Applying this revision to
an existing database records the baseline; it does not create application tables.
"""

from __future__ import annotations

revision = "20261208_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """No application DDL: this revision adopts a separately provisioned schema."""


def downgrade() -> None:
    """Refuse to remove an adoption baseline and imply schema rollback occurred."""
    raise RuntimeError(
        "The existing-schema baseline is not reversible; create a forward migration."
    )
