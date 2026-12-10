"""Root Admin booth-results schemas — read-only historical results console."""

from __future__ import annotations

from pydantic import BaseModel, Field


class BoothResultExportQuery(BaseModel):
    """Bounded export parameters. Mutations are not supported."""

    election_id: int | None = Field(default=None, ge=1)
    ac_no: int | None = Field(default=None, ge=1)
    q: str | None = Field(default=None, max_length=100)
    max_rows: int = Field(default=5000, ge=1, le=5000)
