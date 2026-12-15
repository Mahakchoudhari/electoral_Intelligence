"""Re-run AI parse for a single draft correction (human-triggered)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError

from electoral_db.models import POLLING_IDENTITY_PROPOSALS_TABLE as P

from .ai import parse_with_ai
from .audit import scan_station_finding
from .corrections import _append_conflict_evidence, public_proposal
from .common import actor_id, one, rows
from .analysis import proposals_has_correction_identity
from .proposal_identity import correction_identity, proposed_after_value
from .text_keys import match_key

logger = logging.getLogger("electoral_intelligence.polling_identity_ai_retry")

_AI_RETRY_KINDS = frozenset({"normalize_station_name", "set_booth_name", "set_locality_type"})


async def _name_collision(session, *, ac_no: int, name: str, exclude_ps_id: int) -> dict[str, Any] | None:
    row = await one(
        session,
        """
        SELECT ps_id, name FROM public.polling_stations
        WHERE ac_no = :ac AND lower(trim(name)) = lower(trim(:name)) AND ps_id <> :pid
        LIMIT 1
        """,
        ac=ac_no,
        name=name,
        pid=exclude_ps_id,
    )
    return dict(row) if row else None


async def _clear_conflict_flags(session, proposal_ids: list[UUID]) -> None:
    for pid in proposal_ids:
        row = await one(
            session,
            "SELECT evidence FROM public.polling_identity_proposals WHERE proposal_id = :pid FOR UPDATE",
            pid=pid,
        )
        if not row:
            continue
        ev = dict(row.get("evidence") or {})
        changed = False
        if "needs_review" in ev:
            ev.pop("needs_review", None)
            changed = True
        if "conflicts_with" in ev:
            ev.pop("conflicts_with", None)
            changed = True
        if changed:
            await session.execute(update(P).where(P.c.proposal_id == pid).values(evidence=ev))


async def _reconcile_entity_conflicts(
    session,
    *,
    ac_no: int,
    kind: str,
    ps_id: int | None,
    booth_id: int | None,
    village_id: int | None,
) -> None:
    clauses = ["ac_no = :ac", "kind = :kind", "status IN ('draft', 'approved')"]
    params: dict[str, Any] = {"ac": ac_no, "kind": kind}
    if ps_id is not None:
        clauses.append("ps_id = :ps")
        params["ps"] = ps_id
    if booth_id is not None:
        clauses.append("booth_id = :booth")
        params["booth"] = booth_id
    if village_id is not None:
        clauses.append("village_id = :vil")
        params["vil"] = village_id
    peers = await rows(
        session,
        f"""
        SELECT proposal_id, preview, evidence
        FROM public.polling_identity_proposals
        WHERE {' AND '.join(clauses)}
        FOR UPDATE
        """,
        **params,
    )
    if len(peers) < 2:
        await _clear_conflict_flags(session, [p["proposal_id"] for p in peers])
        return
    pids = [p["proposal_id"] for p in peers]
    await _clear_conflict_flags(session, pids)
    for i, left in enumerate(peers):
        left_after = proposed_after_value(kind, dict(left.get("preview") or {}))
        for right in peers[i + 1 :]:
            right_after = proposed_after_value(kind, dict(right.get("preview") or {}))
            if left_after != right_after:
                await _append_conflict_evidence(session, left["proposal_id"], str(right["proposal_id"]))
                await _append_conflict_evidence(session, right["proposal_id"], str(left["proposal_id"]))


async def retry_proposal_with_ai(
    session,
    *,
    proposal_id: UUID,
    actor: dict[str, Any],
    ai_provider: str | None = None,
    ai_model: str | None = None,
) -> dict[str, Any]:
    """Invoke AI for one draft row and refresh its preview from structured parse output."""
    row = await one(
        session,
        "SELECT * FROM public.polling_identity_proposals WHERE proposal_id = :pid",
        pid=proposal_id,
    )
    if not row:
        raise HTTPException(404, "Proposal not found")
    prop = dict(row)
    if prop.get("status") != "draft":
        raise HTTPException(409, f"Only draft corrections can be AI-retried (got {prop.get('status')})")
    kind = str(prop.get("kind") or "")
    if kind not in _AI_RETRY_KINDS:
        raise HTTPException(400, f"AI retry is not supported for kind {kind!r}")

    ac_no = int(prop["ac_no"])
    ps_id = int(prop["ps_id"]) if prop.get("ps_id") is not None else None
    booth_id = int(prop["booth_id"]) if prop.get("booth_id") is not None else None
    village_id = int(prop["village_id"]) if prop.get("village_id") is not None else None

    finding = await scan_station_finding(session, ac_no=ac_no, ps_id=ps_id) if ps_id else None
    if finding is None and kind != "set_booth_name":
        raise HTTPException(404, "Station not found for this correction")

    repair = (finding or {}).get("script_repair") or {}
    station_blob = repair.get("repaired_for_parse") or (finding or {}).get("station_name") or ""
    prior_preview = dict(prop.get("preview") or {})
    prior_after = proposed_after_value(kind, prior_preview)
    notes = (
        f"Human requested AI retry on proposal {proposal_id}. "
        f"Prior proposed after-value: {prior_after!r}. "
        "Produce the best correction; explain in rationale."
    )
    parse_blob = station_blob or prior_preview.get("before_station_name") or ""
    if notes:
        parse_blob = f"{parse_blob}\n\n[Admin context]\n{notes}"

    # Do not hold a DB transaction open during provider HTTP (Neon idle-in-transaction).
    await session.commit()

    try:
        ai_out = await parse_with_ai(
            station_name=parse_blob,
            booth_no=str(finding["sample_booth_no"]) if finding and finding.get("sample_booth_no") is not None else None,
            village_name=finding.get("village_name") if finding else None,
            village_id=finding.get("village_id") if finding else village_id,
            ac_no=ac_no,
            provider=ai_provider,
            model=ai_model,
        )
    except TypeError as exc:
        # Back-compat if deployed ai.py lacks optional kwargs.
        logger.warning("parse_with_ai retry failed (%s); retrying without admin context", exc)
        ai_out = await parse_with_ai(
            station_name=station_blob or prior_preview.get("before_station_name") or "",
            booth_no=str(finding["sample_booth_no"]) if finding and finding.get("sample_booth_no") is not None else None,
            village_name=finding.get("village_name") if finding else None,
            village_id=finding.get("village_id") if finding else village_id,
            ac_no=ac_no,
            provider=ai_provider,
            model=ai_model,
        )

    if ai_out is None:
        raise HTTPException(
            503,
            "AI parse failed or is disabled. Check polling identity AI config and provider keys.",
        )

    preview = dict(prior_preview)
    evidence = dict(prop.get("evidence") or {})
    original = (finding or {}).get("station_name") or preview.get("before_station_name") or ""

    if kind == "normalize_station_name":
        if not ps_id:
            raise HTTPException(400, "normalize_station_name requires ps_id")
        station_name = (ai_out.station_name or "").strip()
        if not station_name:
            raise HTTPException(422, "AI did not return a station_name")
        if match_key(station_name) == match_key(original):
            raise HTTPException(422, "AI proposed the same name as the current DB value")
        clash = await _name_collision(session, ac_no=ac_no, name=station_name, exclude_ps_id=ps_id)
        preview.update(
            {
                "before_station_name": original,
                "after_station_name": station_name,
                "collision_ps_id": int(clash["ps_id"]) if clash else None,
                "conflict": bool(clash),
            }
        )
        confidence = min(float(ai_out.confidence), 0.55) if clash else float(ai_out.confidence)
        reason = (ai_out.rationale or "AI retry")[:2000]
    elif kind == "set_booth_name":
        if not booth_id:
            raise HTTPException(400, "set_booth_name requires booth_id")
        booth_name = (ai_out.booth_name or "").strip() or None
        if booth_name is None:
            raise HTTPException(422, "AI did not return a booth_name")
        before = preview.get("before_booth_name")
        preview.update({"before_booth_name": before, "after_booth_name": booth_name})
        confidence = float(ai_out.confidence)
        reason = (ai_out.rationale or "AI retry")[:2000]
    else:  # set_locality_type
        if not village_id:
            raise HTTPException(400, "set_locality_type requires village_id")
        loc_type = ai_out.locality_type or "unknown"
        preview.update(
            {
                "before_locality_type": preview.get("before_locality_type"),
                "after_locality_type": loc_type,
            }
        )
        confidence = float(ai_out.confidence)
        reason = (ai_out.rationale or "AI retry")[:2000]

    evidence["ai"] = ai_out.model_dump()
    retries = list(evidence.get("ai_retries") or [])
    retries.append(
        {
            "at": datetime.now(timezone.utc).isoformat(),
            "by_root_admin_id": actor_id(actor),
            "prior_after": prior_after,
        }
    )
    evidence["ai_retries"] = retries[-10:]
    evidence.pop("needs_review", None)
    evidence.pop("conflicts_with", None)

    ident: str | None = None
    has_ident_col = await proposals_has_correction_identity(session)
    if has_ident_col:
        ident = correction_identity(
            ac_no=ac_no,
            kind=kind,
            ps_id=ps_id,
            booth_id=booth_id,
            village_id=village_id,
            preview=preview,
        )

    locked = await one(
        session,
        """
        SELECT * FROM public.polling_identity_proposals
        WHERE proposal_id = :pid FOR UPDATE
        """,
        pid=proposal_id,
    )
    if not locked or dict(locked).get("status") != "draft":
        raise HTTPException(409, "Proposal changed or is no longer draft; refresh and retry")

    if has_ident_col and ident:
        await session.execute(
            text(
                """
                UPDATE public.polling_identity_proposals
                SET status = 'superseded',
                    reason = left(
                        COALESCE(reason, '') || ' | Superseded: peer AI retry produced same correction',
                        2000
                    )
                WHERE ac_no = :ac AND correction_identity = :ident
                  AND proposal_id <> :pid
                  AND status IN ('draft', 'approved')
                """
            ),
            {"ac": ac_no, "ident": ident, "pid": proposal_id},
        )

    values: dict[str, Any] = {
        "preview": preview,
        "evidence": evidence,
        "confidence": max(0.0, min(1.0, confidence)),
        "source": "ai",
        "reason": reason,
    }
    if has_ident_col and ident:
        values["correction_identity"] = ident

    try:
        await session.execute(update(P).where(P.c.proposal_id == proposal_id).values(**values))
    except IntegrityError as exc:
        await session.rollback()
        logger.warning("AI retry correction_identity conflict for %s: %s", proposal_id, exc)
        raise HTTPException(
            409,
            "This AI result matches another active correction. Reject the duplicate row or retry again.",
        ) from exc

    await _reconcile_entity_conflicts(
        session,
        ac_no=ac_no,
        kind=kind,
        ps_id=ps_id,
        booth_id=booth_id,
        village_id=village_id,
    )
    fresh = await one(
        session,
        "SELECT * FROM public.polling_identity_proposals WHERE proposal_id = :pid",
        pid=proposal_id,
    )
    return public_proposal(dict(fresh))