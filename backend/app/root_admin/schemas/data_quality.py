"""Root Admin data-quality schemas — computed checks + persistent resolutions."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class DataQualityExportQuery(BaseModel):
    q: str | None = Field(default=None, max_length=100)
    severity: str | None = Field(default=None, max_length=20)
    check_id: str | None = Field(default=None, max_length=80)
    entity_type: str | None = Field(default=None, max_length=80)
    max_rows: int = Field(default=5000, ge=1, le=5000)


class DataQualityResolveIn(BaseModel):
    """Persist a resolution for a computed DQ finding (unique issue_key)."""

    status: str = Field(default="resolved", max_length=40)
    reason: str = Field(min_length=3, max_length=2000)
    confirm: bool = False
    resolution_note: str | None = Field(default=None, max_length=2000)
    issue_key: str | None = Field(default=None, max_length=500)
    issue_type: str | None = Field(default=None, max_length=120)
    entity_type: str | None = Field(default=None, max_length=80)
    entity_id: str | None = Field(default=None, max_length=120)

    @field_validator("reason")
    @classmethod
    def _reason_nonblank(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if len(cleaned) < 3:
            raise ValueError("reason must be at least 3 non-whitespace characters.")
        return cleaned

    @field_validator("status")
    @classmethod
    def _status_allowed(cls, value: str) -> str:
        cleaned = (value or "").strip().lower()
        allowed = {"resolved", "wont_fix", "reopened", "open"}
        if cleaned not in allowed:
            raise ValueError(f"status must be one of: {', '.join(sorted(allowed))}")
        return cleaned
