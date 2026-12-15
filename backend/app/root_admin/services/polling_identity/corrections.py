"""Preview / approve / apply / rollback for Polling Identity proposals — never mutates booth_no."""
from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import insert, text, update
from sqlalchemy.exc import IntegrityError

from electoral_db.models import POLLING_IDENTITY_PROPOSALS_TABLE as P

from ..audit import record_admin_audit
from .script_repair import proposal_blocks_bulk_apply
from .common import (
    CONFIRM_APPLY,
    CONFIRM_ROLLBACK,
    actor_id,
    digest,
    one,
    rows,
    serialize,
    utcnow,
)

APPROVAL_TTL_MINUTES = 15
LOCALITY_TYPES = frozenset({"village", "city_town", "ward", "area", "unknown"})
PROPOSAL_KINDS = frozenset(
    {
        "normalize_station_name",
        "set_booth_name",
        "link_station_locality",
        "link_booth_locality",
        "set_locality_type",
        "merge_duplicate_station",
        "investigate_village_conflict",
        "unresolved_encoding",
    }
)


def public_proposal(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = serialize(row)
    preview = out.get("preview") or {}
    out["digest"] = digest(
        {
            "proposal_id": out.get("proposal_id"),
            "kind": out.get("kind"),
            "ps_id": out.get("ps_id"),
            "booth_id": out.get("booth_id"),
            "preview": preview,
        }
    )
    return out


async def list_proposals(
    session,
    *,
    ac_no: int | None = None,
    job_id: UUID | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    safe_page = max(1, int(page))
    safe_size = max(1, min(200, int(page_size)))
    offset = (safe_page - 1) * safe_size
    clauses = ["1=1"]
    filters: dict[str, Any] = {}
    if ac_no is not None:
        clauses.append("ac_no = :ac")
        filters["ac"] = ac_no
    if job_id is not None:
        clauses.append("job_id = :jid")
        filters["jid"] = job_id
    if status:
        clauses.append("status = :st")
        filters["st"] = status
    where = " AND ".join(clauses)
    total = int(
        await session.scalar(
            text(f"SELECT count(*) FROM public.polling_identity_proposals WHERE {where}"),
            filters,
        )
        or 0
    )
    found = await rows(
        session,
        f"""
        SELECT * FROM public.polling_identity_proposals
        WHERE {where}
        ORDER BY created_at DESC
        LIMIT :lim OFFSET :off
        """,
        lim=safe_size,
        off=offset,
        **filters,
    )
    return {
        "items": [public_proposal(dict(r)) for r in found],
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
    }


async def get_proposal(session, proposal_id: UUID) -> dict[str, Any]:
    row = await one(
        session,
        "SELECT * FROM public.polling_identity_proposals WHERE proposal_id = :pid",
        pid=proposal_id,
    )
    if not row:
        raise HTTPException(404, "Proposal not found")
    return public_proposal(dict(row))


async def insert_draft_proposal(
    session,
    *,
    job_id: UUID,
    ac_no: int,
    kind: str,
    created_by: int,
    confidence: float,
    source: str,
    evidence: dict[str, Any],
    preview: dict[str, Any],
    reason: str,
    ps_id: int | None = None,
    booth_id: int | None = None,
    village_id: int | None = None,
) -> dict[str, Any]:
    if kind not in PROPOSAL_KINDS:
        raise ValueError(f"unsupported kind {kind}")
    proposal_id = uuid4()
    stmt = (
        insert(P)
        .values(
            proposal_id=proposal_id,
            job_id=job_id,
            ac_no=ac_no,
            kind=kind,
            status="draft",
            ps_id=ps_id,
            booth_id=booth_id,
            village_id=village_id,
            confidence=max(0.0, min(1.0, float(confidence))),
            source=source,
            evidence=evidence or {},
            preview=preview or {},
            snapshot={},
            reason=(reason or "")[:2000],
            created_by=created_by,
        )
        .returning(P)
    )
    try:
        row = (await session.execute(stmt)).mappings().one()
    except IntegrityError as exc:
        detail = str(getattr(exc, "orig", exc))
        raise ValueError(
            f"polling_identity_proposals insert rejected "
            f"(kind={kind!r}, source={source!r}): {detail}. "
            "If this mentions a check constraint, apply Alembic legacy_20261215_02."
        ) from exc
    return public_proposal(dict(row))


async def approve(
    session,
    *,
    actor: dict[str, Any],
    proposal_ids: list[UUID],
    ac_no: int,
    confirmation: str,
    reason: str,
) -> dict[str, Any]:
    expected = CONFIRM_APPLY.format(ac_no=ac_no)
    if confirmation.strip() != expected:
        raise HTTPException(400, f"confirmation must be exactly {expected!r}")
    if not proposal_ids:
        raise HTTPException(400, "proposal_ids required")

    approved = []
    for pid in proposal_ids:
        row = await one(
            session,
            """
            SELECT * FROM public.polling_identity_proposals
            WHERE proposal_id = :pid AND ac_no = :ac FOR UPDATE
            """,
            pid=pid,
            ac=ac_no,
        )
        if not row:
            raise HTTPException(404, f"Proposal {pid} not found for AC {ac_no}")
        if row["status"] not in ("draft", "approved"):
            raise HTTPException(409, f"Proposal {pid} status is {row['status']}")
        prop = dict(row)
        if proposal_blocks_bulk_apply(
            prop["kind"],
            float(prop["confidence"]) if prop.get("confidence") is not None else None,
            prop.get("preview") or {},
        ):
            raise HTTPException(
                409,
                f"Proposal {pid} ({prop['kind']}) requires individual investigation before approval",
            )
        await session.execute(
            update(P)
            .where(P.c.proposal_id == pid)
            .values(
                status="approved",
                approved_by=actor_id(actor),
                approved_at=text("now()"),
                rejected_by=None,
                rejected_at=None,
            )
        )
        approved.append(str(pid))

    await record_admin_audit(
        session,
        acting_root_admin=actor,
        action="POLLING_IDENTITY_APPROVE",
        entity_type="polling_identity_proposals",
        entity_id=str(ac_no),
        previous_value={"proposal_ids": [str(p) for p in proposal_ids]},
        updated_value={"approved": approved},
        reason=reason,
    )
    return {"ac_no": ac_no, "approved": approved, "expires_in_minutes": APPROVAL_TTL_MINUTES}


async def reject(
    session,
    *,
    actor: dict[str, Any],
    proposal_ids: list[UUID],
    ac_no: int,
    reason: str,
) -> dict[str, Any]:
    rejected = []
    for pid in proposal_ids:
        row = await one(
            session,
            """
            SELECT * FROM public.polling_identity_proposals
            WHERE proposal_id = :pid AND ac_no = :ac FOR UPDATE
            """,
            pid=pid,
            ac=ac_no,
        )
        if not row:
            raise HTTPException(404, f"Proposal {pid} not found")
        if row["status"] not in ("draft", "approved"):
            raise HTTPException(409, f"Proposal {pid} status is {row['status']}")
        await session.execute(
            update(P)
            .where(P.c.proposal_id == pid)
            .values(
                status="rejected",
                rejected_by=actor_id(actor),
                rejected_at=text("now()"),
            )
        )
        rejected.append(str(pid))
    await record_admin_audit(
        session,
        acting_root_admin=actor,
        action="POLLING_IDENTITY_REJECT",
        entity_type="polling_identity_proposals",
        entity_id=str(ac_no),
        previous_value={"proposal_ids": [str(p) for p in proposal_ids]},
        updated_value={"rejected": rejected},
        reason=reason,
    )
    return {"ac_no": ac_no, "rejected": rejected}


async def _snapshot_before(session, proposal: dict[str, Any]) -> dict[str, Any]:
    kind = proposal["kind"]
    snap: dict[str, Any] = {"kind": kind}
    if kind == "normalize_station_name" and proposal.get("ps_id"):
        row = await one(
            session,
            "SELECT ps_id, ac_no, name, village_id FROM public.polling_stations WHERE ps_id=:id FOR UPDATE",
            id=proposal["ps_id"],
        )
        if not row:
            raise HTTPException(404, f"Station {proposal['ps_id']} not found")
        snap["station"] = serialize(row)
    elif kind in ("link_booth_locality", "investigate_village_conflict") and proposal.get("booth_id"):
        row = await one(
            session,
            """
            SELECT booth_id, election_id, ac_no, booth_no, booth_name, ps_id, village_id
            FROM public.election_booths WHERE booth_id=:id FOR UPDATE
            """,
            id=proposal["booth_id"],
        )
        if not row:
            raise HTTPException(404, f"Booth {proposal['booth_id']} not found")
        snap["booth"] = serialize(row)
    elif kind == "unresolved_encoding" and proposal.get("ps_id"):
        row = await one(
            session,
            "SELECT ps_id, ac_no, name, village_id FROM public.polling_stations WHERE ps_id=:id",
            id=proposal["ps_id"],
        )
        snap["station"] = serialize(row) if row else {}
    elif kind == "set_booth_name" and proposal.get("booth_id"):
        row = await one(
            session,
            """
            SELECT booth_id, election_id, ac_no, booth_no, booth_name, ps_id, village_id
            FROM public.election_booths WHERE booth_id=:id FOR UPDATE
            """,
            id=proposal["booth_id"],
        )
        if not row:
            raise HTTPException(404, f"Booth {proposal['booth_id']} not found")
        snap["booth"] = serialize(row)
    elif kind == "link_station_locality" and proposal.get("ps_id"):
        row = await one(
            session,
            "SELECT ps_id, ac_no, name, village_id FROM public.polling_stations WHERE ps_id=:id FOR UPDATE",
            id=proposal["ps_id"],
        )
        if not row:
            raise HTTPException(404, f"Station {proposal['ps_id']} not found")
        snap["station"] = serialize(row)
    elif kind == "set_locality_type" and proposal.get("village_id"):
        row = await one(
            session,
            "SELECT village_id, ac_no, name, locality_type FROM public.villages WHERE village_id=:id FOR UPDATE",
            id=proposal["village_id"],
        )
        if not row:
            raise HTTPException(404, f"Locality {proposal['village_id']} not found")
        snap["village"] = serialize(row)
    return snap


async def _apply_one(session, proposal: dict[str, Any]) -> dict[str, Any]:
    kind = proposal["kind"]
    preview = proposal.get("preview") or {}
    if kind in ("investigate_village_conflict", "unresolved_encoding"):
        raise HTTPException(
            409,
            f"Proposal kind {kind} is informational only; resolve via follow-up proposals or reject.",
        )

    if kind == "normalize_station_name":
        new_name = (preview.get("after_station_name") or "").strip()
        if not new_name:
            raise HTTPException(400, "after_station_name required")
        ps_id = proposal["ps_id"]
        ac_no = int(proposal["ac_no"])
        clash = await one(
            session,
            """
            SELECT ps_id, name FROM public.polling_stations
            WHERE ac_no = :ac AND name = :name AND ps_id <> :pid
            LIMIT 1
            """,
            ac=ac_no,
            name=new_name,
            pid=ps_id,
        )
        if clash:
            raise HTTPException(
                409,
                f"Station name {new_name!r} already exists on AC {ac_no} as ps_id={clash['ps_id']}",
            )
        await session.execute(
            text("UPDATE public.polling_stations SET name = :name WHERE ps_id = :pid AND ac_no = :ac"),
            {"name": new_name, "pid": ps_id, "ac": ac_no},
        )
        return {"renamed": True, "ps_id": ps_id, "name": new_name}

    if kind == "set_booth_name":
        booth_id = proposal["booth_id"]
        booth_name = preview.get("after_booth_name")
        if booth_name is not None:
            booth_name = str(booth_name).strip() or None
        # Hard rule: never touch booth_no
        cur = await one(
            session,
            "SELECT booth_id, booth_no FROM public.election_booths WHERE booth_id=:id",
            id=booth_id,
        )
        if not cur:
            raise HTTPException(404, f"Booth {booth_id} not found")
        if preview.get("booth_no") is not None and str(preview["booth_no"]) != str(cur["booth_no"]):
            raise HTTPException(400, "booth_no mutation is forbidden")
        await session.execute(
            text("UPDATE public.election_booths SET booth_name = :bn WHERE booth_id = :id"),
            {"bn": booth_name, "id": booth_id},
        )
        return {"booth_id": booth_id, "booth_name": booth_name, "booth_no": cur["booth_no"]}

    if kind == "link_station_locality":
        ps_id = proposal["ps_id"]
        village_id = preview.get("after_village_id") or proposal.get("village_id")
        if not village_id:
            raise HTTPException(400, "after_village_id required")
        village_id = int(village_id)
        station = await one(
            session,
            "SELECT ps_id, ac_no, village_id FROM public.polling_stations WHERE ps_id=:id FOR UPDATE",
            id=ps_id,
        )
        if not station:
            raise HTTPException(404, f"Station {ps_id} not found")
        if station["village_id"] is not None:
            raise HTTPException(
                409,
                f"Station {ps_id} already has village_id={station['village_id']}; refused overwrite",
            )
        village = await one(
            session,
            "SELECT village_id, ac_no, name FROM public.villages WHERE village_id=:id",
            id=village_id,
        )
        if not village:
            raise HTTPException(404, f"Locality {village_id} not found")
        if int(village["ac_no"]) != int(proposal["ac_no"]):
            raise HTTPException(400, "locality ac_no must match proposal ac_no")
        await session.execute(
            text("UPDATE public.polling_stations SET village_id = :vid WHERE ps_id = :pid"),
            {"vid": village_id, "pid": ps_id},
        )
        return {"ps_id": ps_id, "village_id": village_id, "village_name": village["name"]}

    if kind == "link_booth_locality":
        booth_id = proposal["booth_id"]
        village_id = preview.get("after_village_id") or proposal.get("village_id")
        if not village_id:
            raise HTTPException(400, "after_village_id required")
        village_id = int(village_id)
        booth = await one(
            session,
            """
            SELECT booth_id, ac_no, booth_no, village_id, ps_id
            FROM public.election_booths WHERE booth_id=:id FOR UPDATE
            """,
            id=booth_id,
        )
        if not booth:
            raise HTTPException(404, f"Booth {booth_id} not found")
        if int(booth["ac_no"]) != int(proposal["ac_no"]):
            raise HTTPException(400, "booth ac_no must match proposal ac_no")
        if booth["village_id"] is not None:
            raise HTTPException(
                409,
                f"Booth {booth_id} already has village_id={booth['village_id']}; refused overwrite",
            )
        village = await one(
            session,
            "SELECT village_id, ac_no, name FROM public.villages WHERE village_id=:id",
            id=village_id,
        )
        if not village:
            raise HTTPException(404, f"Locality {village_id} not found")
        if int(village["ac_no"]) != int(proposal["ac_no"]):
            raise HTTPException(400, "locality ac_no must match proposal ac_no")
        await session.execute(
            text("UPDATE public.election_booths SET village_id = :vid WHERE booth_id = :bid"),
            {"vid": village_id, "bid": booth_id},
        )
        return {
            "booth_id": booth_id,
            "booth_no": booth["booth_no"],
            "village_id": village_id,
            "village_name": village["name"],
        }

    if kind == "set_locality_type":
        village_id = proposal["village_id"]
        locality_type = (preview.get("after_locality_type") or "").strip()
        if locality_type not in LOCALITY_TYPES:
            raise HTTPException(400, f"invalid locality_type {locality_type!r}")
        await session.execute(
            text("UPDATE public.villages SET locality_type = :lt WHERE village_id = :id"),
            {"lt": locality_type, "id": village_id},
        )
        return {"village_id": village_id, "locality_type": locality_type}

    if kind == "merge_duplicate_station":
        raise HTTPException(501, "merge_duplicate_station is deferred in v1")

    raise HTTPException(400, f"unsupported kind {kind}")


async def _rollback_one(session, proposal: dict[str, Any]) -> dict[str, Any]:
    kind = proposal["kind"]
    snap = proposal.get("snapshot") or {}
    if kind in ("investigate_village_conflict", "unresolved_encoding"):
        return {"noop": True, "kind": kind}

    if kind == "normalize_station_name":
        before = snap.get("station") or {}
        if not before.get("ps_id") or before.get("name") is None:
            raise HTTPException(409, "missing station snapshot for rollback")
        await session.execute(
            text("UPDATE public.polling_stations SET name = :name WHERE ps_id = :pid"),
            {"name": before["name"], "pid": before["ps_id"]},
        )
        return {"restored_name": before["name"], "ps_id": before["ps_id"]}

    if kind == "set_booth_name":
        before = snap.get("booth") or {}
        if not before.get("booth_id"):
            raise HTTPException(409, "missing booth snapshot for rollback")
        # Restore booth_name only — never booth_no
        await session.execute(
            text("UPDATE public.election_booths SET booth_name = :bn WHERE booth_id = :id"),
            {"bn": before.get("booth_name"), "id": before["booth_id"]},
        )
        return {
            "booth_id": before["booth_id"],
            "booth_name": before.get("booth_name"),
            "booth_no": before.get("booth_no"),
        }

    if kind == "link_station_locality":
        before = snap.get("station") or {}
        if not before.get("ps_id"):
            raise HTTPException(409, "missing station snapshot for rollback")
        await session.execute(
            text("UPDATE public.polling_stations SET village_id = :vid WHERE ps_id = :pid"),
            {"vid": before.get("village_id"), "pid": before["ps_id"]},
        )
        return {"ps_id": before["ps_id"], "village_id": before.get("village_id")}

    if kind == "link_booth_locality":
        before = snap.get("booth") or {}
        if not before.get("booth_id"):
            raise HTTPException(409, "missing booth snapshot for rollback")
        await session.execute(
            text("UPDATE public.election_booths SET village_id = :vid WHERE booth_id = :id"),
            {"vid": before.get("village_id"), "id": before["booth_id"]},
        )
        return {"booth_id": before["booth_id"], "village_id": before.get("village_id")}

    if kind == "set_locality_type":
        before = snap.get("village") or {}
        if not before.get("village_id"):
            raise HTTPException(409, "missing village snapshot for rollback")
        await session.execute(
            text("UPDATE public.villages SET locality_type = :lt WHERE village_id = :id"),
            {"lt": before.get("locality_type") or "unknown", "id": before["village_id"]},
        )
        return {"village_id": before["village_id"], "locality_type": before.get("locality_type")}

    raise HTTPException(400, f"unsupported rollback kind {kind}")


async def apply(
    session,
    *,
    actor: dict[str, Any],
    proposal_ids: list[UUID],
    ac_no: int,
    confirmation: str,
    reason: str,
) -> dict[str, Any]:
    expected = CONFIRM_APPLY.format(ac_no=ac_no)
    if confirmation.strip() != expected:
        raise HTTPException(400, f"confirmation must be exactly {expected!r}")

    results = []
    for pid in proposal_ids:
        row = await one(
            session,
            """
            SELECT * FROM public.polling_identity_proposals
            WHERE proposal_id = :pid AND ac_no = :ac FOR UPDATE
            """,
            pid=pid,
            ac=ac_no,
        )
        if not row:
            raise HTTPException(404, f"Proposal {pid} not found")
        prop = dict(row)
        if prop["status"] == "applied":
            results.append({"proposal_id": str(pid), "status": "applied", "idempotent": True})
            continue
        if prop["status"] != "approved":
            raise HTTPException(409, f"Proposal {pid} must be approved before apply (got {prop['status']})")
        if prop.get("approved_at"):
            approved_at = prop["approved_at"]
            if getattr(approved_at, "tzinfo", None) is None:
                # treat naive as UTC
                from datetime import timezone as _tz

                approved_at = approved_at.replace(tzinfo=_tz.utc)
            if utcnow() - approved_at > timedelta(minutes=APPROVAL_TTL_MINUTES):
                raise HTTPException(409, f"Proposal {pid} approval expired; re-approve")

        snap = await _snapshot_before(session, prop)
        applied = await _apply_one(session, prop)
        await session.execute(
            update(P)
            .where(P.c.proposal_id == pid)
            .values(
                status="applied",
                snapshot=snap,
                applied_at=text("now()"),
            )
        )
        results.append({"proposal_id": str(pid), "status": "applied", "result": applied})

    await record_admin_audit(
        session,
        acting_root_admin=actor,
        action="POLLING_IDENTITY_APPLY",
        entity_type="polling_identity_proposals",
        entity_id=str(ac_no),
        previous_value={"proposal_ids": [str(p) for p in proposal_ids]},
        updated_value={"results": results},
        reason=reason,
    )
    return {"ac_no": ac_no, "results": results}


def check_apply_confirmation(confirmation: str, ac_no: int) -> None:
    expected = CONFIRM_APPLY.format(ac_no=ac_no)
    if confirmation.strip() != expected:
        raise HTTPException(400, f"confirmation must be exactly {expected!r}")


async def count_proposals_for_apply(
    session,
    *,
    ac_no: int,
    approve_drafts_first: bool,
) -> dict[str, int]:
    """Count proposals that an AC-wide apply job would touch."""
    draft = int(
        await session.scalar(
            text(
                """
                SELECT count(*) FROM public.polling_identity_proposals
                WHERE ac_no = :ac AND status = 'draft'
                """
            ),
            {"ac": ac_no},
        )
        or 0
    )
    approved = int(
        await session.scalar(
            text(
                """
                SELECT count(*) FROM public.polling_identity_proposals
                WHERE ac_no = :ac AND status = 'approved'
                """
            ),
            {"ac": ac_no},
        )
        or 0
    )
    if approve_drafts_first:
        return {"draft": draft, "approved": approved, "to_apply": draft + approved}
    return {"draft": draft, "approved": approved, "to_apply": approved}


async def approve_all_drafts_for_ac(
    session,
    *,
    actor: dict[str, Any],
    ac_no: int,
    confirmation: str,
    reason: str,
) -> int:
    check_apply_confirmation(confirmation, ac_no)
    drafts = await rows(
        session,
        """
        SELECT proposal_id, kind, confidence, preview
        FROM public.polling_identity_proposals
        WHERE ac_no = :ac AND status = 'draft'
        FOR UPDATE
        """,
        ac=ac_no,
    )
    approved_ids: list[str] = []
    for row in drafts:
        prop = dict(row)
        if proposal_blocks_bulk_apply(
            prop["kind"],
            float(prop["confidence"]) if prop.get("confidence") is not None else None,
            prop.get("preview") or {},
        ):
            continue
        await session.execute(
            update(P)
            .where(P.c.proposal_id == prop["proposal_id"])
            .values(
                status="approved",
                approved_by=actor_id(actor),
                approved_at=text("now()"),
                rejected_by=None,
                rejected_at=None,
            )
        )
        approved_ids.append(str(prop["proposal_id"]))
    approved_count = len(approved_ids)
    if approved_count:
        await record_admin_audit(
            session,
            acting_root_admin=actor,
            action="POLLING_IDENTITY_APPROVE_ALL",
            entity_type="polling_identity_proposals",
            entity_id=str(ac_no),
            previous_value={"ac_no": ac_no, "status": "draft"},
            updated_value={"approved_count": approved_count},
            reason=reason,
        )
    return approved_count


async def apply_one_approved_proposal(
    session,
    *,
    actor: dict[str, Any],
    ac_no: int,
) -> dict[str, Any] | None:
    """Lock and apply the oldest approved proposal for an AC. Returns None when done."""
    row = await one(
        session,
        """
        SELECT * FROM public.polling_identity_proposals
        WHERE ac_no = :ac AND status = 'approved'
        ORDER BY created_at ASC
        LIMIT 1
        FOR UPDATE SKIP LOCKED
        """,
        ac=ac_no,
    )
    if not row:
        return None
    prop = dict(row)
    pid = prop["proposal_id"]
    if prop.get("approved_at"):
        approved_at = prop["approved_at"]
        if getattr(approved_at, "tzinfo", None) is None:
            from datetime import timezone as _tz

            approved_at = approved_at.replace(tzinfo=_tz.utc)
        if utcnow() - approved_at > timedelta(minutes=APPROVAL_TTL_MINUTES):
            raise HTTPException(409, f"Proposal {pid} approval expired; re-approve")

    snap = await _snapshot_before(session, prop)
    applied = await _apply_one(session, prop)
    await session.execute(
        update(P)
        .where(P.c.proposal_id == pid)
        .values(
            status="applied",
            snapshot=snap,
            applied_at=text("now()"),
        )
    )
    return {"proposal_id": str(pid), "status": "applied", "result": applied}


async def apply_all_approved_for_ac(
    session,
    *,
    actor: dict[str, Any],
    ac_no: int,
    confirmation: str,
    reason: str,
    approve_drafts_first: bool,
    progress_cb=None,
) -> dict[str, Any]:
    """
    Server-side AC-wide apply: optional bulk approve of drafts, then drain approved queue.
    Intended for worker jobs — one HTTP trigger, no client-side pagination.
    """
    check_apply_confirmation(confirmation, ac_no)
    approved_bulk = 0
    if approve_drafts_first:
        approved_bulk = await approve_all_drafts_for_ac(
            session,
            actor=actor,
            ac_no=ac_no,
            confirmation=confirmation,
            reason=reason,
        )

    applied_count = 0
    sample_results: list[dict[str, Any]] = []
    while True:
        row = await apply_one_approved_proposal(session, actor=actor, ac_no=ac_no)
        if row is None:
            break
        applied_count += 1
        if len(sample_results) < 20:
            sample_results.append(row)
        if progress_cb and (applied_count % 25 == 0 or applied_count == 1):
            await progress_cb(applied_count)

    await record_admin_audit(
        session,
        acting_root_admin=actor,
        action="POLLING_IDENTITY_APPLY_AC",
        entity_type="polling_identity_proposals",
        entity_id=str(ac_no),
        previous_value={"ac_no": ac_no, "approve_drafts_first": approve_drafts_first},
        updated_value={
            "approved_bulk": approved_bulk,
            "applied": applied_count,
            "sample_results": sample_results,
        },
        reason=reason,
    )
    return {
        "ac_no": ac_no,
        "approved_bulk": approved_bulk,
        "applied": applied_count,
        "sample_results": sample_results,
    }


async def rollback(
    session,
    *,
    actor: dict[str, Any],
    proposal_ids: list[UUID],
    ac_no: int,
    confirmation: str,
    reason: str,
) -> dict[str, Any]:
    expected = CONFIRM_ROLLBACK.format(ac_no=ac_no)
    if confirmation.strip() != expected:
        raise HTTPException(400, f"confirmation must be exactly {expected!r}")

    results = []
    for pid in proposal_ids:
        row = await one(
            session,
            """
            SELECT * FROM public.polling_identity_proposals
            WHERE proposal_id = :pid AND ac_no = :ac FOR UPDATE
            """,
            pid=pid,
            ac=ac_no,
        )
        if not row:
            raise HTTPException(404, f"Proposal {pid} not found")
        prop = dict(row)
        if prop["status"] == "rolled_back":
            results.append({"proposal_id": str(pid), "status": "rolled_back", "idempotent": True})
            continue
        if prop["status"] != "applied":
            raise HTTPException(409, f"Proposal {pid} must be applied before rollback (got {prop['status']})")
        restored = await _rollback_one(session, prop)
        await session.execute(
            update(P)
            .where(P.c.proposal_id == pid)
            .values(status="rolled_back", rolled_back_at=text("now()"))
        )
        results.append({"proposal_id": str(pid), "status": "rolled_back", "result": restored})

    await record_admin_audit(
        session,
        acting_root_admin=actor,
        action="POLLING_IDENTITY_ROLLBACK",
        entity_type="polling_identity_proposals",
        entity_id=str(ac_no),
        previous_value={"proposal_ids": [str(p) for p in proposal_ids]},
        updated_value={"results": results},
        reason=reason,
    )
    return {"ac_no": ac_no, "results": results}
