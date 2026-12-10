"""Root Admin data-quality checks — computed from live schema, no fake scores.

Resolution / "mark reviewed" is not persisted (no issue table). Auto-fix is
disabled; correct data through the corresponding entity-management module.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Awaitable

from sqlalchemy import String, and_, cast, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from electoral_db.models import (
    BoothResults,
    CallCentreUser,
    ElectionBooths,
    PollingStations,
    UserRoleAssignments,
    VillageBoundaries,
    VillageBoundaryCsvMatchReview,
    Villages,
)

MAX_PAGE_SIZE = 100
EXPORT_MAX_ROWS = 5000
ISSUE_SAMPLE_CAP = 500  # per-check sample ceiling for unfiltered merges

RESOLVE_DISABLED_REASON = (
    "Data quality findings are computed from live database state and cannot be "
    "marked resolved in a persistent store without an approved issue table. "
    "Correct the underlying entity through its management module."
)

UNSUPPORTED_CHECKS = [
    {
        "check_id": "PS_MISSING_STATION_CODE",
        "reason": "polling_stations.station_code does not exist in the active schema.",
    },
    {
        "check_id": "BOOTH_URBAN_WARD_MAPPING",
        "reason": "urban_wards / area_type / ward_id are not available in the active schema.",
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
        "category": "Missing Locality Mapping",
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
]

_CATALOG_BY_ID = {c["check_id"]: c for c in CHECK_CATALOG}

SCHEMA_NOTES: dict[str, Any] = {
    "quality_available": True,
    "fabricated_scores": False,
    "resolution_persistent": False,
    "auto_resolve_allowed": False,
    "resolve_disabled_reason": RESOLVE_DISABLED_REASON,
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
    return {
        "id": f"{check['check_id']}:{check['entity_type']}:{entity_id}",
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
        "detected_at": _iso_now(),
    }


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
        count = await count_fn(session)
        checks_out.append(
            {
                "check_id": check_id,
                "severity": meta["severity"],
                "category": meta["category"],
                "count": count,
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


async def list_data_quality_issues(
    session: AsyncSession,
    *,
    q: str | None = None,
    severity: str | None = None,
    check_id: str | None = None,
    entity_type: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    selected = [
        c
        for c in CHECK_CATALOG
        if not check_id or check_id == "ALL" or c["check_id"] == check_id
    ]
    if check_id and check_id not in _CATALOG_BY_ID and check_id != "ALL":
        raise ValueError(f"Unknown check_id: {check_id}")

    # When a single check is selected, paginate in SQL.
    if check_id and check_id in _CHECK_FNS:
        count_fn, sample_fn = _CHECK_FNS[check_id]
        total = await count_fn(session)
        # Fetch a window then apply q/entity/severity filters (usually no-ops for single check).
        raw = await sample_fn(session, limit=page_size * 3, offset=(page - 1) * page_size)
        items = [
            i
            for i in raw
            if _filter_issue(i, q=q, severity=severity, entity_type=entity_type)
        ][:page_size]
        if q or (severity and severity != "ALL") or (entity_type and entity_type != "ALL"):
            # Filtered totals require a bounded sample recount for honesty.
            sample_all = await sample_fn(session, limit=ISSUE_SAMPLE_CAP, offset=0)
            total = sum(
                1
                for i in sample_all
                if _filter_issue(i, q=q, severity=severity, entity_type=entity_type)
            )
        return {
            "items": items,
            "page": page,
            "page_size": page_size,
            "total": total,
            "schema_notes": SCHEMA_NOTES,
            "computed_at": _iso_now(),
        }

    # Multi-check: severity-ordered merge with per-check sample caps.
    selected_sorted = sorted(selected, key=lambda c: (_severity_rank(c["severity"]), c["check_id"]))
    merged: list[dict[str, Any]] = []
    total = 0
    for meta in selected_sorted:
        count_fn, sample_fn = _CHECK_FNS[meta["check_id"]]
        count = await count_fn(session)
        samples = await sample_fn(session, limit=min(ISSUE_SAMPLE_CAP, max(page_size * 2, 50)), offset=0)
        filtered = [
            i
            for i in samples
            if _filter_issue(i, q=q, severity=severity, entity_type=entity_type)
        ]
        # Approximate total: if filters active use filtered sample size; else use SQL count.
        if q or (severity and severity != "ALL") or (entity_type and entity_type != "ALL"):
            total += len(filtered) if count > ISSUE_SAMPLE_CAP and len(filtered) == len(samples) else len(filtered)
            # If we hit sample cap with no text/entity filter, prefer SQL count for severity-only.
            if not q and not entity_type and severity and severity.upper() == meta["severity"]:
                total = total - len(filtered) + count
            elif not q and not entity_type and (not severity or severity.upper() == "ALL"):
                total = total - len(filtered) + count
        else:
            total += count
        merged.extend(filtered)

    start = (page - 1) * page_size
    items = merged[start : start + page_size]
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "schema_notes": {
            **SCHEMA_NOTES,
            "multi_check_sample_cap_per_check": ISSUE_SAMPLE_CAP,
            "note": (
                "Unfiltered multi-check totals use exact SQL counts; "
                "merged item pages are sampled per check for performance."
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
    max_rows: int = EXPORT_MAX_ROWS,
) -> dict[str, Any]:
    max_rows = min(EXPORT_MAX_ROWS, max(1, int(max_rows or EXPORT_MAX_ROWS)))
    selected = [
        c
        for c in CHECK_CATALOG
        if not check_id or check_id == "ALL" or c["check_id"] == check_id
    ]
    items: list[dict[str, Any]] = []
    exact_total = 0
    for meta in sorted(selected, key=lambda c: (_severity_rank(c["severity"]), c["check_id"])):
        count_fn, sample_fn = _CHECK_FNS[meta["check_id"]]
        count = await count_fn(session)
        exact_total += count
        remaining = max_rows - len(items)
        if remaining <= 0:
            continue
        samples = await sample_fn(session, limit=remaining, offset=0)
        items.extend(
            i
            for i in samples
            if _filter_issue(i, q=q, severity=severity, entity_type=entity_type)
        )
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
        "unsupported_checks": UNSUPPORTED_CHECKS,
        "schema_notes": SCHEMA_NOTES,
    }
