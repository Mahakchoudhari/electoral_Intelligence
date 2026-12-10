"""Shared centralized authentication, JWT, RBAC, and rate limiting helpers."""

from __future__ import annotations

import base64
from collections import deque
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
import secrets
from threading import Lock
import time
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from electoral_db.models import (
    AuthRoles,
    CallCentreUser,
    RootAdmins,
    UserRoleAssignments,
)

PBKDF2_ITERATIONS = 310_000
ALLOWED_PORTALS = frozenset({"analytics", "caller"})
ALLOWED_USER_ROLES = frozenset({"admin", "caller"})
# Independently assignable regular-user interfaces (portal × role pairs).
# Analytics     -> (analytics, admin)
# Caller Admin  -> (caller, admin)
# Caller        -> (caller, caller)
ALLOWED_INTERFACES = frozenset({"analytics", "caller_admin", "caller"})
INTERFACE_ASSIGNMENT_SPECS: dict[str, tuple[str, str]] = {
    "analytics": ("analytics", "admin"),
    "caller_admin": ("caller", "admin"),
    "caller": ("caller", "caller"),
}
REGULAR_TOKEN_ISSUER = "electoral-intelligence-auth"
ROOT_ADMIN_TOKEN_ISSUER = "electoral-intelligence-root-admin"

logger = logging.getLogger("electoral_db.security")


class AuthConfigurationError(RuntimeError):
    """Raised when required authentication secrets or settings are invalid."""


class AuthenticationFailedError(Exception):
    status_code = 401

    def __init__(self, detail: str = "Incorrect username or password") -> None:
        super().__init__(detail)
        self.detail = detail


class AccountBlockedError(Exception):
    status_code = 403

    def __init__(self, detail: str = "Account is inactive or blocked.") -> None:
        super().__init__(detail)
        self.detail = detail


class NoPortalAccessError(Exception):
    status_code = 403

    def __init__(self, detail: str = "No authorized portals assigned to this account.") -> None:
        super().__init__(detail)
        self.detail = detail


class TokenValidationError(Exception):
    status_code = 401

    def __init__(self, detail: str = "Invalid or expired authentication session.") -> None:
        super().__init__(detail)
        self.detail = detail


class InsufficientPermissionError(Exception):
    status_code = 403

    def __init__(self, detail: str = "You do not have permission to access this resource.") -> None:
        super().__init__(detail)
        self.detail = detail


class PasswordChangeRequiredError(Exception):
    status_code = 403

    def __init__(self, detail: str = "Password change required before continuing.") -> None:
        super().__init__(detail)
        self.detail = detail


class RateLimitExceededError(Exception):
    status_code = 429

    def __init__(self, detail: str = "Too many authentication attempts. Please try again later.") -> None:
        super().__init__(detail)
        self.detail = detail


def get_regular_token_ttl_seconds() -> int:
    raw = os.getenv("AUTH_TOKEN_TTL_SECONDS", "43200").strip()
    try:
        ttl = int(raw)
    except ValueError as exc:
        raise AuthConfigurationError("AUTH_TOKEN_TTL_SECONDS must be an integer") from exc
    return max(300, ttl)


def get_root_admin_token_ttl_seconds() -> int:
    raw = os.getenv("ROOT_ADMIN_TOKEN_TTL_SECONDS", "14400").strip()
    try:
        ttl = int(raw)
    except ValueError as exc:
        raise AuthConfigurationError("ROOT_ADMIN_TOKEN_TTL_SECONDS must be an integer") from exc
    return max(300, ttl)


def get_auth_jwt_secret() -> str:
    secret = os.getenv("AUTH_JWT_SECRET", "").strip()
    if len(secret) < 32:
        raise AuthConfigurationError(
            "AUTH_JWT_SECRET environment variable must be set to at least 32 characters."
        )
    return secret


def get_root_admin_jwt_secret() -> str:
    secret = os.getenv("ROOT_ADMIN_JWT_SECRET", "").strip()
    if len(secret) < 32:
        raise AuthConfigurationError(
            "ROOT_ADMIN_JWT_SECRET environment variable must be set to at least 32 characters."
        )
    regular_secret = os.getenv("AUTH_JWT_SECRET", "").strip()
    if regular_secret and hmac.compare_digest(secret, regular_secret):
        raise AuthConfigurationError(
            "ROOT_ADMIN_JWT_SECRET must be distinct from AUTH_JWT_SECRET."
        )
    return secret


