"""Persistent Root Admin audit logging and read-only audit console.

- Reuse existing `root_admin_audit_logs` (legacy_20261210_05 entity columns).
- User actions keep `target_user_pid` set.
- Entity actions also populate typed `entity_type` / `entity_id` columns
  (JSON payloads retain the same keys for backward compatibility).
- Audit rows are not editable or deletable through ordinary admin APIs.
- Sensitive credential fields are redacted on read.
- record_user_audit / record_admin_audit signatures are frozen.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from electoral_db.models import RootAdminAuditLogs

MAX_PAGE_SIZE = 100
EXPORT_MAX_ROWS = 5000

SENSITIVE_KEY_FRAGMENTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "salt",
    "hash",
    "credential",
    "api_key",
    "apikey",
    "jwt",
    "authorization",
)

MUTATIONS_DISABLED_REASON = (
    "Audit log records are immutable through ordinary Root Admin APIs."
)

SCHEMA_NOTES: dict[str, Any] = {
    "source_table": "root_admin_audit_logs",
    "entity_metadata_location": "entity_type/entity_id columns (+ JSON fallback)",
    "entity_columns": ["entity_type", "entity_id"],
    "target_user_pid_optional": True,
    "mutations_allowed": False,
    "mutations_disabled_reason": MUTATIONS_DISABLED_REASON,
    "outcomes": ["SUCCESS", "REJECTED"],
    "export_max_rows": EXPORT_MAX_ROWS,
}


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or 50)))
    return page, page_size


def _as_text(column):
    return cast(column, String)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.isoformat()


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(fragment in lowered for fragment in SENSITIVE_KEY_FRAGMENTS)


def redact_audit_payload(value: Any) -> Any:
    """Recursively redact credential-like fields from audit JSON payloads."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if _is_sensitive_key(str(key)):
                out[str(key)] = "[REDACTED]"
            else:
                out[str(key)] = redact_audit_payload(item)
        return out
    if isinstance(value, list):
        return [redact_audit_payload(item) for item in value]
    return value


def _entity_from_payload(payload: dict[str, Any] | None) -> tuple[str | None, Any, str | None]:
    if not isinstance(payload, dict):
        return None, None, None
    entity_type = payload.get("entity_type")
    entity_id = payload.get("entity_id")
    label = payload.get("entity_label") or payload.get("name") or payload.get("username")
    if label is None and entity_id is not None:
        label = str(entity_id)
    return (
        str(entity_type) if entity_type is not None else None,
        entity_id,
        str(label) if label is not None else None,
    )


