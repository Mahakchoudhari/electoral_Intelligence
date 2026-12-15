"""Root Admin election master-data services.

Schema facts:
- elections UNIQUE (election_year, election_type); election_name nullable
- parties UNIQUE(name), UNIQUE(abbreviation); empty in current disposable DB
- candidates: name NOT NULL, party_id FK nullable
- election_candidates PK (election_id, ac_no, candidate_id) — no surrogate id
- Historical party votes live in wide booth_results columns; do not invent parties
  from column names
- Destructive deletion disabled
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from electoral_db.models import (
    Ac,
    BoothResults,
    Candidates,
    ElectionBooths,
    ElectionCandidates,
    Elections,
    Parties,
)

from .audit import record_admin_audit
from .geography import _is_active_where

MAX_PAGE_SIZE = 100


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or 50)))
    return page, page_size


def _as_text(column):
    return cast(column, String)


async def _scalar_count(session: AsyncSession, stmt: Select) -> int:
    result = await session.execute(stmt)
    return int(result.scalar_one() or 0)


async def _require_election(session: AsyncSession, election_id: int) -> Elections:
    record = (
        await session.execute(select(Elections).where(Elections.election_id == election_id))
    ).scalars().first()
    if record is None:
        raise LookupError(f"Election election_id={election_id} was not found.")
    return record


async def _require_party(session: AsyncSession, party_id: int) -> Parties:
    record = (
        await session.execute(select(Parties).where(Parties.party_id == party_id))
    ).scalars().first()
    if record is None:
        raise LookupError(f"Party party_id={party_id} was not found.")
    return record


async def _require_candidate(session: AsyncSession, candidate_id: int) -> Candidates:
    record = (
        await session.execute(select(Candidates).where(Candidates.candidate_id == candidate_id))
    ).scalars().first()
    if record is None:
        raise LookupError(f"Candidate candidate_id={candidate_id} was not found.")
    return record


async def _require_ac(session: AsyncSession, ac_no: int) -> Ac:
    record = (await session.execute(select(Ac).where(Ac.ac_no == ac_no))).scalars().first()
    if record is None:
        raise LookupError(f"Constituency ac_no={ac_no} was not found.")
    return record


def _display_election_name(row: Any) -> str:
    if row.get("election_name"):
        return row["election_name"]
    year = row.get("election_year")
    etype = row.get("election_type")
    if year is not None and etype:
        return f"{year} {etype}"
    return f"Election #{row.get('election_id')}"


# ---------------------------------------------------------------------------
# Elections
# ---------------------------------------------------------------------------


async def list_elections(
    session: AsyncSession,
    *,
    q: str | None = None,
    election_year: int | None = None,
    election_type: str | None = None,
    is_active: str | None = "all",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = []
    active_clause = _is_active_where(Elections.is_active, is_active)
    if active_clause is not None:
        filters.append(active_clause)
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Elections.election_name.ilike(pattern),
                Elections.election_type.ilike(pattern),
                _as_text(Elections.election_year).ilike(pattern),
                _as_text(Elections.election_id).ilike(pattern),
            )
        )
    if election_year is not None:
        filters.append(Elections.election_year == election_year)
    if election_type:
        filters.append(Elections.election_type == election_type.strip().lower())

    booth_sq = (
        select(
            ElectionBooths.election_id,
            func.count().label("booth_count"),
            func.count(func.distinct(ElectionBooths.ac_no)).label("ac_count"),
        )
        .group_by(ElectionBooths.election_id)
        .subquery()
    )
    result_sq = (
        select(
            ElectionBooths.election_id,
            func.count(BoothResults.booth_id).label("result_count"),
        )
        .select_from(ElectionBooths)
        .join(BoothResults, BoothResults.booth_id == ElectionBooths.booth_id)
        .group_by(ElectionBooths.election_id)
        .subquery()
    )
    nomination_sq = (
        select(
            ElectionCandidates.election_id,
            func.count().label("nomination_count"),
        )
        .group_by(ElectionCandidates.election_id)
        .subquery()
    )

    base = (
        select(
            Elections.election_id,
            Elections.election_year,
            Elections.election_type,
            Elections.election_name,
            Elections.is_active,
            func.coalesce(booth_sq.c.booth_count, 0).label("booth_count"),
            func.coalesce(booth_sq.c.ac_count, 0).label("ac_count"),
            func.coalesce(result_sq.c.result_count, 0).label("result_count"),
            func.coalesce(nomination_sq.c.nomination_count, 0).label("nomination_count"),
        )
        .select_from(Elections)
        .outerjoin(booth_sq, booth_sq.c.election_id == Elections.election_id)
        .outerjoin(result_sq, result_sq.c.election_id == Elections.election_id)
        .outerjoin(nomination_sq, nomination_sq.c.election_id == Elections.election_id)
    )
    if filters:
        base = base.where(and_(*filters))

    total = await _scalar_count(
        session, select(func.count()).select_from(base.order_by(None).subquery())
    )
    rows = (
        await session.execute(
            base.order_by(Elections.election_year.desc(), Elections.election_id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).mappings().all()

    items = []
    for row in rows:
        item = dict(row)
        item["election_id"] = int(item["election_id"])
        item["election_year"] = int(item["election_year"])
        item["booth_count"] = int(item["booth_count"] or 0)
        item["ac_count"] = int(item["ac_count"] or 0)
        item["result_count"] = int(item["result_count"] or 0)
        item["nomination_count"] = int(item["nomination_count"] or 0)
        item["display_name"] = _display_election_name(item)
        item["year_type_locked"] = item["booth_count"] > 0 or item["result_count"] > 0
        item["deletion_allowed"] = False
        item["is_active"] = bool(item.get("is_active", True))
        items.append(item)

    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "schema_notes": {
            "unique_constraint": "(election_year, election_type)",
            "deletion_allowed": False,
            "historical_votes_source": "booth_results wide columns",
        },
    }


async def get_election(session: AsyncSession, election_id: int) -> dict[str, Any] | None:
    booth_count = await _scalar_count(
        session,
        select(func.count()).select_from(ElectionBooths).where(ElectionBooths.election_id == election_id),
    )
    ac_count = await _scalar_count(
        session,
        select(func.count(func.distinct(ElectionBooths.ac_no)))
        .select_from(ElectionBooths)
        .where(ElectionBooths.election_id == election_id),
    )
    result_count = await _scalar_count(
        session,
        select(func.count())
        .select_from(ElectionBooths)
        .join(BoothResults, BoothResults.booth_id == ElectionBooths.booth_id)
        .where(ElectionBooths.election_id == election_id),
    )
    nomination_count = await _scalar_count(
        session,
        select(func.count())
        .select_from(ElectionCandidates)
        .where(ElectionCandidates.election_id == election_id),
    )
    row = (
        await session.execute(
            select(
                Elections.election_id,
                Elections.election_year,
                Elections.election_type,
                Elections.election_name,
                Elections.is_active,
            ).where(Elections.election_id == election_id)
        )
    ).mappings().first()
    if row is None:
        return None
    item = dict(row)
    item["election_id"] = int(item["election_id"])
    item["election_year"] = int(item["election_year"])
    item["booth_count"] = booth_count
    item["ac_count"] = ac_count
    item["result_count"] = result_count
    item["nomination_count"] = nomination_count
    item["display_name"] = _display_election_name(item)
    item["year_type_locked"] = booth_count > 0 or result_count > 0
    item["deletion_allowed"] = False
    item["is_active"] = bool(item.get("is_active", True))
    return item


async def create_election(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    election_year: int,
    election_type: str,
    election_name: str | None = None,
    is_active: bool = True,
) -> dict[str, Any]:
    cleaned_type = election_type.strip().lower()
    if not cleaned_type:
        raise ValueError("election_type is required.")

    conflict = (
        await session.execute(
            select(Elections.election_id).where(
                Elections.election_year == election_year,
                Elections.election_type == cleaned_type,
            )
        )
    ).first()
    if conflict is not None:
        raise ValueError(
            f"An election for year={election_year} type={cleaned_type} already exists."
        )

    record = Elections(
        election_year=election_year,
        election_type=cleaned_type,
        election_name=election_name,
        is_active=bool(is_active),
    )
    session.add(record)
    await session.flush()

    detail = await get_election(session, int(record.election_id))
    assert detail is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="ELECTION_CREATE",
        entity_type="election",
        entity_id=detail["election_id"],
        previous_value=None,
        updated_value={
            "election_id": detail["election_id"],
            "election_year": detail["election_year"],
            "election_type": detail["election_type"],
            "election_name": detail["election_name"],
            "entity_label": detail["display_name"],
        },
        reason="Created election master record",
    )
    await session.commit()
    return detail


async def update_election(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    election_id: int,
    election_year: int | None = None,
    election_type: str | None = None,
    election_name: str | None = None,
    is_active: bool | None = None,
) -> dict[str, Any]:
    record = await _require_election(session, election_id)
    before = await get_election(session, election_id)
    assert before is not None

    year_type_change = election_year is not None or election_type is not None
    if year_type_change and before["year_type_locked"]:
        raise ValueError(
            "election_year and election_type cannot be changed while booths or "
            "results are linked to this election."
        )

    if election_year is not None:
        record.election_year = election_year
    if election_type is not None:
        record.election_type = election_type.strip().lower()
    if election_name is not None:
        record.election_name = election_name.strip() or None

    # uniqueness after potential year/type change
    conflict = (
        await session.execute(
            select(Elections.election_id).where(
                Elections.election_year == record.election_year,
                Elections.election_type == record.election_type,
                Elections.election_id != election_id,
            )
        )
    ).first()
    if conflict is not None:
        raise ValueError(
            f"An election for year={record.election_year} type={record.election_type} already exists."
        )
    if is_active is not None:
        record.is_active = bool(is_active)

    await session.flush()
    after = await get_election(session, election_id)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="ELECTION_UPDATE",
        entity_type="election",
        entity_id=election_id,
        previous_value={
            "election_id": before["election_id"],
            "election_year": before["election_year"],
            "election_type": before["election_type"],
            "election_name": before["election_name"],
        },
        updated_value={
            "election_id": after["election_id"],
            "election_year": after["election_year"],
            "election_type": after["election_type"],
            "election_name": after["election_name"],
            "entity_label": after["display_name"],
        },
        reason="Updated election master record",
    )
    await session.commit()
    return after


# ---------------------------------------------------------------------------
# Parties
# ---------------------------------------------------------------------------


def _party_item(row: Any) -> dict[str, Any]:
    return {
        "party_id": int(row["party_id"]),
        "name": row["name"],
        "abbreviation": row["abbreviation"],
        "candidate_count": int(row.get("candidate_count") or 0),
        "nomination_count": int(row.get("nomination_count") or 0),
        "deletion_allowed": False,
        "is_active": bool(row.get("is_active", True)),
    }


async def list_parties(
    session: AsyncSession,
    *,
    q: str | None = None,
    is_active: str | None = "all",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = []
    active_clause = _is_active_where(Parties.is_active, is_active)
    if active_clause is not None:
        filters.append(active_clause)
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Parties.name.ilike(pattern),
                Parties.abbreviation.ilike(pattern),
                _as_text(Parties.party_id).ilike(pattern),
            )
        )

    cand_sq = (
        select(Candidates.party_id, func.count().label("candidate_count"))
        .where(Candidates.party_id.isnot(None))
        .group_by(Candidates.party_id)
        .subquery()
    )
    nom_sq = (
        select(
            Candidates.party_id,
            func.count().label("nomination_count"),
        )
        .select_from(ElectionCandidates)
        .join(Candidates, Candidates.candidate_id == ElectionCandidates.candidate_id)
        .where(Candidates.party_id.isnot(None))
        .group_by(Candidates.party_id)
        .subquery()
    )

    base = (
        select(
            Parties.party_id,
            Parties.name,
            Parties.abbreviation,
            Parties.is_active,
            func.coalesce(cand_sq.c.candidate_count, 0).label("candidate_count"),
            func.coalesce(nom_sq.c.nomination_count, 0).label("nomination_count"),
        )
        .select_from(Parties)
        .outerjoin(cand_sq, cand_sq.c.party_id == Parties.party_id)
        .outerjoin(nom_sq, nom_sq.c.party_id == Parties.party_id)
    )
    if filters:
        base = base.where(and_(*filters))

    total = await _scalar_count(
        session, select(func.count()).select_from(base.order_by(None).subquery())
    )
    rows = (
        await session.execute(
            base.order_by(Parties.party_id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).mappings().all()

    return {
        "items": [_party_item(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "schema_notes": {
            "unique_name": True,
            "unique_abbreviation": True,
            "normalized_table_populated": total > 0,
            "historical_votes_source": "booth_results wide columns (not inferred from party names)",
            "deletion_allowed": False,
        },
    }


async def get_party(session: AsyncSession, party_id: int) -> dict[str, Any] | None:
    candidate_count = await _scalar_count(
        session,
        select(func.count()).select_from(Candidates).where(Candidates.party_id == party_id),
    )
    nomination_count = await _scalar_count(
        session,
        select(func.count())
        .select_from(ElectionCandidates)
        .join(Candidates, Candidates.candidate_id == ElectionCandidates.candidate_id)
        .where(Candidates.party_id == party_id),
    )
    row = (
        await session.execute(
            select(Parties.party_id, Parties.name, Parties.abbreviation, Parties.is_active).where(
                Parties.party_id == party_id
            )
        )
    ).mappings().first()
    if row is None:
        return None
    return _party_item({**row, "candidate_count": candidate_count, "nomination_count": nomination_count})


async def create_party(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    name: str,
    abbreviation: str | None = None,
    is_active: bool = True,
) -> dict[str, Any]:
    cleaned = name.strip()
    abbr = abbreviation.strip().upper() if abbreviation else None
    if not cleaned:
        raise ValueError("Party name is required.")

    name_conflict = (
        await session.execute(select(Parties.party_id).where(Parties.name == cleaned))
    ).first()
    if name_conflict is not None:
        raise ValueError(f'A party named "{cleaned}" already exists.')

    if abbr:
        abbr_conflict = (
            await session.execute(select(Parties.party_id).where(Parties.abbreviation == abbr))
        ).first()
        if abbr_conflict is not None:
            raise ValueError(f'A party with abbreviation "{abbr}" already exists.')

    record = Parties(name=cleaned, abbreviation=abbr, is_active=bool(is_active))
    session.add(record)
    await session.flush()

    detail = await get_party(session, int(record.party_id))
    assert detail is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="PARTY_CREATE",
        entity_type="party",
        entity_id=detail["party_id"],
        previous_value=None,
        updated_value={
            "party_id": detail["party_id"],
            "name": detail["name"],
            "abbreviation": detail["abbreviation"],
            "entity_label": detail["name"],
        },
        reason="Created party master record",
    )
    await session.commit()
    return detail


async def update_party(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    party_id: int,
    name: str | None = None,
    abbreviation: str | None = None,
    clear_abbreviation: bool = False,
    is_active: bool | None = None,
) -> dict[str, Any]:
    record = await _require_party(session, party_id)
    before = await get_party(session, party_id)
    assert before is not None

    if name is not None:
        cleaned = name.strip()
        conflict = (
            await session.execute(
                select(Parties.party_id).where(
                    Parties.name == cleaned,
                    Parties.party_id != party_id,
                )
            )
        ).first()
        if conflict is not None:
            raise ValueError(f'A party named "{cleaned}" already exists.')
        record.name = cleaned
    if is_active is not None:
        record.is_active = bool(is_active)

    if clear_abbreviation:
        record.abbreviation = None
    elif abbreviation is not None:
        abbr = abbreviation.strip().upper() or None
        if abbr:
            conflict = (
                await session.execute(
                    select(Parties.party_id).where(
                        Parties.abbreviation == abbr,
                        Parties.party_id != party_id,
                    )
                )
            ).first()
            if conflict is not None:
                raise ValueError(f'A party with abbreviation "{abbr}" already exists.')
        record.abbreviation = abbr

    await session.flush()
    after = await get_party(session, party_id)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="PARTY_UPDATE",
        entity_type="party",
        entity_id=party_id,
        previous_value={
            "party_id": before["party_id"],
            "name": before["name"],
            "abbreviation": before["abbreviation"],
        },
        updated_value={
            "party_id": after["party_id"],
            "name": after["name"],
            "abbreviation": after["abbreviation"],
            "entity_label": after["name"],
        },
        reason="Updated party master record",
    )
    await session.commit()
    return after


# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------


def _candidate_item(row: Any) -> dict[str, Any]:
    return {
        "candidate_id": int(row["candidate_id"]),
        "name": row["name"],
        "party_id": int(row["party_id"]) if row["party_id"] is not None else None,
        "party_name": row.get("party_name"),
        "party_abbreviation": row.get("party_abbreviation"),
        "nomination_count": int(row.get("nomination_count") or 0),
        "party_locked": int(row.get("nomination_count") or 0) > 0,
        "deletion_allowed": False,
        "is_active": bool(row.get("is_active", True)),
    }


async def list_candidates(
    session: AsyncSession,
    *,
    q: str | None = None,
    party_id: int | None = None,
    is_active: str | None = "all",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = []
    active_clause = _is_active_where(Candidates.is_active, is_active)
    if active_clause is not None:
        filters.append(active_clause)
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Candidates.name.ilike(pattern),
                Parties.name.ilike(pattern),
                Parties.abbreviation.ilike(pattern),
                _as_text(Candidates.candidate_id).ilike(pattern),
            )
        )
    if party_id is not None:
        filters.append(Candidates.party_id == party_id)

    nom_sq = (
        select(
            ElectionCandidates.candidate_id,
            func.count().label("nomination_count"),
        )
        .group_by(ElectionCandidates.candidate_id)
        .subquery()
    )

    base = (
        select(
            Candidates.candidate_id,
            Candidates.name,
            Candidates.party_id,
            Candidates.is_active,
            Parties.name.label("party_name"),
            Parties.abbreviation.label("party_abbreviation"),
            func.coalesce(nom_sq.c.nomination_count, 0).label("nomination_count"),
        )
        .select_from(Candidates)
        .outerjoin(Parties, Parties.party_id == Candidates.party_id)
        .outerjoin(nom_sq, nom_sq.c.candidate_id == Candidates.candidate_id)
    )
    if filters:
        base = base.where(and_(*filters))

    total = await _scalar_count(
        session, select(func.count()).select_from(base.order_by(None).subquery())
    )
    rows = (
        await session.execute(
            base.order_by(Candidates.candidate_id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).mappings().all()

    return {
        "items": [_candidate_item(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "schema_notes": {
            "party_affiliation_locked_when_nominated": True,
            "deletion_allowed": False,
            "empty_is_valid": True,
        },
    }


async def get_candidate(session: AsyncSession, candidate_id: int) -> dict[str, Any] | None:
    nomination_count = await _scalar_count(
        session,
        select(func.count())
        .select_from(ElectionCandidates)
        .where(ElectionCandidates.candidate_id == candidate_id),
    )
    row = (
        await session.execute(
            select(
                Candidates.candidate_id,
                Candidates.name,
                Candidates.party_id,
                Candidates.is_active,
                Parties.name.label("party_name"),
                Parties.abbreviation.label("party_abbreviation"),
            )
            .outerjoin(Parties, Parties.party_id == Candidates.party_id)
            .where(Candidates.candidate_id == candidate_id)
        )
    ).mappings().first()
    if row is None:
        return None
    return _candidate_item({**row, "nomination_count": nomination_count})


async def create_candidate(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    name: str,
    party_id: int | None = None,
    is_active: bool = True,
) -> dict[str, Any]:
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Candidate name is required.")
    if party_id is not None:
        await _require_party(session, party_id)

    record = Candidates(name=cleaned, party_id=party_id, is_active=bool(is_active))
    session.add(record)
    await session.flush()

    detail = await get_candidate(session, int(record.candidate_id))
    assert detail is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="CANDIDATE_CREATE",
        entity_type="candidate",
        entity_id=detail["candidate_id"],
        previous_value=None,
        updated_value={
            "candidate_id": detail["candidate_id"],
            "name": detail["name"],
            "party_id": detail["party_id"],
            "entity_label": detail["name"],
        },
        reason="Created candidate master record",
    )
    await session.commit()
    return detail


async def update_candidate(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    candidate_id: int,
    name: str | None = None,
    party_id: int | None = None,
    clear_party_id: bool = False,
    is_active: bool | None = None,
) -> dict[str, Any]:
    record = await _require_candidate(session, candidate_id)
    before = await get_candidate(session, candidate_id)
    assert before is not None

    party_change = clear_party_id or party_id is not None
    if party_change and before["party_locked"]:
        raise ValueError(
            "party_id cannot be changed after the candidate has election nominations; "
            "historical affiliations must be preserved."
        )

    if name is not None:
        record.name = name.strip()

    if clear_party_id:
        record.party_id = None
    elif party_id is not None:
        await _require_party(session, party_id)
        record.party_id = party_id
    if is_active is not None:
        record.is_active = bool(is_active)

    await session.flush()
    after = await get_candidate(session, candidate_id)
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="CANDIDATE_UPDATE",
        entity_type="candidate",
        entity_id=candidate_id,
        previous_value={
            "candidate_id": before["candidate_id"],
            "name": before["name"],
            "party_id": before["party_id"],
        },
        updated_value={
            "candidate_id": after["candidate_id"],
            "name": after["name"],
            "party_id": after["party_id"],
            "entity_label": after["name"],
        },
        reason="Updated candidate master record",
    )
    await session.commit()
    return after


# ---------------------------------------------------------------------------
# Nominations (election_candidates)
# ---------------------------------------------------------------------------


def _nomination_item(row: Any) -> dict[str, Any]:
    return {
        "election_id": int(row["election_id"]),
        "ac_no": int(row["ac_no"]),
        "candidate_id": int(row["candidate_id"]),
        # Composite key string for UI row identity — not a DB surrogate
        "nomination_key": f"{row['election_id']}:{row['ac_no']}:{row['candidate_id']}",
        "votes_received": int(row["votes_received"]) if row["votes_received"] is not None else None,
        "candidate_name": row.get("candidate_name"),
        "party_id": int(row["party_id"]) if row.get("party_id") is not None else None,
        "party_name": row.get("party_name"),
        "party_abbreviation": row.get("party_abbreviation"),
        "election_year": int(row["election_year"]) if row.get("election_year") is not None else None,
        "election_type": row.get("election_type"),
        "election_name": row.get("election_name"),
        "election_display_name": _display_election_name(
            {
                "election_id": row["election_id"],
                "election_year": row.get("election_year"),
                "election_type": row.get("election_type"),
                "election_name": row.get("election_name"),
            }
        ),
        "ac_name": row.get("ac_name"),
        "deletion_allowed": False,
        "election_candidate_id_available": False,
    }


async def list_nominations(
    session: AsyncSession,
    *,
    q: str | None = None,
    election_id: int | None = None,
    ac_no: int | None = None,
    party_id: int | None = None,
    candidate_id: int | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page, page_size = _clamp_page(page, page_size)
    filters = []
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Candidates.name.ilike(pattern),
                Parties.name.ilike(pattern),
                Parties.abbreviation.ilike(pattern),
                Ac.name.ilike(pattern),
                _as_text(ElectionCandidates.ac_no).ilike(pattern),
                _as_text(ElectionCandidates.candidate_id).ilike(pattern),
            )
        )
    if election_id is not None:
        filters.append(ElectionCandidates.election_id == election_id)
    if ac_no is not None:
        filters.append(ElectionCandidates.ac_no == ac_no)
    if party_id is not None:
        filters.append(Candidates.party_id == party_id)
    if candidate_id is not None:
        filters.append(ElectionCandidates.candidate_id == candidate_id)

    base = (
        select(
            ElectionCandidates.election_id,
            ElectionCandidates.ac_no,
            ElectionCandidates.candidate_id,
            ElectionCandidates.votes_received,
            Candidates.name.label("candidate_name"),
            Candidates.party_id,
            Parties.name.label("party_name"),
            Parties.abbreviation.label("party_abbreviation"),
            Elections.election_year,
            Elections.election_type,
            Elections.election_name,
            Ac.name.label("ac_name"),
        )
        .select_from(ElectionCandidates)
        .join(Candidates, Candidates.candidate_id == ElectionCandidates.candidate_id)
        .outerjoin(Parties, Parties.party_id == Candidates.party_id)
        .outerjoin(Elections, Elections.election_id == ElectionCandidates.election_id)
        .outerjoin(Ac, Ac.ac_no == ElectionCandidates.ac_no)
    )
    if filters:
        base = base.where(and_(*filters))

    total = await _scalar_count(
        session, select(func.count()).select_from(base.order_by(None).subquery())
    )
    rows = (
        await session.execute(
            base.order_by(
                ElectionCandidates.election_id.desc(),
                ElectionCandidates.ac_no.asc(),
                ElectionCandidates.candidate_id.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).mappings().all()

    return {
        "items": [_nomination_item(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "schema_notes": {
            "primary_key": "(election_id, ac_no, candidate_id)",
            "election_candidate_id_available": False,
            "deletion_allowed": False,
            "empty_is_valid": True,
        },
    }


async def get_nomination(
    session: AsyncSession,
    *,
    election_id: int,
    ac_no: int,
    candidate_id: int,
) -> dict[str, Any] | None:
    row = (
        await session.execute(
            select(
                ElectionCandidates.election_id,
                ElectionCandidates.ac_no,
                ElectionCandidates.candidate_id,
                ElectionCandidates.votes_received,
                Candidates.name.label("candidate_name"),
                Candidates.party_id,
                Parties.name.label("party_name"),
                Parties.abbreviation.label("party_abbreviation"),
                Elections.election_year,
                Elections.election_type,
                Elections.election_name,
                Ac.name.label("ac_name"),
            )
            .select_from(ElectionCandidates)
            .join(Candidates, Candidates.candidate_id == ElectionCandidates.candidate_id)
            .outerjoin(Parties, Parties.party_id == Candidates.party_id)
            .outerjoin(Elections, Elections.election_id == ElectionCandidates.election_id)
            .outerjoin(Ac, Ac.ac_no == ElectionCandidates.ac_no)
            .where(
                ElectionCandidates.election_id == election_id,
                ElectionCandidates.ac_no == ac_no,
                ElectionCandidates.candidate_id == candidate_id,
            )
        )
    ).mappings().first()
    if row is None:
        return None
    return _nomination_item(row)


async def create_nomination(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    election_id: int,
    ac_no: int,
    candidate_id: int,
    votes_received: int | None = None,
) -> dict[str, Any]:
    await _require_election(session, election_id)
    await _require_ac(session, ac_no)
    await _require_candidate(session, candidate_id)

    existing = (
        await session.execute(
            select(ElectionCandidates.candidate_id).where(
                ElectionCandidates.election_id == election_id,
                ElectionCandidates.ac_no == ac_no,
                ElectionCandidates.candidate_id == candidate_id,
            )
        )
    ).first()
    if existing is not None:
        raise ValueError(
            f"Nomination already exists for election={election_id}, ac_no={ac_no}, "
            f"candidate_id={candidate_id}."
        )

    if votes_received is not None and votes_received < 0:
        raise ValueError("votes_received must be null or >= 0.")

    record = ElectionCandidates(
        election_id=election_id,
        ac_no=ac_no,
        candidate_id=candidate_id,
        votes_received=votes_received,
    )
    session.add(record)
    await session.flush()

    detail = await get_nomination(
        session, election_id=election_id, ac_no=ac_no, candidate_id=candidate_id
    )
    assert detail is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="NOMINATION_CREATE",
        entity_type="election_candidate",
        entity_id=detail["nomination_key"],
        previous_value=None,
        updated_value={
            "election_id": detail["election_id"],
            "ac_no": detail["ac_no"],
            "candidate_id": detail["candidate_id"],
            "votes_received": detail["votes_received"],
            "entity_label": f"{detail['candidate_name']} @ AC {detail['ac_no']}",
        },
        reason="Created election nomination",
    )
    await session.commit()
    return detail


async def update_nomination(
    session: AsyncSession,
    *,
    acting_root_admin: dict[str, Any],
    election_id: int,
    ac_no: int,
    candidate_id: int,
    votes_received: int | None = None,
    clear_votes_received: bool = False,
) -> dict[str, Any]:
    record = (
        await session.execute(
            select(ElectionCandidates).where(
                ElectionCandidates.election_id == election_id,
                ElectionCandidates.ac_no == ac_no,
                ElectionCandidates.candidate_id == candidate_id,
            )
        )
    ).scalars().first()
    if record is None:
        raise LookupError(
            f"Nomination election={election_id}, ac_no={ac_no}, candidate_id={candidate_id} "
            "was not found."
        )

    before = await get_nomination(
        session, election_id=election_id, ac_no=ac_no, candidate_id=candidate_id
    )
    assert before is not None

    if clear_votes_received:
        record.votes_received = None
    elif votes_received is not None:
        record.votes_received = votes_received

    await session.flush()
    after = await get_nomination(
        session, election_id=election_id, ac_no=ac_no, candidate_id=candidate_id
    )
    assert after is not None
    await record_admin_audit(
        session,
        acting_root_admin=acting_root_admin,
        action="NOMINATION_UPDATE",
        entity_type="election_candidate",
        entity_id=after["nomination_key"],
        previous_value={
            "election_id": before["election_id"],
            "ac_no": before["ac_no"],
            "candidate_id": before["candidate_id"],
            "votes_received": before["votes_received"],
        },
        updated_value={
            "election_id": after["election_id"],
            "ac_no": after["ac_no"],
            "candidate_id": after["candidate_id"],
            "votes_received": after["votes_received"],
            "entity_label": f"{after['candidate_name']} @ AC {after['ac_no']}",
        },
        reason="Updated nomination votes_received",
    )
    await session.commit()
    return after