def generate_salt_hex(num_bytes: int = 16) -> str:
    return secrets.token_bytes(num_bytes).hex()


def hash_password(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    ).hex()


def hash_password_with_new_salt(password: str) -> tuple[str, str]:
    salt_bytes = secrets.token_bytes(16)
    return hash_password(password, salt_bytes), salt_bytes.hex()


def verify_password(password: str, expected_hash: str | None, salt_hex: str | None) -> bool:
    if not password or not expected_hash or not salt_hex:
        return False
    try:
        salt = bytes.fromhex(salt_hex)
    except (TypeError, ValueError):
        return False
    provided_hash = hash_password(password, salt)
    return hmac.compare_digest(provided_hash, expected_hash)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def encode_jwt_hs256(payload: dict[str, Any], secret: str) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(signature)}"


def decode_jwt_hs256(
    token: str,
    secret: str,
    *,
    expected_issuer: str | None = None,
    expected_actor_type: str | None = None,
) -> dict[str, Any]:
    if not token or token.count(".") != 2:
        raise TokenValidationError("Invalid authentication token")
    header_b64, payload_b64, sig_b64 = token.split(".", 2)
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        provided_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise TokenValidationError("Malformed authentication token") from exc

    if not isinstance(header, dict) or header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise TokenValidationError("Unsupported authentication token header")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise TokenValidationError("Invalid authentication token signature")

    if not isinstance(payload, dict):
        raise TokenValidationError("Malformed authentication token claims")

    now = int(time.time())
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or now >= int(exp):
        raise TokenValidationError("Authentication session expired")

    if expected_issuer and payload.get("iss") != expected_issuer:
        raise TokenValidationError("Invalid authentication token issuer")

    if expected_actor_type and payload.get("actor_type") != expected_actor_type:
        raise TokenValidationError("Invalid authentication token actor scope")

    return payload


def extract_bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise TokenValidationError("Missing or invalid Bearer token")
    token = authorization[len("Bearer "):].strip()
    if not token:
        raise TokenValidationError("Missing Bearer token")
    return token


def sanitize_username_for_log(username: str | None) -> str:
    if not username:
        return "<empty>"
    cleaned = "".join(ch for ch in username.strip() if ch.isprintable() and ch not in "\r\n\t")
    return cleaned[:64] or "<empty>"


def log_security_event(
    event: str,
    *,
    actor_type: str,
    username: str | None = None,
    outcome: str,
    client_ip: str | None = None,
    reason: str | None = None,
) -> None:
    logger.info(
        "security_event=%s actor_type=%s outcome=%s username=%s client_ip=%s reason=%s",
        event,
        actor_type,
        outcome,
        sanitize_username_for_log(username),
        client_ip or "unknown",
        reason or "-",
    )


class LoginRateLimiter:
    """In-process sliding-window rate limiter keyed by (scope, ip, username)."""

    def __init__(
        self,
        *,
        window_seconds: int = 300,
        max_attempts_per_user_ip: int = 10,
        max_attempts_per_ip: int = 30,
    ) -> None:
        self.window_seconds = window_seconds
        self.max_attempts_per_user_ip = max_attempts_per_user_ip
        self.max_attempts_per_ip = max_attempts_per_ip
        self._buckets: dict[str, deque[float]] = {}
        self._lock = Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = deque()
            self._buckets[key] = bucket
        cutoff = now - self.window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        return bucket

    def check_allowed(self, scope: str, client_ip: str, username: str) -> None:
        now = time.monotonic()
        ip_key = f"{scope}:ip:{client_ip or 'unknown'}"
        user_key = f"{scope}:user:{client_ip or 'unknown'}:{username.strip().lower()}"
        with self._lock:
            if len(self._prune(ip_key, now)) >= self.max_attempts_per_ip:
                raise RateLimitExceededError()
            if len(self._prune(user_key, now)) >= self.max_attempts_per_user_ip:
                raise RateLimitExceededError()

    def record_failure(self, scope: str, client_ip: str, username: str) -> None:
        now = time.monotonic()
        ip_key = f"{scope}:ip:{client_ip or 'unknown'}"
        user_key = f"{scope}:user:{client_ip or 'unknown'}:{username.strip().lower()}"
        with self._lock:
            self._prune(ip_key, now).append(now)
            self._prune(user_key, now).append(now)

    def reset_user(self, scope: str, client_ip: str, username: str) -> None:
        user_key = f"{scope}:user:{client_ip or 'unknown'}:{username.strip().lower()}"
        with self._lock:
            self._buckets.pop(user_key, None)


