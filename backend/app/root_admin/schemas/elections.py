"""Pydantic schemas for Root Admin elections, parties, and candidates APIs."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class ElectionCreateIn(BaseModel):
    election_year: int = Field(ge=1950, le=2100)
    election_type: str = Field(min_length=1, max_length=64)
    is_active: bool = True
    election_name: str | None = Field(default=None, max_length=255)

    @field_validator("election_type")
    @classmethod
    def strip_type(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("election_type is required")
        return cleaned

    @field_validator("election_name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ElectionUpdateIn(BaseModel):
    is_active: bool | None = None
    election_year: int | None = Field(default=None, ge=1950, le=2100)
    election_type: str | None = Field(default=None, min_length=1, max_length=64)
    election_name: str | None = Field(default=None, max_length=255)

    @field_validator("election_type")
    @classmethod
    def strip_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("election_type is required")
        return cleaned

    @field_validator("election_name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()


class PartyCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    is_active: bool = True
    abbreviation: str | None = Field(default=None, max_length=32)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Party name is required")
        return cleaned

    @field_validator("abbreviation")
    @classmethod
    def strip_abbr(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned or None


class PartyUpdateIn(BaseModel):
    is_active: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=255)
    abbreviation: str | None = Field(default=None, max_length=32)
    clear_abbreviation: bool = False

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Party name is required")
        return cleaned

    @field_validator("abbreviation")
    @classmethod
    def strip_abbr(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned or None


class CandidateCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    is_active: bool = True
    party_id: int | None = Field(default=None, gt=0)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Candidate name is required")
        return cleaned


class CandidateUpdateIn(BaseModel):
    is_active: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=255)
    party_id: int | None = Field(default=None, gt=0)
    clear_party_id: bool = False

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Candidate name is required")
        return cleaned


class NominationCreateIn(BaseModel):
    election_id: int = Field(gt=0)
    ac_no: int = Field(gt=0)
    candidate_id: int = Field(gt=0)
    votes_received: int | None = Field(default=None, ge=0)


class NominationUpdateIn(BaseModel):
    """Only votes_received is mutable — composite PK fields are immutable."""

    votes_received: int | None = Field(default=None, ge=0)
    clear_votes_received: bool = False
