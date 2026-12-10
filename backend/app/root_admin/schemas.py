"""Pydantic schemas for Root Admin user management APIs."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


PortalName = Literal["analytics", "caller"]
RoleName = Literal["admin", "caller"]
InterfaceName = Literal["analytics", "caller_admin", "caller"]
AccountStatusFilter = Literal["ACTIVE", "BLOCKED", "INACTIVE", "ROTATE", "ALL"]
CredentialStatusFilter = Literal[
    "configured",
    "reset_required",
    "temporary_password_issued",
    "ALL",
]
SortKey = Literal[
    "pid",
    "username",
    "role",
    "created_at",
    "updated_at",
    "last_login_at",
    "is_blocked",
    "must_change_password",
]


def _unique_preserve(values: list[str]) -> list[str]:
    unique: list[str] = []
    for value in values:
        if value not in unique:
            unique.append(value)
    return unique


class UserListQuery(BaseModel):
    q: str | None = Field(default=None, max_length=100)
    portal: PortalName | Literal["ALL"] | None = "ALL"
    role: RoleName | Literal["ALL"] | None = "ALL"
    status: AccountStatusFilter | None = "ALL"
    credential_status: CredentialStatusFilter | None = "ALL"
    sort: SortKey | None = "pid"
    sort_dir: Literal["asc", "desc"] | None = "desc"
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=200)


class UserCreateIn(BaseModel):
    username: str = Field(min_length=3, max_length=100)
    role: RoleName | None = None
    portals: list[PortalName] | None = None
    interfaces: list[InterfaceName] | None = None
    is_active: bool = True
    temporary_password: str | None = Field(default=None, min_length=8, max_length=200)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("Username is required")
        if "root" in cleaned:
            raise ValueError("Root Admin usernames cannot be created from User Management")
        if not all(ch.isalnum() or ch in "._-" for ch in cleaned):
            raise ValueError("Username may only contain letters, numbers, '.', '_' or '-'")
        return cleaned

    @field_validator("portals")
    @classmethod
    def require_portals(cls, value: list[PortalName] | None) -> list[PortalName] | None:
        if value is None:
            return None
        unique = _unique_preserve(list(value))
        if not unique:
            raise ValueError("At least one portal must be assigned")
        return unique  # type: ignore[return-value]

    @field_validator("interfaces")
    @classmethod
    def require_interfaces(cls, value: list[InterfaceName] | None) -> list[InterfaceName] | None:
        if value is None:
            return None
        unique = _unique_preserve(list(value))
        if not unique:
            raise ValueError("At least one interface must be assigned")
        return unique  # type: ignore[return-value]

    @model_validator(mode="after")
    def require_access_selector(self) -> "UserCreateIn":
        if self.interfaces is None and self.portals is None:
            # Default: Caller workspace only
            self.interfaces = ["caller"]
            self.role = self.role or "caller"
            self.portals = ["caller"]
        return self


class UserUpdateIn(BaseModel):
    username: str | None = Field(default=None, min_length=3, max_length=100)
    role: RoleName | None = None
    portals: list[PortalName] | None = None
    interfaces: list[InterfaceName] | None = None
    is_active: bool | None = None

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("Username is required")
        if "root" in cleaned:
            raise ValueError("Root Admin usernames cannot be assigned from User Management")
        if not all(ch.isalnum() or ch in "._-" for ch in cleaned):
            raise ValueError("Username may only contain letters, numbers, '.', '_' or '-'")
        return cleaned

    @field_validator("portals")
    @classmethod
    def validate_portals(cls, value: list[PortalName] | None) -> list[PortalName] | None:
        if value is None:
            return None
        unique = _unique_preserve(list(value))
        if not unique:
            raise ValueError("At least one portal must be assigned")
        return unique  # type: ignore[return-value]

    @field_validator("interfaces")
    @classmethod
    def validate_interfaces(cls, value: list[InterfaceName] | None) -> list[InterfaceName] | None:
        if value is None:
            return None
        unique = _unique_preserve(list(value))
        if not unique:
            raise ValueError("At least one interface must be assigned")
        return unique  # type: ignore[return-value]


class UserRolesPutIn(BaseModel):
    role: RoleName | None = None
    portals: list[PortalName] | None = None
    interfaces: list[InterfaceName] | None = None

    @field_validator("portals")
    @classmethod
    def validate_portals(cls, value: list[PortalName] | None) -> list[PortalName] | None:
        if value is None:
            return None
        unique = _unique_preserve(list(value))
        if not unique:
            raise ValueError("At least one portal must be assigned")
        return unique  # type: ignore[return-value]

    @field_validator("interfaces")
    @classmethod
    def validate_interfaces(cls, value: list[InterfaceName] | None) -> list[InterfaceName] | None:
        if value is None:
            return None
        unique = _unique_preserve(list(value))
        if not unique:
            raise ValueError("At least one interface must be assigned")
        return unique  # type: ignore[return-value]

    @model_validator(mode="after")
    def require_access_selector(self) -> "UserRolesPutIn":
        if self.interfaces is None and self.portals is None:
            raise ValueError("Provide interfaces or portals")
        return self


class BlockUserIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class UnblockUserIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ResetPasswordIn(BaseModel):
    temporary_password: str | None = Field(default=None, min_length=8, max_length=200)
    reason: str | None = Field(default=None, max_length=500)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)

    @model_validator(mode="after")
    def passwords_must_differ(self) -> "PasswordChangeIn":
        if self.current_password == self.new_password:
            raise ValueError("New password must differ from the current password")
        return self


class UserOut(BaseModel):
    pid: int
    username: str
    role: str
    roles: list[str]
    portals: list[str]
    portal_roles: dict[str, list[str]]
    interfaces: list[str] = Field(default_factory=list)
    default_interface: str | None = None
    assignments: list[dict[str, Any]]
    is_active: bool
    is_blocked: bool
    blocked_at: str | None
    blocked_reason: str | None
    must_change_password: bool
    password_changed_at: str | None
    last_login_at: str | None
    token_version: int
    created_at: str | None
    updated_at: str | None
    credential_status: str
    account_status: str


# ---------------------------------------------------------------------------
# Geography & GIS (Phase 1)
# ---------------------------------------------------------------------------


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
