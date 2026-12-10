"""Root Admin dashboard summary — sequential counts on a single AsyncSession."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from electoral_db.models import (
    Ac,
    BoothResults,
    Candidates,
    Districts,
    ElectionBooths,
    Elections,
    ImportBatches,
    Parties,
    PollingStations,
    RootAdminAuditLogs,
    VillageBoundaries,
    Villages,
)

from . import data_quality as dq_service
from . import users as users_service


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.isoformat()


async def _count(session: AsyncSession, model: type) -> int:
    result = await session.execute(select(func.count()).select_from(model))
    return int(result.scalar_one() or 0)


def _entity_from_payload(payload: dict[str, Any] | None) -> tuple[str | None, Any, str | None]:
    if not isinstance(payload, dict):
        return None, None, None
    entity_type = payload.get("entity_type")
    entity_id = payload.get("entity_id")
    label = payload.get("entity_label") or payload.get("name")
    if label is None and entity_id is not None:
        label = str(entity_id)
    return (
        str(entity_type) if entity_type is not None else None,
        entity_id,
        str(label) if label is not None else None,
    )


async def dashboard_summary(session: AsyncSession, *, activity_limit: int = 8) -> dict[str, Any]:
    """Build live dashboard metrics with one session and sequential COUNT queries."""
    user_summary = await users_service.users_summary(session)

    districts = await _count(session, Districts)
    constituencies = await _count(session, Ac)
    villages = await _count(session, Villages)
    boundaries = await _count(session, VillageBoundaries)
    polling_stations = await _count(session, PollingStations)
    election_booths = await _count(session, ElectionBooths)
    elections = await _count(session, Elections)
    parties = await _count(session, Parties)
    candidates = await _count(session, Candidates)
    booth_results = await _count(session, BoothResults)
    import_batches = await _count(session, ImportBatches)

    # Skip full-table ST_IsValid on the dashboard hot path; DQ page still runs it.
    dq_summary = await dq_service.get_data_quality_summary(session, skip_expensive=True)
    dq_metrics = dq_summary.get("metrics") or {}

    activity_rows = (
        await session.execute(
            select(RootAdminAuditLogs)
            .order_by(RootAdminAuditLogs.created_at.desc(), RootAdminAuditLogs.audit_id.desc())
            .limit(activity_limit)
        )
    ).scalars().all()

    recent_activity: list[dict[str, Any]] = []
    for row in activity_rows:
        entity_type, entity_id, entity_label = _entity_from_payload(row.updated_value)
        if entity_type is None:
            entity_type, entity_id, entity_label = _entity_from_payload(row.previous_value)
        if entity_type is None and row.target_user_pid is not None:
            entity_type = "user"
            entity_id = int(row.target_user_pid)
            entity_label = f"pid={row.target_user_pid}"
        recent_activity.append(
            {
                "audit_id": int(row.audit_id),
                "action": row.action,
                "status": row.outcome,
                "outcome": row.outcome,
                "acting_admin": row.acting_username,
                "acting_username": row.acting_username,
                "acting_root_admin_id": int(row.acting_root_admin_id),
                "target_user_pid": int(row.target_user_pid) if row.target_user_pid is not None else None,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "entity_label": entity_label or row.action,
                "timestamp": _iso(row.created_at),
                "created_at": _iso(row.created_at),
                "reason": row.reason,
            }
        )

    return {
        "metrics": {
            "totalUsers": user_summary["total"],
            "activeUsers": user_summary["active"],
            "blockedUsers": user_summary["blocked"],
            "mustChangePassword": user_summary["must_change_password"],
            "districts": districts,
            "constituencies": constituencies,
            "villages": villages,
            "urbanWards": None,
            "urbanWardsAvailable": False,
            "boundaries": boundaries,
            "pollingStations": polling_stations,
            "electionBooths": election_booths,
            "elections": elections,
            "parties": parties,
            "candidates": candidates,
            "boothResults": booth_results,
            "importBatches": import_batches,
            "openQualityIssues": int(dq_metrics.get("open_quality_issues") or 0),
            "errorQualityIssues": int(dq_metrics.get("error_quality_issues") or 0),
            "qualityAvailable": True,
        },
        "recentActivity": recent_activity,
        "recentBatches": [],
        "topIssues": [],
        "availability": {
            "urbanWards": False,
            "dataQuality": True,
            "reason": {
                "urbanWards": "urban_wards table not in active schema",
            },
        },
    }
