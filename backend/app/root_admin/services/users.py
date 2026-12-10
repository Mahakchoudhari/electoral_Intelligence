"""Root Admin user management service operations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from electoral_db.auth import (
    ALLOWED_PORTALS,
    ALLOWED_USER_ROLES,
    authorized_interfaces,
    default_interface_for,
    derive_account_status,
    derive_credential_status,
    generate_temporary_password,
    hash_password_with_new_salt,
    interfaces_from_legacy_portals_and_role,
    legacy_role_for_interfaces,
)
from electoral_db.models import AuthRoles, CallCentreUser, RootAdminAuditLogs, UserRoleAssignments

from .audit import record_user_audit, serialize_audit_entry
from .roles import (
    load_role_catalog,
    normalize_interfaces,
    replace_user_interface_assignments,
)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.isoformat()


def _roles_portals_from_assignments(
    assignment_payloads: list[dict[str, Any]],
) -> tuple[list[str], list[str], dict[str, list[str]]]:
    roles_set: set[str] = set()
    portals_set: set[str] = set()
    portal_roles: dict[str, set[str]] = {}
    for item in assignment_payloads:
        role_name = item["role_name"]
        portal = item["portal"]
        if role_name not in ALLOWED_USER_ROLES or portal not in ALLOWED_PORTALS:
            continue
        roles_set.add(role_name)
        portals_set.add(portal)
        portal_roles.setdefault(portal, set()).add(role_name)
    return (
        sorted(roles_set),
        sorted(portals_set),
        {portal: sorted(roles) for portal, roles in portal_roles.items()},
    )


def serialize_user_from_assignments(
    user: CallCentreUser,
    assignment_payloads: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    assignments = list(assignment_payloads or [])
    roles, portals, portal_roles = _roles_portals_from_assignments(assignments)
    interfaces = authorized_interfaces(portal_roles)
    display_role = legacy_role_for_interfaces(interfaces) if interfaces else (
        "admin" if "admin" in roles else (roles[0] if roles else (user.role or "caller"))
    )
    return {
        "pid": int(user.pid),
        "username": user.username,
        "role": display_role,
        "roles": roles,
        "portals": portals,
        "portal_roles": portal_roles,
        "interfaces": interfaces,
        "default_interface": default_interface_for(interfaces),
        "assignments": assignments,
        "is_active": bool(user.is_active),
        "is_blocked": bool(user.is_blocked),
        "blocked_at": _iso(user.blocked_at),
        "blocked_reason": user.blocked_reason,
        "must_change_password": bool(user.must_change_password),
        "password_changed_at": _iso(user.password_changed_at),
        "last_login_at": _iso(user.last_login_at),
        "token_version": int(user.token_version),
        "created_at": _iso(user.created_at),
        "updated_at": _iso(user.updated_at),
        "credential_status": derive_credential_status(
            hashed_password=user.hashed_password,
            salt=user.salt,
            must_change_password=bool(user.must_change_password),
        ),
        "account_status": derive_account_status(
            is_active=bool(user.is_active),
            is_blocked=bool(user.is_blocked),
        ),
    }


async def _load_assignments_by_pid(
    session: AsyncSession,
    user_pids: list[int],
) -> dict[int, list[dict[str, Any]]]:
    if not user_pids:
        return {}
    rows = (
        await session.execute(
            select(UserRoleAssignments, AuthRoles.role_name)
            .join(AuthRoles, UserRoleAssignments.role_id == AuthRoles.role_id)
            .where(
                UserRoleAssignments.user_pid.in_(user_pids),
                UserRoleAssignments.is_active.is_(True),
            )
            .order_by(UserRoleAssignments.assignment_id)
        )
    ).all()
    by_pid: dict[int, list[dict[str, Any]]] = {pid: [] for pid in user_pids}
    for assignment, role_name in rows:
        by_pid.setdefault(int(assignment.user_pid), []).append(
            {
                "assignment_id": int(assignment.assignment_id),
                "user_pid": int(assignment.user_pid),
                "role_id": int(assignment.role_id),
                "role_name": role_name,
                "portal": assignment.portal,
                "is_active": bool(assignment.is_active),
                "assigned_by": assignment.assigned_by,
                "created_at": _iso(assignment.created_at),
            }
        )
    return by_pid


async def serialize_user(session: AsyncSession, user: CallCentreUser) -> dict[str, Any]:
    by_pid = await _load_assignments_by_pid(session, [int(user.pid)])
    return serialize_user_from_assignments(user, by_pid.get(int(user.pid), []))


def _snapshot_for_audit(user_payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "pid": user_payload["pid"],
        "username": user_payload["username"],
        "role": user_payload["role"],
        "portals": user_payload["portals"],
        "portal_roles": user_payload["portal_roles"],
        "interfaces": user_payload.get("interfaces", []),
        "is_active": user_payload["is_active"],
        "is_blocked": user_payload["is_blocked"],
        "must_change_password": user_payload["must_change_password"],
        "credential_status": user_payload["credential_status"],
        "account_status": user_payload["account_status"],
        "token_version": user_payload["token_version"],
    }


async def get_user_or_none(session: AsyncSession, user_pid: int) -> CallCentreUser | None:
    row = (
        await session.execute(select(CallCentreUser).where(CallCentreUser.pid == user_pid))
    ).scalar_one_or_none()
    if row is None or row.role == "root_admin":
        return None
    return row


MAX_PAGE_SIZE = 100

_SORTABLE_COLUMNS = {
    "pid": CallCentreUser.pid,
    "username": CallCentreUser.username,
    "role": CallCentreUser.role,
    "created_at": CallCentreUser.created_at,
    "updated_at": CallCentreUser.updated_at,
    "last_login_at": CallCentreUser.last_login_at,
    "is_blocked": CallCentreUser.is_blocked,
    "must_change_password": CallCentreUser.must_change_password,
}


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or 50)))
    return page, page_size


def _credential_configured_expr():
    return and_(
        CallCentreUser.salt.is_not(None),
        CallCentreUser.salt != "",
        CallCentreUser.hashed_password.is_not(None),
        CallCentreUser.hashed_password != "",
        func.length(CallCentreUser.hashed_password) >= 8,
    )


def _assignment_exists(*, portal: str | None = None, role_name: str | None = None):
    stmt = (
        select(UserRoleAssignments.assignment_id)
        .join(AuthRoles, UserRoleAssignments.role_id == AuthRoles.role_id)
        .where(
            UserRoleAssignments.user_pid == CallCentreUser.pid,
            UserRoleAssignments.is_active.is_(True),
        )
    )
    if portal:
        stmt = stmt.where(UserRoleAssignments.portal == portal)
    if role_name:
        stmt = stmt.where(AuthRoles.role_name == role_name)
    return exists(stmt)


async def list_users(
    session: AsyncSession,
    *,
    q: str | None = None,
    portal: str | None = "ALL",
    role: str | None = "ALL",
    status: str | None = "ALL",
    credential_status: str | None = "ALL",
    sort: str = "pid",
    sort_dir: str = "desc",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """List users with SQL filters, ORDER BY, LIMIT/OFFSET — no full-table hydrate."""
    page, page_size = _clamp_page(page, page_size)
    stmt = select(CallCentreUser).where(CallCentreUser.role != "root_admin")

    if q:
        needle = q.strip().lower()
        if needle:
            filters = [func.lower(CallCentreUser.username).like(f"%{needle}%")]
            if needle.isdigit():
                filters.append(CallCentreUser.pid == int(needle))
            stmt = stmt.where(or_(*filters))

    if status and status != "ALL":
        if status == "ACTIVE":
            stmt = stmt.where(and_(CallCentreUser.is_active.is_(True), CallCentreUser.is_blocked.is_(False)))
        elif status == "BLOCKED":
            stmt = stmt.where(CallCentreUser.is_blocked.is_(True))
        elif status == "INACTIVE":
            stmt = stmt.where(and_(CallCentreUser.is_active.is_(False), CallCentreUser.is_blocked.is_(False)))
        elif status == "ROTATE":
            stmt = stmt.where(CallCentreUser.must_change_password.is_(True))

    if portal and portal != "ALL":
        stmt = stmt.where(_assignment_exists(portal=portal))
    if role and role != "ALL":
        stmt = stmt.where(_assignment_exists(role_name=role))

    configured = _credential_configured_expr()
    if credential_status and credential_status != "ALL":
        if credential_status == "reset_required":
            stmt = stmt.where(~configured)
        elif credential_status == "temporary_password_issued":
            stmt = stmt.where(and_(configured, CallCentreUser.must_change_password.is_(True)))
        elif credential_status == "configured":
            stmt = stmt.where(and_(configured, CallCentreUser.must_change_password.is_(False)))

    total = int(
        (
            await session.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))
        ).scalar_one()
        or 0
    )

    sort_key = sort if sort in _SORTABLE_COLUMNS else "pid"
    sort_col = _SORTABLE_COLUMNS[sort_key]
    reverse = (sort_dir or "desc").lower() != "asc"
    ordered = stmt.order_by(sort_col.desc() if reverse else sort_col.asc())
    users = (
        await session.execute(ordered.offset((page - 1) * page_size).limit(page_size))
    ).scalars().all()

    assignments_by_pid = await _load_assignments_by_pid(
        session, [int(user.pid) for user in users]
    )
    page_items = [
        serialize_user_from_assignments(user, assignments_by_pid.get(int(user.pid), []))
        for user in users
    ]
    roles = await load_role_catalog(session)
    return {
        "users": page_items,
        "roles": roles,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": max(1, (total + page_size - 1) // page_size) if total else 1,
        },
    }


async def users_summary(session: AsyncSession) -> dict[str, Any]:
    """Aggregate user metrics with SQL COUNTs — never load every user row."""
    non_root = CallCentreUser.role != "root_admin"
    configured = _credential_configured_expr()

    async def _count(*extra) -> int:
        stmt = select(func.count()).select_from(CallCentreUser).where(non_root, *extra)
        return int((await session.execute(stmt)).scalar_one() or 0)

    total = await _count()
    active = await _count(CallCentreUser.is_active.is_(True), CallCentreUser.is_blocked.is_(False))
    blocked = await _count(CallCentreUser.is_blocked.is_(True))
    inactive = await _count(CallCentreUser.is_active.is_(False), CallCentreUser.is_blocked.is_(False))
    must_change = await _count(CallCentreUser.must_change_password.is_(True))
    reset_required = await _count(~configured)

    async def _portal_users(portal: str) -> int:
        stmt = (
            select(func.count(func.distinct(UserRoleAssignments.user_pid)))
            .select_from(UserRoleAssignments)
            .join(CallCentreUser, CallCentreUser.pid == UserRoleAssignments.user_pid)
            .where(
                non_root,
                UserRoleAssignments.is_active.is_(True),
                UserRoleAssignments.portal == portal,
            )
        )
        return int((await session.execute(stmt)).scalar_one() or 0)

    # Interfaces: analytics portal → analytics; caller portal + admin role → caller_admin;
    # caller portal + caller role → caller. Approximate with portal+role assignment counts.
    analytics_portal = await _portal_users("analytics")

    async def _portal_role_users(portal: str, role_name: str) -> int:
        stmt = (
            select(func.count(func.distinct(UserRoleAssignments.user_pid)))
            .select_from(UserRoleAssignments)
            .join(AuthRoles, UserRoleAssignments.role_id == AuthRoles.role_id)
            .join(CallCentreUser, CallCentreUser.pid == UserRoleAssignments.user_pid)
            .where(
                non_root,
                UserRoleAssignments.is_active.is_(True),
                UserRoleAssignments.portal == portal,
                AuthRoles.role_name == role_name,
            )
        )
        return int((await session.execute(stmt)).scalar_one() or 0)

    caller_admin_portal = await _portal_role_users("caller", "admin")
    caller_portal = await _portal_role_users("caller", "caller")

    return {
        "total": total,
        "active": active,
        "blocked": blocked,
        "inactive": inactive,
        "must_change_password": must_change,
        "credential_reset_required": reset_required,
        "analytics_portal": analytics_portal,
        "caller_admin_portal": caller_admin_portal,
        "caller_portal": caller_portal,
    }


async def get_user_detail(session: AsyncSession, user_pid: int) -> dict[str, Any] | None:
    user = await get_user_or_none(session, user_pid)
    if user is None:
        return None
    payload = await serialize_user(session, user)
    activity = await list_user_activity(session, user_pid)
    roles = await load_role_catalog(session)
    return {"user": payload, "roles": roles, "activity": activity}


async def list_user_activity(session: AsyncSession, user_pid: int, *, limit: int = 100) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(RootAdminAuditLogs)
            .where(RootAdminAuditLogs.target_user_pid == user_pid)
            .order_by(RootAdminAuditLogs.created_at.desc(), RootAdminAuditLogs.audit_id.desc())
            .limit(limit)
        )
    ).scalars().all()
    # Reuse audit console serialization so credential-like JSON fields stay redacted.
    return [serialize_audit_entry(row, include_payloads=True) for row in rows]


def _resolve_interfaces(
    *,
    interfaces: list[str] | None,
    portals: list[str] | None,
    preferred_role: str | None,
    fallback: list[str] | None = None,
) -> list[str]:
    if interfaces is not None:
        return normalize_interfaces(interfaces)
    if portals is not None:
        return normalize_interfaces(
            interfaces_from_legacy_portals_and_role(list(portals), preferred_role or "caller")
        )
    return normalize_interfaces(fallback or [])


async def create_user(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    username: str,
    role: str | None = None,
    portals: list[str] | None = None,
    interfaces: list[str] | None = None,
    is_active: bool,
    temporary_password: str | None,
) -> dict[str, Any]:
    cleaned_username = username.strip().lower()
    existing = await session.scalar(
        select(CallCentreUser.pid).where(func.lower(CallCentreUser.username) == cleaned_username)
    )
    if existing is not None:
        raise ValueError(f'Username "{cleaned_username}" already exists.')

    next_interfaces = _resolve_interfaces(
        interfaces=interfaces,
        portals=portals,
        preferred_role=role or "caller",
    )
    if not next_interfaces:
        raise ValueError("At least one interface must be assigned")

    plaintext = temporary_password or generate_temporary_password()
    hashed, salt_hex = hash_password_with_new_salt(plaintext)
    now_dt = datetime.now(timezone.utc)
    display_role = legacy_role_for_interfaces(next_interfaces)
    user = CallCentreUser(
        username=cleaned_username,
        hashed_password=hashed,
        salt=salt_hex,
        role=display_role,
        is_active=is_active,
        is_blocked=False,
        blocked_at=None,
        blocked_reason=None,
        must_change_password=True,
        password_changed_at=None,
        last_login_at=None,
        token_version=1,
        created_at=now_dt,
        updated_at=now_dt,
    )
    session.add(user)
    await session.flush()
    await replace_user_interface_assignments(
        session,
        user_pid=int(user.pid),
        interfaces=next_interfaces,
        assigned_by=str(acting_root_admin["username"]),
    )
    payload = await serialize_user(session, user)
    await record_user_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="USER_CREATE",
        target_user_pid=int(user.pid),
        previous_value=None,
        updated_value=_snapshot_for_audit(payload),
        reason="Created user with temporary credential",
    )
    await session.commit()
    return {"user": payload, "temporary_password": plaintext}


async def update_user(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    user_pid: int,
    username: str | None,
    role: str | None,
    portals: list[str] | None,
    interfaces: list[str] | None = None,
    is_active: bool | None,
) -> dict[str, Any]:
    user = await get_user_or_none(session, user_pid)
    if user is None:
        raise LookupError(f"User pid={user_pid} was not found.")

    before = await serialize_user(session, user)
    next_username = username if username is not None else user.username
    if next_username != user.username:
        duplicate = await session.scalar(
            select(CallCentreUser.pid).where(
                func.lower(CallCentreUser.username) == next_username,
                CallCentreUser.pid != user_pid,
            )
        )
        if duplicate is not None:
            raise ValueError(f'Username "{next_username}" is already in use.')

    preferred = role if role is not None else (
        "admin" if "admin" in before["roles"] else before["role"]
    )
    next_interfaces = _resolve_interfaces(
        interfaces=interfaces,
        portals=portals,
        preferred_role=preferred,
        fallback=before.get("interfaces") or [],
    )
    if not next_interfaces:
        raise ValueError("At least one interface must be assigned")

    now_dt = datetime.now(timezone.utc)
    user.username = next_username
    user.role = legacy_role_for_interfaces(next_interfaces)
    if is_active is not None:
        user.is_active = bool(is_active)
    user.updated_at = now_dt

    await replace_user_interface_assignments(
        session,
        user_pid=user_pid,
        interfaces=next_interfaces,
        assigned_by=str(acting_root_admin["username"]),
    )
    after = await serialize_user(session, user)
    await record_user_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="USER_UPDATE",
        target_user_pid=user_pid,
        previous_value=_snapshot_for_audit(before),
        updated_value=_snapshot_for_audit(after),
    )
    await session.commit()
    return after


async def update_user_roles(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    user_pid: int,
    role: str | None = None,
    portals: list[str] | None = None,
    interfaces: list[str] | None = None,
) -> dict[str, Any]:
    user = await get_user_or_none(session, user_pid)
    if user is None:
        raise LookupError(f"User pid={user_pid} was not found.")

    before = await serialize_user(session, user)
    preferred = role if role is not None else (
        "admin" if "admin" in before["roles"] else before["role"]
    )
    next_interfaces = _resolve_interfaces(
        interfaces=interfaces,
        portals=portals,
        preferred_role=preferred,
        fallback=before.get("interfaces") or [],
    )
    if not next_interfaces:
        raise ValueError("At least one interface must be assigned")

    now_dt = datetime.now(timezone.utc)
    user.role = legacy_role_for_interfaces(next_interfaces)
    user.updated_at = now_dt
    await replace_user_interface_assignments(
        session,
        user_pid=user_pid,
        interfaces=next_interfaces,
        assigned_by=str(acting_root_admin["username"]),
    )
    after = await serialize_user(session, user)
    await record_user_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="PERMISSION_UPDATE",
        target_user_pid=user_pid,
        previous_value={
            "role": before["role"],
            "portals": before["portals"],
            "portal_roles": before["portal_roles"],
            "interfaces": before.get("interfaces", []),
        },
        updated_value={
            "role": after["role"],
            "portals": after["portals"],
            "portal_roles": after["portal_roles"],
            "interfaces": after.get("interfaces", []),
        },
    )
    await session.commit()
    return after


async def reset_user_password(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    user_pid: int,
    temporary_password: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    user = await get_user_or_none(session, user_pid)
    if user is None:
        raise LookupError(f"User pid={user_pid} was not found.")

    before = await serialize_user(session, user)
    plaintext = temporary_password or generate_temporary_password()
    hashed, salt_hex = hash_password_with_new_salt(plaintext)
    now_dt = datetime.now(timezone.utc)
    user.hashed_password = hashed
    user.salt = salt_hex
    user.must_change_password = True
    user.password_changed_at = now_dt
    user.token_version = int(user.token_version) + 1
    user.updated_at = now_dt
    after = await serialize_user(session, user)
    await record_user_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="USER_PASSWORD_RESET",
        target_user_pid=user_pid,
        previous_value={
            "must_change_password": before["must_change_password"],
            "credential_status": before["credential_status"],
            "token_version": before["token_version"],
        },
        updated_value={
            "must_change_password": True,
            "credential_status": after["credential_status"],
            "token_version": after["token_version"],
        },
        reason=reason or "Password reset by Root Admin",
    )
    await session.commit()
    return {"user": after, "temporary_password": plaintext}


async def set_user_blocked(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    user_pid: int,
    block: bool,
    reason: str | None = None,
) -> dict[str, Any]:
    user = await get_user_or_none(session, user_pid)
    if user is None:
        raise LookupError(f"User pid={user_pid} was not found.")

    before = await serialize_user(session, user)
    now_dt = datetime.now(timezone.utc)
    if block:
        user.is_blocked = True
        user.is_active = False
        user.blocked_at = now_dt
        user.blocked_reason = (reason or "").strip() or "Blocked by Root Admin"
    else:
        user.is_blocked = False
        user.is_active = True
        user.blocked_at = None
        user.blocked_reason = None
    user.token_version = int(user.token_version) + 1
    user.updated_at = now_dt
    after = await serialize_user(session, user)
    await record_user_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="USER_BLOCK" if block else "USER_UNBLOCK",
        target_user_pid=user_pid,
        previous_value=_snapshot_for_audit(before),
        updated_value=_snapshot_for_audit(after),
        reason=reason,
    )
    await session.commit()
    return after


async def revoke_sessions(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    user_pid: int,
    reason: str | None = None,
) -> dict[str, Any]:
    user = await get_user_or_none(session, user_pid)
    if user is None:
        raise LookupError(f"User pid={user_pid} was not found.")

    before_tv = int(user.token_version)
    now_dt = datetime.now(timezone.utc)
    user.token_version = before_tv + 1
    user.updated_at = now_dt
    after = await serialize_user(session, user)
    await record_user_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="USER_REVOKE_SESSIONS",
        target_user_pid=user_pid,
        previous_value={"token_version": before_tv},
        updated_value={"token_version": after["token_version"]},
        reason=reason or "Sessions revoked by Root Admin",
    )
    await session.commit()
    return after
