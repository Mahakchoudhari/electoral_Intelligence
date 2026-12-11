"""Root Admin import/staging schemas — upload, validate, commit, abort."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator


class StagingRowIn(BaseModel):
    source_metadata: dict[str, Any] = Field(default_factory=dict)
    ac_no: str | None = Field(default=None, max_length=40)
    ac_name: str | None = Field(default=None, max_length=200)
    booth_no: str | None = Field(default=None, max_length=40)
    village: str | None = Field(default=None, max_length=200)
    station_name_raw: str | None = Field(default=None, max_length=300)
    station_name_norm: str | None = Field(default=None, max_length=300)
    village_confidence: str | None = Field(default=None, max_length=40)
    electors: str | None = Field(default=None, max_length=40)
    votes_polled: str | None = Field(default=None, max_length=40)
    valid_votes: str | None = Field(default=None, max_length=40)
    votes_bjp: str | None = Field(default=None, max_length=40)
    votes_rld: str | None = Field(default=None, max_length=40)
    votes_itemised: str | None = Field(default=None, max_length=40)
    votes_other_nota: str | None = Field(default=None, max_length=40)
    share_bjp: str | None = Field(default=None, max_length=40)
    share_rld: str | None = Field(default=None, max_length=40)
    source_line: int | None = Field(default=None, ge=1)


class ImportBatchCreateIn(BaseModel):
    election_id: int | None = Field(default=None, ge=1)
    source_file: str = Field(min_length=1, max_length=255)
    rows: list[StagingRowIn] = Field(min_length=1, max_length=5000)


class ImportBatchCommitIn(BaseModel):
    """Promote validated staging rows into electoral tables."""

    reason: str = Field(min_length=3, max_length=2000)
    confirm: bool = False
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("reason")
    @classmethod
    def _reason_nonblank(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if len(cleaned) < 3:
            raise ValueError("reason must be at least 3 non-whitespace characters.")
        return cleaned


class ImportBatchExportQuery(BaseModel):
    q: str | None = Field(default=None, max_length=100)
    election_id: int | None = Field(default=None, ge=1)
    status: str | None = Field(default=None, max_length=40)
    max_rows: int = Field(default=5000, ge=1, le=5000)
