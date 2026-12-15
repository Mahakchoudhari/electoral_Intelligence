"""REST endpoints for the authenticated caller workspace."""

from __future__ import annotations

import csv
import io
from bisect import bisect_left, bisect_right
import hmac
import hashlib
import json
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, AsyncIterator

from electoral_db.auth import (
    AccountBlockedError,
    AuthConfigurationError,
    AuthenticationFailedError,
    LoginRateLimiter,
    NoPortalAccessError,
    PasswordChangeRequiredError,
    RateLimitExceededError,
    TokenValidationError,
    assert_password_change_not_required,
    authenticate_regular_user,
    change_regular_user_password,
    extract_bearer_token,
    hash_password,
    log_security_event,
    revoke_user_sessions,
    verify_regular_user_token,
)
from electoral_db.query import fetch_all
from electoral_db.models import (
    Ac,
    AuthRoles,
    Call,
    CallCentreUser,
    Districts,
    SamparkSutra,
    SamparkSutraAuditLog,
    UserRoleAssignments,
    Villages,
)
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Date, String, Text, bindparam, cast, exists, func, or_, select, text as sql_text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/api/caller", tags=["Caller workspace"])
_caller_login_rate_limiter = LoginRateLimiter()


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class CreateUserIn(BaseModel):
    username: str = Field(min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=4, max_length=200)
    role: str = Field(default="caller", pattern=r"^(caller|admin)$")


class SamparkSutraUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=30)
    fathers_name: str | None = Field(default=None, max_length=200)
    age: int | None = Field(default=None, ge=1, le=130)
    caste: str | None = Field(default=None, max_length=100)
    epic_id: str | None = Field(default=None, max_length=50)
    social_media: str | None = Field(default=None, max_length=255)
    flag: str | None = Field(default=None, max_length=100)
    village_id: int | None = None


class CreateSamparkSutraIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    phone: str = Field(min_length=6, max_length=30)
    ac_no: int
    village_id: int
    fathers_name: str | None = Field(default=None, max_length=200)
    age: int | None = Field(default=None, ge=1, le=130)
    caste: str | None = Field(default=None, max_length=100)
    epic_id: str | None = Field(default=None, max_length=50)
    social_media: str | None = Field(default=None, max_length=255)
    flag: str | None = Field(default=None, max_length=100)


class CreateVillageIn(BaseModel):
    ac_no: int
    name: str = Field(min_length=1, max_length=200)


CALL_RESPONSE_STATUSES: tuple[str, ...] = (
    "NOT RECEIVE",
    "CALL BACK",
    "DETAIL NOT SHARE",
    "EPIC ID NEEDED",
    "INVALID NUMBER",
    "WRONG NUMBER",
    "VERIFIED",
    "NOT INTERESTED",
)

_RESPONSE_ALIASES: dict[str, str] = {
    "NOT RECIEVE": "NOT RECEIVE",
    "NOT RECEIVED": "NOT RECEIVE",
    "NOT RECIEVED": "NOT RECEIVE",
    "DETAILS NOT SHARE": "DETAIL NOT SHARE",
    "DETAILS NOT SHARING": "DETAIL NOT SHARE",
    "DETAIL NOT SHARED": "DETAIL NOT SHARE",
    "NOT INTRESTED": "NOT INTERESTED",
    "EPIC ID NEDDED": "EPIC ID NEEDED",
    "WRONG NO": "WRONG NUMBER",
    "INVALID NO": "INVALID NUMBER",
}


def normalize_response_status(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.strip().upper().replace("_", " ").split())
    if not cleaned:
        return None
    canonical = _RESPONSE_ALIASES.get(cleaned, cleaned)
    if canonical not in CALL_RESPONSE_STATUSES:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid response_status '{value}'. Allowed: {', '.join(CALL_RESPONSE_STATUSES)}",
        )
    return canonical


def parse_response_status_filter(raw: str | None) -> list[str]:
    if not raw or not raw.strip():
        return []
    items: list[str] = []
    for part in raw.split(","):
        norm = normalize_response_status(part)
        if norm and norm not in items:
            items.append(norm)
    return items


class CallIn(BaseModel):
    sid: int
    ac_no: int
    village_id: int | None = None
    has_problem: bool
    response_status: str | None = Field(default=None, max_length=60)
    summary: str = Field(default="", max_length=10000)
    category: str = Field(default="", max_length=200)
    feedback: str = Field(default="", max_length=10000)
    update_sutra: bool = False
    sutra_data: SamparkSutraUpdate | None = None


@router.post("/login")
async def login(payload: LoginIn, request: Request) -> dict[str, Any]:
    session = get_session(request)
    ip = _client_ip(request)
    try:
        _caller_login_rate_limiter.check_allowed("caller", ip, payload.username)
        result = await authenticate_regular_user(session, payload.username, payload.password)
    except RateLimitExceededError as exc:
        log_security_event("caller_login", actor_type="user", username=payload.username, outcome="rate_limited", client_ip=ip, reason="rate_limit")
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except AuthenticationFailedError as exc:
        _caller_login_rate_limiter.record_failure("caller", ip, payload.username)
        log_security_event("caller_login", actor_type="user", username=payload.username, outcome="failed", client_ip=ip, reason="invalid_credentials")
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (AccountBlockedError, NoPortalAccessError) as exc:
        log_security_event("caller_login", actor_type="user", username=payload.username, outcome="denied", client_ip=ip, reason=type(exc).__name__)
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    if "caller" not in result.get("portals", []):
        log_security_event("caller_login", actor_type="user", username=result["username"], outcome="denied", client_ip=ip, reason="portal_not_authorized")
        raise HTTPException(status_code=403, detail="Caller portal access is not authorized for this account")

    _caller_login_rate_limiter.reset_user("caller", ip, payload.username)
    log_security_event("caller_login", actor_type="user", username=result["username"], outcome="success", client_ip=ip)
    return result


