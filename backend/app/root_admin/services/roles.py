"""Role and portal helpers for Root Admin user management."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from electoral_db.auth import (
    ALLOWED_INTERFACES,
    ALLOWED_PORTALS,
    ALLOWED_USER_ROLES,
    INTERFACE_ASSIGNMENT_SPECS,
    interfaces_from_legacy_portals_and_role,
    legacy_role_for_interfaces,
)
from electoral_db.models import AuthRoles, UserRoleAssignments


async def load_role_catalog(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (await session.execute(select(AuthRoles).order_by(AuthRoles.role_id))).scalars().all()
    return [
        {
            "role_id": int(row.role_id),
            "role_name": row.role_name,
            "default_portal": row.default_portal,
            "description": row.description,
            "is_system": bool(row.is_system),
            "portals": sorted(ALLOWED_PORTALS),
        }
        for row in rows
        if row.role_name in ALLOWED_USER_ROLES
    ]


def normalize_interfaces(interfaces: list[str] | None) -> list[str]:
    unique: list[str] = []
    for key in ("analytics", "caller_admin", "caller"):
        if interfaces and key in interfaces and key not in unique:
            unique.append(key)
    return unique


def role_for_portal(portal: str, preferred_role: str) -> str:
    """Legacy mapper kept for compatibility with older callers."""
    if portal == "analytics":
        return "admin"
    if preferred_role == "admin":
        return "admin"
    return "caller"


async def replace_user_interface_assignments(
    session: AsyncSession,
    *,
    user_pid: int,
    interfaces: list[str],
    assigned_by: str,
) -> list[UserRoleAssignments]:
    """Replace RBAC rows using independent interface keys (no inheritance)."""
    normalized = normalize_interfaces(interfaces)
    if not normalized:
        raise ValueError("At least one interface must be assigned")
    unknown = set(normalized) - ALLOWED_INTERFACES
    if unknown:
        raise ValueError(f"Unsupported interfaces: {sorted(unknown)}")

    role_rows = (
        await session.execute(select(AuthRoles).where(AuthRoles.role_name.in_(tuple(ALLOWED_USER_ROLES))))
    ).scalars().all()
    role_ids = {row.role_name: int(row.role_id) for row in role_rows}
    if set(ALLOWED_USER_ROLES) - set(role_ids):
        raise RuntimeError("Authentication roles are not initialized")

    existing = (
        await session.execute(
            select(UserRoleAssignments).where(UserRoleAssignments.user_pid == user_pid)
        )
    ).scalars().all()
    for assignment in existing:
        await session.delete(assignment)
    await session.flush()

    created: list[UserRoleAssignments] = []
    seen_pairs: set[tuple[str, str]] = set()
    for interface in normalized:
        portal, role_name = INTERFACE_ASSIGNMENT_SPECS[interface]
        pair = (portal, role_name)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        assignment = UserRoleAssignments(
            user_pid=user_pid,
            role_id=role_ids[role_name],
            portal=portal,
            is_active=True,
            assigned_by=assigned_by,
        )
        session.add(assignment)
        created.append(assignment)
    await session.flush()
    return created


async def replace_user_portal_assignments(
    session: AsyncSession,
    *,
    user_pid: int,
    portals: list[str],
    preferred_role: str,
    assigned_by: str,
) -> list[UserRoleAssignments]:
    """Legacy portals+role writer — maps onto independent interfaces without inventing workspace access."""
    interfaces = interfaces_from_legacy_portals_and_role(list(portals or []), preferred_role)
    return await replace_user_interface_assignments(
        session,
        user_pid=user_pid,
        interfaces=interfaces,
        assigned_by=assigned_by,
    )


__all__ = [
    "load_role_catalog",
    "normalize_interfaces",
    "role_for_portal",
    "replace_user_interface_assignments",
    "replace_user_portal_assignments",
    "legacy_role_for_interfaces",
]
