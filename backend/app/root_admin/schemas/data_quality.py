"""Root Admin data-quality schemas — computed checks, no persistent issue store."""

from __future__ import annotations

from pydantic import BaseModel, Field


class DataQualityExportQuery(BaseModel):
    q: str | None = Field(default=None, max_length=100)
    severity: str | None = Field(default=None, max_length=20)
    check_id: str | None = Field(default=None, max_length=80)
    entity_type: str | None = Field(default=None, max_length=80)
    max_rows: int = Field(default=5000, ge=1, le=5000)
