"""Pydantic schemas for Root Admin geography APIs."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class DistrictUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    district_lgd: int | None = None
    state_code: str | None = Field(default=None, max_length=32)
    state_name: str | None = Field(default=None, max_length=200)
    clear_district_lgd: bool = False


class ConstituencyCreateIn(BaseModel):
    ac_no: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=200)
    district_code: int | None = None
    geojson_name: str | None = Field(default=None, max_length=200)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Constituency name is required")
        return cleaned


class ConstituencyUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    district_code: int | None = None
    set_district: bool = False
    geojson_name: str | None = Field(default=None, max_length=200)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    clear_location: bool = False

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Constituency name is required")
        return cleaned


class VillageCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    ac_no: int = Field(gt=0)
    village_code: str | None = Field(default=None, max_length=100)
    sentiment: str | None = Field(default=None, max_length=50)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Village name is required")
        return cleaned


class VillageUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    village_code: str | None = Field(default=None, max_length=100)
    sentiment: str | None = Field(default=None, max_length=50)
    clear_village_code: bool = False
    clear_sentiment: bool = False

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Village name is required")
        return cleaned
