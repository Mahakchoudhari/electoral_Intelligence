"""Pydantic schemas for Root Admin polling station and election booth APIs."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class PollingStationCreateIn(BaseModel):
    ac_no: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=500)
    is_active: bool = True
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    village_id: int | None = Field(default=None, gt=0)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Station name is required")
        return cleaned


class PollingStationUpdateIn(BaseModel):
    is_active: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=500)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    clear_location: bool = False
    village_id: int | None = Field(default=None, gt=0)
    clear_village_id: bool = False

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Station name is required")
        return cleaned


class ElectionBoothCreateIn(BaseModel):
    election_id: int = Field(gt=0)
    ac_no: int = Field(gt=0)
    is_active: bool = True
    booth_no: str = Field(min_length=1, max_length=64)
    booth_name: str | None = Field(default=None, max_length=200)
    ps_id: int | None = Field(default=None, gt=0)
    village_id: int | None = Field(default=None, gt=0)
    source_file: str | None = Field(default=None, max_length=500)
    source_line: int | None = Field(default=None, ge=1)

    @field_validator("booth_no")
    @classmethod
    def strip_booth_no(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("booth_no is required")
        return cleaned

    @field_validator("booth_name")
    @classmethod
    def strip_booth_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("source_file")
    @classmethod
    def strip_source_file(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ElectionBoothUpdateIn(BaseModel):
    """Safe mapping corrections only — election_id, ac_no, booth_no are immutable."""

    is_active: bool | None = None
    booth_name: str | None = Field(default=None, max_length=200)
    clear_booth_name: bool = False
    ps_id: int | None = Field(default=None, gt=0)
    clear_ps_id: bool = False
    village_id: int | None = Field(default=None, gt=0)
    clear_village_id: bool = False

    @field_validator("booth_name")
    @classmethod
    def strip_booth_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None
