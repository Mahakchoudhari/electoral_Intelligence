"""Persistent Root Admin audit logging for user-management and geography actions.

Phase 1 inventory (P0):
- Reuse existing `root_admin_audit_logs` — no schema/Alembic changes.
- User actions keep `target_user_pid` set.
- Geography / GIS / entity actions use `target_user_pid=NULL` and put
  `entity_type` / `entity_id` inside previous_value / updated_value JSON.
- Do not duplicate user/role models; reuse services/users.py + services/roles.py.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from electoral_db.models import RootAdminAuditLogs


async def record_user_audit(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    action: str,
    target_user_pid: int | None,
    previous_value: dict[str, Any] | None = None,
    updated_value: dict[str, Any] | None = None,
    reason: str | None = None,
    outcome: str = "SUCCESS",
) -> RootAdminAuditLogs:
    entry = RootAdminAuditLogs(
        acting_root_admin_id=int(acting_root_admin["root_admin_id"]),
        acting_username=str(acting_root_admin["username"]),
        target_user_pid=target_user_pid,
        action=action,
        outcome=outcome,
        previous_value=previous_value,
        updated_value=updated_value,
        reason=reason,
    )
    session.add(entry)
    await session.flush()
    return entry


async def record_admin_audit(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    action: str,
    entity_type: str | None = None,
    entity_id: Any | None = None,
    previous_value: dict[str, Any] | None = None,
    updated_value: dict[str, Any] | None = None,
    reason: str | None = None,
    outcome: str = "SUCCESS",
    target_user_pid: int | None = None,
) -> RootAdminAuditLogs:
    """Record an audit row for user or non-user (geography/GIS) admin actions.

    Non-user entity metadata is folded into the JSON columns so we avoid schema
    changes while still exposing entity_type / entity_id to the dashboard feed.
    """
    prev = dict(previous_value or {})
    nxt = dict(updated_value or {})
    if entity_type is not None:
        prev.setdefault("entity_type", entity_type)
        nxt.setdefault("entity_type", entity_type)
    if entity_id is not None:
        prev.setdefault("entity_id", entity_id)
        nxt.setdefault("entity_id", entity_id)

    return await record_user_audit(
        session,
        acting_root_admin=acting_root_admin,
        action=action,
        target_user_pid=target_user_pid,
        previous_value=prev or None,
        updated_value=nxt or None,
        reason=reason,
        outcome=outcome,
    )
