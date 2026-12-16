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
from .duplicate_validation import (
    evaluate_station_name_duplicate,
    load_v2_proposal_review,
    is_ac_name_unique_violation,
    is_investigation_conflict_detail,
)
from .proposal_identity import (
    ACTIVE_STATUSES,
    correction_identity,
    entity_tuple,
    proposed_after_value,
    proposed_before_value,
)
from .script_repair import proposal_blocks_bulk_apply
from .json_normalize import JsonNormalizationError, normalize_for_jsonb, normalize_row_mapping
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


async def edit_draft(session, *, proposal_id, value, reason, actor):
    row = await one(session, "SELECT * FROM public.polling_identity_proposals WHERE proposal_id=:pid FOR UPDATE", pid=proposal_id)
    if not row:
        raise HTTPException(404, "Proposal not found")
    if row["status"] != "draft" or row["kind"] not in ("normalize_station_name", "set_booth_name"):
        raise HTTPException(409, "Only draft station or room names can be edited")
    value = value.strip()
    if not value:
        raise HTTPException(400, "A nonempty name is required")
    preview = dict(row.get("preview") or {})
    if not await _source_state_matches_preview(session, kind=row["kind"], ps_id=row.get("ps_id"),
        booth_id=row.get("booth_id"), village_id=row.get("village_id"), preview=preview):
        raise HTTPException(409, "Source changed; rescan before editing")
    evidence = dict(row.get("evidence") or {})
    if row["kind"] == "normalize_station_name":
        dup = await evaluate_station_name_duplicate(
            session,
            ac_no=int(row["ac_no"]),
            ps_id=int(row["ps_id"]),
            proposed_name=value,
            village_resolution=evidence.get("village_resolution") if isinstance(evidence, dict) else None,
        )
        if dup.has_blocking_conflict:
            raise HTTPException(409, dup.blocking_message or "Potential duplicate requires investigation")
        preview.update(
            after_station_name=value,
            conflict=False,
            collision_ps_id=None,
            requires_investigation=dup.needs_investigation,
            duplicate_status=dup.status,
        )
        evidence["duplicate_evaluation"] = dup.as_evidence()
        edit_needs_review = dup.needs_investigation
    else:
        booth = await one(session, "SELECT booth_no FROM public.election_booths WHERE booth_id=:bid AND ac_no=:ac", bid=row["booth_id"], ac=row["ac_no"])
        if not booth or value == str(booth["booth_no"]):
            raise HTTPException(409, "Room label must differ from the official ECI booth number")
        preview["after_booth_name"] = value
        edit_needs_review = False
    ident = correction_identity(ac_no=row["ac_no"], kind=row["kind"], ps_id=row.get("ps_id"), booth_id=row.get("booth_id"), village_id=row.get("village_id"), preview=preview)
    peer = await one(session, "SELECT proposal_id FROM public.polling_identity_proposals WHERE correction_identity=:ident AND status IN ('draft','approved') AND proposal_id<>:pid LIMIT 1", ident=ident, pid=proposal_id)
    if peer:
        raise HTTPException(409, "This correction already exists; review the existing proposal")
    evidence.update(needs_review=edit_needs_review, manually_reviewed=True)
    safe_preview = normalize_for_jsonb(preview)
    safe_evidence = normalize_for_jsonb(evidence)
    await session.execute(update(P).where(P.c.proposal_id == proposal_id).values(preview=safe_preview,
        evidence=safe_evidence, correction_identity=ident, confidence=1.0, reason=reason))
    await record_admin_audit(session, acting_root_admin=actor, action="POLLING_IDENTITY_MANUAL_EDIT",
        entity_type="polling_identity_proposals", entity_id=str(proposal_id),
        previous_value=normalize_for_jsonb({"preview": row.get("preview")}),
        updated_value=normalize_for_jsonb({"preview": safe_preview}), reason=reason)
    return await get_proposal(session, proposal_id)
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


def _is_v2_station_name(row: dict[str, Any]) -> bool:
    evidence = row.get("evidence") or {}
    validation = evidence.get("validation") if isinstance(evidence, dict) else None
    return (row.get("kind") == "normalize_station_name"
            and isinstance(validation, dict) and validation.get("contract") == "v2")


async def _v2_review_for_proposal(session, row: dict[str, Any]) -> dict[str, Any] | None:
    if not _is_v2_station_name(row):
        return None
    if row.get("status") not in ("draft", "approved"):
        return None
    review = await load_v2_proposal_review(session, ac_no=int(row["ac_no"]), target=row)
    return review.get(str(row["proposal_id"]))


async def _assert_v2_review_clear(session, row: dict[str, Any]) -> None:
    review = await _v2_review_for_proposal(session, row)
    if review:
        raise HTTPException(
            409,
            f"Proposal {row['proposal_id']} requires manual investigation: "
            f"{review['status']} (village_id={review['village_id']}, "
            f"peer_ps_ids={review['peer_ps_ids']}, current_ps_ids={review['current_ps_ids']})",
        )


