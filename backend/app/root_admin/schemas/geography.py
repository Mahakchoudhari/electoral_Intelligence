"""Pydantic schemas for Root Admin geography APIs."""

from __future__ import annotations

from typing import Any

from pydantic import (
    AliasChoices,
    BaseModel,
    Field,
    field_validator,
    model_validator,
)


def _require_gis_boundary_geojson(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict) or not value:
        raise ValueError("gis_boundary must be a non-empty GeoJSON object")
    return value


class DistrictUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    district_lgd: int | None = None
    state_code: str | None = Field(default=None, max_length=32)
    state_name: str | None = Field(default=None, max_length=200)
    is_active: bool | None = None
    clear_district_lgd: bool = False
    gis_boundary: dict[str, Any] | None = Field(
        default=None,
        description="GeoJSON MultiPolygon (or Polygon) — set/replace only; districts.gis_boundary is NOT NULL.",
    )
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("gis_boundary")
    @classmethod
    def require_geojson_object(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        return _require_gis_boundary_geojson(value)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class DistrictCreateIn(BaseModel):
    """Create district with mandatory MultiPolygon gis_boundary (NOT NULL)."""

    district_code: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=200)
    is_active: bool = True
    district_lgd: int | None = None
    state_code: str | None = Field(default=None, max_length=32)
    state_name: str | None = Field(default=None, max_length=200)
    gis_boundary: dict[str, Any] = Field(
        ...,
        description="GeoJSON MultiPolygon (or Polygon) geometry — required.",
    )
    source_properties: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("District name is required")
        return cleaned

    @field_validator("gis_boundary")
    @classmethod
    def require_geojson_object(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _require_gis_boundary_geojson(value)


class ConstituencyCreateIn(BaseModel):
    ac_no: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=200)
    district_code: int | None = None
    is_active: bool = True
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
    is_active: bool | None = None
    geojson_name: str | None = Field(default=None, max_length=200)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    clear_location: bool = False
    gis_boundary: dict[str, Any] | None = Field(
        default=None,
        description="GeoJSON MultiPolygon (or Polygon) — set/replace AC gis_boundary.",
    )
    clear_gis_boundary: bool = False
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Constituency name is required")
        return cleaned

    @field_validator("gis_boundary")
    @classmethod
    def require_geojson_object(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        return _require_gis_boundary_geojson(value)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def reject_clear_and_set_geometry(self) -> ConstituencyUpdateIn:
        if self.clear_gis_boundary and self.gis_boundary is not None:
            raise ValueError("Provide either gis_boundary or clear_gis_boundary, not both")
        return self


_LOCALITY_TYPES = frozenset({"village", "city_town", "ward", "area", "unknown"})


class VillageCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    ac_no: int = Field(gt=0)
    is_active: bool = True
    village_code: str | None = Field(default=None, max_length=100)
    sentiment: str | None = Field(default=None, max_length=50)
    locality_type: str = Field(default="unknown", max_length=32)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Locality name is required")
        return cleaned

    @field_validator("locality_type")
    @classmethod
    def validate_locality_type(cls, value: str) -> str:
        cleaned = (value or "unknown").strip().lower()
        if cleaned not in _LOCALITY_TYPES:
            raise ValueError(
                "locality_type must be one of: village, city_town, ward, area, unknown"
            )
        return cleaned


class VillageBulkDeleteIn(BaseModel):
    village_ids: list[int] = Field(min_length=1, max_length=100)

    @field_validator("village_ids")
    @classmethod
    def validate_ids(cls, value: list[int]) -> list[int]:
        if any(item <= 0 for item in value) or len(set(value)) != len(value):
            raise ValueError("Select unique positive locality IDs")
        return value


class VillageUpdateIn(BaseModel):
    ac_no: int | None = Field(default=None, gt=0)
    reason: str | None = Field(default=None, max_length=2000)
    is_active: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    village_code: str | None = Field(default=None, max_length=100)
    sentiment: str | None = Field(default=None, max_length=50)
    locality_type: str | None = Field(default=None, max_length=32)
    clear_village_code: bool = False
    clear_sentiment: bool = False

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Locality name is required")
        return cleaned

    @field_validator("locality_type")
    @classmethod
    def validate_locality_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if cleaned not in _LOCALITY_TYPES:
            raise ValueError(
                "locality_type must be one of: village, city_town, ward, area, unknown"
            )
        return cleaned






# ---------------------------------------------------------------------------
# GIS village_boundaries write contracts (Workstream A)
# Accept both `geometry` and legacy `gis_object` field names.
# ---------------------------------------------------------------------------


def _require_geojson_geometry(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict) or not value:
        raise ValueError("geometry must be a non-empty GeoJSON object")
    geom_type = value.get("type")
    if geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError(
            f'Unsupported geometry type "{geom_type}". Expected Polygon or MultiPolygon.'
        )
    if "coordinates" not in value:
        raise ValueError("geometry.coordinates is required")
    return value


class BoundaryValidateIn(BaseModel):
    """Dry-run geometry validation payload."""

    geometry: dict[str, Any] = Field(
        ...,
        validation_alias=AliasChoices("geometry", "gis_object"),
        description="GeoJSON Polygon or MultiPolygon (SRID 4326).",
    )

    @field_validator("geometry")
    @classmethod
    def require_geometry(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _require_geojson_geometry(value)


class BoundaryCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    ac_no: int = Field(gt=0)
    is_active: bool = True
    district_code: int | None = Field(default=None, gt=0)
    village_id: int | None = Field(default=None, gt=0)
    vil_lgd: int | None = None
    alternate_name: str | None = Field(default=None, max_length=200)
    geometry: dict[str, Any] = Field(
        ...,
        validation_alias=AliasChoices("geometry", "gis_object"),
    )
    source_properties: dict[str, Any] | None = None
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Boundary name is required")
        return cleaned

    @field_validator("geometry")
    @classmethod
    def require_geometry(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _require_geojson_geometry(value)


class BoundaryUpdateIn(BaseModel):
    expected_version_no: int = Field(ge=0)
    is_active: bool | None = None
    ac_no: int | None = Field(default=None, gt=0)
    geometry: dict[str, Any] | None = Field(
        default=None,
        validation_alias=AliasChoices("geometry", "gis_object"),
    )
    name: str | None = Field(default=None, min_length=1, max_length=200)
    alternate_name: str | None = Field(default=None, max_length=200)
    village_id: int | None = Field(default=None, gt=0)
    clear_village_id: bool = False
    vil_lgd: int | None = None
    clear_vil_lgd: bool = False
    source_properties: dict[str, Any] | None = None
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Boundary name is required")
        return cleaned

    @field_validator("geometry")
    @classmethod
    def require_geometry(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        return _require_geojson_geometry(value)

    @model_validator(mode="after")
    def at_least_one_mutation(self) -> BoundaryUpdateIn:
        touched = any(
            [
                self.is_active is not None,
                self.geometry is not None,
                self.ac_no is not None,
                self.name is not None,
                self.alternate_name is not None,
                self.village_id is not None,
                self.clear_village_id,
                self.vil_lgd is not None,
                self.clear_vil_lgd,
                self.source_properties is not None,
            ]
        )
        if not touched:
            raise ValueError("At least one boundary field must be provided")
        return self


class BoundaryDeleteItem(BaseModel):
    objectid: int = Field(gt=0)
    expected_version_no: int = Field(ge=0)


class BoundaryBulkDeleteIn(BaseModel):
    boundaries: list[BoundaryDeleteItem] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_boundaries(self) -> BoundaryBulkDeleteIn:
        ids = [item.objectid for item in self.boundaries]
        if len(ids) != len(set(ids)):
            raise ValueError("Boundary objectids must be unique")
        return self


class BoundaryRollbackIn(BaseModel):
    target_version_no: int = Field(gt=0)
    expected_version_no: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("reason is required for boundary rollback")
        return cleaned


class BoundaryImportIn(BaseModel):
    geojson: dict[str, Any] = Field(
        ...,
        description="GeoJSON Feature, FeatureCollection, Polygon, or MultiPolygon.",
    )
    reason: str = Field(min_length=1, max_length=2000)
    default_ac_no: int | None = Field(default=None, gt=0)
    default_district_code: int | None = Field(default=None, gt=0)
    apply: bool = True

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("reason is required for GeoJSON import")
        return cleaned

    @field_validator("geojson")
    @classmethod
    def require_geojson(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict) or not value:
            raise ValueError("geojson must be a non-empty GeoJSON object")
        return value


class BoundarySnapIn(BaseModel):
    expected_version_no: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=2000)
    tolerance_deg: float | None = Field(default=None, gt=0, le=0.01)
    reference_objectid: int | None = Field(default=None, gt=0)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("reason is required for snap")
        return cleaned


class BoundarySplitIn(BaseModel):
    expected_version_no: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=2000)
    blade: dict[str, Any] = Field(
        ...,
        description="GeoJSON LineString or MultiLineString used as the split blade.",
    )

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("reason is required for split")
        return cleaned

    @field_validator("blade")
    @classmethod
    def require_blade(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict) or value.get("type") not in {
            "LineString",
            "MultiLineString",
        }:
            raise ValueError("blade must be a GeoJSON LineString or MultiLineString")
        if "coordinates" not in value:
            raise ValueError("blade.coordinates is required")
        return value


class BoundaryMergeIn(BaseModel):
    target_objectid: int = Field(gt=0)
    source_objectid: int = Field(gt=0)
    expected_version_no: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=2000)
    retire_source: bool = False

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("reason is required for merge")
        return cleaned

    @model_validator(mode="after")
    def distinct_ids(self) -> BoundaryMergeIn:
        if self.target_objectid == self.source_objectid:
            raise ValueError("target_objectid and source_objectid must differ")
        return self
