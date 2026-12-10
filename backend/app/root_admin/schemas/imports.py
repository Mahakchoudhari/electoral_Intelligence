"""Root Admin import/staging schemas — staging only, no production apply."""

from __future__ import annotations

from pydantic import BaseModel, Field


class StagingRowIn(BaseModel):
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


class ImportBatchExportQuery(BaseModel):
    q: str | None = Field(default=None, max_length=100)
    election_id: int | None = Field(default=None, ge=1)
    status: str | None = Field(default=None, max_length=40)
    max_rows: int = Field(default=5000, ge=1, le=5000)
