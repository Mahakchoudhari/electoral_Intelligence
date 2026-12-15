"""Root Admin data-quality checks — computed from live schema, no fake scores.

Findings are computed live; resolutions persist in data_quality_resolutions
(legacy_20261210_05). Resolved / wont_fix issues are suppressed from open
lists until reopened. Auto-fix remains disabled.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Awaitable

from sqlalchemy import String, and_, cast, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from electoral_db.models import (
    BoothResults,
    CallCentreUser,
    DataQualityResolutions,
    ElectionBooths,
    PollingStations,
    UserRoleAssignments,
    VillageBoundaries,
    VillageBoundaryCsvMatchReview,
    Villages,
)

from .audit import record_admin_audit

MAX_PAGE_SIZE = 100
EXPORT_MAX_ROWS = 5000
ISSUE_SAMPLE_CAP = 500  # per-check sample ceiling for unfiltered merges

SUPPRESSED_RESOLUTION_STATUSES = frozenset({"resolved", "wont_fix"})
ACTIVE_RESOLUTION_STATUSES = frozenset({"open", "reopened"})
ALLOWED_RESOLUTION_STATUSES = frozenset({"open", "resolved", "wont_fix", "reopened"})

# Kept for transitional callers that imported the old 501 copy.
RESOLVE_DISABLED_REASON = (
    "Data quality resolve requires confirm=true, a non-blank reason, and a "
    "valid issue_key (check_id:entity_type:entity_id)."
)

UNSUPPORTED_CHECKS = [
    {
        "check_id": "PS_MISSING_STATION_CODE",
        "reason": "polling_stations.station_code does not exist in the active schema.",
    },
    {
        "check_id": "BOOTH_HISTORY_LINEAGE",
        "reason": "booth_history is not registered in the active schema.",
    },
]

CHECK_CATALOG: list[dict[str, Any]] = [
    {
        "check_id": "BOOTH_MISSING_PS_LINK",
        "severity": "WARNING",
        "category": "Station Mapping",
        "entity_type": "election_booth",
        "target_route": "/root-admin/polling/booths",
        "description": "election_booths.ps_id IS NULL",
        "recommendation": "Map the booth to a polling station via Election Booths.",
    },
    {
        "check_id": "BOOTH_MISSING_VILLAGE_LINK",
        "severity": "WARNING",
        "category": "Missing Village Mapping",
        "entity_type": "election_booth",
        "target_route": "/root-admin/polling/booths",
        "description": "election_booths.village_id IS NULL",
        "recommendation": "Map the booth to a village via Election Booths.",
    },
    {
        "check_id": "PS_MISSING_LOCATION",
        "severity": "WARNING",
        "category": "Incomplete Station Metadata",
        "entity_type": "polling_station",
        "target_route": "/root-admin/polling/stations",
        "description": "polling_stations.location IS NULL",
        "recommendation": "Set station coordinates via Polling Stations.",
    },
    {
        "check_id": "GIS_BOUNDARY_MISSING_VILLAGE_LINK",
        "severity": "ERROR",
        "category": "Missing Relationship",
        "entity_type": "village_boundary",
        "target_route": "/root-admin/geography/boundaries",
        "description": "village_boundaries.village_id IS NULL",
        "recommendation": "Link the boundary to a village (GIS write remains approval-gated).",
    },
    {
        "check_id": "GIS_BOUNDARY_INVALID_GEOMETRY",
        "severity": "ERROR",
        "category": "Invalid Geometry",
        "entity_type": "village_boundary",
        "target_route": "/root-admin/geography/boundaries",
        "description": "NOT ST_IsValid(village_boundaries.gis_object)",
        "recommendation": "Repair geometry via an approved GIS workflow.",
    },
    {
        "check_id": "BOOTH_DUPLICATE_NUMBER",
        "severity": "ERROR",
        "category": "Duplicate Booth Number",
        "entity_type": "election_booth",
        "target_route": "/root-admin/polling/booths",
        "description": "Duplicate (election_id, ac_no, booth_no) groups",
        "recommendation": "Review colliding booth rows; do not auto-merge.",
    },
    {
        "check_id": "BOOTH_PS_AC_MISMATCH",
        "severity": "ERROR",
        "category": "Inconsistent Relationship",
        "entity_type": "election_booth",
        "target_route": "/root-admin/polling/booths",
        "description": "election_booths.ac_no differs from polling_stations.ac_no",
        "recommendation": "Correct the booth→station mapping.",
    },
    {
        "check_id": "BOOTH_VILLAGE_AC_MISMATCH",
        "severity": "ERROR",
        "category": "Inconsistent Relationship",
        "entity_type": "election_booth",
        "target_route": "/root-admin/polling/booths",
        "description": "election_booths.ac_no differs from villages.ac_no",
        "recommendation": "Correct the booth→village mapping.",
    },
    {
        "check_id": "BOOTH_WITHOUT_RESULTS",
        "severity": "WARNING",
        "category": "Missing Results",
        "entity_type": "election_booth",
        "target_route": "/root-admin/results",
        "description": "election_booths with no matching booth_results row",
        "recommendation": "Verify whether results are expected for this election.",
    },
    {
        "check_id": "RESULT_VOTE_ARITHMETIC",
        "severity": "ERROR",
        "category": "Results Integrity",
        "entity_type": "booth_result",
        "target_route": "/root-admin/results",
        "description": "valid_votes > votes_polled OR votes_polled > electors",
        "recommendation": "Investigate source data; mutations remain approval-gated.",
    },
    {
        "check_id": "USER_MISSING_PORTAL_ACCESS",
        "severity": "WARNING",
        "category": "Missing Portal Access",
        "entity_type": "user",
        "target_route": "/root-admin/users",
        "description": "Active unblocked user with zero active role assignments",
        "recommendation": "Assign Analytics and/or Caller portal permissions.",
    },
    {
        "check_id": "BOUNDARY_MATCH_PENDING_REVIEW",
        "severity": "INFO",
        "category": "Boundary Match Review",
        "entity_type": "village_boundary",
        "target_route": "/root-admin/geography/boundaries",
        "description": "village_boundary_csv_match_review not verified",
        "recommendation": "Review candidate matches in GIS workflows.",
    },
    {
        "check_id": "AC_DISTRICT_BOUNDARY_MISMATCH",
        "severity": "WARNING",
        "category": "AC-District Boundary Mismatch",
        "entity_type": "ac",
        "target_route": "/root-admin/geography/constituencies",
        "description": "Stored AC boundary extends >= 5% outside its assigned district boundary.",
        "recommendation": (
            "Audit the outside polygon against official delimitation, district "
            "version, and mapped village polygons before any manual boundary edit."
        ),
    },
]

AC_DISTRICT_MISMATCH_MIN_PCT = 5.0

_CATALOG_BY_ID = {c["check_id"]: c for c in CHECK_CATALOG}

SCHEMA_NOTES: dict[str, Any] = {
    "quality_available": True,
    "fabricated_scores": False,
    "resolution_persistent": True,
    "resolution_table": "data_quality_resolutions",
    "auto_resolve_allowed": False,
    "suppressed_statuses": sorted(SUPPRESSED_RESOLUTION_STATUSES),
    "allowed_resolution_statuses": sorted(ALLOWED_RESOLUTION_STATUSES),
    "unsupported_checks": UNSUPPORTED_CHECKS,
    "export_max_rows": EXPORT_MAX_ROWS,
    "source": "computed_live_queries",
}


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or 50)))
    return page, page_size


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _issue(
    check: dict[str, Any],
    *,
    entity_id: Any,
    entity_label: str,
    description: str | None = None,
) -> dict[str, Any]:
    issue_key = f"{check['check_id']}:{check['entity_type']}:{entity_id}"
    return {
        "id": issue_key,
        "issue_key": issue_key,
        "check_id": check["check_id"],
        "severity": check["severity"],
        "category": check["category"],
        "entity_type": check["entity_type"],
        "entity_id": entity_id,
        "entity_label": entity_label,
        "description": description or check["description"],
        "recommendation": check["recommendation"],
        "target_route": check["target_route"],
        "resolved": False,
        "resolution_status": None,
        "detected_at": _iso_now(),
    }


def _iso_dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.isoformat()


def serialize_resolution(row: DataQualityResolutions) -> dict[str, Any]:
    return {
        "resolution_id": int(row.resolution_id),
        "issue_key": row.issue_key,
        "issue_type": row.issue_type,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "status": row.status,
        "resolution_note": row.resolution_note,
        "acting_root_admin_id": int(row.acting_root_admin_id),
        "acting_username": row.acting_username,
        "resolved_at": _iso_dt(row.resolved_at),
        "created_at": _iso_dt(row.created_at),
        "updated_at": _iso_dt(row.updated_at),
    }


async def _load_resolutions_by_key(
    session: AsyncSession,
    *,
    statuses: frozenset[str] | None = None,
) -> dict[str, DataQualityResolutions]:
    stmt = select(DataQualityResolutions)
    if statuses:
        stmt = stmt.where(DataQualityResolutions.status.in_(tuple(statuses)))
    rows = (await session.execute(stmt)).scalars().all()
    return {str(r.issue_key): r for r in rows}


async def _count_suppressed_for_check(session: AsyncSession, check_id: str) -> int:
    """Count resolved/wont_fix rows whose issue_key belongs to this check."""
    prefix = f"{check_id}:"
    return await _scalar_count(
        session,
        select(func.count())
        .select_from(DataQualityResolutions)
        .where(
            DataQualityResolutions.status.in_(tuple(SUPPRESSED_RESOLUTION_STATUSES)),
            DataQualityResolutions.issue_key.like(f"{prefix}%"),
        ),
    )


def _annotate_issue(
    issue: dict[str, Any],
    resolution: DataQualityResolutions | None,
) -> dict[str, Any]:
    out = dict(issue)
    if resolution is None:
        out["resolved"] = False
        out["resolution_status"] = None
        return out
    status = str(resolution.status or "").lower()
    out["resolved"] = status in SUPPRESSED_RESOLUTION_STATUSES
    out["resolution_status"] = status
    out["resolution_id"] = int(resolution.resolution_id)
    out["resolution_note"] = resolution.resolution_note
    return out


def _parse_issue_key(issue_key: str) -> tuple[str, str | None, str | None]:
    parts = (issue_key or "").split(":", 2)
    if len(parts) < 1 or not parts[0]:
        raise ValueError("issue_key must be check_id:entity_type:entity_id")
    check_id = parts[0]
    entity_type = parts[1] if len(parts) > 1 else None
    entity_id = parts[2] if len(parts) > 2 else None
    return check_id, entity_type, entity_id


async def _scalar_count(session: AsyncSession, stmt: Select) -> int:
    return int((await session.execute(stmt)).scalar_one() or 0)


async def _count_booth_missing_ps(session: AsyncSession) -> int:
    return await _scalar_count(
        session,
        select(func.count()).select_from(ElectionBooths).where(ElectionBooths.ps_id.is_(None)),
    )


async def _sample_booth_missing_ps(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["BOOTH_MISSING_PS_LINK"]
    rows = (
        await session.execute(
            select(
                ElectionBooths.booth_id,
                ElectionBooths.booth_no,
                ElectionBooths.ac_no,
                ElectionBooths.election_id,
            )
            .where(ElectionBooths.ps_id.is_(None))
            .order_by(ElectionBooths.booth_id.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [
        _issue(
            check,
            entity_id=int(r.booth_id),
            entity_label=f"Booth #{r.booth_no} (AC {r.ac_no}, election {r.election_id})",
        )
        for r in rows
    ]


async def _count_booth_missing_village(session: AsyncSession) -> int:
    return await _scalar_count(
        session,
        select(func.count()).select_from(ElectionBooths).where(ElectionBooths.village_id.is_(None)),
    )


async def _sample_booth_missing_village(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["BOOTH_MISSING_VILLAGE_LINK"]
    rows = (
        await session.execute(
            select(
                ElectionBooths.booth_id,
                ElectionBooths.booth_no,
                ElectionBooths.ac_no,
                ElectionBooths.election_id,
            )
            .where(ElectionBooths.village_id.is_(None))
            .order_by(ElectionBooths.booth_id.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [
        _issue(
            check,
            entity_id=int(r.booth_id),
            entity_label=f"Booth #{r.booth_no} (AC {r.ac_no}, election {r.election_id})",
        )
        for r in rows
    ]


async def _count_ps_missing_location(session: AsyncSession) -> int:
    return await _scalar_count(
        session,
        select(func.count()).select_from(PollingStations).where(PollingStations.location.is_(None)),
    )


async def _sample_ps_missing_location(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["PS_MISSING_LOCATION"]
    rows = (
        await session.execute(
            select(PollingStations.ps_id, PollingStations.name, PollingStations.ac_no)
            .where(PollingStations.location.is_(None))
            .order_by(PollingStations.ps_id.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [
        _issue(
            check,
            entity_id=int(r.ps_id),
            entity_label=f"{r.name} (AC {r.ac_no})",
            description="Physical polling station has no geographic coordinates (location IS NULL).",
        )
        for r in rows
    ]


async def _count_gis_missing_village(session: AsyncSession) -> int:
    return await _scalar_count(
        session,
        select(func.count())
        .select_from(VillageBoundaries)
        .where(VillageBoundaries.village_id.is_(None)),
    )


async def _sample_gis_missing_village(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["GIS_BOUNDARY_MISSING_VILLAGE_LINK"]
    rows = (
        await session.execute(
            select(
                VillageBoundaries.objectid,
                VillageBoundaries.name,
                VillageBoundaries.ac_no,
            )
            .where(VillageBoundaries.village_id.is_(None))
            .order_by(VillageBoundaries.objectid.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [
        _issue(
            check,
            entity_id=int(r.objectid),
            entity_label=f"{r.name or 'Boundary'} (#{r.objectid}, AC {r.ac_no})",
        )
        for r in rows
    ]


async def _count_gis_invalid(session: AsyncSession) -> int:
    result = await session.execute(
        text(
            "SELECT COUNT(*) FROM village_boundaries "
            "WHERE gis_object IS NOT NULL AND NOT ST_IsValid(gis_object)"
        )
    )
    return int(result.scalar_one() or 0)


async def _sample_gis_invalid(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["GIS_BOUNDARY_INVALID_GEOMETRY"]
    result = await session.execute(
        text(
            "SELECT objectid, name, ac_no FROM village_boundaries "
            "WHERE gis_object IS NOT NULL AND NOT ST_IsValid(gis_object) "
            "ORDER BY objectid ASC OFFSET :offset LIMIT :limit"
        ),
        {"offset": offset, "limit": limit},
    )
    rows = result.all()
    return [
        _issue(
            check,
            entity_id=int(r.objectid),
            entity_label=f"{r.name or 'Boundary'} (#{r.objectid}, AC {r.ac_no})",
            description="PostGIS ST_IsValid returned false for this boundary geometry.",
        )
        for r in rows
    ]


async def _count_booth_dupes(session: AsyncSession) -> int:
    sub = (
        select(
            ElectionBooths.election_id,
            ElectionBooths.ac_no,
            ElectionBooths.booth_no,
            func.count().label("cnt"),
        )
        .group_by(ElectionBooths.election_id, ElectionBooths.ac_no, ElectionBooths.booth_no)
        .having(func.count() > 1)
        .subquery()
    )
    return await _scalar_count(session, select(func.count()).select_from(sub))


async def _sample_booth_dupes(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["BOOTH_DUPLICATE_NUMBER"]
    result = await session.execute(
        text(
            """
            WITH dups AS (
              SELECT election_id, ac_no, booth_no, COUNT(*) AS cnt,
                     MIN(booth_id) AS sample_booth_id
              FROM election_booths
              GROUP BY election_id, ac_no, booth_no
              HAVING COUNT(*) > 1
            )
            SELECT sample_booth_id, election_id, ac_no, booth_no, cnt
            FROM dups
            ORDER BY sample_booth_id ASC
            OFFSET :offset LIMIT :limit
            """
        ),
        {"offset": offset, "limit": limit},
    )
    rows = result.all()
    return [
        _issue(
            check,
            entity_id=int(r.sample_booth_id),
            entity_label=f"Booth #{r.booth_no} (AC {r.ac_no}, election {r.election_id})",
            description=(
                f"Collides with {int(r.cnt)} rows sharing election_id={r.election_id}, "
                f"ac_no={r.ac_no}, booth_no={r.booth_no}."
            ),
        )
        for r in rows
    ]


async def _count_booth_ps_mismatch(session: AsyncSession) -> int:
    return await _scalar_count(
        session,
        select(func.count())
        .select_from(ElectionBooths)
        .join(PollingStations, ElectionBooths.ps_id == PollingStations.ps_id)
        .where(ElectionBooths.ac_no != PollingStations.ac_no),
    )


async def _sample_booth_ps_mismatch(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["BOOTH_PS_AC_MISMATCH"]
    rows = (
        await session.execute(
            select(
                ElectionBooths.booth_id,
                ElectionBooths.booth_no,
                ElectionBooths.ac_no,
                PollingStations.ac_no.label("ps_ac_no"),
                ElectionBooths.ps_id,
            )
            .join(PollingStations, ElectionBooths.ps_id == PollingStations.ps_id)
            .where(ElectionBooths.ac_no != PollingStations.ac_no)
            .order_by(ElectionBooths.booth_id.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [
        _issue(
            check,
            entity_id=int(r.booth_id),
            entity_label=f"Booth #{r.booth_no} (booth AC {r.ac_no} ≠ station AC {r.ps_ac_no})",
            description=(
                f"Booth booth_id={r.booth_id} ac_no={r.ac_no} maps to ps_id={r.ps_id} "
                f"with ac_no={r.ps_ac_no}."
            ),
        )
        for r in rows
    ]


async def _count_booth_village_mismatch(session: AsyncSession) -> int:
    return await _scalar_count(
        session,
        select(func.count())
        .select_from(ElectionBooths)
        .join(Villages, ElectionBooths.village_id == Villages.village_id)
        .where(ElectionBooths.ac_no != Villages.ac_no),
    )


async def _sample_booth_village_mismatch(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["BOOTH_VILLAGE_AC_MISMATCH"]
    rows = (
        await session.execute(
            select(
                ElectionBooths.booth_id,
                ElectionBooths.booth_no,
                ElectionBooths.ac_no,
                Villages.ac_no.label("village_ac_no"),
                ElectionBooths.village_id,
            )
            .join(Villages, ElectionBooths.village_id == Villages.village_id)
            .where(ElectionBooths.ac_no != Villages.ac_no)
            .order_by(ElectionBooths.booth_id.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [
        _issue(
            check,
            entity_id=int(r.booth_id),
            entity_label=f"Booth #{r.booth_no} (booth AC {r.ac_no} ≠ village AC {r.village_ac_no})",
            description=(
                f"Booth booth_id={r.booth_id} ac_no={r.ac_no} maps to village_id={r.village_id} "
                f"with ac_no={r.village_ac_no}."
            ),
        )
        for r in rows
    ]


async def _count_booth_without_results(session: AsyncSession) -> int:
    return await _scalar_count(
        session,
        select(func.count())
        .select_from(ElectionBooths)
        .outerjoin(BoothResults, ElectionBooths.booth_id == BoothResults.booth_id)
        .where(BoothResults.booth_id.is_(None)),
    )


async def _sample_booth_without_results(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["BOOTH_WITHOUT_RESULTS"]
    rows = (
        await session.execute(
            select(
                ElectionBooths.booth_id,
                ElectionBooths.booth_no,
                ElectionBooths.ac_no,
                ElectionBooths.election_id,
            )
            .outerjoin(BoothResults, ElectionBooths.booth_id == BoothResults.booth_id)
            .where(BoothResults.booth_id.is_(None))
            .order_by(ElectionBooths.booth_id.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [
        _issue(
            check,
            entity_id=int(r.booth_id),
            entity_label=f"Booth #{r.booth_no} (AC {r.ac_no}, election {r.election_id})",
        )
        for r in rows
    ]


async def _count_result_arithmetic(session: AsyncSession) -> int:
    return await _scalar_count(
        session,
        select(func.count())
        .select_from(BoothResults)
        .where(
            or_(
                and_(
                    BoothResults.valid_votes.is_not(None),
                    BoothResults.votes_polled.is_not(None),
                    BoothResults.valid_votes > BoothResults.votes_polled,
                ),
                and_(
                    BoothResults.electors.is_not(None),
                    BoothResults.votes_polled.is_not(None),
                    BoothResults.votes_polled > BoothResults.electors,
                ),
            )
        ),
    )


async def _sample_result_arithmetic(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["RESULT_VOTE_ARITHMETIC"]
    rows = (
        await session.execute(
            select(
                BoothResults.booth_id,
                BoothResults.electors,
                BoothResults.votes_polled,
                BoothResults.valid_votes,
            )
            .where(
                or_(
                    and_(
                        BoothResults.valid_votes.is_not(None),
                        BoothResults.votes_polled.is_not(None),
                        BoothResults.valid_votes > BoothResults.votes_polled,
                    ),
                    and_(
                        BoothResults.electors.is_not(None),
                        BoothResults.votes_polled.is_not(None),
                        BoothResults.votes_polled > BoothResults.electors,
                    ),
                )
            )
            .order_by(BoothResults.booth_id.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    issues = []
    for r in rows:
        parts = []
        if r.valid_votes is not None and r.votes_polled is not None and r.valid_votes > r.votes_polled:
            parts.append(f"valid_votes ({r.valid_votes}) > votes_polled ({r.votes_polled})")
        if r.electors is not None and r.votes_polled is not None and r.votes_polled > r.electors:
            parts.append(f"votes_polled ({r.votes_polled}) > electors ({r.electors})")
        issues.append(
            _issue(
                check,
                entity_id=int(r.booth_id),
                entity_label=f"Booth result #{r.booth_id}",
                description="; ".join(parts) or check["description"],
            )
        )
    return issues


async def _count_user_missing_portal(session: AsyncSession) -> int:
    active_assign = (
        select(UserRoleAssignments.user_pid)
        .where(UserRoleAssignments.is_active.is_(True))
        .distinct()
        .subquery()
    )
    return await _scalar_count(
        session,
        select(func.count())
        .select_from(CallCentreUser)
        .outerjoin(active_assign, CallCentreUser.pid == active_assign.c.user_pid)
        .where(
            CallCentreUser.is_active.is_(True),
            CallCentreUser.is_blocked.is_(False),
            active_assign.c.user_pid.is_(None),
        ),
    )


async def _sample_user_missing_portal(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["USER_MISSING_PORTAL_ACCESS"]
    active_assign = (
        select(UserRoleAssignments.user_pid)
        .where(UserRoleAssignments.is_active.is_(True))
        .distinct()
        .subquery()
    )
    rows = (
        await session.execute(
            select(CallCentreUser.pid, CallCentreUser.username)
            .outerjoin(active_assign, CallCentreUser.pid == active_assign.c.user_pid)
            .where(
                CallCentreUser.is_active.is_(True),
                CallCentreUser.is_blocked.is_(False),
                active_assign.c.user_pid.is_(None),
            )
            .order_by(CallCentreUser.pid.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [
        _issue(
            check,
            entity_id=int(r.pid),
            entity_label=str(r.username),
            description="Active user account has zero active Analytics or Caller portal role assignments.",
        )
        for r in rows
    ]


async def _count_boundary_pending(session: AsyncSession) -> int:
    return await _scalar_count(
        session,
        select(func.count())
        .select_from(VillageBoundaryCsvMatchReview)
        .where(
            ~func.lower(cast(VillageBoundaryCsvMatchReview.review_status, String)).in_(
                ("verified", "accepted")
            )
        ),
    )


async def _sample_boundary_pending(session: AsyncSession, *, limit: int, offset: int = 0) -> list[dict]:
    check = _CATALOG_BY_ID["BOUNDARY_MATCH_PENDING_REVIEW"]
    rows = (
        await session.execute(
            select(
                VillageBoundaryCsvMatchReview.boundary_objectid,
                VillageBoundaryCsvMatchReview.village_id,
                VillageBoundaryCsvMatchReview.review_status,
                VillageBoundaryCsvMatchReview.candidate_score,
            )
            .where(
                ~func.lower(cast(VillageBoundaryCsvMatchReview.review_status, String)).in_(
                    ("verified", "accepted")
                )
            )
            .order_by(VillageBoundaryCsvMatchReview.boundary_objectid.asc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [
        _issue(
            check,
            entity_id=int(r.boundary_objectid),
            entity_label=f"Boundary #{r.boundary_objectid} ↔ Village #{r.village_id}",
            description=(
                f"Candidate match score {r.candidate_score} "
                f"({r.review_status}) awaiting confirmation."
            ),
        )
        for r in rows
    ]


async def _count_ac_district_mismatch(session: AsyncSession) -> int:
    min_ratio = AC_DISTRICT_MISMATCH_MIN_PCT / 100.0
    result = await session.execute(
        text(
            """
            SELECT COUNT(*)
            FROM ac a
            JOIN districts d ON d.district_code = a.district_code
            WHERE a.gis_boundary IS NOT NULL
              AND d.gis_boundary IS NOT NULL
              AND NOT ST_CoveredBy(a.gis_boundary, d.gis_boundary)
              AND (
                ST_Area(a.gis_boundary) - ST_Area(
                  ST_Intersection(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))
                )
              ) / NULLIF(ST_Area(a.gis_boundary), 0) >= :min_ratio
            """
        ),
        {"min_ratio": min_ratio},
    )
    return int(result.scalar_one() or 0)


async def _sample_ac_district_mismatch(
    session: AsyncSession, *, limit: int, offset: int = 0
) -> list[dict]:
    check = _CATALOG_BY_ID["AC_DISTRICT_BOUNDARY_MISMATCH"]
    min_ratio = AC_DISTRICT_MISMATCH_MIN_PCT / 100.0
    result = await session.execute(
        text(
            """
            WITH flagged AS (
                SELECT a.ac_no,
                       a.name AS ac_name,
                       a.district_code,
                       d.name AS district_name,
                       ST_Area(a.gis_boundary::geography) / 1e6 AS ac_total_km2,
                       ST_Area(
                         ST_Intersection(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography
                       ) / 1e6 AS intersection_km2,
                       ST_Area(
                         ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography
                       ) / 1e6 AS outside_km2
                FROM ac a
                JOIN districts d ON d.district_code = a.district_code
                WHERE a.gis_boundary IS NOT NULL
                  AND d.gis_boundary IS NOT NULL
                  AND NOT ST_CoveredBy(a.gis_boundary, d.gis_boundary)
                  AND (
                    ST_Area(a.gis_boundary) - ST_Area(
                      ST_Intersection(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))
                    )
                  ) / NULLIF(ST_Area(a.gis_boundary), 0) >= :min_ratio
            )
            SELECT ac_no,
                   ac_name,
                   district_code,
                   district_name,
                   ac_total_km2,
                   intersection_km2,
                   outside_km2,
                   (outside_km2 / NULLIF(ac_total_km2, 0)) * 100.0 AS outside_pct
            FROM flagged
            ORDER BY outside_pct DESC, ac_no ASC
            OFFSET :offset LIMIT :limit
            """
        ),
        {"min_ratio": min_ratio, "offset": offset, "limit": limit},
    )
    rows = result.all()
    items: list[dict[str, Any]] = []
    for r in rows:
        ac_total = float(r.ac_total_km2 or 0.0)
        inter_km2 = float(r.intersection_km2 or 0.0)
        outside_km2 = float(r.outside_km2 or 0.0)
        outside_pct = float(r.outside_pct or 0.0)
        items.append(
            _issue(
                check,
                entity_id=int(r.ac_no),
                entity_label=(
                    f"AC {int(r.ac_no)} — {r.ac_name or 'AC'} "
                    f"(District {r.district_code} {r.district_name or ''})".strip()
                ),
                description=(
                    f"AC {int(r.ac_no)} extends {outside_km2:.2f} km² ({outside_pct:.2f}%) "
                    f"outside assigned district {r.district_code} ({r.district_name}); "
                    f"intersection {inter_km2:.2f} km² / total {ac_total:.2f} km²."
                ),
            )
        )
    return items


CheckFns = tuple[
    Callable[[AsyncSession], Awaitable[int]],
    Callable[..., Awaitable[list[dict]]],
]

_CHECK_FNS: dict[str, CheckFns] = {
    "BOOTH_MISSING_PS_LINK": (_count_booth_missing_ps, _sample_booth_missing_ps),
    "BOOTH_MISSING_VILLAGE_LINK": (_count_booth_missing_village, _sample_booth_missing_village),
    "PS_MISSING_LOCATION": (_count_ps_missing_location, _sample_ps_missing_location),
    "GIS_BOUNDARY_MISSING_VILLAGE_LINK": (_count_gis_missing_village, _sample_gis_missing_village),
    "GIS_BOUNDARY_INVALID_GEOMETRY": (_count_gis_invalid, _sample_gis_invalid),
    "BOOTH_DUPLICATE_NUMBER": (_count_booth_dupes, _sample_booth_dupes),
    "BOOTH_PS_AC_MISMATCH": (_count_booth_ps_mismatch, _sample_booth_ps_mismatch),
    "BOOTH_VILLAGE_AC_MISMATCH": (_count_booth_village_mismatch, _sample_booth_village_mismatch),
    "BOOTH_WITHOUT_RESULTS": (_count_booth_without_results, _sample_booth_without_results),
    "RESULT_VOTE_ARITHMETIC": (_count_result_arithmetic, _sample_result_arithmetic),
    "USER_MISSING_PORTAL_ACCESS": (_count_user_missing_portal, _sample_user_missing_portal),
    "BOUNDARY_MATCH_PENDING_REVIEW": (_count_boundary_pending, _sample_boundary_pending),
    "AC_DISTRICT_BOUNDARY_MISMATCH": (_count_ac_district_mismatch, _sample_ac_district_mismatch),
}


def _severity_rank(severity: str) -> int:
    return {"ERROR": 0, "WARNING": 1, "INFO": 2}.get(severity, 9)


# Full-table ST_IsValid is too expensive for the dashboard summary path.
_EXPENSIVE_DASHBOARD_CHECKS = frozenset({"GIS_BOUNDARY_INVALID_GEOMETRY"})


async def get_data_quality_summary(
    session: AsyncSession,
    *,
    skip_expensive: bool = False,
) -> dict[str, Any]:
    checks_out: list[dict[str, Any]] = []
    open_total = 0
    error_total = 0
    warning_total = 0
    info_total = 0
    skipped: list[str] = []

    for meta in CHECK_CATALOG:
        check_id = meta["check_id"]
        if skip_expensive and check_id in _EXPENSIVE_DASHBOARD_CHECKS:
            skipped.append(check_id)
            checks_out.append(
                {
                    "check_id": check_id,
                    "severity": meta["severity"],
                    "category": meta["category"],
                    "count": None,
                    "skipped": True,
                    "description": meta["description"],
                    "recommendation": meta["recommendation"],
                }
            )
            continue
        count_fn, _ = _CHECK_FNS[check_id]
        raw_count = await count_fn(session)
        suppressed = await _count_suppressed_for_check(session, check_id)
        count = max(0, raw_count - suppressed)
        checks_out.append(
            {
                "check_id": check_id,
                "severity": meta["severity"],
                "category": meta["category"],
                "count": count,
                "raw_count": raw_count,
                "suppressed_count": suppressed,
                "description": meta["description"],
                "recommendation": meta["recommendation"],
            }
        )
        open_total += count
        if meta["severity"] == "ERROR":
            error_total += count
        elif meta["severity"] == "WARNING":
            warning_total += count
        else:
            info_total += count

    return {
        "quality_available": True,
        "metrics": {
            "open_quality_issues": open_total,
            "error_quality_issues": error_total,
            "warning_quality_issues": warning_total,
            "info_quality_issues": info_total,
            "checks": checks_out,
            "skipped_checks": skipped,
        },
        "schema_notes": SCHEMA_NOTES,
        "computed_at": _iso_now(),
    }


def _filter_issue(
    issue: dict[str, Any],
    *,
    q: str | None,
    severity: str | None,
    entity_type: str | None,
) -> bool:
    if severity and severity.upper() != "ALL" and issue["severity"] != severity.upper():
        return False
    if entity_type and entity_type != "ALL" and issue["entity_type"] != entity_type:
        return False
    if q:
        needle = q.strip().lower()
        hay = " ".join(
            str(issue.get(k) or "")
            for k in ("id", "check_id", "category", "entity_label", "description", "entity_type")
        ).lower()
        if needle not in hay:
            return False
    return True


def _keep_open_issue(
    issue: dict[str, Any],
    *,
    suppressed: dict[str, DataQualityResolutions],
    resolutions: dict[str, DataQualityResolutions],
    include_resolved: bool,
) -> dict[str, Any] | None:
    key = str(issue.get("issue_key") or issue.get("id") or "")
    res = resolutions.get(key)
    if key in suppressed and not include_resolved:
        return None
    return _annotate_issue(issue, res)


async def _fetch_matching_slice(
    session: AsyncSession,
    sample_fn: Callable[..., Awaitable[list[dict]]],
    *,
    match_offset: int,
    limit: int,
    suppressed: dict[str, DataQualityResolutions],
    resolutions: dict[str, DataQualityResolutions],
    include_resolved: bool,
    q: str | None,
    severity: str | None,
    entity_type: str | None,
) -> list[dict[str, Any]]:
    """Return up to `limit` matching issues starting at match_offset within one check."""
    if limit <= 0:
        return []

    out: list[dict[str, Any]] = []
    raw_offset = 0
    matched_seen = 0
    batch = max(limit * 4, 100)
    # Allow deep pages; suppressions/filters may require scanning past the open offset.
    max_scan = max(match_offset + limit * 8, ISSUE_SAMPLE_CAP * 40)

    while len(out) < limit and raw_offset < max_scan:
        raw = await sample_fn(session, limit=batch, offset=raw_offset)
        if not raw:
            break
        raw_offset += len(raw)
        for issue in raw:
            if not _filter_issue(issue, q=q, severity=severity, entity_type=entity_type):
                continue
            annotated = _keep_open_issue(
                issue,
                suppressed=suppressed,
                resolutions=resolutions,
                include_resolved=include_resolved,
            )
            if annotated is None:
                continue
            if matched_seen < match_offset:
                matched_seen += 1
                continue
            out.append(annotated)
            if len(out) >= limit:
                break
        if len(raw) < batch:
            break
    return out


async def _count_matching_in_check(
    session: AsyncSession,
    sample_fn: Callable[..., Awaitable[list[dict]]],
    *,
    suppressed: dict[str, DataQualityResolutions],
    resolutions: dict[str, DataQualityResolutions],
    include_resolved: bool,
    q: str | None,
    severity: str | None,
    entity_type: str | None,
) -> int:
    """Count matching open issues in one check by scanning SQL pages."""
    total = 0
    raw_offset = 0
    batch = 500
    while True:
        raw = await sample_fn(session, limit=batch, offset=raw_offset)
        if not raw:
            break
        raw_offset += len(raw)
        for issue in raw:
            if not _filter_issue(issue, q=q, severity=severity, entity_type=entity_type):
                continue
            annotated = _keep_open_issue(
                issue,
                suppressed=suppressed,
                resolutions=resolutions,
                include_resolved=include_resolved,
            )
            if annotated is not None:
                total += 1
        if len(raw) < batch:
            break
    return total


async def list_data_quality_issues(
    session: AsyncSession,
    *,
    q: str | None = None,
    severity: str | None = None,
    check_id: str | None = None,
    entity_type: str | None = None,
    include_resolved: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """List DQ findings with true server-side pagination.

    Checks are merged in severity order (ERROR → WARNING → INFO). Totals always
    reflect the full matching open set; each page is fetched via SQL offset/limit
    (with overscan only to honor suppressions and text filters).
    """
    page, page_size = _clamp_page(page, page_size)
    if check_id and check_id not in _CATALOG_BY_ID and check_id != "ALL":
        raise ValueError(f"Unknown check_id: {check_id}")

    selected = [
        c
        for c in CHECK_CATALOG
        if (not check_id or check_id == "ALL" or c["check_id"] == check_id)
        and c["check_id"] in _CHECK_FNS
    ]
    # Catalog-level narrowing when filters map cleanly onto check metadata.
    if severity and severity.upper() != "ALL":
        selected = [c for c in selected if c["severity"] == severity.upper()]
    if entity_type and entity_type != "ALL" and not (q and q.strip()):
        selected = [c for c in selected if c["entity_type"] == entity_type]

    selected_sorted = sorted(
        selected, key=lambda c: (_severity_rank(c["severity"]), c["check_id"])
    )

    resolutions = await _load_resolutions_by_key(session)
    suppressed = {
        k: v
        for k, v in resolutions.items()
        if str(v.status or "").lower() in SUPPRESSED_RESOLUTION_STATUSES
    }

    # Text search still needs post-filter scanning; severity/entity are catalog-narrowed above.
    needs_scan_total = bool(q and q.strip())

    check_open_counts: list[tuple[dict[str, Any], int, Callable[..., Awaitable[list[dict]]]]] = []
    total = 0
    for meta in selected_sorted:
        count_fn, sample_fn = _CHECK_FNS[meta["check_id"]]
        if needs_scan_total:
            count = await _count_matching_in_check(
                session,
                sample_fn,
                suppressed=suppressed,
                resolutions=resolutions,
                include_resolved=include_resolved,
                q=q,
                severity=None,  # already narrowed
                entity_type=entity_type if (q and q.strip()) else None,
            )
        else:
            raw_count = await count_fn(session)
            suppressed_n = (
                0
                if include_resolved
                else await _count_suppressed_for_check(session, meta["check_id"])
            )
            count = raw_count if include_resolved else max(0, raw_count - suppressed_n)
        check_open_counts.append((meta, count, sample_fn))
        total += count

    skip = (page - 1) * page_size
    need = page_size
    items: list[dict[str, Any]] = []
    for _meta, count, sample_fn in check_open_counts:
        if need <= 0:
            break
        if count <= 0:
            continue
        if skip >= count:
            skip -= count
            continue
        chunk = await _fetch_matching_slice(
            session,
            sample_fn,
            match_offset=skip,
            limit=need,
            suppressed=suppressed,
            resolutions=resolutions,
            include_resolved=include_resolved,
            q=q,
            severity=None,
            entity_type=entity_type if (q and q.strip()) else None,
        )
        skip = 0
        items.extend(chunk)
        need = page_size - len(items)

    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
        "schema_notes": {
            **SCHEMA_NOTES,
            "note": (
                "Open totals subtract persisted resolved/wont_fix resolutions; "
                "list pages use severity-ordered SQL pagination across checks."
            ),
        },
        "computed_at": _iso_now(),
    }


async def export_data_quality_issues(
    session: AsyncSession,
    *,
    q: str | None = None,
    severity: str | None = None,
    check_id: str | None = None,
    entity_type: str | None = None,
    include_resolved: bool = False,
    max_rows: int = EXPORT_MAX_ROWS,
) -> dict[str, Any]:
    max_rows = min(EXPORT_MAX_ROWS, max(1, int(max_rows or EXPORT_MAX_ROWS)))
    selected = [
        c
        for c in CHECK_CATALOG
        if not check_id or check_id == "ALL" or c["check_id"] == check_id
    ]
    resolutions = await _load_resolutions_by_key(session)
    suppressed = {
        k: v
        for k, v in resolutions.items()
        if str(v.status or "").lower() in SUPPRESSED_RESOLUTION_STATUSES
    }
    items: list[dict[str, Any]] = []
    exact_total = 0
    for meta in sorted(selected, key=lambda c: (_severity_rank(c["severity"]), c["check_id"])):
        count_fn, sample_fn = _CHECK_FNS[meta["check_id"]]
        raw_count = await count_fn(session)
        suppressed_n = 0 if include_resolved else await _count_suppressed_for_check(
            session, meta["check_id"]
        )
        exact_total += raw_count if include_resolved else max(0, raw_count - suppressed_n)
        remaining = max_rows - len(items)
        if remaining <= 0:
            continue
        samples = await sample_fn(session, limit=min(remaining * 3, ISSUE_SAMPLE_CAP), offset=0)
        for i in samples:
            if len(items) >= max_rows:
                break
            if not _filter_issue(i, q=q, severity=severity, entity_type=entity_type):
                continue
            annotated = _keep_open_issue(
                i,
                suppressed=suppressed,
                resolutions=resolutions,
                include_resolved=include_resolved,
            )
            if annotated is not None:
                items.append(annotated)
    return {
        "items": items[:max_rows],
        "total": exact_total,
        "exported": min(len(items), max_rows),
        "truncated": exact_total > len(items[:max_rows]),
        "max_rows": max_rows,
        "schema_notes": SCHEMA_NOTES,
        "computed_at": _iso_now(),
    }


async def list_data_quality_filter_options(session: AsyncSession) -> dict[str, Any]:
    _ = session  # options are catalog-driven; session kept for API symmetry
    return {
        "severities": ["ERROR", "WARNING", "INFO"],
        "check_ids": [c["check_id"] for c in CHECK_CATALOG],
        "categories": sorted({c["category"] for c in CHECK_CATALOG}),
        "entity_types": sorted({c["entity_type"] for c in CHECK_CATALOG}),
        "resolution_statuses": sorted(ALLOWED_RESOLUTION_STATUSES),
        "unsupported_checks": UNSUPPORTED_CHECKS,
        "schema_notes": SCHEMA_NOTES,
    }


async def list_data_quality_resolutions(
    session: AsyncSession,
    *,
    q: str | None = None,
    status: str | None = None,
    issue_type: str | None = None,
    entity_type: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = []
    if status and status.upper() != "ALL":
        cleaned = status.strip().lower()
        if cleaned not in ALLOWED_RESOLUTION_STATUSES:
            raise ValueError(
                f"status must be one of: {', '.join(sorted(ALLOWED_RESOLUTION_STATUSES))}"
            )
        filters.append(DataQualityResolutions.status == cleaned)
    if issue_type and issue_type != "ALL":
        filters.append(DataQualityResolutions.issue_type == issue_type)
    if entity_type and entity_type != "ALL":
        filters.append(DataQualityResolutions.entity_type == entity_type)
    if q:
        needle = f"%{q.strip()}%"
        filters.append(
            or_(
                DataQualityResolutions.issue_key.ilike(needle),
                DataQualityResolutions.issue_type.ilike(needle),
                DataQualityResolutions.entity_id.ilike(needle),
                DataQualityResolutions.resolution_note.ilike(needle),
                DataQualityResolutions.acting_username.ilike(needle),
            )
        )

    base = select(DataQualityResolutions)
    count_stmt = select(func.count()).select_from(DataQualityResolutions)
    if filters:
        base = base.where(*filters)
        count_stmt = count_stmt.where(*filters)

    total = await _scalar_count(session, count_stmt)
    rows = (
        await session.execute(
            base.order_by(
                DataQualityResolutions.updated_at.desc(),
                DataQualityResolutions.resolution_id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()
    return {
        "items": [serialize_resolution(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "schema_notes": SCHEMA_NOTES,
    }


async def resolve_data_quality_issue(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    issue_id: str | None = None,
    status: str = "resolved",
    reason: str,
    confirm: bool = False,
    resolution_note: str | None = None,
    issue_key: str | None = None,
    issue_type: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """Upsert a resolution by unique issue_key; audit in the same transaction."""
    if not confirm:
        raise ValueError("confirm=true is required to persist a data-quality resolution.")
    cleaned_reason = (reason or "").strip()
    if len(cleaned_reason) < 3:
        raise ValueError("reason must be at least 3 non-whitespace characters.")

    cleaned_status = (status or "resolved").strip().lower()
    if cleaned_status not in ALLOWED_RESOLUTION_STATUSES:
        raise ValueError(
            f"status must be one of: {', '.join(sorted(ALLOWED_RESOLUTION_STATUSES))}"
        )

    key = (issue_key or issue_id or "").strip()
    if not key:
        raise ValueError("issue_key (or issue_id path) is required.")

    parsed_check, parsed_etype, parsed_eid = _parse_issue_key(key)
    final_issue_type = (issue_type or parsed_check).strip()
    final_entity_type = (entity_type or parsed_etype or "").strip() or None
    final_entity_id = (
        str(entity_id).strip()
        if entity_id is not None and str(entity_id).strip()
        else (str(parsed_eid) if parsed_eid is not None else None)
    )

    if final_issue_type not in _CATALOG_BY_ID and final_issue_type not in {
        c["check_id"] for c in UNSUPPORTED_CHECKS
    }:
        # Allow resolving catalogued checks; reject unknown keys to avoid junk rows.
        if parsed_check not in _CATALOG_BY_ID:
            raise ValueError(f"Unknown check_id in issue_key: {parsed_check}")

    existing = (
        await session.execute(
            select(DataQualityResolutions)
            .where(DataQualityResolutions.issue_key == key)
            .with_for_update()
        )
    ).scalar_one_or_none()

    now = datetime.now(timezone.utc)
    note = (resolution_note or cleaned_reason).strip() or None
    actor_id = int(acting_root_admin["root_admin_id"])
    actor_name = str(acting_root_admin["username"])

    previous_value: dict[str, Any] | None = None
    if existing is None:
        row = DataQualityResolutions(
            issue_key=key,
            issue_type=final_issue_type,
            entity_type=final_entity_type,
            entity_id=final_entity_id,
            status=cleaned_status,
            resolution_note=note,
            acting_root_admin_id=actor_id,
            acting_username=actor_name,
            resolved_at=now,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        action = "data_quality.resolve.create"
    else:
        previous_value = serialize_resolution(existing)
        existing.status = cleaned_status
        existing.resolution_note = note
        existing.issue_type = final_issue_type
        if final_entity_type is not None:
            existing.entity_type = final_entity_type
        if final_entity_id is not None:
            existing.entity_id = final_entity_id
        existing.acting_root_admin_id = actor_id
        existing.acting_username = actor_name
        existing.updated_at = now
        if cleaned_status in SUPPRESSED_RESOLUTION_STATUSES:
            existing.resolved_at = now
        row = existing
        action = "data_quality.resolve.update"

    await session.flush()
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action=action,
        entity_type="data_quality_resolution",
        entity_id=int(row.resolution_id),
        previous_value=previous_value,
        updated_value={
            **serialize_resolution(row),
            "issue_key": key,
        },
        reason=cleaned_reason,
        outcome="SUCCESS",
    )
    await session.commit()
    await session.refresh(row)
    return {
        "resolution": serialize_resolution(row),
        "issue_key": key,
        "suppressed": cleaned_status in SUPPRESSED_RESOLUTION_STATUSES,
        "schema_notes": SCHEMA_NOTES,
    }


async def audit_ac_district_boundary(
    session: AsyncSession,
    ac_no: int,
    *,
    include_geojson: bool = False,
    threshold_pct: float = AC_DISTRICT_MISMATCH_MIN_PCT,
) -> dict[str, Any] | None:
    """Read-only AC-wise spatial audit comparing stored AC geometry against its district."""
    geojson_select = (
        ", ST_AsGeoJSON(ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))) AS outside_geojson"
        if include_geojson
        else ""
    )
    row = (
        await session.execute(
            text(
                f"""
                SELECT a.ac_no,
                       a.name AS ac_name,
                       a.district_code,
                       d.name AS district_name,
                       d.district_lgd,
                       a.gis_boundary IS NOT NULL AS has_ac_boundary,
                       d.gis_boundary IS NOT NULL AS has_district_boundary,
                       CASE WHEN a.gis_boundary IS NOT NULL
                            THEN ST_Area(a.gis_boundary::geography) / 1e6
                            ELSE 0.0 END AS ac_total_km2,
                       CASE WHEN d.gis_boundary IS NOT NULL
                            THEN ST_Area(d.gis_boundary::geography) / 1e6
                            ELSE 0.0 END AS district_total_km2,
                       CASE WHEN a.gis_boundary IS NOT NULL AND d.gis_boundary IS NOT NULL
                            THEN ST_Area(ST_Intersection(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography) / 1e6
                            ELSE 0.0 END AS intersection_km2,
                       CASE WHEN a.gis_boundary IS NOT NULL AND d.gis_boundary IS NOT NULL
                            THEN ST_Area(ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography) / 1e6
                            ELSE 0.0 END AS outside_km2
                       {geojson_select}
                FROM ac a
                LEFT JOIN districts d ON d.district_code = a.district_code
                WHERE a.ac_no = :ac_no
                """
            ),
            {"ac_no": int(ac_no)},
        )
    ).mappings().first()

    if row is None:
        return None

    ac_total = float(row["ac_total_km2"] or 0.0)
    inter_km2 = float(row["intersection_km2"] or 0.0)
    outside_km2 = float(row["outside_km2"] or 0.0)
    outside_pct = (outside_km2 / ac_total * 100.0) if ac_total > 0 else 0.0
    flagged = bool(
        row["has_ac_boundary"]
        and row["has_district_boundary"]
        and outside_pct >= float(threshold_pct)
    )

    outside_by_district: list[dict[str, Any]] = []
    contributing_villages: list[dict[str, Any]] = []

    if row["has_ac_boundary"] and row["has_district_boundary"] and outside_km2 > 0.01:
        ext_dist_rows = (
            await session.execute(
                text(
                    """
                    WITH ext AS (
                        SELECT ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary)) AS geom
                        FROM ac a
                        JOIN districts d ON d.district_code = a.district_code
                        WHERE a.ac_no = :ac_no
                    )
                    SELECT d.district_code,
                           d.district_lgd,
                           d.name AS district_name,
                           ST_Area(ST_Intersection(ext.geom, ST_MakeValid(d.gis_boundary))::geography) / 1e6 AS outside_in_district_km2
                    FROM ext
                    JOIN districts d ON ST_Intersects(ext.geom, d.gis_boundary)
                    WHERE ST_Area(ST_Intersection(ext.geom, ST_MakeValid(d.gis_boundary))::geography) / 1e6 > 0.01
                    ORDER BY outside_in_district_km2 DESC, d.district_code ASC
                    """
                ),
                {"ac_no": int(ac_no)},
            )
        ).mappings().all()
        outside_by_district = [
            {
                "district_code": int(r["district_code"]),
                "district_lgd": int(r["district_lgd"]) if r["district_lgd"] is not None else None,
                "district_name": r["district_name"],
                "outside_km2": round(float(r["outside_in_district_km2"] or 0.0), 4),
            }
            for r in ext_dist_rows
        ]

        vb_rows = (
            await session.execute(
                text(
                    """
                    WITH ext AS (
                        SELECT ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary)) AS geom
                        FROM ac a
                        JOIN districts d ON d.district_code = a.district_code
                        WHERE a.ac_no = :ac_no
                    )
                    SELECT vb.objectid,
                           vb.name,
                           vb.ac_no,
                           vb.district_code,
                           vb.vil_lgd,
                           vb.village_id,
                           ST_Area(vb.gis_object::geography) / 1e6 AS vb_area_km2,
                           ST_Area(ST_Intersection(ST_MakeValid(vb.gis_object), ext.geom)::geography) / 1e6 AS overlap_ext_km2
                    FROM village_boundaries vb, ext
                    WHERE vb.gis_object IS NOT NULL
                      AND ST_Intersects(vb.gis_object, ext.geom)
                      AND ST_Area(ST_Intersection(ST_MakeValid(vb.gis_object), ext.geom)::geography) / 1e6 > 0.01
                    ORDER BY overlap_ext_km2 DESC, vb.objectid ASC
                    """
                ),
                {"ac_no": int(ac_no)},
            )
        ).mappings().all()
        contributing_villages = [
            {
                "objectid": int(r["objectid"]),
                "name": r["name"],
                "ac_no": int(r["ac_no"]) if r["ac_no"] is not None else None,
                "district_code": int(r["district_code"]) if r["district_code"] is not None else None,
                "vil_lgd": int(r["vil_lgd"]) if r["vil_lgd"] is not None else None,
                "village_id": int(r["village_id"]) if r["village_id"] is not None else None,
                "vb_area_km2": round(float(r["vb_area_km2"] or 0.0), 4),
                "overlap_ext_km2": round(float(r["overlap_ext_km2"] or 0.0), 4),
            }
            for r in vb_rows
        ]

    payload: dict[str, Any] = {
        "check_id": "AC_DISTRICT_BOUNDARY_MISMATCH",
        "issue_key": f"AC_DISTRICT_BOUNDARY_MISMATCH:ac:{int(row['ac_no'])}",
        "ac_no": int(row["ac_no"]),
        "ac_name": row["ac_name"],
        "district_code": int(row["district_code"]) if row["district_code"] is not None else None,
        "district_name": row["district_name"],
        "district_lgd": int(row["district_lgd"]) if row["district_lgd"] is not None else None,
        "has_ac_boundary": bool(row["has_ac_boundary"]),
        "has_district_boundary": bool(row["has_district_boundary"]),
        "ac_total_km2": round(ac_total, 4),
        "district_total_km2": round(float(row["district_total_km2"] or 0.0), 4),
        "intersection_km2": round(inter_km2, 4),
        "outside_km2": round(outside_km2, 4),
        "outside_pct": round(outside_pct, 2),
        "threshold_pct": float(threshold_pct),
        "mismatch_flagged": flagged,
        "outside_by_district": outside_by_district,
        "contributing_villages": contributing_villages,
        "computed_at": _iso_now(),
    }
    if include_geojson:
        raw_gj = row.get("outside_geojson")
        payload["outside_geojson"] = json.loads(raw_gj) if raw_gj else None
    return payload
