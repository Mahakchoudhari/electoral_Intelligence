"""Persistent Root Admin audit logging for user-management actions."""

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