def authorized_interfaces(portal_roles: dict[str, list[str]] | None) -> list[str]:
    """Derive independently assignable interfaces from portal_roles.

    Caller Admin (caller/admin) does NOT imply Caller workspace (caller/caller).
    Analytics (analytics/admin) does NOT imply Caller Admin.
    """
    portal_roles = portal_roles or {}
    analytics_roles = set(portal_roles.get("analytics") or [])
    caller_roles = set(portal_roles.get("caller") or [])
    interfaces: list[str] = []
    if "admin" in analytics_roles:
        interfaces.append("analytics")
    if "admin" in caller_roles:
        interfaces.append("caller_admin")
    if "caller" in caller_roles:
        interfaces.append("caller")
    return interfaces


def has_interface(portal_roles: dict[str, list[str]] | None, interface: str) -> bool:
    return interface in authorized_interfaces(portal_roles)


def default_interface_for(interfaces: list[str]) -> str | None:
    for key in ("analytics", "caller_admin", "caller"):
        if key in interfaces:
            return key
    return None


def default_portal_for(portals: list[str] | None = None, *, interfaces: list[str] | None = None) -> str | None:
    """Backward-compatible default portal; prefers interface-aware ordering when provided."""
    if interfaces is not None:
        chosen = default_interface_for(interfaces)
        if chosen == "analytics":
            return "analytics"
        if chosen in {"caller_admin", "caller"}:
            return "caller"
        return None
    portals = portals or []
    if "analytics" in portals:
        return "analytics"
    if "caller" in portals:
        return "caller"
    return None


def legacy_role_for_interfaces(interfaces: list[str]) -> str:
    """Populate call_centre_user.role from interface set (non-root only)."""
    if "analytics" in interfaces or "caller_admin" in interfaces:
        return "admin"
    if "caller" in interfaces:
        return "caller"
    return "caller"


def interfaces_from_legacy_portals_and_role(portals: list[str], preferred_role: str) -> list[str]:
    """Map legacy portals+preferred_role payloads onto independent interfaces.

    Does not invent Caller workspace access for Caller Admin (admin on caller portal).
    """
    interfaces: list[str] = []
    if "analytics" in portals:
        interfaces.append("analytics")
    if "caller" in portals:
        if preferred_role == "admin":
            interfaces.append("caller_admin")
        else:
            interfaces.append("caller")
    return interfaces


async def fetch_user_roles_and_portals(
    session: AsyncSession,
    user_pid: int,
) -> tuple[list[str], list[str], dict[str, list[str]]]:
    rows = (
        await session.execute(
            select(AuthRoles.role_name, UserRoleAssignments.portal)
            .join(AuthRoles, UserRoleAssignments.role_id == AuthRoles.role_id)
            .where(
                UserRoleAssignments.user_pid == user_pid,
                UserRoleAssignments.is_active.is_(True),
            )
        )
    ).all()

    roles_set: set[str] = set()
    portals_set: set[str] = set()
    portal_roles: dict[str, set[str]] = {}

    for role_name, portal in rows:
        if role_name not in ALLOWED_USER_ROLES or portal not in ALLOWED_PORTALS:
            continue
        roles_set.add(role_name)
        portals_set.add(portal)
        portal_roles.setdefault(portal, set()).add(role_name)

    return (
        sorted(roles_set),
        sorted(portals_set),
        {portal: sorted(r) for portal, r in portal_roles.items()},
    )


def _derive_display_role(roles: list[str], legacy_role: str | None) -> str:
    if "admin" in roles and (legacy_role == "admin" or "caller" not in roles):
        return "admin"
    if legacy_role and legacy_role in roles:
        return legacy_role
    return roles[0] if roles else ""


