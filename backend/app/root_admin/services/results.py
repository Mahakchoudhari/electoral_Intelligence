"""Root Admin historical booth results — read + controlled corrections.

Schema facts:
- booth_results PK is booth_id (FK → election_booths)
- Party votes live in wide votes_* columns (legacy archive)
- booth_votes / votes_itemised are not in the active managed schema
- Controlled PATCH corrections append booth_result_corrections rows
- CREATE / DELETE / booth_votes normalization remain forbidden
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from electoral_db.models import (
    Ac,
    BoothResultCorrections,
    BoothResults,
    ElectionBooths,
    Elections,
)

from .audit import record_admin_audit

MAX_PAGE_SIZE = 100
EXPORT_MAX_ROWS = 5000

# Actual wide-column party vote keys present on booth_results.
PARTY_VOTE_KEYS: tuple[str, ...] = (
    "bjp",
    "rld",
    "samajwadi",
    "bsp",
    "inc",
    "aap",
    "aimim",
    "ind",
    "asp",
    "nota",
)

PARTY_DISPLAY_LABELS: dict[str, str] = {
    "bjp": "BJP",
    "rld": "RLD",
    "samajwadi": "SP",
    "bsp": "BSP",
    "inc": "INC",
    "aap": "AAP",
    "aimim": "AIMIM",
    "ind": "IND",
    "asp": "ASP",
    "nota": "NOTA",
}

# Whitelisted mutable fields for controlled corrections (wide booth_results only).
CORRECTABLE_FIELDS: tuple[str, ...] = (
    "electors",
    "votes_polled",
    "valid_votes",
    "votes_other_nota",
    *(f"votes_{key}" for key in PARTY_VOTE_KEYS),
)

BOOTH_VOTES_UNAVAILABLE_REASON = (
    "booth_votes table is not in the active managed schema; "
    "historical party totals use wide booth_results.votes_* columns."
)
VOTES_ITEMISED_UNAVAILABLE_REASON = (
    "votes_itemised is not a booth_results column in the active schema."
)
CREATE_DISABLED_REASON = (
    "Creating booth_results rows through Root Admin is not supported; "
    "use verified import pipelines."
)
DELETE_DISABLED_REASON = (
    "Hard-deleting historical booth_results is forbidden; use controlled corrections."
)
MUTATIONS_DISABLED_REASON = DELETE_DISABLED_REASON  # backward-compatible alias for DELETE/POST

SCHEMA_NOTES: dict[str, Any] = {
    "vote_storage": "booth_results_wide_columns",
    "booth_votes_available": False,
    "booth_votes_unavailable_reason": BOOTH_VOTES_UNAVAILABLE_REASON,
    "votes_itemised_available": False,
    "votes_itemised_unavailable_reason": VOTES_ITEMISED_UNAVAILABLE_REASON,
    "corrections_allowed": True,
    "create_allowed": False,
    "delete_allowed": False,
    "mutations_allowed": True,
    "mutations_disabled_reason": None,
    "create_disabled_reason": CREATE_DISABLED_REASON,
    "delete_disabled_reason": DELETE_DISABLED_REASON,
    "correctable_fields": list(CORRECTABLE_FIELDS),
    "party_vote_keys": list(PARTY_VOTE_KEYS),
    "export_max_rows": EXPORT_MAX_ROWS,
}


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or 50)))
    return page, page_size


def _as_text(column):
    return cast(column, String)


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _turnout_pct(electors: int | None, votes_polled: int | None) -> float | None:
    if electors is None or votes_polled is None or electors <= 0:
        return None
    return round((votes_polled / electors) * 100.0, 2)


def _party_votes_from_row(row: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key in PARTY_VOTE_KEYS:
        votes = _to_int(row.get(f"votes_{key}"))
        share = _to_float(row.get(f"share_{key}"))
        # Include rows with an explicit value (including 0); omit pure NULLs.
        if votes is None and share is None:
            continue
        items.append(
            {
                "party_key": key,
                "label": PARTY_DISPLAY_LABELS.get(key, key.upper()),
                "votes": votes,
                "share": share,
            }
        )
    return items


def _result_item(row: Any) -> dict[str, Any]:
    electors = _to_int(row.get("electors"))
    votes_polled = _to_int(row.get("votes_polled"))
    valid_votes = _to_int(row.get("valid_votes"))
    party_votes = _party_votes_from_row(row)
    return {
        "booth_id": int(row["booth_id"]),
        "election_id": int(row["election_id"]),
        "election_year": _to_int(row.get("election_year")),
        "election_type": row.get("election_type"),
        "election_name": row.get("election_name"),
        "ac_no": int(row["ac_no"]),
        "ac_name": row.get("ac_name"),
        "booth_no": row.get("booth_no"),
        "electors": electors,
        "votes_polled": votes_polled,
        "valid_votes": valid_votes,
        "turnout_pct": _turnout_pct(electors, votes_polled),
        "votes_other_nota": _to_int(row.get("votes_other_nota")),
        "votes_nota": _to_int(row.get("votes_nota")),
        "party_votes": party_votes,
        # Explicit unavailable / approval-gated fields
        "votes_itemised": None,
        "votes_itemised_available": False,
        "candidate_votes_available": False,
        "mutations_allowed": True,
        "corrections_allowed": True,
        "create_allowed": False,
        "delete_allowed": False,
    }


async def _scalar_count(session: AsyncSession, stmt: Select) -> int:
    result = await session.execute(stmt)
    return int(result.scalar_one() or 0)


def _base_select() -> Select:
    return (
        select(
            BoothResults.booth_id.label("booth_id"),
            BoothResults.electors.label("electors"),
            BoothResults.votes_polled.label("votes_polled"),
            BoothResults.valid_votes.label("valid_votes"),
            BoothResults.votes_bjp.label("votes_bjp"),
            BoothResults.votes_rld.label("votes_rld"),
            BoothResults.votes_samajwadi.label("votes_samajwadi"),
            BoothResults.votes_bsp.label("votes_bsp"),
            BoothResults.votes_inc.label("votes_inc"),
            BoothResults.votes_aap.label("votes_aap"),
            BoothResults.votes_aimim.label("votes_aimim"),
            BoothResults.votes_ind.label("votes_ind"),
            BoothResults.votes_asp.label("votes_asp"),
            BoothResults.votes_nota.label("votes_nota"),
            BoothResults.votes_other_nota.label("votes_other_nota"),
            BoothResults.share_bjp.label("share_bjp"),
            BoothResults.share_rld.label("share_rld"),
            BoothResults.share_samajwadi.label("share_samajwadi"),
            BoothResults.share_bsp.label("share_bsp"),
            BoothResults.share_inc.label("share_inc"),
            BoothResults.share_aap.label("share_aap"),
            BoothResults.share_aimim.label("share_aimim"),
            BoothResults.share_ind.label("share_ind"),
            BoothResults.share_asp.label("share_asp"),
            BoothResults.share_nota.label("share_nota"),
            ElectionBooths.election_id.label("election_id"),
            ElectionBooths.ac_no.label("ac_no"),
            ElectionBooths.booth_no.label("booth_no"),
            Elections.election_year.label("election_year"),
            Elections.election_type.label("election_type"),
            Elections.election_name.label("election_name"),
            Ac.name.label("ac_name"),
        )
        .select_from(BoothResults)
        .join(ElectionBooths, ElectionBooths.booth_id == BoothResults.booth_id)
        .join(Elections, Elections.election_id == ElectionBooths.election_id)
        .outerjoin(Ac, Ac.ac_no == ElectionBooths.ac_no)
    )


def _apply_filters(
    stmt: Select,
    *,
    q: str | None = None,
    election_id: int | None = None,
    ac_no: int | None = None,
) -> Select:
    conditions = []
    if election_id is not None:
        conditions.append(ElectionBooths.election_id == int(election_id))
    if ac_no is not None:
        conditions.append(ElectionBooths.ac_no == int(ac_no))
    if q:
        needle = q.strip()
        if needle:
            like = f"%{needle}%"
            text_match = or_(
                _as_text(BoothResults.booth_id).ilike(like),
                ElectionBooths.booth_no.ilike(like),
                Ac.name.ilike(like),
            )
            if needle.isdigit():
                conditions.append(
                    or_(
                        text_match,
                        BoothResults.booth_id == int(needle),
                        ElectionBooths.ac_no == int(needle),
                    )
                )
            else:
                conditions.append(text_match)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    return stmt


async def list_booth_results(
    session: AsyncSession,
    *,
    q: str | None = None,
    election_id: int | None = None,
    ac_no: int | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)

    base = _apply_filters(_base_select(), q=q, election_id=election_id, ac_no=ac_no)
    count_stmt = select(func.count()).select_from(base.order_by(None).subquery())
    total = await _scalar_count(session, count_stmt)

    rows_stmt = (
        base.order_by(
            Elections.election_year.desc().nullslast(),
            ElectionBooths.ac_no.asc(),
            ElectionBooths.booth_no.asc(),
            BoothResults.booth_id.asc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await session.execute(rows_stmt)).mappings().all()
    items = [_result_item(dict(row)) for row in rows]

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "schema_notes": SCHEMA_NOTES,
    }


async def get_booth_result(session: AsyncSession, booth_id: int) -> dict[str, Any] | None:
    stmt = _base_select().where(BoothResults.booth_id == int(booth_id))
    row = (await session.execute(stmt)).mappings().first()
    if row is None:
        return None
    item = _result_item(dict(row))
    item["schema_notes"] = SCHEMA_NOTES
    return item


async def export_booth_results(
    session: AsyncSession,
    *,
    q: str | None = None,
    election_id: int | None = None,
    ac_no: int | None = None,
    max_rows: int = EXPORT_MAX_ROWS,
) -> dict[str, Any]:
    max_rows = min(EXPORT_MAX_ROWS, max(1, int(max_rows or EXPORT_MAX_ROWS)))
    base = _apply_filters(_base_select(), q=q, election_id=election_id, ac_no=ac_no)
    count_stmt = select(func.count()).select_from(base.order_by(None).subquery())
    total = await _scalar_count(session, count_stmt)

    rows_stmt = (
        base.order_by(
            Elections.election_year.desc().nullslast(),
            ElectionBooths.ac_no.asc(),
            ElectionBooths.booth_no.asc(),
            BoothResults.booth_id.asc(),
        ).limit(max_rows)
    )
    rows = (await session.execute(rows_stmt)).mappings().all()
    items = [_result_item(dict(row)) for row in rows]

    return {
        "items": items,
        "total": total,
        "exported": len(items),
        "truncated": total > len(items),
        "max_rows": max_rows,
        "schema_notes": SCHEMA_NOTES,
        "mutations_allowed": True,
        "corrections_allowed": True,
        "create_allowed": False,
        "delete_allowed": False,
    }


async def list_result_filter_options(session: AsyncSession) -> dict[str, Any]:
    """Lightweight election/AC options for Results filter dropdowns."""
    elections = (
        await session.execute(
            select(
                Elections.election_id,
                Elections.election_year,
                Elections.election_type,
                Elections.election_name,
            )
            .order_by(Elections.election_year.desc().nullslast(), Elections.election_id.desc())
            .limit(100)
        )
    ).mappings().all()

    # Distinct ACs that appear in booth_results (bounded).
    ac_rows = (
        await session.execute(
            select(Ac.ac_no, Ac.name)
            .where(
                Ac.ac_no.in_(
                    select(ElectionBooths.ac_no)
                    .select_from(ElectionBooths)
                    .join(BoothResults, BoothResults.booth_id == ElectionBooths.booth_id)
                    .distinct()
                )
            )
            .order_by(Ac.ac_no.asc())
            .limit(500)
        )
    ).mappings().all()

    return {
        "elections": [
            {
                "election_id": int(r["election_id"]),
                "election_year": _to_int(r.get("election_year")),
                "election_type": r.get("election_type"),
                "election_name": r.get("election_name")
                or (
                    f"{r.get('election_year')} {r.get('election_type')}"
                    if r.get("election_year") and r.get("election_type")
                    else f"Election #{r['election_id']}"
                ),
            }
            for r in elections
        ],
        "constituencies": [
            {"ac_no": int(r["ac_no"]), "name": r.get("name") or f"AC {r['ac_no']}"}
            for r in ac_rows
        ],
        "schema_notes": SCHEMA_NOTES,
    }


def _field_value(record: BoothResults, field_name: str) -> int | None:
    return _to_int(getattr(record, field_name, None))


def _validate_totals_consistency(
    *,
    electors: int | None,
    votes_polled: int | None,
    valid_votes: int | None,
    party_votes: dict[str, int | None],
) -> None:
    for label, value in (
        ("electors", electors),
        ("votes_polled", votes_polled),
        ("valid_votes", valid_votes),
        *party_votes.items(),
    ):
        if value is not None and value < 0:
            raise ValueError(f"{label} must be non-negative.")

    if electors is not None and votes_polled is not None and votes_polled > electors:
        raise ValueError("votes_polled cannot exceed electors.")
    if votes_polled is not None and valid_votes is not None and valid_votes > votes_polled:
        raise ValueError("valid_votes cannot exceed votes_polled.")

    present = [v for v in party_votes.values() if v is not None]
    if present and valid_votes is not None:
        party_sum = sum(present)
        # Soft sanity: party sum should not wildly exceed valid_votes.
        if party_sum > valid_votes + max(5, int(valid_votes * 0.05)):
            raise ValueError(
                f"Sum of party votes ({party_sum}) exceeds valid_votes ({valid_votes}) beyond tolerance."
            )


async def correct_booth_result(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    booth_id: int,
    reason: str,
    changes: dict[str, int | None],
    expected: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise ValueError("reason is required for booth result corrections.")

    unknown = [k for k in changes if k not in CORRECTABLE_FIELDS]
    if unknown:
        raise ValueError(f"Unsupported correction fields: {', '.join(sorted(unknown))}")
    if not changes:
        raise ValueError("At least one whitelisted vote/elector field must be provided.")

    record = (
        await session.execute(
            select(BoothResults).where(BoothResults.booth_id == int(booth_id)).with_for_update()
        )
    ).scalars().first()
    if record is None:
        raise LookupError(f"Booth result booth_id={booth_id} was not found.")

    # Mandatory optimistic concurrency: client-observed previous values must match.
    if not expected:
        raise ValueError(
            "expected is required for booth result corrections "
            "(map each changing field to the observed previous value)."
        )
    for field_name in changes:
        if field_name not in expected:
            raise ValueError(
                f"expected must include the observed previous value for {field_name}."
            )
    for field_name, expected_value in expected.items():
        if field_name not in CORRECTABLE_FIELDS:
            continue
        current = _field_value(record, field_name)
        exp = _to_int(expected_value) if expected_value is not None else None
        if current != exp:
            raise RuntimeError(
                f"Concurrent modification detected on {field_name}: "
                f"expected {exp}, found {current}."
            )

    before_snapshot: dict[str, Any] = {
        field: _field_value(record, field) for field in CORRECTABLE_FIELDS
    }

    applied: list[dict[str, Any]] = []
    for field_name, new_value in changes.items():
        if new_value is not None and int(new_value) < 0:
            raise ValueError(f"{field_name} must be non-negative.")
        previous = _field_value(record, field_name)
        nxt = int(new_value) if new_value is not None else None
        if previous == nxt:
            continue
        setattr(record, field_name, nxt)
        correction = BoothResultCorrections(
            booth_id=int(booth_id),
            field_name=field_name,
            previous_value=previous,
            new_value=nxt,
            reason=cleaned_reason,
            acting_root_admin_id=int(acting_root_admin["root_admin_id"]),
            acting_username=str(acting_root_admin.get("username") or ""),
        )
        session.add(correction)
        applied.append(
            {
                "field_name": field_name,
                "previous_value": previous,
                "new_value": nxt,
            }
        )

    if not applied:
        raise ValueError("No booth result fields changed.")

    # Consistency check against the post-mutation snapshot.
    merged = dict(before_snapshot)
    for item in applied:
        merged[item["field_name"]] = item["new_value"]
    party_votes = {f"votes_{k}": merged.get(f"votes_{k}") for k in PARTY_VOTE_KEYS}
    _validate_totals_consistency(
        electors=merged.get("electors"),
        votes_polled=merged.get("votes_polled"),
        valid_votes=merged.get("valid_votes"),
        party_votes=party_votes,
    )

    await session.flush()
    after = await get_booth_result(session, booth_id)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="BOOTH_RESULT_CORRECT",
        entity_type="booth_result",
        entity_id=booth_id,
        previous_value={
            "booth_id": booth_id,
            "fields": {item["field_name"]: item["previous_value"] for item in applied},
        },
        updated_value={
            "booth_id": booth_id,
            "fields": {item["field_name"]: item["new_value"] for item in applied},
            "corrections": applied,
            "entity_label": f"booth_result {booth_id}",
        },
        reason=cleaned_reason,
    )
    await session.commit()
    after["corrections_applied"] = applied
    after["reason"] = cleaned_reason
    return after


async def list_booth_result_corrections(
    session: AsyncSession,
    booth_id: int,
    *,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    exists = (
        await session.execute(
            select(BoothResults.booth_id).where(BoothResults.booth_id == int(booth_id))
        )
    ).first()
    if exists is None:
        raise LookupError(f"Booth result booth_id={booth_id} was not found.")

    total = await _scalar_count(
        session,
        select(func.count())
        .select_from(BoothResultCorrections)
        .where(BoothResultCorrections.booth_id == int(booth_id)),
    )
    rows = (
        await session.execute(
            select(BoothResultCorrections)
            .where(BoothResultCorrections.booth_id == int(booth_id))
            .order_by(
                BoothResultCorrections.created_at.desc(),
                BoothResultCorrections.correction_id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    items = []
    for row in rows:
        created = row.created_at.isoformat() if row.created_at is not None else None
        items.append(
            {
                "correction_id": int(row.correction_id),
                "booth_id": int(row.booth_id),
                "field_name": row.field_name,
                "previous_value": row.previous_value,
                "new_value": row.new_value,
                "reason": row.reason,
                "acting_root_admin_id": int(row.acting_root_admin_id),
                "acting_username": row.acting_username,
                "created_at": created,
            }
        )
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "booth_id": int(booth_id),
    }