def public_proposal(row: dict[str, Any] | None,
                    review: dict[str, Any] | None = None) -> dict[str, Any] | None:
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
    evidence = out.get("evidence") or {}
    out["has_conflict"] = bool(
        isinstance(evidence, dict) and evidence.get("conflicts_with")
    )
    out["needs_review"] = bool(
        isinstance(evidence, dict) and evidence.get("needs_review")
    ) or bool(review)
    if review:
        out["cross_proposal_review"] = review
        out["has_conflict"] = True
    return out


async def list_proposals(
    session,
    *,
    ac_no: int | None = None,
    job_id: UUID | None = None,
    kind: str | None = None,
    status: str | None = None,
    needs_review: bool | None = None,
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
        from .analysis import append_proposal_job_scope

        append_proposal_job_scope(clauses, filters, job_id)
    if status:
        clauses.append("status = :st")
        filters["st"] = status
    if kind:
        clauses.append("kind = :kind")
        filters["kind"] = kind
    where = " AND ".join(clauses)
    if needs_review is None:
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
        reviews: dict[str, dict[str, Any]] = {}
        review_acs = {int(r["ac_no"]) for r in found if _is_v2_station_name(dict(r))}
        for review_ac in review_acs:
            reviews.update(await load_v2_proposal_review(session, ac_no=review_ac))
        return {
            "items": [public_proposal(dict(r), reviews.get(str(r["proposal_id"]))) for r in found],
            "total": total,
            "page": safe_page,
            "page_size": safe_size,
        }

    found_all = await rows(
        session,
        f"""
        SELECT * FROM public.polling_identity_proposals
        WHERE {where}
        ORDER BY created_at DESC
        """,
        **filters,
    )
    reviews = {}
    review_acs = {int(r["ac_no"]) for r in found_all if _is_v2_station_name(dict(r))}
    for review_ac in review_acs:
        reviews.update(await load_v2_proposal_review(session, ac_no=review_ac))
    filtered = [
        item
        for r in found_all
        if (item := public_proposal(dict(r), reviews.get(str(r["proposal_id"])))) is not None
        and bool(item["needs_review"]) is bool(needs_review)
    ]
    return {
        "items": filtered[offset : offset + safe_size],
        "total": len(filtered),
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
    return public_proposal(dict(row), await _v2_review_for_proposal(session, dict(row)))


async def _current_field_value(
    session,
    *,
    kind: str,
    ps_id: int | None,
    booth_id: int | None,
    village_id: int | None,
) -> str | None:
    if kind == "normalize_station_name" and ps_id:
        row = await one(session, "SELECT name FROM public.polling_stations WHERE ps_id=:id", id=ps_id)
        return row["name"] if row else None
    if kind == "set_booth_name" and booth_id:
        row = await one(session, "SELECT booth_name FROM public.election_booths WHERE booth_id=:id", id=booth_id)
        return row["booth_name"] if row else None
    if kind == "set_locality_type" and village_id:
        row = await one(
            session, "SELECT locality_type FROM public.villages WHERE village_id=:id", id=village_id
        )
        return row["locality_type"] if row else None
    if kind == "link_station_locality" and ps_id:
        row = await one(session, "SELECT village_id::text FROM public.polling_stations WHERE ps_id=:id", id=ps_id)
        return row["village_id"] if row else None
    if kind == "link_booth_locality" and booth_id:
        row = await one(session, "SELECT village_id::text FROM public.election_booths WHERE booth_id=:id", id=booth_id)
        return row["village_id"] if row else None
    return None


async def correction_already_satisfied(
    session,
    *,
    kind: str,
    ps_id: int | None,
    booth_id: int | None,
    village_id: int | None,
    preview: dict[str, Any],
) -> bool:
    """True when live DB already matches the proposed end state."""
    current = await _current_field_value(
        session, kind=kind, ps_id=ps_id, booth_id=booth_id, village_id=village_id
    )
    if current is None and kind not in ("set_booth_name",):
        return False
    after = proposed_after_value(kind, preview)
    if kind in ("link_station_locality", "link_booth_locality"):
        return str(current or "") == after and bool(after)
    from .proposal_identity import _norm

    return _norm(current) == after and bool(after)


async def _source_state_matches_preview(
    session,
    *,
    kind: str,
    ps_id: int | None,
    booth_id: int | None,
    village_id: int | None,
    preview: dict[str, Any],
    lock: bool = True,
) -> bool:
    from .proposal_identity import _norm

    before_expected = proposed_before_value(kind, preview)
    before_keys = {
        "normalize_station_name": "before_station_name", "set_booth_name": "before_booth_name",
        "link_station_locality": "before_village_id", "link_booth_locality": "before_village_id",
        "set_locality_type": "before_locality_type",
    }
    if not before_expected and before_keys.get(kind) not in preview:
        return True
    # Serialize competing corrections before checking source state, including null room labels.
    for_update = " FOR UPDATE" if lock else ""
    if kind in ("normalize_station_name", "link_station_locality"):
        target = await one(session, f"SELECT ps_id FROM public.polling_stations WHERE ps_id=:id{for_update}", id=ps_id)
    elif kind in ("set_booth_name", "link_booth_locality"):
        target = await one(session, f"SELECT booth_id FROM public.election_booths WHERE booth_id=:id{for_update}", id=booth_id)
    elif kind == "set_locality_type":
        target = await one(session, f"SELECT village_id FROM public.villages WHERE village_id=:id{for_update}", id=village_id)
    else:
        return True
    if not target:
        return False
    current = await _current_field_value(
        session, kind=kind, ps_id=ps_id, booth_id=booth_id, village_id=village_id
    )
    return _norm(current) == before_expected


async def _append_conflict_evidence(session, proposal_id: UUID, other_id: str) -> None:
    row = await one(
        session,
        "SELECT evidence FROM public.polling_identity_proposals WHERE proposal_id = :pid FOR UPDATE",
        pid=proposal_id,
    )
    if not row:
        return
    ev = dict(row.get("evidence") or {})
    conflicts = [str(x) for x in (ev.get("conflicts_with") or [])]
    if other_id not in conflicts:
        conflicts.append(other_id)
    ev["conflicts_with"] = conflicts
    ev["needs_review"] = True
    await session.execute(
        update(P).where(P.c.proposal_id == proposal_id).values(evidence=normalize_for_jsonb(ev))
    )


async def _return_reused_proposal(
    session,
    row: dict[str, Any],
    *,
    scan_job_id: UUID,
) -> dict[str, Any]:
    """Reuse active proposal without mutating approval history or originating job_id."""
    status = row.get("status")
    if status == "approved":
        return public_proposal(dict(row))
    if status == "draft":
        ev = dict(row.get("evidence") or {})
        seen = [str(x) for x in (ev.get("seen_on_job_ids") or [])]
        sj = str(scan_job_id)
        if sj not in seen:
            seen.append(sj)
            ev["seen_on_job_ids"] = seen[-20:]
            safe_ev = normalize_for_jsonb(ev)
            await session.execute(
                update(P).where(P.c.proposal_id == row["proposal_id"]).values(evidence=safe_ev)
            )
            row = {**row, "evidence": safe_ev}
    return public_proposal(dict(row))


async def _supersede_draft(
    session,
    proposal_id: UUID,
    *,
    superseded_by: UUID | None,
    reason: str,
) -> None:
    await session.execute(
        text(
            """
            UPDATE public.polling_identity_proposals
            SET status = 'superseded', superseded_by = :sb, reason = :reason
            WHERE proposal_id = :pid
            """
        ),
        {"pid": proposal_id, "sb": superseded_by, "reason": (reason or "")[:2000]},
    )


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
) -> dict[str, Any] | None:
    if kind not in PROPOSAL_KINDS:
        raise ValueError(f"unsupported kind {kind}")
    try:
        preview = normalize_for_jsonb(preview or {})
        evidence = normalize_for_jsonb(dict(evidence or {}))
    except JsonNormalizationError as exc:
        raise ValueError(f"proposal JSON payload invalid (kind={kind!r}): {exc}") from exc

    if await correction_already_satisfied(
        session, kind=kind, ps_id=ps_id, booth_id=booth_id, village_id=village_id, preview=preview
    ):
        return None

    ident = correction_identity(
        ac_no=ac_no,
        kind=kind,
        ps_id=ps_id,
        booth_id=booth_id,
        village_id=village_id,
        preview=preview,
    )

    existing = await one(
        session,
        """
        SELECT * FROM public.polling_identity_proposals
        WHERE ac_no = :ac AND correction_identity = :ident
          AND status IN ('draft', 'approved')
        FOR UPDATE
        """,
        ac=ac_no,
        ident=ident,
    )
    if existing:
        prop = dict(existing)
        if await _source_state_matches_preview(
            session,
            kind=kind,
            ps_id=ps_id,
            booth_id=booth_id,
            village_id=village_id,
            preview=dict(prop.get("preview") or {}),
        ):
            return await _return_reused_proposal(session, prop, scan_job_id=job_id)
        await _supersede_draft(
            session,
            prop["proposal_id"],
            superseded_by=None,
            reason="Superseded: live source no longer matches proposal preview",
        )

    # Supersede stale active rows on same entity when source data drifted.
    entity = entity_tuple(kind, ps_id=ps_id, booth_id=booth_id, village_id=village_id)
    _, e_ps, e_booth, e_vil = entity
    stale_clauses = ["ac_no = :ac", "kind = :kind", "status IN ('draft', 'approved')"]
    params: dict[str, Any] = {"ac": ac_no, "kind": kind}
    if e_ps is not None:
        stale_clauses.append("ps_id = :ps")
        params["ps"] = e_ps
    if e_booth is not None:
        stale_clauses.append("booth_id = :booth")
        params["booth"] = e_booth
    if e_vil is not None:
        stale_clauses.append("village_id = :vil")
        params["vil"] = e_vil
    peers = await rows(
        session,
        f"SELECT * FROM public.polling_identity_proposals WHERE {' AND '.join(stale_clauses)} FOR UPDATE",
        **params,
    )
    current = await _current_field_value(
        session, kind=kind, ps_id=ps_id, booth_id=booth_id, village_id=village_id
    )
    from .proposal_identity import _norm

    before_expected = proposed_before_value(kind, preview)
    if before_expected and current is not None and _norm(current) != before_expected:
        evidence["source_drift"] = {"expected_before": before_expected, "current": current}

    proposal_id = uuid4()
    reuse_peer = next((p for p in peers if p.get("correction_identity") == ident), None)
    if reuse_peer is not None:
        if await _source_state_matches_preview(
            session,
            kind=kind,
            ps_id=ps_id,
            booth_id=booth_id,
            village_id=village_id,
            preview=dict(reuse_peer.get("preview") or {}),
        ):
            return await _return_reused_proposal(session, dict(reuse_peer), scan_job_id=job_id)
        await _supersede_draft(
            session,
            reuse_peer["proposal_id"],
            superseded_by=None,
            reason="Superseded: live source no longer matches proposal preview",
        )

    for peer in peers:
        peer_id = peer["proposal_id"]
        if peer.get("correction_identity") == ident:
            continue
        peer_after = proposed_after_value(kind, dict(peer.get("preview") or {}))
        if peer_after == proposed_after_value(kind, preview):
            await _supersede_draft(
                session,
                peer_id,
                superseded_by=None,
                reason="Superseded by equivalent correction on newer scan",
            )
            continue
        peer_key = str(peer_id)
        evidence.setdefault("conflicts_with", []).append(peer_key)
        evidence["needs_review"] = True
        await _append_conflict_evidence(session, peer_id, str(proposal_id))

    evidence = normalize_for_jsonb(evidence)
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
            correction_identity=ident,
            confidence=max(0.0, min(1.0, float(confidence))),
            source=source,
            evidence=evidence,
            preview=preview,
            snapshot={},
            reason=(reason or "")[:2000],
            created_by=created_by,
        )
        .returning(P)
    )
    row = None
    try:
        async with session.begin_nested():
            row = (await session.execute(stmt)).mappings().one()
    except IntegrityError as exc:
        row = None
        pgcode = getattr(getattr(exc, "orig", None), "sqlstate", None) or getattr(
            getattr(exc, "orig", None), "pgcode", None
        )
        if pgcode and pgcode != "23505":
            raise
    if row is None:
        raced = await one(
            session,
            """
            SELECT * FROM public.polling_identity_proposals
            WHERE ac_no = :ac AND correction_identity = :ident
              AND status IN ('draft', 'approved')
            """,
            ac=ac_no,
            ident=ident,
        )
        if raced:
            return await _return_reused_proposal(session, dict(raced), scan_job_id=job_id)
        raise ValueError(
            f"polling_identity_proposals insert rejected (kind={kind!r}, source={source!r}): "
            "unique active correction_identity. Apply Alembic legacy_20261215_06."
        )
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
        prev = dict(prop.get("preview") or {})
        if prop["kind"] in ("investigate_village_conflict", "unresolved_encoding", "merge_duplicate_station"):
            raise HTTPException(
                409,
                f"Proposal {pid} ({prop['kind']}) is informational only and cannot be approved",
            )
        if prev.get("conflict"):
            raise HTTPException(
                409,
                f"Proposal {pid} ({prop['kind']}) requires individual investigation before approval",
            )
        if (
            prop["kind"] == "set_booth_name"
            and prev.get("booth_no") is not None
            and str(prev.get("after_booth_name") or "").strip() == str(prev.get("booth_no")).strip()
        ):
            raise HTTPException(409, f"Proposal {pid} copies official booth_no; edit room label first")
        ev = dict(prop.get("evidence") or {})
        if ev.get("conflicts_with"):
            raise HTTPException(
                409,
                f"Proposal {pid} has conflicting values flagged for review",
            )
        await _assert_v2_review_clear(session, prop)
        values: dict[str, Any] = {
            "status": "approved",
            "approved_by": actor_id(actor),
            "approved_at": text("now()"),
            "rejected_by": None,
            "rejected_at": None,
        }
        if prev.get("requires_investigation"):
            prev["requires_investigation"] = False
            values["preview"] = normalize_for_jsonb(prev)
        if ev.get("needs_review"):
            ev["needs_review"] = False
            ev["manually_reviewed"] = True
            values["evidence"] = normalize_for_jsonb(ev)
        await session.execute(
            update(P)
            .where(P.c.proposal_id == pid)
            .values(**values)
        )
        approved.append(str(pid))

    await record_admin_audit(
        session,
        acting_root_admin=actor,
        action="POLLING_IDENTITY_APPROVE",
        entity_type="polling_identity_proposals",
        entity_id=str(ac_no),
        previous_value=normalize_for_jsonb({"proposal_ids": [str(p) for p in proposal_ids]}),
        updated_value=normalize_for_jsonb({"approved": approved}),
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
        previous_value=normalize_for_jsonb({"proposal_ids": [str(p) for p in proposal_ids]}),
        updated_value=normalize_for_jsonb({"rejected": rejected}),
        reason=reason,
    )
    return {"ac_no": ac_no, "rejected": rejected}


