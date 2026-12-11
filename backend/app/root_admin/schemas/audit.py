"""Root Admin audit-log schemas — read-only administrative governance console."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AuditExportQuery(BaseModel):
    """Bounded audit export parameters. Mutations are not supported."""

    q: str | None = Field(default=None, max_length=100)
    acting_username: str | None = Field(default=None, max_length=100)
    action: str | None = Field(default=None, max_length=100)
    outcome: str | None = Field(default=None, max_length=20)
    entity_type: str | None = Field(default=None, max_length=100)
    entity_id: str | None = Field(default=None, max_length=120)
    target_user_pid: int | None = Field(default=None, ge=1)
    created_from: str | None = Field(default=None, max_length=64)
    created_to: str | None = Field(default=None, max_length=64)
    max_rows: int = Field(default=5000, ge=1, le=5000)