async def require_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    try:
        token = extract_bearer_token(authorization)
    except TokenValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    session = get_session(request)
    try:
        async with session.begin():
            return await verify_regular_user_token(session, token)
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except (TokenValidationError, AccountBlockedError, NoPortalAccessError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


async def require_user_without_password_gate(
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Session endpoints allowed while must_change_password is true."""
    return await require_user(request, authorization)


@router.get("/me")
async def caller_me(user: dict[str, Any] = Depends(require_user_without_password_gate)) -> dict[str, Any]:
    if "caller" not in user.get("portals", []):
        raise HTTPException(status_code=403, detail="Caller portal access required")
    return user


@router.post("/logout")
async def caller_logout(
    request: Request,
    user: dict[str, Any] = Depends(require_user_without_password_gate),
) -> dict[str, str]:
    session = get_session(request)
    await revoke_user_sessions(session, user["pid"])
    log_security_event("caller_logout", actor_type="user", username=user["username"], outcome="success", client_ip=_client_ip(request))
    return {"status": "logged_out"}


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)

    @model_validator(mode="after")
    def passwords_must_differ(self):
        if self.current_password == self.new_password:
            raise ValueError("New password must differ from the current password")
        return self


@router.post("/auth/change-password")
async def caller_change_password(
    payload: PasswordChangeIn,
    request: Request,
    user: dict[str, Any] = Depends(require_user_without_password_gate),
) -> dict[str, Any]:
    if "caller" not in user.get("portals", []):
        raise HTTPException(status_code=403, detail="Caller portal access required")
    session = get_session(request)
    ip = _client_ip(request)
    try:
        result = await change_regular_user_password(
            session,
            user_pid=user["pid"],
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
    except AuthenticationFailedError as exc:
        log_security_event(
            "caller_password_change",
            actor_type="user",
            username=user.get("username"),
            outcome="failed",
            client_ip=ip,
            reason="invalid_credentials",
        )
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (AccountBlockedError, NoPortalAccessError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    log_security_event(
        "caller_password_change",
        actor_type="user",
        username=result["username"],
        outcome="success",
        client_ip=ip,
    )
    return result


_AUDIT_SENSITIVE_KEYS = frozenset(
    {
        "hashed_password",
        "salt",
        "password",
        "token",
        "access_token",
        "refresh_token",
        "authorization",
        "secret",
    }
)


def _sanitize_audit_details(details: dict[str, Any] | None) -> dict[str, Any] | None:
    """Drop credentials/tokens from audit payloads; keep contact field diffs."""
    if details is None:
        return None

    def _clean(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: _clean(item)
                for key, item in value.items()
                if key.casefold() not in _AUDIT_SENSITIVE_KEYS
            }
        if isinstance(value, list):
            return [_clean(item) for item in value]
        return value

    return _clean(details)


async def log_sutra_audit(
    session: AsyncSession,
    sid: int | None,
    action: str,
    caller: dict[str, Any],
    contact_name: str | None,
    contact_phone: str | None,
    ac_no: int | None,
    village_id: int | None,
    details: dict[str, Any] | None,
) -> None:
    """Append one audit row inside the caller's open transaction (atomic with CRUD)."""
    if action not in {"CREATED", "UPDATED", "DELETED"}:
        raise HTTPException(status_code=500, detail=f"Unsupported audit action: {action}")
    session.add(
        SamparkSutraAuditLog(
            sid=sid,
            action=action,
            caller_pid=caller.get("pid"),
            username=caller.get("username"),
            contact_name=contact_name,
            contact_phone=contact_phone,
            ac_no=ac_no,
            village_id=village_id,
            details=_sanitize_audit_details(details),
        )
    )


async def require_caller_portal(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    """Any Caller-side interface (Caller workspace or Caller Admin). Shared supporting ops."""
    try:
        assert_password_change_not_required(user)
    except PasswordChangeRequiredError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if "caller" not in user.get("portals", []):
        raise HTTPException(status_code=403, detail="Caller portal access required")
    return user


async def require_caller(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    """Caller workspace only — does not inherit from Caller Admin."""
    try:
        assert_password_change_not_required(user)
    except PasswordChangeRequiredError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    portal_roles = user.get("portal_roles", {}).get("caller", [])
    if "caller" not in user.get("portals", []) or "caller" not in portal_roles:
        raise HTTPException(status_code=403, detail="Caller workspace access required")
    return user


async def require_admin(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    """Caller Admin only — does not inherit Analytics or Caller workspace."""
    try:
        assert_password_change_not_required(user)
    except PasswordChangeRequiredError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    portal_roles = user.get("portal_roles", {}).get("caller", [])
    if "caller" not in user.get("portals", []) or "admin" not in portal_roles:
        raise HTTPException(status_code=403, detail="Caller admin access required")
    return user


async def get_database_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Provide the request-scoped SQLAlchemy session."""
    runtime = getattr(request.app.state, "database_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")
    async with runtime.session() as session:
        request.state.db_session = session
        yield session


def get_session(request: Request) -> AsyncSession:
    """Retrieve the request-scoped session initialized by the router dependency."""
    session = getattr(request.state, "db_session", None)
    if session is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")
    return session


TARGET_DISTRICT_NAMES = (
    "Agra",
    "Aligarh",
    "Amroha",
    "Baghpat",
    "Bijnor",
    "Bulandshahr",
    "Gautam Buddha Nagar",
    "Ghaziabad",
    "Hapur",
    "Hathras",
    "Mathura",
    "Meerut",
    "Moradabad",
    "Muzaffarnagar",
    "Saharanpur",
    "Shamli",
)


@router.get("/districts")
async def list_districts(request: Request, _: dict[str, Any] = Depends(require_caller_portal)):
    rows = (
        await get_session(request).execute(
            select(Districts.district_code, Districts.name)
            .where(Districts.name.in_(TARGET_DISTRICT_NAMES))
            .order_by(Districts.name)
        )
    ).mappings().all()
    return [{"district_code": row["district_code"], "name": row["name"]} for row in rows]


@router.get("/assemblies")
async def list_assemblies(
    district_code: int | None = None,
    request: Request = None,
    _: dict[str, Any] = Depends(require_caller_portal),
):
    session = get_session(request)
    statement = (
        select(
            Ac.ac_no,
            func.coalesce(Ac.geojson_name, Ac.name).label("name"),
            Ac.district_code,
            Districts.name.label("district_name"),
        )
        .outerjoin(Districts, Districts.district_code == Ac.district_code)
    )
    if district_code is not None:
        statement = statement.where(Ac.district_code == district_code).order_by(Ac.ac_no)
    else:
        statement = statement.order_by(Districts.name, Ac.name, Ac.ac_no)
    rows = (await session.execute(statement)).mappings().all()
    return [
        {
            "ac_no": row["ac_no"],
            "name": row["name"],
            "district_code": row["district_code"],
            "district_name": row["district_name"] or "District",
        }
        for row in rows
    ]


@router.get("/villages")
async def list_villages(
    ac_no: int,
    request: Request,
    has_contacts: bool = False,
    _: dict[str, Any] = Depends(require_caller_portal),
):
    session = get_session(request)
    statement = (
        select(
            Villages.village_id,
            Villages.name,
            func.count(SamparkSutra.sid).label("contact_count"),
        )
        .select_from(Villages)
    )
    if has_contacts:
        statement = statement.join(SamparkSutra, SamparkSutra.village_id == Villages.village_id)
    else:
        statement = statement.outerjoin(SamparkSutra, SamparkSutra.village_id == Villages.village_id)
    statement = statement.where(Villages.ac_no == ac_no).group_by(Villages.village_id, Villages.name)
    if has_contacts:
        statement = statement.having(func.count(SamparkSutra.sid) > 0)
    rows = (await session.execute(statement.order_by(Villages.name))).mappings().all()
    return [
        {
            "village_id": row["village_id"],
            "name": row["name"],
            "contact_count": row["contact_count"],
        }
        for row in rows
    ]


@router.post("/villages")
async def create_village(
    payload: CreateVillageIn,
    request: Request,
    _: dict[str, Any] = Depends(require_caller_portal),
):
    normalized_name = " ".join(payload.name.split())
    if not normalized_name:
        raise HTTPException(status_code=422, detail="Village name is required")

    session = get_session(request)
    ac_exists = (
        await session.execute(select(Ac.ac_no).where(Ac.ac_no == payload.ac_no))
    ).scalar_one_or_none()
    if ac_exists is None:
        raise HTTPException(status_code=422, detail="Selected Assembly Constituency does not exist")

    existing = (
        await session.execute(
            select(Villages.village_id, Villages.ac_no, Villages.name).where(
                Villages.ac_no == payload.ac_no,
                func.lower(func.trim(Villages.name)) == normalized_name.lower(),
            )
        )
    ).mappings().first()
    if existing is not None:
        return {
            "village_id": existing["village_id"],
            "ac_no": existing["ac_no"],
            "name": existing["name"],
            "created": False,
        }

    village = Villages(ac_no=payload.ac_no, name=normalized_name)
    session.add(village)
    await session.commit()
    await session.refresh(village)
    return {
        "village_id": village.village_id,
        "ac_no": village.ac_no,
        "name": village.name,
        "created": True,
    }


async def update_sutra_record(
    session: AsyncSession,
    sid: int,
    data: SamparkSutraUpdate,
    caller: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Update a contact within the caller's explicit transaction."""
    contact = (
        await session.execute(
            select(SamparkSutra).where(SamparkSutra.sid == sid).with_for_update()
        )
    ).scalar_one_or_none()
    if contact is None:
        raise HTTPException(status_code=404, detail="Sampark Sutra not found")

    row_before = {
        "sid": contact.sid,
        "ac_no": contact.ac_no,
        "village_id": contact.village_id,
        "name": contact.name,
        "phone": contact.phone,
        "fathers_name": contact.fathers_name,
        "age": contact.age,
        "caste": contact.caste,
        "epic_id": contact.EPIC_ID,
        "social_media": contact.social_media,
        "flag": contact.flag,
    }
    if data.name is not None and data.name.strip():
        contact.name = data.name.strip()
    if data.phone is not None and data.phone.strip():
        contact.phone = data.phone.strip()
    if data.fathers_name is not None:
        contact.fathers_name = data.fathers_name.strip() or None
    if data.age is not None:
        contact.age = data.age
    if data.caste is not None:
        contact.caste = data.caste.strip() or None
    if data.epic_id is not None:
        contact.EPIC_ID = data.epic_id.strip() or None
    if data.social_media is not None:
        contact.social_media = data.social_media.strip() or None
    if data.flag is not None:
        contact.flag = data.flag.strip() or None
    if data.village_id is not None:
        village_row = (
            await session.execute(
                select(Villages.village_id, Villages.ac_no).where(
                    Villages.village_id == data.village_id
                )
            )
        ).one_or_none()
        if village_row is None:
            raise HTTPException(status_code=422, detail="Selected village does not exist")
        contact.village_id = data.village_id
        if village_row.ac_no is not None:
            contact.ac_no = village_row.ac_no

    await session.flush()
    row_after = {
        "sid": contact.sid,
        "ac_no": contact.ac_no,
        "village_id": contact.village_id,
        "name": contact.name,
        "phone": contact.phone,
        "fathers_name": contact.fathers_name,
        "age": contact.age,
        "caste": contact.caste,
        "epic_id": contact.EPIC_ID,
        "social_media": contact.social_media,
        "flag": contact.flag,
    }

    changes: dict[str, dict[str, Any]] = {}
    for key in (
        "name", "phone", "fathers_name", "age", "caste", "epic_id",
        "social_media", "flag", "village_id", "ac_no",
    ):
        if row_before[key] != row_after[key]:
            changes[key] = {"before": row_before[key], "after": row_after[key]}
    if changes and caller:
        await log_sutra_audit(
            session=session,
            sid=sid,
            action="UPDATED",
            caller=caller,
            contact_name=row_after["name"],
            contact_phone=row_after["phone"],
            ac_no=row_after["ac_no"],
            village_id=row_after["village_id"],
            details={"changes": changes},
        )

    location_query = (
        select(
            Villages.name.label("village_name"),
            func.coalesce(Ac.geojson_name, Ac.name).label("ac_name"),
            Districts.name.label("district_name"),
        )
        .select_from(Villages)
        .outerjoin(Ac, Ac.ac_no == func.coalesce(row_after["ac_no"], Villages.ac_no))
        .outerjoin(Districts, Districts.district_code == Ac.district_code)
        .where(Villages.village_id == row_after["village_id"])
    )
    loc = (await session.execute(location_query)).mappings().first()

    return {
        "sid": row_after["sid"],
        "ac_no": row_after["ac_no"],
        "village_id": row_after["village_id"],
        "name": row_after["name"] or "Unnamed contact",
        "phone": row_after["phone"],
        "fathers_name": row_after["fathers_name"],
        "age": row_after["age"],
        "caste": row_after["caste"],
        "epic_id": row_after["epic_id"],
        "social_media": row_after["social_media"],
        "flag": row_after["flag"],
        "village_name": loc["village_name"] if loc else None,
        "ac_name": loc["ac_name"] if loc else None,
        "district_name": loc["district_name"] if loc else None,
    }


@router.get("/sampark-sutras")
async def list_sampark_sutras(
    village_id: int | None = None,
    ac_no: int | None = None,
    district_code: int | None = None,
    never_called: bool = False,
    response_status: str | None = None,
    search: str | None = None,
    limit: int = 5000,
    offset: int = 0,
    request: Request = None,
    _: dict[str, Any] = Depends(require_caller),
):
    session = get_session(request)
    conditions = []
    params = []
    idx = 1

    if village_id is not None:
        conditions.append(f"ss.village_id = ${idx}")
        params.append(village_id)
        idx += 1
    elif ac_no is not None:
        conditions.append(f"(ss.ac_no = ${idx} OR v.ac_no = ${idx})")
        params.append(ac_no)
        idx += 1
    elif district_code is not None:
        conditions.append(f"a.district_code = ${idx}")
        params.append(district_code)
        idx += 1

    if never_called:
        conditions.append("NOT EXISTS (SELECT 1 FROM public.\"call\" c WHERE c.sid = ss.sid)")

    parsed_statuses = parse_response_status_filter(response_status)
    if parsed_statuses:
        conditions.append(f"lc.last_response_status = ANY(${idx}::text[])")
        params.append(parsed_statuses)
        idx += 1

    if search and search.strip():
        term = f"%{search.strip()}%"
        conditions.append(
            f"(ss.name ILIKE ${idx} OR ss.phone ILIKE ${idx} OR ss.fathers_name ILIKE ${idx} "
            f"OR ss.\"EPIC_ID\" ILIKE ${idx} OR v.name ILIKE ${idx} "
            f"OR lc.last_response_status ILIKE ${idx} OR lc.last_call_feedback ILIKE ${idx})"
        )
        params.append(term)
        idx += 1

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    query = f"""
        SELECT ss.sid, ss.ac_no, ss.village_id, ss.name, ss.phone, ss.fathers_name,
               ss.age, ss.caste, ss."EPIC_ID" AS epic_id, ss.social_media, ss.flag,
               v.name AS village_name,
               COALESCE(a.geojson_name, a.name) AS ac_name,
               d.name AS district_name,
               (SELECT count(*) FROM public."call" c WHERE c.sid = ss.sid) AS call_count,
               lc.last_response_status,
               lc.last_call_feedback,
               lc.last_call_at
        FROM sampark_sutra ss
        LEFT JOIN villages v ON v.village_id = ss.village_id
        LEFT JOIN ac a ON a.ac_no = COALESCE(ss.ac_no, v.ac_no)
        LEFT JOIN districts d ON d.district_code = a.district_code
        LEFT JOIN LATERAL (
            SELECT c.response_status AS last_response_status,
                   c.feedback AS last_call_feedback,
                   c.created_at AS last_call_at
            FROM public."call" c
            WHERE c.sid = ss.sid
            ORDER BY c.created_at DESC, c.cid DESC
            LIMIT 1
        ) lc ON TRUE
        {where_clause}
        ORDER BY ss.name NULLS LAST, ss.sid
        LIMIT {max(1, min(limit, 10000))} OFFSET {max(0, offset)}
    """
    rows = await fetch_all(session, query, *params)
    return [
        {
            "sid": row["sid"],
            "ac_no": row["ac_no"],
            "village_id": row["village_id"],
            "name": row["name"] or "Unnamed contact",
            "phone": row["phone"],
            "fathers_name": row["fathers_name"],
            "age": row["age"],
            "caste": row["caste"],
            "epic_id": row["epic_id"],
            "social_media": row["social_media"],
            "flag": row["flag"],
            "village_name": row["village_name"],
            "ac_name": row["ac_name"],
            "district_name": row["district_name"],
            "call_count": row["call_count"],
            "last_response_status": row["last_response_status"],
            "last_call_feedback": row["last_call_feedback"],
            "last_call_at": row["last_call_at"].isoformat() if row["last_call_at"] else None,
        }
        for row in rows
    ]


@router.post("/sampark-sutras", status_code=201)
async def create_sampark_sutra(
    payload: CreateSamparkSutraIn,
    request: Request,
    caller: dict[str, Any] = Depends(require_caller),
):
    session = get_session(request)
    name = payload.name.strip()
    phone = payload.phone.strip()
    fathers_name = payload.fathers_name.strip() if payload.fathers_name else None
    caste = payload.caste.strip() if payload.caste else None
    epic_id = payload.epic_id.strip() if payload.epic_id else None
    social_media = payload.social_media.strip() if payload.social_media else None
    flag = payload.flag.strip() if payload.flag else None

    try:
        async with session.begin():
            existing = (await session.execute(
                select(SamparkSutra).where(SamparkSutra.phone == phone)
            )).scalar_one_or_none()
            if existing:
                raise HTTPException(status_code=409, detail=f"Phone number already registered to '{existing.name}' (ID #{existing.sid})")
            v_row = (await session.execute(
                select(Villages.village_id, Villages.name.label("village_name"), Ac.name.label("ac_name"), Districts.name.label("district_name"))
                .join(Ac, Ac.ac_no == Villages.ac_no)
                .join(Districts, Districts.district_code == Ac.district_code)
                .where(Villages.village_id == payload.village_id, Villages.ac_no == payload.ac_no)
            )).mappings().one_or_none()
            if v_row is None:
                raise HTTPException(status_code=422, detail="Selected village does not match the chosen Assembly Constituency")
            row = SamparkSutra(name=name, phone=phone, ac_no=payload.ac_no, village_id=payload.village_id,
                fathers_name=fathers_name, age=payload.age, caste=caste, EPIC_ID=epic_id,
                social_media=social_media, flag=flag)
            session.add(row)
            await session.flush()
            contact_dict = {"sid": row.sid, "ac_no": row.ac_no, "village_id": row.village_id,
                "name": row.name, "phone": row.phone, "fathers_name": row.fathers_name,
                "age": row.age, "caste": row.caste, "epic_id": row.EPIC_ID,
                "social_media": row.social_media, "flag": row.flag,
                "village_name": v_row["village_name"], "ac_name": v_row["ac_name"],
                "district_name": v_row["district_name"], "call_count": 0}
            await log_sutra_audit(session, row.sid, "CREATED", caller, name, phone,
                payload.ac_no, payload.village_id, contact_dict)
        return contact_dict
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(status_code=409, detail="Phone number is already registered") from exc
        # Keep contact+audit atomic: non-unique constraint failures become JSON 500
        # after the request transaction has rolled back.
        raise HTTPException(
            status_code=500,
            detail="Contact write failed due to a database constraint",
        ) from exc


@router.delete("/sampark-sutras/{sid}")
async def delete_sampark_sutra(
    sid: int,
    reason: str | None = None,
    request: Request = None,
    caller: dict[str, Any] = Depends(require_caller),
):
    session = get_session(request)
    async with session.begin():
        result = (await session.execute(
            select(
                SamparkSutra,
                Villages.name.label("village_name"),
                func.coalesce(Ac.geojson_name, Ac.name).label("ac_name"),
            )
            .select_from(SamparkSutra)
            .outerjoin(Villages, Villages.village_id == SamparkSutra.village_id)
            .outerjoin(Ac, Ac.ac_no == SamparkSutra.ac_no)
            .where(SamparkSutra.sid == sid)
            .with_for_update(of=SamparkSutra)
        )).one_or_none()
        if result is None:
            raise HTTPException(status_code=404, detail="Sampark Sutra not found")
        row, village_name, ac_name = result
        related_calls = await session.scalar(
            select(func.count()).select_from(Call).where(Call.sid == sid)
        )
        if related_calls:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot delete Sampark Sutra with {related_calls} historical call(s). "
                    "Historical call relationships are preserved; remove or reassign calls first."
                ),
            )
        contact_name, contact_phone = row.name, row.phone
        snapshot = {"sid": row.sid, "name": row.name, "phone": row.phone, "ac_no": row.ac_no,
            "village_id": row.village_id, "fathers_name": row.fathers_name, "age": row.age,
            "caste": row.caste, "epic_id": row.EPIC_ID, "social_media": row.social_media,
            "flag": row.flag, "village_name": village_name, "ac_name": ac_name}
        await log_sutra_audit(session, sid, "DELETED", caller, contact_name, contact_phone,
            row.ac_no, row.village_id, {"snapshot": snapshot, "reason": reason.strip() if reason else None})
        await session.delete(row)

    return {"message": f"Sampark Sutra '{contact_name}' was removed successfully", "sid": sid}


@router.get("/sampark-sutras/audit-logs")
async def list_audit_logs(
    sid: int | None = None,
    action: str | None = None,
    limit: int = 100,
    request: Request = None,
    _: dict[str, Any] = Depends(require_caller_portal),
):
    """Caller workspace and Caller Admin may read the append-only contact audit trail."""
    session = get_session(request)
    bound = max(1, min(limit, 500))
    statement = select(
        SamparkSutraAuditLog.log_id,
        SamparkSutraAuditLog.sid,
        SamparkSutraAuditLog.action,
        SamparkSutraAuditLog.caller_pid,
        SamparkSutraAuditLog.username,
        SamparkSutraAuditLog.contact_name,
        SamparkSutraAuditLog.contact_phone,
        SamparkSutraAuditLog.ac_no,
        SamparkSutraAuditLog.village_id,
        SamparkSutraAuditLog.details,
        SamparkSutraAuditLog.created_at,
        func.to_char(
            func.timezone("Asia/Kolkata", SamparkSutraAuditLog.created_at),
            "DD Mon YYYY, HH24:MI",
        ).label("time_formatted"),
    ).order_by(SamparkSutraAuditLog.created_at.desc(), SamparkSutraAuditLog.log_id.desc())
    if sid is not None:
        statement = statement.where(SamparkSutraAuditLog.sid == sid)
    if action:
        normalized = action.strip().upper()
        if normalized not in {"CREATED", "UPDATED", "DELETED"}:
            raise HTTPException(status_code=422, detail="action must be CREATED, UPDATED, or DELETED")
        statement = statement.where(SamparkSutraAuditLog.action == normalized)
    rows = (await session.execute(statement.limit(bound))).mappings().all()
    return [
        {
            "log_id": row["log_id"],
            "sid": row["sid"],
            "action": row["action"],
            "caller_pid": row["caller_pid"],
            "username": row["username"] or "Unknown",
            "contact_name": row["contact_name"] or "Unnamed contact",
            "contact_phone": row["contact_phone"],
            "ac_no": row["ac_no"],
            "village_id": row["village_id"],
            "details": row["details"],
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "time_formatted": row["time_formatted"],
        }
        for row in rows
    ]



@router.get("/sampark-sutras/{sid}")
async def get_sampark_sutra(sid: int, request: Request, _: dict[str, Any] = Depends(require_caller_portal)):
    session = get_session(request)
    call_count = select(func.count(Call.cid)).where(Call.sid == SamparkSutra.sid).scalar_subquery()
    row = (await session.execute(
        select(SamparkSutra.sid, SamparkSutra.ac_no, SamparkSutra.village_id,
            SamparkSutra.name, SamparkSutra.phone, SamparkSutra.fathers_name,
            SamparkSutra.age, SamparkSutra.caste, SamparkSutra.EPIC_ID.label("epic_id"),
            SamparkSutra.social_media, SamparkSutra.flag, Villages.name.label("village_name"),
            func.coalesce(Ac.geojson_name, Ac.name).label("ac_name"),
            Districts.name.label("district_name"), call_count.label("call_count"))
        .select_from(SamparkSutra)
        .outerjoin(Villages, Villages.village_id == SamparkSutra.village_id)
        .outerjoin(Ac, Ac.ac_no == func.coalesce(SamparkSutra.ac_no, Villages.ac_no))
        .outerjoin(Districts, Districts.district_code == Ac.district_code)
        .where(SamparkSutra.sid == sid)
    )).mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Sampark Sutra contact not found")
    return {
        "sid": row["sid"],
        "ac_no": row["ac_no"],
        "village_id": row["village_id"],
        "name": row["name"] or "Unnamed contact",
        "phone": row["phone"],
        "fathers_name": row["fathers_name"],
        "age": row["age"],
        "caste": row["caste"],
        "epic_id": row["epic_id"],
        "social_media": row["social_media"],
        "flag": row["flag"],
        "village_name": row["village_name"],
        "ac_name": row["ac_name"],
        "district_name": row["district_name"],
        "call_count": row["call_count"],
    }


@router.get("/sampark-sutras/{sid}/calls")
async def get_contact_calls(
    sid: int,
    request: Request,
    _: dict[str, Any] = Depends(require_caller_portal),
):
    session = get_session(request)
    problem_flags = ("true", "1", "yes", "problem", "substantive")
    rows = (await session.execute(
        select(Call.cid, Call.sid, Call.created_at,
            func.to_char(func.timezone("Asia/Kolkata", Call.created_at), "DD Mon YYYY, HH24:MI").label("call_time"),
            Call.summary, Call.category, Call.feedback, Call.response_status, Call.provider,
            func.lower(func.coalesce(Call.flag, "")).in_(problem_flags).label("has_problem"),
            CallCentreUser.username.label("caller_username"))
        .select_from(Call)
        .outerjoin(CallCentreUser, CallCentreUser.pid == Call.caller_pid)
        .where(Call.sid == sid)
        .order_by(Call.created_at.desc(), Call.cid.desc())
    )).mappings().all()
    return [
        {
            "cid": r["cid"],
            "sid": r["sid"],
            "created_at": r["created_at"].isoformat(),
            "call_time": r["call_time"],
            "caller_username": r["caller_username"] or "Caller",
            "summary": r["summary"],
            "category": r["category"],
            "feedback": r["feedback"],
            "response_status": r["response_status"],
            "has_problem": r["has_problem"],
            "provider": r["provider"],
        }
        for r in rows
    ]


@router.patch("/sampark-sutras/{sid}")
async def update_sampark_sutra_endpoint(
    sid: int,
    payload: SamparkSutraUpdate,
    request: Request,
    caller: dict[str, Any] = Depends(require_caller),
):
    session = get_session(request)
    async with session.begin():
        return await update_sutra_record(session, sid, payload, caller=caller)


@router.post("/calls", status_code=201)
async def create_call(
    payload: CallIn, request: Request, caller: dict[str, Any] = Depends(require_caller),
) -> dict[str, Any]:
    session = get_session(request)
    if payload.has_problem and not payload.summary.strip():
        raise HTTPException(status_code=422, detail="Add a short summary for a reported issue")

    response_status = normalize_response_status(payload.response_status)

    updated_sutra = None
    effective_ac_no = payload.ac_no
    effective_village_id = payload.village_id

    call_id = f"caller-{secrets.token_urlsafe(18)}"
    summary = payload.summary.strip()
    if not summary and not payload.has_problem:
        if response_status and not payload.update_sutra:
            summary = f"Response: {response_status}"
        else:
            summary = "Profile verified & missing details updated" if payload.update_sutra else "No issue reported"
    category = payload.category.strip()
    if not category and not payload.has_problem:
        category = "Profile & Information"

    async with session.begin():
        if payload.update_sutra and payload.sutra_data is not None and payload.sutra_data.village_id is not None:
            updated_sutra = await update_sutra_record(session, payload.sid, payload.sutra_data, caller=caller)
            effective_ac_no = updated_sutra["ac_no"]
            effective_village_id = updated_sutra["village_id"]
        elif payload.village_id is not None:
            sutra = (await session.execute(
                select(SamparkSutra.sid, SamparkSutra.ac_no, SamparkSutra.village_id)
                .join(Villages, Villages.village_id == SamparkSutra.village_id)
                .where(SamparkSutra.sid == payload.sid, SamparkSutra.village_id == payload.village_id,
                       Villages.ac_no == payload.ac_no)
            )).one_or_none()
            if sutra is None:
                raise HTTPException(status_code=422, detail="Sampark Sutra does not match the selected village and AC")
        else:
            sutra = (await session.execute(
                select(SamparkSutra.sid, SamparkSutra.ac_no, SamparkSutra.village_id)
                .join(Ac, Ac.ac_no == SamparkSutra.ac_no)
                .where(
                    SamparkSutra.sid == payload.sid,
                    SamparkSutra.village_id.is_(None),
                    SamparkSutra.ac_no == payload.ac_no,
                )
            )).one_or_none()
            if sutra is None:
                raise HTTPException(status_code=422, detail="Sampark Sutra does not match the selected AC")
        if updated_sutra is None and payload.update_sutra and payload.sutra_data is not None:
            updated_sutra = await update_sutra_record(session, payload.sid, payload.sutra_data, caller=caller)
        row = Call(provider="caller-dashboard", provider_call_id=call_id,
            created_at=datetime.now(timezone.utc), summary=summary or None, category=category or "",
            sid=payload.sid, ac_no=effective_ac_no, village_id=effective_village_id,
            caller_pid=caller["pid"], flag="true" if payload.has_problem else "false",
            feedback=payload.feedback.strip(), response_status=response_status)
        session.add(row)
        await session.flush()
        call_result = {"cid": row.cid, "created_at": row.created_at}

    return {
        "report_id": call_result["cid"],
        "call_id": call_id,
        "created_at": call_result["created_at"].isoformat(),
        "caller_pid": caller["pid"],
        "response_status": response_status,
        "updated_sutra": updated_sutra,
    }


async def fetch_filtered_admin_calls(
    session: AsyncSession,
    date_from: date | None = None,
    date_to: date | None = None,
    caller_pid: int | None = None,
    district_code: int | None = None,
    ac_no: int | None = None,
    ac_nos: list[int] | None = None,
    has_problem: bool | None = None,
    response_statuses: list[str] | None = None,
    search: str | None = None,
) -> list[Any]:
    local_created_date = cast(func.timezone("Asia/Kolkata", Call.created_at), Date)
    ac_scope = func.coalesce(Call.ac_no, SamparkSutra.ac_no)
    village_scope = func.coalesce(Call.village_id, SamparkSutra.village_id)
    is_problem = func.lower(func.coalesce(Call.flag, "")).in_(
        ("true", "1", "yes", "problem", "substantive")
    )
    statement = (
        select(
            Call.caller_pid,
            Call.sid,
            CallCentreUser.username,
            local_created_date.label("work_date"),
            Call.cid,
            func.to_char(func.timezone("Asia/Kolkata", Call.created_at), "HH24:MI").label("call_time"),
            func.to_char(
                func.timezone("Asia/Kolkata", Call.created_at), "YYYY-MM-DD HH24:MI:SS"
            ).label("created_at_formatted"),
            Call.created_at,
            Call.summary,
            Call.category,
            Call.feedback,
            Call.response_status,
            Call.provider,
            is_problem.label("has_problem"),
            SamparkSutra.name.label("sampark_sutra_name"),
            SamparkSutra.phone.label("sampark_sutra_phone"),
            village_scope.label("village_id"),
            Villages.name.label("village_name"),
            func.coalesce(Ac.geojson_name, Ac.name).label("assembly_name"),
            ac_scope.label("ac_no"),
            Districts.name.label("district_name"),
            Districts.district_code,
        )
        .select_from(Call)
        .join(CallCentreUser, CallCentreUser.pid == Call.caller_pid)
        .outerjoin(SamparkSutra, SamparkSutra.sid == Call.sid)
        .outerjoin(Villages, Villages.village_id == village_scope)
        .outerjoin(Ac, Ac.ac_no == ac_scope)
        .outerjoin(Districts, Districts.district_code == Ac.district_code)
        .where(Call.caller_pid.is_not(None))
    )
    if date_from is not None:
        statement = statement.where(local_created_date >= date_from)
    if date_to is not None:
        statement = statement.where(local_created_date <= date_to)
    if caller_pid is not None:
        statement = statement.where(Call.caller_pid == caller_pid)
    if district_code is not None:
        statement = statement.where(Districts.district_code == district_code)
    if ac_nos:
        statement = statement.where(ac_scope.in_(ac_nos))
    elif ac_no is not None:
        statement = statement.where(ac_scope == ac_no)
    if has_problem is not None:
        statement = statement.where(is_problem if has_problem else ~is_problem)
    if response_statuses:
        statement = statement.where(Call.response_status.in_(response_statuses))
    if search and search.strip():
        term = f"%{search.strip()}%"
        statement = statement.where(or_(
            CallCentreUser.username.ilike(term),
            SamparkSutra.name.ilike(term),
            SamparkSutra.phone.ilike(term),
            Villages.name.ilike(term),
            Call.summary.ilike(term),
            Call.category.ilike(term),
            Call.feedback.ilike(term),
            Call.response_status.ilike(term),
            Ac.name.ilike(term),
            Ac.geojson_name.ilike(term),
            Districts.name.ilike(term),
            cast(ac_scope, String).ilike(term),
        ))
    statement = statement.order_by(
        local_created_date.desc(),
        CallCentreUser.username,
        Call.created_at.desc(),
        Call.cid.desc(),
    )
    return list((await session.execute(statement)).mappings().all())


def normalize_phone_for_call_check(value: str | None) -> str:
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    # Caller exports use ten-digit Indian numbers; database records may include +91.
    return digits[-10:] if len(digits) >= 10 else digits


@router.post("/admin/verify-dialer-report")
async def verify_dialer_report(
    request: Request,
    filename: str | None = None,
    _: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    """Compare missed/callback database call records with a caller-software CSV."""
    if not filename or not filename.lower().endswith(".csv"):
        raise HTTPException(status_code=422, detail="Upload a .csv caller report")
    content = await request.body()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="CSV is too large (maximum 10 MB)")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = content.decode("cp1252")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=422, detail="CSV text encoding is not supported") from exc

    reader = csv.DictReader(io.StringIO(text))
    required = {"Date Time", "CallerID", "Call Type", "CallStatus"}
    headers = {str(name or "").strip() for name in (reader.fieldnames or [])}
    if not required.issubset(headers):
        missing = ", ".join(sorted(required - headers))
        raise HTTPException(status_code=422, detail=f"CSV is missing required columns: {missing}")

    report_rows: list[dict[str, Any]] = []
    rejected_rows = 0
    for line_number, raw in enumerate(reader, start=2):
        row = {str(k or "").strip(): (v or "").strip() for k, v in raw.items()}
        if not any(row.values()):
            continue
        if row.get("Call Type", "").casefold() != "outgoing":
            continue
        phone = normalize_phone_for_call_check(row.get("CallerID"))
        raw_time = row.get("Date Time", "")
        try:
            # Caller reports use local wall time without a timezone, in Asia/Kolkata.
            dialed_at = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
            if dialed_at.tzinfo is not None:
                ist = timezone(timedelta(hours=5, minutes=30))
                dialed_at = dialed_at.astimezone(ist).replace(tzinfo=None)
        except ValueError:
            rejected_rows += 1
            continue
        if len(phone) != 10:
            rejected_rows += 1
            continue
        report_rows.append({
            "line": line_number,
            "phone": phone,
            "dialed_at": dialed_at,
            "call_status": row.get("CallStatus", "").strip(),
        })
        if len(report_rows) > 100000:
            raise HTTPException(status_code=413, detail="CSV has more than 100,000 outgoing rows")

    if not report_rows:
        raise HTTPException(status_code=422, detail="No valid outgoing call rows found in this CSV")

    phones = sorted({row["phone"] for row in report_rows})
    report_start_day = min(row["dialed_at"].date() for row in report_rows)
    report_end_day = max(row["dialed_at"].date() for row in report_rows)
    min_day = report_start_day - timedelta(days=1)
    max_day = report_end_day + timedelta(days=1)
    records_query = sql_text(
        """SELECT c.cid, c.sid, c.created_at,
                  timezone('Asia/Kolkata', c.created_at) AS local_created_at,
                  c.response_status, c.feedback, ss.phone, ss.name AS contact_name,
                  u.username AS caller_username
           FROM public."call" c
           JOIN public.sampark_sutra ss ON ss.sid = c.sid
           LEFT JOIN public.call_centre_user u ON u.pid = c.caller_pid
           WHERE right(regexp_replace(COALESCE(ss.phone, ''), '\\D', '', 'g'), 10) = ANY(:phones)
             AND timezone('Asia/Kolkata', c.created_at)::date BETWEEN :min_day AND :max_day
           ORDER BY c.created_at, c.cid"""
    ).bindparams(
        bindparam("phones", type_=ARRAY(Text())),
        bindparam("min_day", type_=Date),
        bindparam("max_day", type_=Date),
    )
    records = (
        await get_session(request).execute(
            records_query,
            {"phones": phones, "min_day": min_day, "max_day": max_day},
        )
    ).mappings().all()

    # Group and sort report attempts first so large daily exports avoid a full
    # database-calls x CSV-rows comparison.
    reports_by_phone: dict[str, list[tuple[datetime, int]]] = {}
    for report_index, report in enumerate(report_rows):
        reports_by_phone.setdefault(report["phone"], []).append((report["dialed_at"], report_index))
    for phone_reports in reports_by_phone.values():
        phone_reports.sort()

    # Assign each dialer row to at most one database record (closest timestamp wins).
    candidates: list[tuple[float, int, int]] = []
    for db_index, record in enumerate(records):
        phone = normalize_phone_for_call_check(record["phone"])
        db_time = record["local_created_at"].replace(tzinfo=None)
        phone_reports = reports_by_phone.get(phone, [])
        start = bisect_left(phone_reports, (db_time - timedelta(minutes=30), -1))
        end = bisect_right(phone_reports, (db_time + timedelta(minutes=30), 10**12))
        for dialed_at, report_index in phone_reports[start:end]:
            delta = abs((db_time - dialed_at).total_seconds())
            candidates.append((delta, db_index, report_index))
    candidates.sort()
    db_to_report: dict[int, int] = {}
    used_report_rows: set[int] = set()
    for _, db_index, report_index in candidates:
        if db_index not in db_to_report and report_index not in used_report_rows:
            db_to_report[db_index] = report_index
            used_report_rows.add(report_index)

    checks = []
    counts = {"matched": 0, "consistent": 0, "conflict": 0, "not_connected": 0, "answered": 0, "other_status": 0, "missing": 0}
    report_scope_indexes = [
        db_index
        for db_index, record in enumerate(records)
        if record["response_status"] in {"NOT RECEIVE", "CALL BACK"}
        and (
            report_start_day <= record["local_created_at"].date() <= report_end_day
            or db_index in db_to_report
        )
    ]

    for db_index in report_scope_indexes:
        record = records[db_index]
        report = report_rows[db_to_report[db_index]] if db_index in db_to_report else None
        if report is None:
            result = "no_dialer_match"
            conflict_reason = "No outgoing dialer attempt for this phone within 30 minutes."
            counts["missing"] += 1
        else:
            counts["matched"] += 1
            status = report["call_status"].casefold()
            disconnected = status in {"not connected", "failed", "busy", "no answer", "no answer/reject"}
            answered = status == "answered"
            if disconnected:
                counts["not_connected"] += 1
            elif answered:
                counts["answered"] += 1
            else:
                counts["other_status"] += 1
            expected_not_connected = record["response_status"] == "NOT RECEIVE" and disconnected
            expected_callback = record["response_status"] == "CALL BACK" and answered
            if expected_not_connected or expected_callback:
                result = "consistent"
                counts["consistent"] += 1
            else:
                result = "status_conflict"
                conflict_reason = (
                    f"Database says {record['response_status']}; caller report says {report['call_status'] or 'no status'}."
                )
                counts["conflict"] += 1
        # Keep the result focused on accountability exceptions. Consistent calls
        # are counted above but do not need to be reviewed or exported.
        if result == "consistent":
            continue
        checks.append({
            "call_id": record["cid"],
            "sid": record["sid"],
            "contact_name": record["contact_name"] or "Unknown contact",
            "phone": record["phone"],
            "database_time": record["local_created_at"].strftime("%Y-%m-%d %H:%M:%S"),
            "response_status": record["response_status"],
            "caller": record["caller_username"] or "Unknown caller",
            "result": result,
            "conflict_reason": conflict_reason,
            "csv_line": report["line"] if report else None,
            "csv_time": report["dialed_at"].strftime("%Y-%m-%d %H:%M:%S") if report else None,
            "csv_status": report["call_status"] if report else None,
        })
    checks.sort(key=lambda item: (
        1 if item["result"] == "status_conflict" else 0,
        item["database_time"],
    ), reverse=True)
    return {
        "filename": filename,
        "report_rows": len(report_rows),
        "report_start_date": report_start_day.isoformat(),
        "report_end_date": report_end_day.isoformat(),
        "rejected_rows": rejected_rows,
        "eligible_database_calls": len(report_scope_indexes),
        "counts": counts,
        "checks": checks,
        "matching_window_minutes": 30,
        "checked_statuses": ["NOT RECEIVE", "CALL BACK"],
    }


@router.get("/admin/activity")
async def admin_activity(
    request: Request,
    date_from: date | None = None,
    date_to: date | None = None,
    caller_pid: int | None = None,
    district_code: int | None = None,
    ac_no: int | None = None,
    ac_nos: str | None = None,
    has_problem: bool | None = None,
    response_status: str | None = None,
    search: str | None = None,
    _: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    session = get_session(request)
    caller_portal_assigned = exists(
        select(UserRoleAssignments.assignment_id).where(
            UserRoleAssignments.user_pid == CallCentreUser.pid,
            UserRoleAssignments.portal == "caller",
            UserRoleAssignments.is_active.is_(True),
        )
    )
    callers = (
        await session.execute(
            select(CallCentreUser.pid, CallCentreUser.username)
            .where(caller_portal_assigned)
            .order_by(CallCentreUser.username)
        )
    ).mappings().all()

    parsed_ac_nos = None
    if ac_nos and ac_nos.strip():
        try:
            parsed_ac_nos = [int(x.strip()) for x in ac_nos.split(",") if x.strip().isdigit()]
        except ValueError:
            parsed_ac_nos = None

    parsed_response_statuses = parse_response_status_filter(response_status)

    rows = await fetch_filtered_admin_calls(
        session=session,
        date_from=date_from,
        date_to=date_to,
        caller_pid=caller_pid,
        district_code=district_code,
        ac_no=ac_no,
        ac_nos=parsed_ac_nos,
        has_problem=has_problem,
        response_statuses=parsed_response_statuses or None,
        search=search,
    )

    groups: dict[tuple[int, str, date], dict[str, Any]] = {}
    caller_summary_map: dict[int, dict[str, Any]] = {}
    category_counts: dict[str, dict[str, int]] = {}
    response_counts: dict[str, int] = {status: 0 for status in CALL_RESPONSE_STATUSES}
    assembly_counts: dict[str, int] = {}
    district_counts: dict[str, int] = {}
    all_calls: list[dict[str, Any]] = []

    total_calls = 0
    total_issues = 0

    for caller in callers:
        c_pid = caller["pid"]
        caller_summary_map[c_pid] = {
            "caller_pid": c_pid,
            "username": caller["username"],
            "total_calls": 0,
            "issues_reported": 0,
            "clear_calls": 0,
            "issue_rate_pct": 0.0,
            "districts": set(),
            "assemblies": set(),
            "villages": set(),
            "last_call_time": None,
            "dates_active": set(),
        }

    for row in rows:
        key = (row["caller_pid"], row["username"], row["work_date"])
        group = groups.setdefault(key, {
            "caller_pid": row["caller_pid"],
            "username": row["username"],
            "work_date": row["work_date"].isoformat(),
            "calls_logged": 0,
            "issues_reported": 0,
            "calls": [],
        })
        has_problem = row["has_problem"]
        group["calls_logged"] += 1
        group["issues_reported"] += int(has_problem)
        total_calls += 1
        total_issues += int(has_problem)

        call_item = {
            "report_id": row["cid"],
            "sid": row["sid"],
            "call_time": row["call_time"],
            "created_at_formatted": row["created_at_formatted"],
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "work_date": row["work_date"].isoformat(),
            "caller_pid": row["caller_pid"],
            "caller_username": row["username"],
            "sampark_sutra_name": row["sampark_sutra_name"],
            "sampark_sutra_phone": row["sampark_sutra_phone"],
            "village_id": row["village_id"],
            "village_name": row["village_name"],
            "assembly_name": row["assembly_name"],
            "ac_no": row["ac_no"],
            "district_name": row["district_name"],
            "district_code": row["district_code"],
            "summary": row["summary"],
            "category": row["category"] or "General / Uncategorized",
            "feedback": row["feedback"],
            "response_status": row["response_status"],
            "has_problem": has_problem,
            "provider": row["provider"],
        }
        group["calls"].append(call_item)
        all_calls.append(call_item)
        if row["response_status"] in response_counts:
            response_counts[row["response_status"]] += 1

        c_stat = caller_summary_map.setdefault(row["caller_pid"], {
            "caller_pid": row["caller_pid"],
            "username": row["username"],
            "total_calls": 0,
            "issues_reported": 0,
            "clear_calls": 0,
            "issue_rate_pct": 0.0,
            "districts": set(),
            "assemblies": set(),
            "villages": set(),
            "last_call_time": None,
            "dates_active": set(),
        })
        c_stat["total_calls"] += 1
        if has_problem:
            c_stat["issues_reported"] += 1
        else:
            c_stat["clear_calls"] += 1
        if row["district_name"]:
            c_stat["districts"].add(row["district_name"])
        if row["assembly_name"]:
            c_stat["assemblies"].add(row["assembly_name"])
        if row["village_id"] is not None:
            c_stat["villages"].add(("id", row["village_id"]))
        elif row["village_name"]:
            c_stat["villages"].add(("name", row["village_name"]))
        c_stat["dates_active"].add(row["work_date"].isoformat())
        if c_stat["last_call_time"] is None and row["created_at_formatted"]:
            c_stat["last_call_time"] = row["created_at_formatted"]

        cat_key = row["category"] or "General / Uncategorized"
        cat_rec = category_counts.setdefault(cat_key, {"count": 0, "issues": 0})
        cat_rec["count"] += 1
        if has_problem:
            cat_rec["issues"] += 1

        if row["assembly_name"]:
            assembly_counts[row["assembly_name"]] = assembly_counts.get(row["assembly_name"], 0) + 1
        if row["district_name"]:
            district_counts[row["district_name"]] = district_counts.get(row["district_name"], 0) + 1

    caller_stats = []
    for c_stat in caller_summary_map.values():
        tot = c_stat["total_calls"]
        iss = c_stat["issues_reported"]
        rate = round((iss / tot * 100), 1) if tot > 0 else 0.0
        caller_stats.append({
            "caller_pid": c_stat["caller_pid"],
            "username": c_stat["username"],
            "total_calls": tot,
            "issues_reported": iss,
            "clear_calls": c_stat["clear_calls"],
            "issue_rate_pct": rate,
            "districts": sorted(list(c_stat["districts"])),
            "assemblies": sorted(list(c_stat["assemblies"])),
            "villages_count": len(c_stat["villages"]),
            "last_call_time": c_stat["last_call_time"],
            "days_active": len(c_stat["dates_active"]),
        })
    caller_stats.sort(key=lambda x: (x["total_calls"], x["issues_reported"]), reverse=True)

    sorted_categories = [
        {"category": k, "count": v["count"], "issues": v["issues"]}
        for k, v in sorted(category_counts.items(), key=lambda x: x[1]["count"], reverse=True)
    ]
    sorted_assemblies = [
        {"name": k, "count": v}
        for k, v in sorted(assembly_counts.items(), key=lambda x: x[1], reverse=True)
    ]
    sorted_districts = [
        {"name": k, "count": v}
        for k, v in sorted(district_counts.items(), key=lambda x: x[1], reverse=True)
    ]

    unique_districts = {
        r["district_code"] if r["district_code"] is not None else r["district_name"]
        for r in rows
        if r["district_code"] is not None or r["district_name"]
    }
    unique_assemblies = {
        r["ac_no"] if r["ac_no"] is not None else r["assembly_name"]
        for r in rows
        if r["ac_no"] is not None or r["assembly_name"]
    }
    unique_villages = {
        ("id", r["village_id"]) if r["village_id"] is not None else ("name", r["village_name"])
        for r in rows
        if r["village_id"] is not None or r["village_name"]
    }
    active_callers_count = len({r["caller_pid"] for r in rows})
    overall_issue_rate = round((total_issues / total_calls * 100), 1) if total_calls > 0 else 0.0

    # Cross-district Assembly Comparison stats
    assembly_stats_map: dict[int, dict[str, Any]] = {}
    for call in all_calls:
        ac_num = call.get("ac_no")
        if not ac_num:
            continue
        st = assembly_stats_map.setdefault(ac_num, {
            "ac_no": ac_num,
            "name": call.get("assembly_name") or f"AC #{ac_num}",
            "district_name": call.get("district_name") or "District",
            "district_code": call.get("district_code"),
            "total_calls": 0,
            "issues_reported": 0,
            "clear_calls": 0,
            "issue_rate_pct": 0.0,
            "callers": set(),
            "villages": set(),
        })
        st["total_calls"] += 1
        if call.get("has_problem"):
            st["issues_reported"] += 1
        else:
            st["clear_calls"] += 1
        if call.get("caller_username"):
            st["callers"].add(call["caller_username"])
        if call.get("village_id") is not None:
            st["villages"].add(("id", call["village_id"]))
        elif call.get("village_name"):
            st["villages"].add(("name", call["village_name"]))

    assembly_comparison = []
    for ac_num, st in sorted(assembly_stats_map.items(), key=lambda x: x[1]["total_calls"], reverse=True):
        tot = st["total_calls"]
        iss = st["issues_reported"]
        assembly_comparison.append({
            "ac_no": ac_num,
            "name": st["name"],
            "district_name": st["district_name"],
            "district_code": st["district_code"],
            "total_calls": tot,
            "issues_reported": iss,
            "clear_calls": st["clear_calls"],
            "issue_rate_pct": round(100.0 * iss / tot, 1) if tot > 0 else 0.0,
            "callers": sorted(st["callers"]),
            "villages_count": len(st["villages"]),
        })

    return {
        "callers": [{"pid": row["pid"], "username": row["username"]} for row in callers],
        "summary": {
            "calls_logged": total_calls,
            "issues_reported": total_issues,
            "clear_calls": total_calls - total_issues,
            "issue_rate_pct": overall_issue_rate,
            "active_callers": active_callers_count,
            "total_callers": len(callers),
            "districts_covered": len(unique_districts),
            "assemblies_covered": len(unique_assemblies),
            "villages_covered": len(unique_villages),
            "top_categories": sorted_categories[:12],
            "top_assemblies": sorted_assemblies[:12],
            "top_districts": sorted_districts[:12],
            "response_counts": response_counts,
        },
        "caller_stats": caller_stats,
        "daily_activity": list(groups.values()),
        "all_calls": all_calls,
        "assembly_comparison": assembly_comparison,
    }


@router.get("/admin/export-report")
async def export_admin_report(
    request: Request,
    date_from: date | None = None,
    date_to: date | None = None,
    caller_pid: int | None = None,
    district_code: int | None = None,
    ac_no: int | None = None,
    ac_nos: str | None = None,
    has_problem: bool | None = None,
    response_status: str | None = None,
    search: str | None = None,
    _: dict[str, Any] = Depends(require_admin),
) -> Response:
    session = get_session(request)
    parsed_ac_nos = None
    if ac_nos and ac_nos.strip():
        try:
            parsed_ac_nos = [int(x.strip()) for x in ac_nos.split(",") if x.strip().isdigit()]
        except ValueError:
            parsed_ac_nos = None

    parsed_response_statuses = parse_response_status_filter(response_status)

    rows = await fetch_filtered_admin_calls(
        session=session,
        date_from=date_from,
        date_to=date_to,
        caller_pid=caller_pid,
        district_code=district_code,
        ac_no=ac_no,
        ac_nos=parsed_ac_nos,
        has_problem=has_problem,
        response_statuses=parsed_response_statuses or None,
        search=search,
    )
    output = io.StringIO()
    # Write UTF-8 BOM so Excel opens Hindi/UTF-8 flawlessly
    output.write("\ufeff")
    writer = csv.writer(output, quoting=csv.QUOTE_MINIMAL)
    writer.writerow([
        "Call ID",
        "Work Date",
        "Call Time (IST)",
        "Created At",
        "Caller Username",
        "District",
        "Assembly Constituency",
        "AC No",
        "Village",
        "Sampark Sutra Name",
        "Contact Phone",
        "Call Outcome",
        "Response Status",
        "Category",
        "Call Summary",
        "Feedback / Notes",
    ])
    for row in rows:
        writer.writerow([
            row["cid"],
            row["work_date"].isoformat() if row["work_date"] else "",
            row["call_time"] or "",
            row["created_at_formatted"] or "",
            row["username"] or "",
            row["district_name"] or "",
            row["assembly_name"] or "",
            row["ac_no"] or "",
            row["village_name"] or "",
            row["sampark_sutra_name"] or "",
            row["sampark_sutra_phone"] or "",
            "Issue Reported" if row["has_problem"] else "No Issue / Clear",
            row["response_status"] or "",
            row["category"] or "",
            row["summary"] or "",
            row["feedback"] or "",
        ])
    filename = f"caller_activity_report_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.csv"
    return Response(
        content=output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/admin/users", status_code=201)
async def create_user(
    payload: CreateUserIn,
    request: Request,
    admin_user: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    session = get_session(request)
    username = payload.username.strip().lower()
    salt = secrets.token_bytes(16)
    password_hash = hash_password(payload.password, salt)
    role = payload.role if payload.role in ("caller", "admin") else "caller"
    try:
        async with session.begin():
            duplicate = await session.scalar(select(exists().where(func.lower(CallCentreUser.username) == username)))
            if duplicate:
                raise HTTPException(status_code=409, detail=f"Username '{username}' already exists")
            role_id = await session.scalar(select(AuthRoles.role_id).where(AuthRoles.role_name == role))
            if role_id is None:
                raise HTTPException(status_code=503, detail="Authentication roles are not initialized")
            row = CallCentreUser(
                username=username,
                hashed_password=password_hash,
                salt=salt.hex(),
                role=role,
                must_change_password=True,
            )
            session.add(row)
            await session.flush()
            # Grant only Caller portal scope from Caller Admin (no escalation to Analytics or Root Admin).
            session.add(
                UserRoleAssignments(
                    user_pid=row.pid,
                    role_id=role_id,
                    portal="caller",
                    is_active=True,
                    assigned_by=admin_user.get("username") or "caller_admin",
                )
            )
            result = {"pid": row.pid, "username": row.username, "role": row.role, "portals": ["caller"]}
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        raise HTTPException(status_code=409, detail=f"Username '{username}' already exists") from exc

    return {
        "pid": result["pid"],
        "username": result["username"],
        "role": result["role"],
        "portals": result["portals"],
        "message": f"User '{result['username']}' created successfully as {result['role']}",
    }