async def acknowledge_collision(
    session,
    *,
    actor: dict[str, Any],
    proposal_ids: list[UUID],
    ac_no: int,
    reason: str,
) -> dict[str, Any]:
    """Allow human-verified distinct-room stations in the same village to share a school name."""
    if not proposal_ids:
        raise HTTPException(400, "proposal_ids required")
    acknowledged: list[str] = []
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
        if row["kind"] != "normalize_station_name":
            raise HTTPException(409, f"Proposal {pid} ({row['kind']}) is not a station name proposal")
        prop = dict(row)
        review = await _v2_review_for_proposal(session, prop)
        if review and review.get("status") == "village_unresolved":
            raise HTTPException(
                409,
                f"Proposal {pid} has an unresolved village; verify or link the village before acknowledging",
            )
        ev = dict(prop.get("evidence") or {})
        if ev.get("conflicts_with"):
            raise HTTPException(
                409,
                f"Proposal {pid} has conflicting proposal values; resolve conflicts first",
            )
        prev = dict(prop.get("preview") or {})
        ev["collision_acknowledged"] = True
        ev["collision_acknowledged_by"] = actor_id(actor)
        ev["manually_reviewed"] = True
        ev["needs_review"] = False
        prev["conflict"] = False
        prev["requires_investigation"] = False
        await session.execute(
            update(P)
            .where(P.c.proposal_id == pid)
            .values(
                evidence=normalize_for_jsonb(ev),
                preview=normalize_for_jsonb(prev),
            )
        )
        acknowledged.append(str(pid))

    await record_admin_audit(
        session,
        acting_root_admin=actor,
        action="POLLING_IDENTITY_COLLISION_ACKNOWLEDGED",
        entity_type="polling_identity_proposals",
        entity_id=str(ac_no),
        previous_value=normalize_for_jsonb({"proposal_ids": [str(p) for p in proposal_ids]}),
        updated_value=normalize_for_jsonb({"acknowledged": acknowledged}),
        reason=reason,
    )
    return {"ac_no": ac_no, "acknowledged": acknowledged}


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
        snap["station"] = normalize_row_mapping(row)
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
        snap["booth"] = normalize_row_mapping(row)
    elif kind == "unresolved_encoding" and proposal.get("ps_id"):
        row = await one(
            session,
            "SELECT ps_id, ac_no, name, village_id FROM public.polling_stations WHERE ps_id=:id",
            id=proposal["ps_id"],
        )
        snap["station"] = normalize_row_mapping(row) if row else {}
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
        snap["booth"] = normalize_row_mapping(row)
    elif kind == "link_station_locality" and proposal.get("ps_id"):
        row = await one(
            session,
            "SELECT ps_id, ac_no, name, village_id FROM public.polling_stations WHERE ps_id=:id FOR UPDATE",
            id=proposal["ps_id"],
        )
        if not row:
            raise HTTPException(404, f"Station {proposal['ps_id']} not found")
        snap["station"] = normalize_row_mapping(row)
    elif kind == "set_locality_type" and proposal.get("village_id"):
        row = await one(
            session,
            "SELECT village_id, ac_no, name, locality_type FROM public.villages WHERE village_id=:id FOR UPDATE",
            id=proposal["village_id"],
        )
        if not row:
            raise HTTPException(404, f"Locality {proposal['village_id']} not found")
        snap["village"] = normalize_row_mapping(row)
    return normalize_for_jsonb(snap)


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
        cur = await one(
            session,
            "SELECT ps_id, name FROM public.polling_stations WHERE ps_id = :pid AND ac_no = :ac",
            pid=ps_id,
            ac=ac_no,
        )
        if not cur:
            raise HTTPException(404, f"Station {ps_id} not found on AC {ac_no}")
        if (cur.get("name") or "").strip() == new_name:
            return {"renamed": False, "idempotent": True, "ps_id": ps_id, "name": new_name}
        ev = proposal.get("evidence") or {}
        dup = await evaluate_station_name_duplicate(
            session,
            ac_no=ac_no,
            ps_id=int(ps_id),
            proposed_name=new_name,
            village_resolution=ev.get("village_resolution") if isinstance(ev, dict) else None,
        )
        if dup.needs_investigation:
            collision_acknowledged = bool(isinstance(ev, dict) and ev.get("collision_acknowledged"))
            if not (collision_acknowledged and dup.status == "same_village_potential_duplicate"):
                raise HTTPException(
                    409,
                    dup.blocking_message
                    or f"Station name {new_name!r} on AC {ac_no} requires manual investigation.",
                )
        try:
            async with session.begin_nested():
                await session.execute(
                    text("UPDATE public.polling_stations SET name = :name WHERE ps_id = :pid AND ac_no = :ac"),
                    {"name": new_name, "pid": ps_id, "ac": ac_no},
                )
        except IntegrityError as exc:
            if is_ac_name_unique_violation(exc):
                raise HTTPException(
                    409,
                    f"Database constraint uq_polling_station_ac_name (ac_no, name) blocks "
                    f"cross-village duplicate name {new_name!r} on AC {ac_no}; "
                    f"schema approval required before applying.",
                ) from exc
            raise
        return {"renamed": True, "ps_id": ps_id, "name": new_name}

    if kind == "set_booth_name":
        booth_id = proposal["booth_id"]
        booth_name = preview.get("after_booth_name")
        if booth_name is not None:
            booth_name = str(booth_name).strip() or None
        # Hard rule: never touch booth_no
        cur = await one(
            session,
            "SELECT booth_id, ac_no, ps_id, booth_no FROM public.election_booths WHERE booth_id=:id",
            id=booth_id,
        )
        if not cur:
            raise HTTPException(404, f"Booth {booth_id} not found")
        if cur.get("ac_no") is not None and int(cur["ac_no"]) != int(proposal["ac_no"]):
            raise HTTPException(400, "booth ac_no must match proposal ac_no")
        if (
            proposal.get("ps_id") is not None
            and cur.get("ps_id") is not None
            and int(cur["ps_id"]) != int(proposal["ps_id"])
        ):
            raise HTTPException(409, f"Booth {booth_id} no longer belongs to station {proposal['ps_id']}")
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
        if station.get("ac_no") is not None and int(station["ac_no"]) != int(proposal["ac_no"]):
            raise HTTPException(400, "station ac_no must match proposal ac_no")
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
        booth_villages = await rows(
            session,
            """
            SELECT DISTINCT village_id
            FROM public.election_booths
            WHERE ps_id = :pid AND ac_no = :ac AND village_id IS NOT NULL
            """,
            pid=ps_id,
            ac=int(proposal["ac_no"]),
        )
        conflicting_bvids = [int(b["village_id"]) for b in booth_villages if int(b["village_id"]) != village_id]
        if conflicting_bvids:
            raise HTTPException(
                409,
                f"Station {ps_id} has booths linked to village_id={conflicting_bvids}; "
                f"village association is ambiguous — manual investigation required.",
            )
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
        if (
            proposal.get("ps_id") is not None
            and booth.get("ps_id") is not None
            and int(booth["ps_id"]) != int(proposal["ps_id"])
        ):
            raise HTTPException(409, f"Booth {booth_id} no longer belongs to station {proposal['ps_id']}")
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
        village = await one(
            session,
            "SELECT village_id, ac_no FROM public.villages WHERE village_id=:id FOR UPDATE",
            id=village_id,
        )
        if not village:
            raise HTTPException(404, f"Locality {village_id} not found")
        if int(village["ac_no"]) != int(proposal["ac_no"]):
            raise HTTPException(400, "locality ac_no must match proposal ac_no")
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
        ev = prop.get("evidence") or {}
        if isinstance(ev, dict) and ev.get("needs_review"):
            raise HTTPException(
                409,
                f"Proposal {pid} is flagged for conflict review; resolve before apply",
            )
        await _assert_v2_review_clear(session, prop)
        if not await _source_state_matches_preview(
            session,
            kind=prop["kind"],
            ps_id=prop.get("ps_id"),
            booth_id=prop.get("booth_id"),
            village_id=prop.get("village_id"),
            preview=dict(prop.get("preview") or {}),
        ):
            raise HTTPException(
                409,
                f"Proposal {pid} no longer matches live data (source drift); re-scan or reject",
            )
        if prop.get("approved_at"):
            approved_at = prop["approved_at"]
            if getattr(approved_at, "tzinfo", None) is None:
                # treat naive as UTC
                from datetime import timezone as _tz

                approved_at = approved_at.replace(tzinfo=_tz.utc)
            if utcnow() - approved_at > timedelta(minutes=APPROVAL_TTL_MINUTES):
                raise HTTPException(409, f"Proposal {pid} approval expired; re-approve")

        snap = normalize_for_jsonb(await _snapshot_before(session, prop))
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
        previous_value=normalize_for_jsonb({"proposal_ids": [str(p) for p in proposal_ids]}),
        updated_value=normalize_for_jsonb({"results": results}),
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
    job_id: UUID | None = None,
    kind: str | None = None,
    encoding_filter: str | None = None,
) -> dict[str, int]:
    """Count proposals that an AC-wide apply job would touch."""
    from .analysis import NEEDS_REVIEW_EXCLUSION, append_proposal_job_scope, encoding_filter_clause

    review_guard = NEEDS_REVIEW_EXCLUSION
    clauses_d = ["ac_no = :ac", "status = 'draft'", review_guard]
    clauses_a = ["ac_no = :ac", "status = 'approved'", review_guard]
    params: dict[str, Any] = {"ac": ac_no}
    append_proposal_job_scope(clauses_d, params, job_id)
    append_proposal_job_scope(clauses_a, params, job_id)
    if kind:
        clauses_d.append("kind = :kind")
        clauses_a.append("kind = :kind")
        params["kind"] = kind
    enc_sql, enc_params = encoding_filter_clause(encoding_filter)
    params.update(enc_params)
    where_d = " AND ".join(clauses_d) + enc_sql
    where_a = " AND ".join(clauses_a) + enc_sql
    draft = int(
        await session.scalar(
            text(f"SELECT count(*) FROM public.polling_identity_proposals WHERE {where_d}"),
            params,
        )
        or 0
    )
    approved = int(
        await session.scalar(
            text(f"SELECT count(*) FROM public.polling_identity_proposals WHERE {where_a}"),
            params,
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
    job_id: UUID | None = None,
    kind: str | None = None,
    encoding_filter: str | None = None,
) -> int:
    from .analysis import (
        NEEDS_REVIEW_EXCLUSION,
        append_proposal_job_scope,
        encoding_filter_clause,
    )

    check_apply_confirmation(confirmation, ac_no)
    clauses = [
        "ac_no = :ac",
        "status = 'draft'",
        NEEDS_REVIEW_EXCLUSION,
    ]
    params: dict[str, Any] = {"ac": ac_no}
    append_proposal_job_scope(clauses, params, job_id)
    if kind:
        clauses.append("kind = :kind")
        params["kind"] = kind
    enc_sql, enc_params = encoding_filter_clause(encoding_filter)
    params.update(enc_params)
    where = " AND ".join(clauses) + enc_sql
    drafts = await rows(
        session,
        f"""
        SELECT proposal_id, kind, confidence, preview, evidence
        FROM public.polling_identity_proposals
        WHERE {where}
        FOR UPDATE
        """,
        **params,
    )
    review_map = (await load_v2_proposal_review(session, ac_no=ac_no)
                  if any(_is_v2_station_name(dict(row)) for row in drafts) else {})
    approved_ids: list[str] = []
    for row in drafts:
        prop = dict(row)
        if proposal_blocks_bulk_apply(
            prop["kind"],
            float(prop["confidence"]) if prop.get("confidence") is not None else None,
            prop.get("preview") or {},
        ):
            continue
        ev = prop.get("evidence") or {}
        if isinstance(ev, dict) and ev.get("needs_review"):
            continue
        if str(prop["proposal_id"]) in review_map:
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


async def refresh_scope_approval_timestamps(
    session,
    *,
    ac_no: int,
    job_id: UUID | None = None,
    kind: str | None = None,
    encoding_filter: str | None = None,
) -> int:
    """Refresh approved_at for in-scope approved rows so long worker apply runs do not hit APPROVAL_TTL."""
    from .analysis import NEEDS_REVIEW_EXCLUSION, append_proposal_job_scope, encoding_filter_clause

    clauses = ["ac_no = :ac", "status = 'approved'", NEEDS_REVIEW_EXCLUSION]
    params: dict[str, Any] = {"ac": ac_no}
    append_proposal_job_scope(clauses, params, job_id)
    if kind:
        clauses.append("kind = :kind")
        params["kind"] = kind
    enc_sql, enc_params = encoding_filter_clause(encoding_filter)
    params.update(enc_params)
    where = " AND ".join(clauses) + enc_sql
    res = await session.execute(
        text(
            f"""
            UPDATE public.polling_identity_proposals
            SET approved_at = now()
            WHERE {where}
            """
        ),
        params,
    )
    return int(res.rowcount or 0)


async def _reject_apply_conflict(
    session,
    *,
    proposal_id: UUID,
    actor: dict[str, Any],
    detail: str,
) -> None:
    note = f"Apply skipped: {detail}"[:2000]
    await session.execute(
        update(P)
        .where(P.c.proposal_id == proposal_id)
        .values(
            status="rejected",
            rejected_by=actor_id(actor),
            rejected_at=text("now()"),
            reason=note,
        )
    )


async def _flag_apply_for_investigation(
    session,
    *,
    proposal_id: UUID,
    detail: str,
    preview: dict[str, Any] | None,
    evidence: dict[str, Any] | None,
) -> None:
    """Demote potential-duplicate/ambiguous-village proposals to draft review instead of rejecting."""
    ev = dict(evidence or {})
    ev["needs_review"] = True
    prev = dict(preview or {})
    prev["requires_investigation"] = True
    if "uq_polling_station_ac_name" in detail.lower():
        ev["schema_constraint_blocked"] = "uq_polling_station_ac_name"
    else:
        prev["conflict"] = True
    note = f"Needs investigation: {detail}"[:2000]
    await session.execute(
        update(P)
        .where(P.c.proposal_id == proposal_id)
        .values(
            status="draft",
            approved_by=None,
            approved_at=None,
            evidence=normalize_for_jsonb(ev),
            preview=normalize_for_jsonb(prev),
            reason=note,
        )
    )


async def apply_one_approved_proposal(
    session,
    *,
    actor: dict[str, Any],
    ac_no: int,
    job_id: UUID | None = None,
    kind: str | None = None,
    encoding_filter: str | None = None,
    conflict_policy: str = "raise",
    enforce_approval_ttl: bool = True,
) -> dict[str, Any] | None:
    """Lock and apply the oldest approved proposal for an AC. Returns None when done."""
    from .analysis import NEEDS_REVIEW_EXCLUSION, append_proposal_job_scope, encoding_filter_clause

    clauses = [
        "ac_no = :ac",
        "status = 'approved'",
        NEEDS_REVIEW_EXCLUSION,
    ]
    params: dict[str, Any] = {"ac": ac_no}
    append_proposal_job_scope(clauses, params, job_id)
    if kind:
        clauses.append("kind = :kind")
        params["kind"] = kind
    enc_sql, enc_params = encoding_filter_clause(encoding_filter)
    params.update(enc_params)
    where = " AND ".join(clauses) + enc_sql
    row = await one(
        session,
        f"""
        SELECT * FROM public.polling_identity_proposals
        WHERE {where}
        ORDER BY created_at ASC
        LIMIT 1
        FOR UPDATE SKIP LOCKED
        """,
        **params,
    )
    if not row:
        return None
    prop = dict(row)
    pid = prop["proposal_id"]

    async def _finish_apply() -> dict[str, Any]:
        ev = prop.get("evidence") or {}
        if isinstance(ev, dict) and ev.get("needs_review"):
            raise HTTPException(409, f"Proposal {pid} is flagged for conflict review")
        await _assert_v2_review_clear(session, prop)
        if not await _source_state_matches_preview(
            session,
            kind=prop["kind"],
            ps_id=prop.get("ps_id"),
            booth_id=prop.get("booth_id"),
            village_id=prop.get("village_id"),
            preview=dict(prop.get("preview") or {}),
        ):
            raise HTTPException(409, f"Proposal {pid} source drift — skip apply")
        if enforce_approval_ttl and prop.get("approved_at"):
            approved_at = prop["approved_at"]
            if getattr(approved_at, "tzinfo", None) is None:
                from datetime import timezone as _tz

                approved_at = approved_at.replace(tzinfo=_tz.utc)
            if utcnow() - approved_at > timedelta(minutes=APPROVAL_TTL_MINUTES):
                raise HTTPException(409, f"Proposal {pid} approval expired; re-approve")

        snap = normalize_for_jsonb(await _snapshot_before(session, prop))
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

    try:
        return await _finish_apply()
    except HTTPException as exc:
        if conflict_policy != "reject_and_continue" or exc.status_code not in (400, 409):
            raise
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        if is_investigation_conflict_detail(detail):
            await _flag_apply_for_investigation(
                session,
                proposal_id=pid,
                detail=detail,
                preview=prop.get("preview"),
                evidence=prop.get("evidence"),
            )
            return {
                "proposal_id": str(pid),
                "status": "draft",
                "needs_review": True,
                "skipped": True,
                "detail": detail,
            }
        await _reject_apply_conflict(session, proposal_id=pid, actor=actor, detail=detail)
        return {"proposal_id": str(pid), "status": "rejected", "skipped": True, "detail": detail}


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
        row = await apply_one_approved_proposal(
            session,
            actor=actor,
            ac_no=ac_no,
            conflict_policy="reject_and_continue",
        )
        if row is None:
            break
        if not row.get("skipped"):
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
        previous_value=normalize_for_jsonb({"proposal_ids": [str(p) for p in proposal_ids]}),
        updated_value=normalize_for_jsonb({"results": results}),
        reason=reason,
    )
    return {"ac_no": ac_no, "results": results}
