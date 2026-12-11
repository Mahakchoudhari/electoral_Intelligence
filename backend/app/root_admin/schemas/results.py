"""Root Admin booth-results schemas — read + controlled corrections."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator


class BoothResultExportQuery(BaseModel):
    """Bounded export parameters."""

    election_id: int | None = Field(default=None, ge=1)
    ac_no: int | None = Field(default=None, ge=1)
    q: str | None = Field(default=None, max_length=100)
    max_rows: int = Field(default=5000, ge=1, le=5000)


class BoothResultCorrectionIn(BaseModel):
    """Controlled patch of wide booth_results vote/elector fields.

    ``reason`` is mandatory. Only whitelisted fields are accepted.
    ``expected`` is mandatory for every field being changed (optimistic
    concurrency: client-observed previous values).
    """

    reason: str = Field(min_length=1, max_length=2000)
    electors: int | None = Field(default=None, ge=0)
    votes_polled: int | None = Field(default=None, ge=0)
    valid_votes: int | None = Field(default=None, ge=0)
    votes_other_nota: int | None = Field(default=None, ge=0)
    votes_bjp: int | None = Field(default=None, ge=0)
    votes_rld: int | None = Field(default=None, ge=0)
    votes_samajwadi: int | None = Field(default=None, ge=0)
    votes_bsp: int | None = Field(default=None, ge=0)
    votes_inc: int | None = Field(default=None, ge=0)
    votes_aap: int | None = Field(default=None, ge=0)
    votes_aimim: int | None = Field(default=None, ge=0)
    votes_ind: int | None = Field(default=None, ge=0)
    votes_asp: int | None = Field(default=None, ge=0)
    votes_nota: int | None = Field(default=None, ge=0)
    expected: dict[str, Any]

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("reason is required for booth result corrections")
        return cleaned

    @model_validator(mode="after")
    def require_fields_and_expected(self) -> BoothResultCorrectionIn:
        field_keys = (
            "electors",
            "votes_polled",
            "valid_votes",
            "votes_other_nota",
            "votes_bjp",
            "votes_rld",
            "votes_samajwadi",
            "votes_bsp",
            "votes_inc",
            "votes_aap",
            "votes_aimim",
            "votes_ind",
            "votes_asp",
            "votes_nota",
        )
        changing = [key for key in field_keys if getattr(self, key) is not None]
        if not changing:
            raise ValueError("At least one whitelisted vote/elector field must be provided")
        if not isinstance(self.expected, dict) or not self.expected:
            raise ValueError(
                "expected is required: map each changing field to the client-observed previous value"
            )
        missing = [key for key in changing if key not in self.expected]
        if missing:
            raise ValueError(
                "expected must include previous values for: " + ", ".join(sorted(missing))
            )
        return self