async def authenticate_regular_user(
    session: AsyncSession,
    username: str,
    password: str,
) -> dict[str, Any]:
    cleaned_username = username.strip().lower()
    if not cleaned_username or not password:
        raise AuthenticationFailedError()

    row = (
        await session.execute(
            select(CallCentreUser).where(
                func.lower(CallCentreUser.username) == cleaned_username
            )
        )
    ).scalar_one_or_none()

    if row is None or not verify_password(password, row.hashed_password, row.salt):
        raise AuthenticationFailedError()

    if row.role == "root_admin":
        raise AuthenticationFailedError()

    if not row.is_active or row.is_blocked:
        raise AccountBlockedError("Account is inactive or blocked. Contact an administrator.")

    roles, portals, portal_roles = await fetch_user_roles_and_portals(session, int(row.pid))
    interfaces = authorized_interfaces(portal_roles)
    if not interfaces:
        raise NoPortalAccessError()

    now_dt = datetime.now(timezone.utc)
    await session.execute(
        update(CallCentreUser)
        .where(CallCentreUser.pid == row.pid)
        .values(last_login_at=now_dt, updated_at=now_dt)
    )
    await session.commit()

    ttl = get_regular_token_ttl_seconds()
    now_ts = int(time.time())
    payload = {
        "iss": REGULAR_TOKEN_ISSUER,
        "actor_type": "user",
        "sub": str(row.pid),
        "username": row.username,
        "roles": roles,
        "portals": portals,
        "tv": int(row.token_version),
        "iat": now_ts,
        "exp": now_ts + ttl,
        "jti": secrets.token_hex(12),
    }
    token = encode_jwt_hs256(payload, get_auth_jwt_secret())
    return {
        "access_token": token,
        "token_type": "bearer",
        "actor_type": "user",
        "pid": int(row.pid),
        "username": row.username,
        "role": _derive_display_role(roles, row.role),
        "roles": roles,
        "portals": portals,
        "portal_roles": portal_roles,
        "interfaces": interfaces,
        "default_interface": default_interface_for(interfaces),
        "default_portal": default_portal_for(portals, interfaces=interfaces),
        "must_change_password": bool(row.must_change_password),
        "expires_in": ttl,
    }


async def authenticate_root_admin(
    session: AsyncSession,
    username: str,
    password: str,
) -> dict[str, Any]:
    cleaned_username = username.strip().lower()
    if not cleaned_username or not password:
        raise AuthenticationFailedError()

    row = (
        await session.execute(
            select(RootAdmins).where(
                func.lower(RootAdmins.username) == cleaned_username
            )
        )
    ).scalar_one_or_none()

    if row is None or not verify_password(password, row.hashed_password, row.salt):
        raise AuthenticationFailedError()

    if not row.is_active or row.is_blocked:
        raise AccountBlockedError("Root Admin account is inactive or blocked.")

    now_dt = datetime.now(timezone.utc)
    await session.execute(
        update(RootAdmins)
        .where(RootAdmins.root_admin_id == row.root_admin_id)
        .values(last_login_at=now_dt, updated_at=now_dt)
    )
    await session.commit()

    ttl = get_root_admin_token_ttl_seconds()
    now_ts = int(time.time())
    payload = {
        "iss": ROOT_ADMIN_TOKEN_ISSUER,
        "actor_type": "root_admin",
        "sub": str(row.root_admin_id),
        "username": row.username,
        "roles": ["root_admin"],
        "portals": ["root-admin"],
        "tv": int(row.token_version),
        "iat": now_ts,
        "exp": now_ts + ttl,
        "jti": secrets.token_hex(12),
    }
    token = encode_jwt_hs256(payload, get_root_admin_jwt_secret())
    return {
        "access_token": token,
        "token_type": "bearer",
        "actor_type": "root_admin",
        "root_admin_id": int(row.root_admin_id),
        "username": row.username,
        "role": "root_admin",
        "roles": ["root_admin"],
        "portals": ["root-admin"],
        "default_portal": "root-admin",
        "must_change_password": bool(row.must_change_password),
        "expires_in": ttl,
    }


async def verify_regular_user_token(
    session: AsyncSession,
    token: str,
) -> dict[str, Any]:
    claims = decode_jwt_hs256(
        token,
        get_auth_jwt_secret(),
        expected_issuer=REGULAR_TOKEN_ISSUER,
        expected_actor_type="user",
    )
    try:
        user_pid = int(claims["sub"])
        token_version = int(claims["tv"])
    except (KeyError, TypeError, ValueError) as exc:
        raise TokenValidationError("Invalid authentication session subject") from exc

    row = (
        await session.execute(
            select(CallCentreUser).where(CallCentreUser.pid == user_pid)
        )
    ).scalar_one_or_none()
    if row is None or row.role == "root_admin":
        raise TokenValidationError("Invalid or expired authentication session")

    if not row.is_active or row.is_blocked:
        raise AccountBlockedError("Account is inactive or blocked.")

    if int(row.token_version) != token_version:
        raise TokenValidationError("Authentication session has been invalidated")

    roles, portals, portal_roles = await fetch_user_roles_and_portals(session, int(row.pid))
    interfaces = authorized_interfaces(portal_roles)
    if not interfaces:
        raise NoPortalAccessError()

    return {
        "actor_type": "user",
        "pid": int(row.pid),
        "username": row.username,
        "role": _derive_display_role(roles, row.role),
        "roles": roles,
        "portals": portals,
        "portal_roles": portal_roles,
        "interfaces": interfaces,
        "default_interface": default_interface_for(interfaces),
        "default_portal": default_portal_for(portals, interfaces=interfaces),
        "must_change_password": bool(row.must_change_password),
    }


