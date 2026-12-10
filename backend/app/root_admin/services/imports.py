"""Root Admin bulk import staging — upload/validate/abort only.

Promotion into electoral tables and production refresh stay disabled (501).
Batch counters and source_file are derived from staging_election_csv.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from sqlalchemy import String, and_, cast, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from electoral_db.models import Ac, Elections, ImportBatches, StagingElectionCsv

from .audit import record_admin_audit

MAX_PAGE_SIZE = 100
EXPORT_MAX_ROWS = 5000
UPLOAD_MAX_ROWS = 5000
_SOURCE_FILE_SAFE = re.compile(r"^[A-Za-z0-9._-]+$")

ALLOWED_STATUSES = frozenset({"loading", "validated", "completed", "failed"})

COMMIT_DISABLED_REASON = (
    "Staging → electoral table promotion requires an approved mapping policy, "
    "duplicate handling, and transactional semantics. Not enabled in Phase 8."
)
REFRESH_DISABLED_REASON = (
    "Production database refresh is an ops-only procedure "
    "(scripts/database/refresh_database.py) and is not available through Root Admin APIs."
)
GEOJSON_DISABLED_REASON = (
    "GeoJSON / boundary import has no staging table in the active schema; "
    "GIS writes remain approval-gated."
)

SCHEMA_NOTES: dict[str, Any] = {
    "staging_table": "staging_election_csv",
    "batch_table": "import_batches",
    "allowed_statuses": sorted(ALLOWED_STATUSES),
    "derived_fields": ["source_file", "total_rows"],
    "commit_allowed": False,
    "commit_disabled_reason": COMMIT_DISABLED_REASON,
    "refresh_allowed": False,
    "refresh_disabled_reason": REFRESH_DISABLED_REASON,
    "geojson_import_allowed": False,
    "geojson_disabled_reason": GEOJSON_DISABLED_REASON,
    "upload_max_rows": UPLOAD_MAX_ROWS,
    "export_max_rows": EXPORT_MAX_ROWS,
}


def _sanitize_source_file(source_file: str | None) -> str:
    """Keep only a basename metadata label — never a path for filesystem ops."""
    raw = (source_file or "").strip()
    if not raw:
        raise ValueError("source_file is required.")
    name = PureWindowsPath(raw).name or PurePosixPath(raw).name
    name = name.strip().replace("\x00", "")
    if not name or name in {".", ".."} or not _SOURCE_FILE_SAFE.match(name):
        raise ValueError(
            "source_file must be a simple basename (letters, digits, . _ - only)."
        )
    if len(name) > 255:
        raise ValueError("source_file must be at most 255 characters.")
    return name


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or 50)))
    return page, page_size


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.isoformat()


def _as_text(column):
    return cast(column, String)


async def _scalar_count(session: AsyncSession, stmt: Select) -> int:
    return int((await session.execute(stmt)).scalar_one() or 0)


def _batch_filters(
    *,
    q: str | None = None,
    election_id: int | None = None,
    status: str | None = None,
) -> list[Any]:
    clauses: list[Any] = []
    if election_id is not None:
        clauses.append(ImportBatches.election_id == int(election_id))
    if status and status != "ALL":
        clauses.append(ImportBatches.status == status.strip().lower())
    if q:
        needle = f"%{q.strip()}%"
        # Search against batch_id text and status; source_file lives on staging.
        clauses.append(
            or_(
                _as_text(ImportBatches.batch_id).ilike(needle),
                ImportBatches.status.ilike(needle),
            )
        )
    return clauses


async def _derived_for_batches(
    session: AsyncSession, batch_ids: list[int]
) -> dict[int, dict[str, Any]]:
    if not batch_ids:
        return {}
    rows = (
        await session.execute(
            select(
                StagingElectionCsv.batch_id,
                func.count().label("total_rows"),
                func.min(StagingElectionCsv.source_file).label("source_file"),
            )
            .where(StagingElectionCsv.batch_id.in_(batch_ids))
            .group_by(StagingElectionCsv.batch_id)
        )
    ).all()
    return {
        int(r.batch_id): {
            "total_rows": int(r.total_rows or 0),
            "source_file": r.source_file,
        }
        for r in rows
    }


def _serialize_batch(row: Any, derived: dict[str, Any] | None = None) -> dict[str, Any]:
    derived = derived or {}
    return {
        "batch_id": int(row.batch_id),
        "election_id": int(row.election_id) if row.election_id is not None else None,
        "started_at": _iso(row.started_at),
        "status": row.status,
        "source_file": derived.get("source_file"),
        "total_rows": int(derived.get("total_rows") or 0),
        # Persisted counters do not exist; expose nulls for UI honesty.
        "imported_rows": None,
        "failed_rows": None,
        "completed_at": None,
        "schema_notes": {
            "commit_allowed": False,
            "derived_from_staging": True,
        },
    }


def _serialize_staging(row: Any) -> dict[str, Any]:
    return {
        "staging_id": int(row.staging_id),
        "batch_id": int(row.batch_id),
        "source_file": row.source_file,
        "ac_no": row.ac_no,
        "ac_name": row.ac_name,
        "booth_no": row.booth_no,
        "village": row.village,
        "station_name_raw": row.station_name_raw,
        "station_name_norm": row.station_name_norm,
        "village_confidence": row.village_confidence,
        "electors": row.electors,
        "votes_polled": row.votes_polled,
        "valid_votes": row.valid_votes,
        "votes_bjp": row.votes_bjp,
        "votes_rld": row.votes_rld,
        "votes_itemised": row.votes_itemised,
        "votes_other_nota": row.votes_other_nota,
        "share_bjp": row.share_bjp,
        "share_rld": row.share_rld,
        "source_line": int(row.source_line) if row.source_line is not None else None,
    }


async def list_import_batches(
    session: AsyncSession,
    *,
    q: str | None = None,
    election_id: int | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    clauses = _batch_filters(q=q, election_id=election_id, status=status)
    where = and_(*clauses) if clauses else True

    total = await _scalar_count(
        session, select(func.count()).select_from(ImportBatches).where(where)
    )
    rows = (
        await session.execute(
            select(ImportBatches)
            .where(where)
            .order_by(ImportBatches.started_at.desc(), ImportBatches.batch_id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    derived = await _derived_for_batches(session, [int(r.batch_id) for r in rows])
    # Optional q match against source_file: filter in Python after derive when q set.
    items = [_serialize_batch(r, derived.get(int(r.batch_id))) for r in rows]
    if q:
        needle = q.strip().lower()
        items = [
            i
            for i in items
            if needle in str(i.get("source_file") or "").lower()
            or needle in str(i["batch_id"])
            or needle in str(i.get("status") or "").lower()
        ]

    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "schema_notes": SCHEMA_NOTES,
    }


async def get_import_batch(session: AsyncSession, batch_id: int) -> dict[str, Any] | None:
    row = (
        await session.execute(
            select(ImportBatches).where(ImportBatches.batch_id == int(batch_id))
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    derived = await _derived_for_batches(session, [int(batch_id)])
    detail = _serialize_batch(row, derived.get(int(batch_id)))
    detail["schema_notes"] = SCHEMA_NOTES
    return detail


async def list_staging_rows(
    session: AsyncSession,
    batch_id: int,
    *,
    q: str | None = None,
    ac_no: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    batch = await get_import_batch(session, batch_id)
    if batch is None:
        raise ValueError(f"Import batch batch_id={batch_id} was not found.")

    clauses: list[Any] = [StagingElectionCsv.batch_id == int(batch_id)]
    if ac_no and ac_no != "ALL":
        clauses.append(StagingElectionCsv.ac_no == str(ac_no))
    if q:
        needle = f"%{q.strip()}%"
        clauses.append(
            or_(
                StagingElectionCsv.ac_no.ilike(needle),
                StagingElectionCsv.ac_name.ilike(needle),
                StagingElectionCsv.booth_no.ilike(needle),
                StagingElectionCsv.village.ilike(needle),
                StagingElectionCsv.station_name_raw.ilike(needle),
                StagingElectionCsv.source_file.ilike(needle),
            )
        )
    where = and_(*clauses)
    total = await _scalar_count(
        session, select(func.count()).select_from(StagingElectionCsv).where(where)
    )
    rows = (
        await session.execute(
            select(StagingElectionCsv)
            .where(where)
            .order_by(
                StagingElectionCsv.source_line.asc().nulls_last(),
                StagingElectionCsv.staging_id.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()
    return {
        "batch": batch,
        "items": [_serialize_staging(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "schema_notes": SCHEMA_NOTES,
    }


async def export_import_batches(
    session: AsyncSession,
    *,
    q: str | None = None,
    election_id: int | None = None,
    status: str | None = None,
    max_rows: int = EXPORT_MAX_ROWS,
) -> dict[str, Any]:
    max_rows = min(EXPORT_MAX_ROWS, max(1, int(max_rows or EXPORT_MAX_ROWS)))
    listed = await list_import_batches(
        session,
        q=q,
        election_id=election_id,
        status=status,
        page=1,
        page_size=max_rows,
    )
    # Re-fetch up to max_rows without page clamp issues: run direct query.
    clauses = _batch_filters(q=None, election_id=election_id, status=status)
    where = and_(*clauses) if clauses else True
    rows = (
        await session.execute(
            select(ImportBatches)
            .where(where)
            .order_by(ImportBatches.started_at.desc(), ImportBatches.batch_id.desc())
            .limit(max_rows)
        )
    ).scalars().all()
    derived = await _derived_for_batches(session, [int(r.batch_id) for r in rows])
    items = [_serialize_batch(r, derived.get(int(r.batch_id))) for r in rows]
    if q:
        needle = q.strip().lower()
        items = [
            i
            for i in items
            if needle in str(i.get("source_file") or "").lower()
            or needle in str(i["batch_id"])
            or needle in str(i.get("status") or "").lower()
        ]
    total = listed["total"]
    return {
        "items": items[:max_rows],
        "total": total,
        "exported": min(len(items), max_rows),
        "truncated": total > len(items[:max_rows]),
        "max_rows": max_rows,
        "schema_notes": SCHEMA_NOTES,
    }


async def export_staging_rows(
    session: AsyncSession,
    batch_id: int,
    *,
    max_rows: int = EXPORT_MAX_ROWS,
) -> dict[str, Any]:
    max_rows = min(EXPORT_MAX_ROWS, max(1, int(max_rows or EXPORT_MAX_ROWS)))
    listed = await list_staging_rows(session, batch_id, page=1, page_size=max_rows)
    return {
        "batch": listed["batch"],
        "items": listed["items"][:max_rows],
        "total": listed["total"],
        "exported": min(len(listed["items"]), max_rows),
        "truncated": listed["total"] > max_rows,
        "max_rows": max_rows,
        "schema_notes": SCHEMA_NOTES,
    }


async def list_import_filter_options(session: AsyncSession) -> dict[str, Any]:
    statuses = (
        await session.execute(
            select(ImportBatches.status).distinct().order_by(ImportBatches.status.asc())
        )
    ).scalars().all()
    elections = (
        await session.execute(
            select(Elections.election_id, Elections.election_year, Elections.election_name)
            .order_by(Elections.election_year.desc(), Elections.election_id.desc())
            .limit(200)
        )
    ).all()
    return {
        "statuses": [s for s in statuses if s] or sorted(ALLOWED_STATUSES),
        "allowed_statuses": sorted(ALLOWED_STATUSES),
        "elections": [
            {
                "election_id": int(r.election_id),
                "election_year": r.election_year,
                "election_name": r.election_name,
            }
            for r in elections
        ],
        "schema_notes": SCHEMA_NOTES,
    }


def _normalize_station(name: str | None) -> str | None:
    if not name:
        return None
    return name.strip().upper() or None


async def create_import_batch(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    election_id: int | None,
    source_file: str,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    if not rows:
        raise ValueError("At least one staging row is required.")
    if len(rows) > UPLOAD_MAX_ROWS:
        raise ValueError(f"Upload limited to {UPLOAD_MAX_ROWS} rows per batch.")

    source_file = _sanitize_source_file(source_file)

    if election_id is not None:
        exists = (
            await session.execute(
                select(Elections.election_id).where(Elections.election_id == int(election_id))
            )
        ).scalar_one_or_none()
        if exists is None:
            raise ValueError(f"election_id={election_id} was not found.")

    batch = ImportBatches(
        election_id=int(election_id) if election_id is not None else None,
        status="loading",
    )
    session.add(batch)
    await session.flush()

    for idx, raw in enumerate(rows):
        station_raw = (raw.get("station_name_raw") or "").strip() or None
        station_norm = raw.get("station_name_norm") or _normalize_station(station_raw)
        session.add(
            StagingElectionCsv(
                batch_id=int(batch.batch_id),
                source_file=source_file,
                ac_no=(str(raw["ac_no"]).strip() if raw.get("ac_no") is not None else None) or None,
                ac_name=(str(raw["ac_name"]).strip() if raw.get("ac_name") is not None else None) or None,
                booth_no=(str(raw["booth_no"]).strip() if raw.get("booth_no") is not None else None) or None,
                village=(str(raw["village"]).strip() if raw.get("village") is not None else None) or None,
                station_name_raw=station_raw,
                station_name_norm=station_norm,
                village_confidence=(
                    str(raw["village_confidence"]).strip()
                    if raw.get("village_confidence") is not None
                    else None
                )
                or None,
                electors=(str(raw["electors"]).strip() if raw.get("electors") is not None else None) or None,
                votes_polled=(
                    str(raw["votes_polled"]).strip() if raw.get("votes_polled") is not None else None
                )
                or None,
                valid_votes=(
                    str(raw["valid_votes"]).strip() if raw.get("valid_votes") is not None else None
                )
                or None,
                votes_bjp=(str(raw["votes_bjp"]).strip() if raw.get("votes_bjp") is not None else None) or None,
                votes_rld=(str(raw["votes_rld"]).strip() if raw.get("votes_rld") is not None else None) or None,
                votes_itemised=(
                    str(raw["votes_itemised"]).strip() if raw.get("votes_itemised") is not None else None
                )
                or None,
                votes_other_nota=(
                    str(raw["votes_other_nota"]).strip()
                    if raw.get("votes_other_nota") is not None
                    else None
                )
                or None,
                share_bjp=(str(raw["share_bjp"]).strip() if raw.get("share_bjp") is not None else None) or None,
                share_rld=(str(raw["share_rld"]).strip() if raw.get("share_rld") is not None else None) or None,
                source_line=int(raw["source_line"]) if raw.get("source_line") is not None else idx + 2,
            )
        )

    await session.flush()
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="IMPORT_BATCH_UPLOAD",
        entity_type="import_batch",
        entity_id=int(batch.batch_id),
        updated_value={
            "entity_label": source_file,
            "election_id": election_id,
            "row_count": len(rows),
            "status": "loading",
        },
        outcome="SUCCESS",
    )
    await session.commit()
    return await get_import_batch(session, int(batch.batch_id))  # type: ignore[return-value]


def _parse_nonneg_int(value: str | None, field: str, errors: list[str]) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        errors.append(f"{field} must be an integer")
        return None
    if n < 0:
        errors.append(f"{field} must be a non-negative integer")
        return None
    return n


async def validate_import_batch(
    session: AsyncSession,
    batch_id: int,
    *,
    acting_root_admin: dict[str, Any],
) -> dict[str, Any]:
    """Dry-run validation against live ACs; does not write electoral tables."""
    batch_row = (
        await session.execute(
            select(ImportBatches).where(ImportBatches.batch_id == int(batch_id))
        )
    ).scalar_one_or_none()
    if batch_row is None:
        raise ValueError(f"Import batch batch_id={batch_id} was not found.")

    staging = (
        await session.execute(
            select(StagingElectionCsv)
            .where(StagingElectionCsv.batch_id == int(batch_id))
            .order_by(
                StagingElectionCsv.source_line.asc().nulls_last(),
                StagingElectionCsv.staging_id.asc(),
            )
            .limit(UPLOAD_MAX_ROWS)
        )
    ).scalars().all()

    known_acs = {
        str(v)
        for v in (
            await session.execute(select(Ac.ac_no))
        ).scalars().all()
    }

    row_errors: list[dict[str, Any]] = []
    seen_booths: set[str] = set()
    valid = 0
    failed = 0

    for row in staging:
        errors: list[str] = []
        ac_no = (row.ac_no or "").strip()
        booth_no = (row.booth_no or "").strip()
        if not ac_no or ac_no not in known_acs:
            errors.append(f'Missing relationship: ac_no "{ac_no or "blank"}" not found')
        booth_int = None
        try:
            booth_int = int(booth_no) if booth_no else None
        except ValueError:
            booth_int = None
        if booth_int is None or booth_int <= 0:
            errors.append("Invalid booth_no (must be > 0)")
        else:
            key = f"{ac_no}:{booth_int}"
            if key in seen_booths:
                errors.append(f"Duplicate booth_no #{booth_int} in AC {ac_no}")
            seen_booths.add(key)

        electors = _parse_nonneg_int(row.electors, "electors", errors)
        votes_polled = _parse_nonneg_int(row.votes_polled, "votes_polled", errors)
        valid_votes = _parse_nonneg_int(row.valid_votes, "valid_votes", errors)
        if electors is not None and votes_polled is not None and votes_polled > electors:
            errors.append(f"votes_polled ({votes_polled}) > electors ({electors})")
        if votes_polled is not None and valid_votes is not None and valid_votes > votes_polled:
            errors.append("valid_votes exceeds votes_polled")

        if errors:
            failed += 1
            row_errors.append(
                {
                    "staging_id": int(row.staging_id),
                    "source_line": int(row.source_line) if row.source_line is not None else None,
                    "ac_no": ac_no,
                    "booth_no": booth_no,
                    "errors": errors,
                }
            )
        else:
            valid += 1

    previous_status = batch_row.status
    new_status = "validated" if failed == 0 and valid > 0 else "failed" if failed > 0 else "failed"
    batch_row.status = new_status
    await session.flush()
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="IMPORT_BATCH_VALIDATE",
        entity_type="import_batch",
        entity_id=int(batch_id),
        previous_value={"status": previous_status},
        updated_value={
            "status": new_status,
            "valid": valid,
            "failed": failed,
            "total": valid + failed,
            "entity_label": f"batch_id={batch_id}",
        },
        outcome="SUCCESS" if failed == 0 else "REJECTED",
        reason="Dry-run staging validation; no electoral tables modified.",
    )
    await session.commit()

    detail = await get_import_batch(session, int(batch_id))
    return {
        "batch": detail,
        "summary": {
            "total": valid + failed,
            "valid": valid,
            "failed": failed,
            "status": new_status,
        },
        "row_errors": row_errors[:500],
        "row_errors_truncated": len(row_errors) > 500,
        "schema_notes": {
            **SCHEMA_NOTES,
            "validation_persisted": False,
            "electoral_tables_modified": False,
        },
    }


async def abort_import_batch(
    session: AsyncSession,
    batch_id: int,
    *,
    acting_root_admin: dict[str, Any],
    delete_staging: bool = False,
) -> dict[str, Any]:
    batch_row = (
        await session.execute(
            select(ImportBatches).where(ImportBatches.batch_id == int(batch_id))
        )
    ).scalar_one_or_none()
    if batch_row is None:
        raise ValueError(f"Import batch batch_id={batch_id} was not found.")

    previous = {"status": batch_row.status}
    batch_row.status = "failed"
    deleted = 0
    if delete_staging:
        result = await session.execute(
            delete(StagingElectionCsv).where(StagingElectionCsv.batch_id == int(batch_id))
        )
        deleted = int(result.rowcount or 0)

    await session.flush()
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="IMPORT_BATCH_ABORT",
        entity_type="import_batch",
        entity_id=int(batch_id),
        previous_value=previous,
        updated_value={
            "status": "failed",
            "staging_deleted": delete_staging,
            "staging_rows_deleted": deleted,
            "entity_label": f"batch_id={batch_id}",
        },
        outcome="SUCCESS",
    )
    await session.commit()
    detail = await get_import_batch(session, int(batch_id))
    return {
        "batch": detail,
        "staging_rows_deleted": deleted,
        "schema_notes": SCHEMA_NOTES,
    }
