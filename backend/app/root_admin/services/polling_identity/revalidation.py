"""Safe revalidation of rejected polling station name proposals without rerunning AI."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import text, update

from electoral_db.models import POLLING_IDENTITY_PROPOSALS_TABLE as P

from ..audit import record_admin_audit
from .analysis import proposals_has_correction_identity
from .common import rows
from .duplicate_validation import evaluate_station_name_duplicate
from .proposal_identity import (
    _norm,
    correction_identity,
    proposed_after_value,
    proposed_before_value,
)

_COLLISION_REASON_MARKERS = (
    "already exists on ac",
    "already exists in ac",
    "another station already uses",
    "name collision",
    "uq_polling_station_ac_name",
    "duplicate",
)


def is_ac_collision_rejection(
    proposal: dict[str, Any],
    *,
    include_conflicted_drafts: bool = False,
) -> bool:
    """True when a proposal was rejected (or flagged) due to AC-wide name collision."""
    if proposal.get("kind") != "normalize_station_name":
        return False
    status = str(proposal.get("status") or "")
    if status != "rejected" and not (include_conflicted_drafts and status == "draft"):
        return False
    if proposal.get("ps_id") is None:
        return False
    preview = proposal.get("preview") or {}
    if not isinstance(preview, dict) or not (preview.get("after_station_name") or "").strip():
        return False

    evidence = proposal.get("evidence") or {}
    reason_l = str(proposal.get("reason") or "").lower()
    has_marker = any(marker in reason_l for marker in _COLLISION_REASON_MARKERS)

    if status == "rejected" and "apply skipped:" in reason_l:
        return has_marker

    has_struct_collision = bool(
        preview.get("collision_ps_id") is not None
        or preview.get("conflict") is True
        or (isinstance(evidence, dict) and evidence.get("collision") is not None)
    )
    if status == "draft":
        return has_struct_collision
    return has_marker or has_struct_collision


def _original_confidence(proposal: dict[str, Any], evidence: dict[str, Any]) -> float:
    current = float(proposal.get("confidence") or 0.0)
    candidates: list[float] = []
    ai_ev = evidence.get("ai")
    if isinstance(ai_ev, dict):
        sn = ai_ev.get("station_name")
        if isinstance(sn, dict) and sn.get("confidence") is not None:
            candidates.append(float(sn["confidence"]))
        elif ai_ev.get("confidence") is not None:
            candidates.append(float(ai_ev["confidence"]))
    sr = evidence.get("script_repair")
    if proposal.get("source") == "script_decode" and isinstance(sr, dict):
        if sr.get("encoding_confidence") is not None:
            candidates.append(float(sr["encoding_confidence"]))
    if candidates and current <= 0.55:
        return max(0.0, min(1.0, max(current, max(candidates))))
    return max(0.0, min(1.0, current))


def _non_collision_needs_review(evidence: dict[str, Any], confidence: float) -> bool:
    ai_ev = evidence.get("ai")
    if isinstance(ai_ev, dict):
        if ai_ev.get("requires_review"):
            return True
        if ai_ev.get("encoding_status") in ("uncertain", "unresolved"):
            return True
        overall = ai_ev.get("overall_confidence")
        if overall is not None and float(overall) < 0.75:
            return True
    if evidence.get("conflicts_with"):
        return True
    return confidence < 0.75


async def _load_ac_cache(session, *, ac_no: int, has_ident_col: bool) -> dict[str, Any]:
    station_rows = await rows(
        session,
        """
        SELECT ps.ps_id, ps.ac_no, ps.name, ps.village_id,
               v.name AS village_name, v.ac_no AS village_ac_no,
               (ps.location IS NOT NULL) AS has_location
        FROM public.polling_stations ps
        LEFT JOIN public.villages v ON v.village_id = ps.village_id
        WHERE ps.ac_no = :ac
        ORDER BY ps.ps_id
        """,
        ac=int(ac_no),
    )
    stations = [dict(r) for r in station_rows]
    stations_by_ps = {int(s["ps_id"]): s for s in stations}

    booth_rows = await rows(
        session,
        """
        SELECT ps_id, booth_id, election_id, booth_no, booth_name, village_id
        FROM public.election_booths
        WHERE ac_no = :ac
        ORDER BY ps_id, election_id DESC, booth_id
        """,
        ac=int(ac_no),
    )
    booths_by_ps: dict[int, list[dict[str, Any]]] = {}
    for b in booth_rows:
        bd = dict(b)
        if bd.get("ps_id") is not None:
            booths_by_ps.setdefault(int(bd["ps_id"]), []).append(bd)

    active_idents: dict[str, str] = {}
    if has_ident_col:
        active_rows = await rows(
            session,
            """
            SELECT correction_identity, proposal_id::text AS proposal_id
            FROM public.polling_identity_proposals
            WHERE ac_no = :ac
              AND correction_identity IS NOT NULL
              AND status IN ('draft', 'approved')
            """,
            ac=int(ac_no),
        )
        for ar in active_rows:
            active_idents[str(ar["correction_identity"])] = str(ar["proposal_id"])

    return {
        "stations": stations,
        "stations_by_ps": stations_by_ps,
        "booths_by_ps": booths_by_ps,
        "active_idents": active_idents,
    }


async def revalidate_rejected_proposals(
    session,
    *,
    ac_no: int | None = None,
    proposal_ids: list[UUID] | None = None,
    actor: dict[str, Any] | None = None,
    dry_run: bool = True,
    include_conflicted_drafts: bool = False,
    reason: str = "Revalidate proposals rejected by AC-wide duplicate validation",
) -> dict[str, Any]:
    """Re-evaluate eligible rejected proposals using village-aware duplicate rules.

    Never executes paid AI calls and never merges or mutates polling_stations.
    """
    statuses = ("rejected", "draft") if include_conflicted_drafts else ("rejected",)
    clauses = ["kind = 'normalize_station_name'", "status = ANY(:statuses)"]
    params: dict[str, Any] = {"statuses": list(statuses)}
    if ac_no is not None:
        clauses.append("ac_no = :ac")
        params["ac"] = int(ac_no)
    if proposal_ids:
        clauses.append("proposal_id = ANY(:pids)")
        params["pids"] = list(proposal_ids)

    lock_sql = " FOR UPDATE" if not dry_run else ""
    found = await rows(
        session,
        f"""
        SELECT * FROM public.polling_identity_proposals
        WHERE {' AND '.join(clauses)}
        ORDER BY ac_no, created_at ASC
        {lock_sql}
        """,
        **params,
    )

    has_ident_col = await proposals_has_correction_identity(session)
    seen_reopened_idents: set[tuple[int, str]] = set()
    ac_caches: dict[int, dict[str, Any]] = {}
    summary = {
        "dry_run": dry_run,
        "ac_no": ac_no,
        "inspected": len(found),
        "eligible": 0,
        "reopened_clean": 0,
        "reopened_for_investigation": 0,
        "skipped": 0,
        "ineligible": 0,
        "items": [],
    }

    for raw_row in found:
        prop = dict(raw_row)
        pid = prop["proposal_id"]
        if not is_ac_collision_rejection(
            prop, include_conflicted_drafts=include_conflicted_drafts
        ):
            summary["ineligible"] += 1
            continue

        summary["eligible"] += 1
        prop_ac = int(prop["ac_no"])
        ps_id = int(prop["ps_id"])
        preview = dict(prop.get("preview") or {})
        evidence = dict(prop.get("evidence") or {})
        after_name = str(preview.get("after_station_name") or "").strip()

        cache = ac_caches.get(prop_ac)
        if cache is None:
            cache = await _load_ac_cache(session, ac_no=prop_ac, has_ident_col=has_ident_col)
            ac_caches[prop_ac] = cache

        station_row = cache["stations_by_ps"].get(ps_id)
        current_name = station_row.get("name") if station_row else None
        after_norm = proposed_after_value("normalize_station_name", preview)
        if current_name is not None and after_norm and _norm(current_name) == after_norm:
            summary["skipped"] += 1
            summary["items"].append(
                {
                    "proposal_id": str(pid),
                    "ac_no": prop_ac,
                    "ps_id": ps_id,
                    "outcome": "skipped_already_satisfied",
                }
            )
            continue

        before_expected = proposed_before_value("normalize_station_name", preview)
        has_before_key = "before_station_name" in preview
        source_matches = (
            True
            if (not before_expected and not has_before_key)
            else (station_row is not None and _norm(current_name) == before_expected)
        )
        if not source_matches:
            summary["skipped"] += 1
            summary["items"].append(
                {
                    "proposal_id": str(pid),
                    "ac_no": prop_ac,
                    "ps_id": ps_id,
                    "outcome": "skipped_source_drift",
                }
            )
            continue

        ident = correction_identity(
            ac_no=prop_ac,
            kind="normalize_station_name",
            ps_id=ps_id,
            booth_id=None,
            village_id=prop.get("village_id"),
            preview=preview,
        )
        if prop.get("status") == "rejected":
            existing_active = cache["active_idents"].get(ident)
            if (prop_ac, ident) in seen_reopened_idents or (
                existing_active is not None and existing_active != str(pid)
            ):
                summary["skipped"] += 1
                summary["items"].append(
                    {
                        "proposal_id": str(pid),
                        "ac_no": prop_ac,
                        "ps_id": ps_id,
                        "outcome": "skipped_active_duplicate_proposal",
                        **({"active_peer_proposal_id": existing_active} if existing_active else {}),
                    }
                )
                continue

        dup = await evaluate_station_name_duplicate(
            session,
            ac_no=prop_ac,
            ps_id=ps_id,
            proposed_name=after_name,
            village_resolution=evidence.get("village_resolution")
            if isinstance(evidence.get("village_resolution"), dict)
            else None,
            prefetched_stations=cache["stations"],
            prefetched_booths_by_ps=cache["booths_by_ps"],
        )

        restored_conf = _original_confidence(prop, evidence)
        new_conf = min(restored_conf, 0.55) if dup.needs_investigation else restored_conf
        needs_review = dup.needs_investigation or _non_collision_needs_review(
            evidence, new_conf
        )
        outcome = (
            "reopened_for_investigation" if dup.needs_investigation else "reopened_clean"
        )
        if outcome == "reopened_clean":
            summary["reopened_clean"] += 1
        else:
            summary["reopened_for_investigation"] += 1

        new_preview = {
            **preview,
            "conflict": dup.has_blocking_conflict,
            "collision_ps_id": dup.primary_collision_ps_id,
            "requires_investigation": dup.needs_investigation,
            "duplicate_status": dup.status,
        }
        new_evidence = dict(evidence)
        new_evidence.pop("collision", None)
        new_evidence.pop("schema_constraint_blocked", None)
        new_evidence["duplicate_evaluation"] = dup.as_evidence()
        new_evidence["needs_review"] = needs_review
        raw_hist = new_evidence.get("revalidation_history")
        hist = list(raw_hist) if isinstance(raw_hist, list) else []
        hist.append(
            {
                "at": datetime.now(timezone.utc).isoformat(),
                "previous_status": prop.get("status"),
                "previous_reason": prop.get("reason"),
                "outcome": outcome,
                "duplicate_status": dup.status,
            }
        )
        new_evidence["revalidation_history"] = hist[-10:]

        if dup.needs_investigation and dup.blocking_message:
            new_reason = f"Revalidated for investigation: {dup.blocking_message}"[:2000]
        elif dup.other_village_matches:
            new_reason = (
                f"Revalidated: allowed across different verified villages "
                f"({len(dup.other_village_matches)} other-village match(es))."
            )[:2000]
        else:
            new_reason = "Revalidated: no duplicate conflict within AC."

        if not dry_run:
            values: dict[str, Any] = {
                "status": "draft",
                "rejected_by": None,
                "rejected_at": None,
                "approved_by": None,
                "approved_at": None,
                "confidence": new_conf,
                "preview": new_preview,
                "evidence": new_evidence,
                "reason": new_reason,
            }
            if has_ident_col:
                values["correction_identity"] = ident
            await session.execute(
                update(P).where(P.c.proposal_id == pid).values(**values)
            )
        seen_reopened_idents.add((prop_ac, ident))

        summary["items"].append(
            {
                "proposal_id": str(pid),
                "ac_no": prop_ac,
                "ps_id": ps_id,
                "after_station_name": after_name,
                "outcome": outcome,
                "duplicate_status": dup.status,
                "needs_review": needs_review,
                "other_village_match_count": len(dup.other_village_matches),
                "blocking_match_count": len(dup.blocking_matches),
            }
        )

    if not dry_run and actor is not None and (
        summary["reopened_clean"] or summary["reopened_for_investigation"]
    ):
        await record_admin_audit(
            session,
            acting_root_admin=actor,
            action="POLLING_IDENTITY_REVALIDATE_REJECTED",
            entity_type="polling_identity_proposals",
            entity_id=str(ac_no or "all"),
            previous_value={
                "ac_no": ac_no,
                "proposal_ids": [str(p) for p in proposal_ids] if proposal_ids else None,
            },
            updated_value={
                "reopened_clean": summary["reopened_clean"],
                "reopened_for_investigation": summary["reopened_for_investigation"],
                "skipped": summary["skipped"],
            },
            reason=reason,
        )

    return summary
