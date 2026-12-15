"""Root Admin elections, parties, candidates, and nominations HTTP routes."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..schemas import (
    CandidateCreateIn,
    CandidateUpdateIn,
    ElectionCreateIn,
    ElectionUpdateIn,
    NominationCreateIn,
    NominationUpdateIn,
    PartyCreateIn,
    PartyUpdateIn,
)
from ..services import elections as elections_service

router = APIRouter()


# ---------------------------------------------------------------------------
# Elections
# ---------------------------------------------------------------------------


@router.get("/elections")
async def list_elections(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    election_year: int | None = Query(default=None, ge=1950, le=2100),
    election_type: str | None = Query(default=None, max_length=64),
    is_active: Literal["all", "true", "false"] = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await elections_service.list_elections(
        session,
        q=q,
        election_year=election_year,
        election_type=election_type,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )


@router.get("/elections/{election_id}")
async def get_election(
    election_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await elections_service.get_election(session, election_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Election election_id={election_id} was not found.")
    return detail


@router.post("/elections", status_code=201)
async def create_election(
    payload: ElectionCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await elections_service.create_election(
            session,
            acting_root_admin=root_admin,
            election_year=payload.election_year,
            election_type=payload.election_type,
            election_name=payload.election_name,
            is_active=payload.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/elections/{election_id}")
async def patch_election(
    election_id: int,
    payload: ElectionUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await elections_service.update_election(
            session,
            acting_root_admin=root_admin,
            election_id=election_id,
            election_year=payload.election_year,
            election_type=payload.election_type,
            election_name=payload.election_name,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/elections/{election_id}", status_code=501)
async def delete_election_disabled(
    election_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(
        status_code=501,
        detail=(
            f"Destructive deletion of election_id={election_id} is disabled to protect "
            "historical booth and result associations."
        ),
    )


# ---------------------------------------------------------------------------
# Parties
# ---------------------------------------------------------------------------


@router.get("/parties")
async def list_parties(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    is_active: Literal["all", "true", "false"] = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await elections_service.list_parties(
        session, q=q, is_active=is_active, page=page, page_size=page_size
    )


@router.get("/parties/{party_id}")
async def get_party(
    party_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await elections_service.get_party(session, party_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Party party_id={party_id} was not found.")
    return detail


@router.post("/parties", status_code=201)
async def create_party(
    payload: PartyCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await elections_service.create_party(
            session,
            acting_root_admin=root_admin,
            name=payload.name,
            abbreviation=payload.abbreviation,
            is_active=payload.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/parties/{party_id}")
async def patch_party(
    party_id: int,
    payload: PartyUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await elections_service.update_party(
            session,
            acting_root_admin=root_admin,
            party_id=party_id,
            name=payload.name,
            abbreviation=payload.abbreviation,
            clear_abbreviation=payload.clear_abbreviation,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/parties/{party_id}", status_code=501)
async def delete_party_disabled(
    party_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(
        status_code=501,
        detail=f"Destructive deletion of party_id={party_id} is disabled.",
    )


# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------


@router.get("/candidates")
async def list_candidates(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    party_id: int | None = Query(default=None, gt=0),
    is_active: Literal["all", "true", "false"] = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await elections_service.list_candidates(
        session, q=q, party_id=party_id, is_active=is_active, page=page, page_size=page_size
    )


@router.get("/candidates/{candidate_id}")
async def get_candidate(
    candidate_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await elections_service.get_candidate(session, candidate_id)
    if detail is None:
        raise HTTPException(
            status_code=404, detail=f"Candidate candidate_id={candidate_id} was not found."
        )
    return detail


@router.post("/candidates", status_code=201)
async def create_candidate(
    payload: CandidateCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await elections_service.create_candidate(
            session,
            acting_root_admin=root_admin,
            name=payload.name,
            party_id=payload.party_id,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/candidates/{candidate_id}")
async def patch_candidate(
    candidate_id: int,
    payload: CandidateUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await elections_service.update_candidate(
            session,
            acting_root_admin=root_admin,
            candidate_id=candidate_id,
            name=payload.name,
            party_id=payload.party_id,
            clear_party_id=payload.clear_party_id,
            is_active=payload.is_active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Nominations
# ---------------------------------------------------------------------------


@router.get("/nominations")
async def list_nominations(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    election_id: int | None = Query(default=None, gt=0),
    ac_no: int | None = Query(default=None, gt=0),
    party_id: int | None = Query(default=None, gt=0),
    candidate_id: int | None = Query(default=None, gt=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await elections_service.list_nominations(
        session,
        q=q,
        election_id=election_id,
        ac_no=ac_no,
        party_id=party_id,
        candidate_id=candidate_id,
        page=page,
        page_size=page_size,
    )


@router.get("/nominations/{election_id}/{ac_no}/{candidate_id}")
async def get_nomination(
    election_id: int,
    ac_no: int,
    candidate_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await elections_service.get_nomination(
        session, election_id=election_id, ac_no=ac_no, candidate_id=candidate_id
    )
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"Nomination election={election_id}, ac_no={ac_no}, "
                f"candidate_id={candidate_id} was not found."
            ),
        )
    return detail


@router.post("/nominations", status_code=201)
async def create_nomination(
    payload: NominationCreateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await elections_service.create_nomination(
            session,
            acting_root_admin=root_admin,
            election_id=payload.election_id,
            ac_no=payload.ac_no,
            candidate_id=payload.candidate_id,
            votes_received=payload.votes_received,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/nominations/{election_id}/{ac_no}/{candidate_id}")
async def patch_nomination(
    election_id: int,
    ac_no: int,
    candidate_id: int,
    payload: NominationUpdateIn,
    root_admin: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await elections_service.update_nomination(
            session,
            acting_root_admin=root_admin,
            election_id=election_id,
            ac_no=ac_no,
            candidate_id=candidate_id,
            votes_received=payload.votes_received,
            clear_votes_received=payload.clear_votes_received,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