async def verify_root_admin_token(
    session: AsyncSession,
    token: str,
) -> dict[str, Any]:
    claims = decode_jwt_hs256(
        token,
        get_root_admin_jwt_secret(),
        expected_issuer=ROOT_ADMIN_TOKEN_ISSUER,
        expected_actor_type="root_admin",
    )
    try:
        root_admin_id = int(claims["sub"])
        token_version = int(claims["tv"])
    except (KeyError, TypeError, ValueError) as exc:
        raise TokenValidationError("Invalid Root Admin session subject") from exc

    row = (
        await session.execute(
            select(RootAdmins).where(RootAdmins.root_admin_id == root_admin_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise TokenValidationError("Invalid or expired Root Admin session")

    if not row.is_active or row.is_blocked:
        raise AccountBlockedError("Root Admin account is inactive or blocked.")

    if int(row.token_version) != token_version:
        raise TokenValidationError("Root Admin session has been invalidated")

    return {
        "actor_type": "root_admin",
        "root_admin_id": int(row.root_admin_id),
        "username": row.username,
        "role": "root_admin",
        "roles": ["root_admin"],
        "portals": ["root-admin"],
        "default_portal": "root-admin",
        "must_change_password": bool(row.must_change_password),
    }


async def revoke_user_sessions(session: AsyncSession, user_pid: int) -> None:
    now_dt = datetime.now(timezone.utc)
    await session.execute(
        update(CallCentreUser)
        .where(CallCentreUser.pid == user_pid)
        .values(token_version=CallCentreUser.token_version + 1, updated_at=now_dt)
    )
    await session.commit()


async def revoke_root_admin_sessions(session: AsyncSession, root_admin_id: int) -> None:
    now_dt = datetime.now(timezone.utc)
    await session.execute(
        update(RootAdmins)
        .where(RootAdmins.root_admin_id == root_admin_id)
        .values(token_version=RootAdmins.token_version + 1, updated_at=now_dt)
    )
    await session.commit()


def is_credential_configured(hashed_password: str | None, salt: str | None) -> bool:
    return bool(salt) and bool(hashed_password) and len(str(hashed_password)) >= 8


def derive_credential_status(*, hashed_password: str | None, salt: str | None, must_change_password: bool) -> str:
    if not is_credential_configured(hashed_password, salt):
        return "reset_required"
    if must_change_password:
        return "temporary_password_issued"
    return "configured"


def derive_account_status(*, is_active: bool, is_blocked: bool) -> str:
    if is_blocked:
        return "blocked"
    if not is_active:
        return "inactive"
    return "active"


def generate_temporary_password(length: int = 12) -> str:
    """Generate a one-time password that is never logged or persisted in plaintext."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"
    body = "".join(secrets.choice(alphabet) for _ in range(max(8, length)))
    return f"Tmp#{body}"


def assert_password_change_not_required(user: dict[str, Any]) -> None:
    if user.get("must_change_password"):
        raise PasswordChangeRequiredError()


async def change_regular_user_password(
    session: AsyncSession,
    *,
    user_pid: int,
    current_password: str,
    new_password: str,
) -> dict[str, Any]:
    """Validate current password, set a new credential, and issue a fresh session token."""
    if not current_password or not new_password:
        raise AuthenticationFailedError("Current and new passwords are required.")
    if len(new_password) < 8:
        raise AuthenticationFailedError("New password must be at least 8 characters.")
    if current_password == new_password:
        raise AuthenticationFailedError("New password must differ from the current password.")

    row = (
        await session.execute(select(CallCentreUser).where(CallCentreUser.pid == user_pid))
    ).scalar_one_or_none()
    if row is None or row.role == "root_admin":
        raise AuthenticationFailedError()
    if not row.is_active or row.is_blocked:
        raise AccountBlockedError("Account is inactive or blocked.")
    if not verify_password(current_password, row.hashed_password, row.salt):
        raise AuthenticationFailedError("Current password is incorrect.")

    hashed, salt_hex = hash_password_with_new_salt(new_password)
    now_dt = datetime.now(timezone.utc)
    new_token_version = int(row.token_version) + 1
    await session.execute(
        update(CallCentreUser)
        .where(CallCentreUser.pid == user_pid)
        .values(
            hashed_password=hashed,
            salt=salt_hex,
            must_change_password=False,
            password_changed_at=now_dt,
            token_version=new_token_version,
            updated_at=now_dt,
            last_login_at=now_dt,
        )
    )
    await session.commit()

    roles, portals, portal_roles = await fetch_user_roles_and_portals(session, user_pid)
    interfaces = authorized_interfaces(portal_roles)
    if not interfaces:
        raise NoPortalAccessError()

    ttl = get_regular_token_ttl_seconds()
    now_ts = int(time.time())
    payload = {
        "iss": REGULAR_TOKEN_ISSUER,
        "actor_type": "user",
        "sub": str(user_pid),
        "username": row.username,
        "roles": roles,
        "portals": portals,
        "tv": new_token_version,
        "iat": now_ts,
        "exp": now_ts + ttl,
        "jti": secrets.token_hex(12),
    }
    token = encode_jwt_hs256(payload, get_auth_jwt_secret())
    return {
        "access_token": token,
        "token_type": "bearer",
        "actor_type": "user",
        "pid": int(user_pid),
        "username": row.username,
        "role": _derive_display_role(roles, row.role),
        "roles": roles,
        "portals": portals,
        "portal_roles": portal_roles,
        "interfaces": interfaces,
        "default_interface": default_interface_for(interfaces),
        "default_portal": default_portal_for(portals, interfaces=interfaces),
        "must_change_password": False,
        "expires_in": ttl,
    }


async def change_root_admin_password(
    session: AsyncSession,
    *,
    root_admin_id: int,
    current_password: str,
    new_password: str,
) -> dict[str, Any]:
    """Validate current Root Admin password, rotate credential, and issue a fresh token."""
    if not current_password or not new_password:
        raise AuthenticationFailedError("Current and new passwords are required.")
    if len(new_password) < 8:
        raise AuthenticationFailedError("New password must be at least 8 characters.")
    if current_password == new_password:
        raise AuthenticationFailedError("New password must differ from the current password.")

    row = (
        await session.execute(
            select(RootAdmins).where(RootAdmins.root_admin_id == root_admin_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise AuthenticationFailedError()
    if not row.is_active or row.is_blocked:
        raise AccountBlockedError("Root Admin account is inactive or blocked.")
    if not verify_password(current_password, row.hashed_password, row.salt):
        raise AuthenticationFailedError("Current password is incorrect.")

    hashed, salt_hex = hash_password_with_new_salt(new_password)
    now_dt = datetime.now(timezone.utc)
    new_token_version = int(row.token_version) + 1
    await session.execute(
        update(RootAdmins)
        .where(RootAdmins.root_admin_id == root_admin_id)
        .values(
            hashed_password=hashed,
            salt=salt_hex,
            must_change_password=False,
            password_changed_at=now_dt,
            token_version=new_token_version,
            updated_at=now_dt,
            last_login_at=now_dt,
        )
    )
    await session.commit()

    ttl = get_root_admin_token_ttl_seconds()
    now_ts = int(time.time())
    payload = {
        "iss": ROOT_ADMIN_TOKEN_ISSUER,
        "actor_type": "root_admin",
        "sub": str(root_admin_id),
        "username": row.username,
        "roles": ["root_admin"],
        "portals": ["root-admin"],
        "tv": new_token_version,
        "iat": now_ts,
        "exp": now_ts + ttl,
        "jti": secrets.token_hex(12),
    }
    token = encode_jwt_hs256(payload, get_root_admin_jwt_secret())
    return {
        "access_token": token,
        "token_type": "bearer",
        "actor_type": "root_admin",
        "root_admin_id": int(root_admin_id),
        "username": row.username,
        "role": "root_admin",
        "roles": ["root_admin"],
        "portals": ["root-admin"],
        "default_portal": "root-admin",
        "must_change_password": False,
        "expires_in": ttl,
    }