def serialize_audit_entry(row: RootAdminAuditLogs, *, include_payloads: bool = True) -> dict[str, Any]:
    prev_raw = row.previous_value if isinstance(row.previous_value, dict) else None
    upd_raw = row.updated_value if isinstance(row.updated_value, dict) else None
    # Prefer typed columns from legacy_20261210_05; fall back to JSON / user pid.
    entity_type = getattr(row, "entity_type", None)
    entity_id: Any = getattr(row, "entity_id", None)
    _, json_entity_id, entity_label = _entity_from_payload(upd_raw)
    if entity_type is None or entity_id is None or entity_label is None:
        jt, ji, jl = _entity_from_payload(prev_raw)
        if entity_type is None:
            entity_type = jt
        if entity_id is None:
            entity_id = ji if ji is not None else json_entity_id
        if entity_label is None:
            entity_label = jl
    if entity_type is None and row.target_user_pid is not None:
        entity_type = "user"
        entity_id = int(row.target_user_pid)
        entity_label = f"pid={row.target_user_pid}"
    if entity_label is None and entity_id is not None:
        entity_label = str(entity_id)

    item: dict[str, Any] = {
        "audit_id": int(row.audit_id),
        "acting_root_admin_id": int(row.acting_root_admin_id),
        "acting_admin": row.acting_username,
        "acting_username": row.acting_username,
        "target_user_pid": int(row.target_user_pid) if row.target_user_pid is not None else None,
        "action": row.action,
        "outcome": row.outcome,
        "status": row.outcome,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "entity_label": entity_label or row.action,
        "reason": row.reason,
        "notes": row.reason,
        "timestamp": _iso(row.created_at),
        "created_at": _iso(row.created_at),
        "mutations_allowed": False,
    }
    if include_payloads:
        item["previous_value"] = redact_audit_payload(prev_raw) if prev_raw is not None else None
        item["updated_value"] = redact_audit_payload(upd_raw) if upd_raw is not None else None
    return item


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
        acting_username=str(
            acting_root_admin.get("username")
            or f"root_admin:{acting_root_admin['root_admin_id']}"
        ),
        target_user_pid=target_user_pid,
        action=action,
        outcome=outcome,
        previous_value=previous_value,
        updated_value=updated_value,
        reason=reason,
        entity_type="user" if target_user_pid is not None else None,
        entity_id=str(target_user_pid) if target_user_pid is not None else None,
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

    Signature frozen: entity metadata is written to typed columns and mirrored
    into JSON payloads for older readers.
    """
    prev = dict(previous_value or {})
    nxt = dict(updated_value or {})
    if entity_type is not None:
        prev.setdefault("entity_type", entity_type)
        nxt.setdefault("entity_type", entity_type)
    if entity_id is not None:
        prev.setdefault("entity_id", entity_id)
        nxt.setdefault("entity_id", entity_id)

    entry = await record_user_audit(
        session,
        acting_root_admin=acting_root_admin,
        action=action,
        target_user_pid=target_user_pid,
        previous_value=prev or None,
        updated_value=nxt or None,
        reason=reason,
        outcome=outcome,
    )
    # Prefer explicit entity args over the user-default set by record_user_audit.
    if entity_type is not None:
        entry.entity_type = str(entity_type)
    if entity_id is not None:
        entry.entity_id = str(entity_id)
    await session.flush()
    return entry


async def _scalar_count(session: AsyncSession, stmt: Select) -> int:
    result = await session.execute(stmt)
    return int(result.scalar_one() or 0)


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"Invalid datetime value: {value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _apply_audit_filters(
    stmt: Select,
    *,
    q: str | None = None,
    acting_username: str | None = None,
    action: str | None = None,
    outcome: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    target_user_pid: int | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> Select:
    conditions = []
    if acting_username:
        conditions.append(RootAdminAuditLogs.acting_username.ilike(acting_username.strip()))
    if action:
        conditions.append(RootAdminAuditLogs.action.ilike(action.strip()))
    if outcome:
        conditions.append(RootAdminAuditLogs.outcome == outcome.strip().upper())
    if target_user_pid is not None:
        conditions.append(RootAdminAuditLogs.target_user_pid == int(target_user_pid))
    if created_from is not None:
        conditions.append(RootAdminAuditLogs.created_at >= created_from)
    if created_to is not None:
        conditions.append(RootAdminAuditLogs.created_at <= created_to)
    if entity_type:
        et = entity_type.strip()
        # Prefer typed columns (legacy_20261210_05); fall back to JSON payloads.
        entity_match = or_(
            RootAdminAuditLogs.entity_type.ilike(et),
            cast(RootAdminAuditLogs.updated_value["entity_type"], String).ilike(et),
            cast(RootAdminAuditLogs.previous_value["entity_type"], String).ilike(et),
        )
        if et.lower() == "user":
            entity_match = or_(
                entity_match,
                RootAdminAuditLogs.target_user_pid.isnot(None),
            )
        conditions.append(entity_match)
    if entity_id is not None and str(entity_id).strip():
        eid = str(entity_id).strip()
        entity_id_match = or_(
            RootAdminAuditLogs.entity_id == eid,
            cast(RootAdminAuditLogs.updated_value["entity_id"], String) == eid,
            cast(RootAdminAuditLogs.previous_value["entity_id"], String) == eid,
        )
        if eid.isdigit():
            entity_id_match = or_(
                entity_id_match,
                RootAdminAuditLogs.target_user_pid == int(eid),
            )
        conditions.append(entity_id_match)
    if q:
        needle = q.strip()
        if needle:
            like = f"%{needle}%"
            text_match = or_(
                RootAdminAuditLogs.acting_username.ilike(like),
                RootAdminAuditLogs.action.ilike(like),
                RootAdminAuditLogs.reason.ilike(like),
                _as_text(RootAdminAuditLogs.audit_id).ilike(like),
                cast(RootAdminAuditLogs.previous_value, String).ilike(like),
                cast(RootAdminAuditLogs.updated_value, String).ilike(like),
            )
            if needle.isdigit():
                conditions.append(
                    or_(
                        text_match,
                        RootAdminAuditLogs.audit_id == int(needle),
                        RootAdminAuditLogs.target_user_pid == int(needle),
                        RootAdminAuditLogs.acting_root_admin_id == int(needle),
                    )
                )
            else:
                conditions.append(text_match)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    return stmt


async def list_audit_logs(
    session: AsyncSession,
    *,
    q: str | None = None,
    acting_username: str | None = None,
    action: str | None = None,
    outcome: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    target_user_pid: int | None = None,
    created_from: str | None = None,
    created_to: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    from_dt = _parse_dt(created_from)
    to_dt = _parse_dt(created_to)

    base = _apply_audit_filters(
        select(RootAdminAuditLogs),
        q=q,
        acting_username=acting_username,
        action=action,
        outcome=outcome,
        entity_type=entity_type,
        entity_id=entity_id,
        target_user_pid=target_user_pid,
        created_from=from_dt,
        created_to=to_dt,
    )
    count_stmt = select(func.count()).select_from(base.order_by(None).subquery())
    total = await _scalar_count(session, count_stmt)

    rows = (
        await session.execute(
            base.order_by(
                RootAdminAuditLogs.created_at.desc(),
                RootAdminAuditLogs.audit_id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return {
        "items": [serialize_audit_entry(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "schema_notes": SCHEMA_NOTES,
    }


async def get_audit_log(session: AsyncSession, audit_id: int) -> dict[str, Any] | None:
    row = (
        await session.execute(
            select(RootAdminAuditLogs).where(RootAdminAuditLogs.audit_id == int(audit_id))
        )
    ).scalars().first()
    if row is None:
        return None
    item = serialize_audit_entry(row)
    item["schema_notes"] = SCHEMA_NOTES
    return item


async def export_audit_logs(
    session: AsyncSession,
    *,
    q: str | None = None,
    acting_username: str | None = None,
    action: str | None = None,
    outcome: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    target_user_pid: int | None = None,
    created_from: str | None = None,
    created_to: str | None = None,
    max_rows: int = EXPORT_MAX_ROWS,
) -> dict[str, Any]:
    max_rows = min(EXPORT_MAX_ROWS, max(1, int(max_rows or EXPORT_MAX_ROWS)))
    from_dt = _parse_dt(created_from)
    to_dt = _parse_dt(created_to)

    base = _apply_audit_filters(
        select(RootAdminAuditLogs),
        q=q,
        acting_username=acting_username,
        action=action,
        outcome=outcome,
        entity_type=entity_type,
        entity_id=entity_id,
        target_user_pid=target_user_pid,
        created_from=from_dt,
        created_to=to_dt,
    )
    count_stmt = select(func.count()).select_from(base.order_by(None).subquery())
    total = await _scalar_count(session, count_stmt)
    rows = (
        await session.execute(
            base.order_by(
                RootAdminAuditLogs.created_at.desc(),
                RootAdminAuditLogs.audit_id.desc(),
            ).limit(max_rows)
        )
    ).scalars().all()
    items = [serialize_audit_entry(row) for row in rows]
    return {
        "items": items,
        "total": total,
        "exported": len(items),
        "truncated": total > len(items),
        "max_rows": max_rows,
        "schema_notes": SCHEMA_NOTES,
        "mutations_allowed": False,
    }


async def list_audit_filter_options(session: AsyncSession) -> dict[str, Any]:
    actors = (
        await session.execute(
            select(RootAdminAuditLogs.acting_username)
            .distinct()
            .order_by(RootAdminAuditLogs.acting_username.asc())
            .limit(200)
        )
    ).scalars().all()
    actions = (
        await session.execute(
            select(RootAdminAuditLogs.action)
            .distinct()
            .order_by(RootAdminAuditLogs.action.asc())
            .limit(200)
        )
    ).scalars().all()
    return {
        "actors": [str(a) for a in actors if a],
        "actions": [str(a) for a in actions if a],
        "outcomes": ["SUCCESS", "REJECTED"],
        "schema_notes": SCHEMA_NOTES,
    }
