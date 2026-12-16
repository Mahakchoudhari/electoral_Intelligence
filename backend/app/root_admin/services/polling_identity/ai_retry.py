"""Re-run AI parse for a single draft correction (human-triggered)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from electoral_db.models import POLLING_IDENTITY_PROPOSALS_TABLE as P

from .ai import AiParseOutcome, IdentityParseOutput, parse_with_ai_outcome
from .audit import scan_station_finding
from .common import actor_id, one, rows
from .analysis import proposals_has_correction_identity
from .duplicate_validation import evaluate_station_name_duplicate
from .proposal_identity import correction_identity, proposed_after_value
from .script_repair import _looks_readable_english
from .text_keys import match_key

logger = logging.getLogger("electoral_intelligence.polling_identity_ai_retry")

AI_RETRY_KINDS = frozenset({"normalize_station_name", "set_booth_name", "set_locality_type"})
_AI_RETRY_KINDS = AI_RETRY_KINDS


async def assert_retryable_proposal(session: AsyncSession, *, proposal_id: UUID) -> dict[str, Any]:
    """Validate proposal before enqueueing worker AI retry."""
    row = await one(
        session,
        """
        SELECT proposal_id, ac_no, status, kind
        FROM public.polling_identity_proposals
        WHERE proposal_id = :pid
        """,
        pid=proposal_id,
    )
    if not row:
        raise HTTPException(404, "Proposal not found")
    prop = dict(row)
    if prop.get("status") != "draft":
        raise HTTPException(409, f"Only draft corrections can be AI-retried (got {prop.get('status')})")
    kind = str(prop.get("kind") or "")
    if kind not in AI_RETRY_KINDS:
        raise HTTPException(400, f"AI retry is not supported for kind {kind!r}")
    return prop


@dataclass
class RetryContext:
    prop: dict[str, Any]
    finding: dict[str, Any] | None
    parse_blob: str
    original_station_name: str
    prior_preview: dict[str, Any]
    prior_after: str | None
    ac_no: int
    ps_id: int | None
    booth_id: int | None
    village_id: int | None
    kind: str


async def load_retry_context(session: AsyncSession, *, proposal_id: UUID) -> RetryContext:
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

    prior_preview = dict(prop.get("preview") or {})
    prior_after = proposed_after_value(kind, prior_preview)
    original = (finding or {}).get("station_name") or prior_preview.get("before_station_name") or ""
    repair = (finding or {}).get("script_repair") or {}
    # Prefer live Latin label — not Kruti-mangled repaired_for_parse.
    if original and _looks_readable_english(original):
        parse_blob = str(original).strip()
    else:
        parse_blob = (repair.get("repaired_for_parse") or original or "").strip()

    admin_notes = (
        f"Human requested AI retry on proposal {proposal_id}. "
        f"Prior proposed after-value: {prior_after!r}. "
        "Output a sensible station/building label; do not emit garbled script. "
        "Explain in rationale."
    )
    parse_blob = f"{parse_blob}\n\n[Admin context]\n{admin_notes}"

    return RetryContext(
        prop=prop,
        finding=finding,
        parse_blob=parse_blob,
        original_station_name=str(original or ""),
        prior_preview=prior_preview,
        prior_after=prior_after,
        ac_no=ac_no,
        ps_id=ps_id,
        booth_id=booth_id,
        village_id=village_id,
        kind=kind,
    )


class AiRetryProviderError(RuntimeError):
    """Raised when the AI provider call fails during a worker retry_ai job."""

    def __init__(self, message: str, *, retryable: bool = False, status_code: int = 503):
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


async def invoke_retry_ai_outcome(
    ctx: RetryContext,
    *,
    ai_provider: str | None = None,
    ai_model: str | None = None,
    factory=None,
    notes=None,
) -> AiParseOutcome:
    f = ctx.finding
    if (ctx.prop.get("evidence") or {}).get("prompt_version"):
        from .ai_batch import BatchInterpreter, ProviderPaused, BudgetExceeded
        from .ai_contract import context_for, PROMPT_VERSION
        if factory is None:
            return AiParseOutcome(parsed=None, error="Worker provider manager required for versioned AI retry")
        record = {**(f or {}), "ac_no": ctx.ac_no, "ps_id": ctx.ps_id,
            "station_name": ctx.original_station_name, "previous_proposal": ctx.prior_preview,
            "admin_notes": notes}
        engine = BatchInterpreter(factory, provider=ai_provider, model=ai_model,
            batch_size=1, max_tokens=100000, max_cost_usd=1, deadline_seconds=90)
        try:
            values = await engine.interpret([record])
        except ProviderPaused as exc:
            return AiParseOutcome(parsed=None, error=str(exc), retryable=True, status_code=429)
        except BudgetExceeded as exc:
            return AiParseOutcome(parsed=None, error=str(exc), retryable=False)
        rid = context_for(record)["record_id"]
        value = values.get(rid)
        if value is None:
            return AiParseOutcome(parsed=None, error="AI retry returned no valid correlated result", status_code=502)
        selected = value.booth_name if ctx.kind == "set_booth_name" else value.station_name
        def proposed(field):
            return field.value if field.action == "set" else None
        parsed = IdentityParseOutput(station_name=proposed(value.station_name), booth_name=proposed(value.booth_name),
            locality_name=proposed(value.locality_name), locality_type=value.locality_type,
            confidence=min(value.overall_confidence, selected.confidence), rationale=value.rationale)
        return AiParseOutcome(parsed=parsed, metadata={"prompt_version": PROMPT_VERSION,
            **engine.provenance.get(rid, {}), "result": value.model_dump(), "metrics": engine.metrics})
    return await parse_with_ai_outcome(
        factory=factory,
        notes=notes,
        station_name=ctx.parse_blob,
        booth_no=str(f["sample_booth_no"]) if f and f.get("sample_booth_no") is not None else None,
        village_name=f.get("village_name") if f else None,
        village_id=f.get("village_id") if f else ctx.village_id,
        ac_no=ctx.ac_no,
        provider=ai_provider,
        model=ai_model,
    )


async def invoke_retry_ai(
    ctx: RetryContext,
    *,
    ai_provider: str | None = None,
    ai_model: str | None = None,
) -> IdentityParseOutput | None:
    outcome = await invoke_retry_ai_outcome(ctx, ai_provider=ai_provider, ai_model=ai_model)
    return outcome.parsed


async def _append_conflict_evidence(session, proposal_id: UUID, other_id: str) -> None:
    row = await one(
        session,
        "SELECT evidence FROM public.polling_identity_proposals WHERE proposal_id = :pid FOR UPDATE",
        pid=proposal_id,
    )
    if not row:
        return
    mapped = dict(row)
    ev = dict(mapped.get("evidence") or {})
    raw_conflicts = ev.get("conflicts_with")
    conflicts = [str(x) for x in raw_conflicts] if isinstance(raw_conflicts, list) else []
    if other_id not in conflicts:
        conflicts.append(other_id)
    ev["conflicts_with"] = conflicts
    ev["needs_review"] = True
    await session.execute(update(P).where(P.c.proposal_id == proposal_id).values(evidence=ev))


async def _clear_conflict_flags(session, proposal_ids: list[UUID]) -> None:
    for pid in proposal_ids:
        row = await one(
            session,
            "SELECT evidence FROM public.polling_identity_proposals WHERE proposal_id = :pid FOR UPDATE",
            pid=pid,
        )
        if not row:
            continue
        ev = dict(dict(row).get("evidence") or {})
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
        await _clear_conflict_flags(session, [dict(p)["proposal_id"] for p in peers])
        return
    pids = [dict(p)["proposal_id"] for p in peers]
    await _clear_conflict_flags(session, pids)
    for i, left in enumerate(peers):
        left_m = dict(left)
        left_after = proposed_after_value(kind, dict(left_m.get("preview") or {}))
        for right in peers[i + 1 :]:
            right_m = dict(right)
            right_after = proposed_after_value(kind, dict(right_m.get("preview") or {}))
            if left_after != right_after:
                await _append_conflict_evidence(session, left_m["proposal_id"], str(right_m["proposal_id"]))
                await _append_conflict_evidence(session, right_m["proposal_id"], str(left_m["proposal_id"]))


async def persist_retry_ai(
    session: AsyncSession,
    *,
    proposal_id: UUID,
    ctx: RetryContext,
    ai_out: IdentityParseOutput,
    actor: dict[str, Any],
    metadata: dict | None = None,
) -> dict[str, Any]:
    from .corrections import public_proposal

    kind = ctx.kind
    preview = dict(ctx.prior_preview)
    prop = ctx.prop
    evidence = dict(prop.get("evidence") or {})
    original = ctx.original_station_name

    dup_needs_review = False
    if kind == "normalize_station_name":
        if not ctx.ps_id:
            raise HTTPException(400, "normalize_station_name requires ps_id")
        station_name = (ai_out.station_name or "").strip()
        if not station_name:
            raise HTTPException(422, "AI did not return a station_name")
        if match_key(station_name) == match_key(original):
            raise HTTPException(422, "AI proposed the same name as the current DB value")
        dup = await evaluate_station_name_duplicate(
            session,
            ac_no=ctx.ac_no,
            ps_id=ctx.ps_id,
            proposed_name=station_name,
            village_resolution=(ctx.finding or {}).get("village_resolution"),
        )
        preview.update(
            {
                "before_station_name": original,
                "after_station_name": station_name,
                "collision_ps_id": dup.primary_collision_ps_id,
                "conflict": dup.has_blocking_conflict,
                "requires_investigation": dup.needs_investigation,
                "duplicate_status": dup.status,
            }
        )
        evidence["duplicate_evaluation"] = dup.as_evidence()
        dup_needs_review = dup.needs_investigation
        confidence = min(float(ai_out.confidence), 0.55) if dup.needs_investigation else float(ai_out.confidence)
        base_reason = (ai_out.rationale or "AI retry")[:2000]
        reason = (
            f"{dup.blocking_message} {base_reason}"[:2000]
            if dup.needs_investigation and dup.blocking_message
            else base_reason
        )
    elif kind == "set_booth_name":
        if not ctx.booth_id:
            raise HTTPException(400, "set_booth_name requires booth_id")
        booth_name = (ai_out.booth_name or "").strip() or None
        if booth_name is None:
            raise HTTPException(422, "AI did not return a booth_name")
        preview.update(
            {
                "before_booth_name": preview.get("before_booth_name"),
                "after_booth_name": booth_name,
            }
        )
        confidence = float(ai_out.confidence)
        reason = (ai_out.rationale or "AI retry")[:2000]
    else:
        if not ctx.village_id:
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
    raw_retries = evidence.get("ai_retries")
    retries = list(raw_retries) if isinstance(raw_retries, list) else []
    retries.append(
        {
            "at": datetime.now(timezone.utc).isoformat(),
            "by_root_admin_id": actor_id(actor),
            "prior_after": ctx.prior_after,
        }
    )
    evidence["ai_retries"] = retries[-10:]
    evidence.pop("needs_review", None)
    evidence.pop("conflicts_with", None)
    if metadata:
        evidence["versioned_ai_retry"] = metadata
        evidence["needs_review"] = bool(dup_needs_review or metadata["result"]["requires_review"] or
            metadata["result"]["encoding_status"] in ("uncertain", "unresolved") or ai_out.confidence < .75)
    elif dup_needs_review:
        evidence["needs_review"] = True

    ident: str | None = None
    has_ident_col = await proposals_has_correction_identity(session)
    if has_ident_col:
        ident = correction_identity(
            ac_no=ctx.ac_no,
            kind=kind,
            ps_id=ctx.ps_id,
            booth_id=ctx.booth_id,
            village_id=ctx.village_id,
            preview=preview,
        )

    locked = await one(
        session,
        """
        SELECT status FROM public.polling_identity_proposals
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
            {"ac": ctx.ac_no, "ident": ident, "pid": proposal_id},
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
        logger.warning("AI retry correction_identity conflict for %s: %s", proposal_id, exc)
        raise HTTPException(
            409,
            "This AI result matches another active correction. Reject the duplicate row or retry again.",
        ) from exc

    await _reconcile_entity_conflicts(
        session,
        ac_no=ctx.ac_no,
        kind=kind,
        ps_id=ctx.ps_id,
        booth_id=ctx.booth_id,
        village_id=ctx.village_id,
    )
    fresh = await one(
        session,
        "SELECT * FROM public.polling_identity_proposals WHERE proposal_id = :pid",
        pid=proposal_id,
    )
    if not fresh:
        raise HTTPException(500, "Proposal missing after AI retry update")
    out = public_proposal(dict(fresh))
    if not out:
        raise HTTPException(500, "Could not serialize proposal after AI retry")
    return out


async def retry_proposal_with_ai(
    session: AsyncSession,
    *,
    proposal_id: UUID,
    actor: dict[str, Any],
    ai_provider: str | None = None,
    ai_model: str | None = None,
) -> dict[str, Any]:
    """Load context, call AI (caller should commit before invoke), persist."""
    ctx = await load_retry_context(session, proposal_id=proposal_id)
    outcome = await invoke_retry_ai_outcome(ctx, ai_provider=ai_provider, ai_model=ai_model)
    if outcome.parsed is None:
        raise HTTPException(
            outcome.status_code,
            outcome.error or "AI parse failed or is disabled. Check polling identity AI config and provider keys.",
        )
    return await persist_retry_ai(session, proposal_id=proposal_id, ctx=ctx, ai_out=outcome.parsed, actor=actor)


__all__ = [
    "AI_RETRY_KINDS",
    "AiRetryProviderError",
    "assert_retryable_proposal",
    "load_retry_context",
    "invoke_retry_ai",
    "invoke_retry_ai_outcome",
    "persist_retry_ai",
    "retry_proposal_with_ai",
]
