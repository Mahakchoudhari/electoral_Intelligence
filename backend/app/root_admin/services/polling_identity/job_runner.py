"""Execute polling_identity_jobs: AC scan → draft proposals, or AC-wide apply (worker)."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import json
import time
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import text as sa_text

from .ai import parse_with_ai
from ..gis_integrity.ai_providers import AiProviderFactory
from .ai_batch import BatchInterpreter, V2BatchInterpreter, ProviderPaused, BudgetExceeded
from . import defaults as correction_defaults
from .ai_contract import (PROMPT_VERSION, V2_PROMPT_VERSION,
                          V2_SUPPORTED_PROMPT_VERSIONS, V2IdentityResult)
from .ai_context import build_context
from .ai_peer_context import build_source_peer_hints
from .ai_proposals import draft_ai_proposals, draft_v2_ai_proposals
from .audit import scan_ac
from .common import (
    _IDENTITY_SCAN_OPS,
    actor_from_identity_job,
    identity_job_op,
    identity_job_payload,
    one,
    rows,
)
from ..audit import record_admin_audit
from . import corrections
from .corrections import (
    apply_one_approved_proposal,
    approve_all_drafts_for_ac,
    count_proposals_for_apply,
    insert_draft_proposal,
)
from .duplicate_validation import evaluate_station_name_duplicate
from .parser import normalize_token, parse_compound_name
from .json_normalize import normalize_row_mapping
from .text_keys import match_key
from app.job_infra.live_events import publish_job_event
from app.job_infra.queue_hooks import on_progress as publish_queue_progress
from app.job_infra.settings import get_job_infra_settings

from .queue import PostgresIdentityQueue, get_identity_queue

logger = logging.getLogger("electoral_intelligence.polling_identity_jobs")

HIGH_CONF = 0.75


@asynccontextmanager
async def _identity_db_session(runtime, db_sem: asyncio.Semaphore | None):
    if db_sem is None:
        async with runtime.transaction() as session:
            yield session
    else:
        async with db_sem:
            async with runtime.transaction() as session:
                yield session


async def _booths_for_station(session, ps_id: int) -> list[dict[str, Any]]:
    found = await rows(
        session,
        """
        SELECT booth_id, booth_no, booth_name, village_id, election_id
        FROM public.election_booths
        WHERE ps_id = :pid
        ORDER BY election_id DESC, booth_id
        """,
        pid=ps_id,
    )
    return [dict(r) for r in found]


async def _draft_station_name_proposal(
    session,
    *,
    job_id: UUID,
    ac_no: int,
    ps_id: int,
    village_id: int | None,
    before_name: str,
    after_name: str,
    created_by: int,
    confidence: float,
    source: str,
    evidence: dict[str, Any],
    reason: str,
    village_resolution: dict[str, Any] | None = None,
    preview_extra: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Evaluate village-aware duplicates and insert a normalize_station_name draft."""
    cleaned_after = after_name.strip()
    dup = await evaluate_station_name_duplicate(
        session,
        ac_no=ac_no,
        ps_id=ps_id,
        proposed_name=cleaned_after,
        village_resolution=village_resolution,
    )
    prop_evidence = {
        **evidence,
        "duplicate_evaluation": dup.as_evidence(),
    }
    if dup.needs_investigation:
        prop_evidence["needs_review"] = True
        if dup.blocking_matches:
            prop_evidence["collision"] = serialize_safe(dup.blocking_matches[0])
    preview = {
        "before_station_name": before_name,
        "after_station_name": cleaned_after,
        **(preview_extra or {}),
        "collision_ps_id": dup.primary_collision_ps_id,
        "conflict": dup.has_blocking_conflict,
        "requires_investigation": dup.needs_investigation,
        "duplicate_status": dup.status,
    }
    prop_conf = min(float(confidence), 0.55) if dup.needs_investigation else float(confidence)
    prop_reason = (
        f"{dup.blocking_message} {reason}".strip()
        if dup.needs_investigation and dup.blocking_message
        else reason
    )
    return await insert_draft_proposal(
        session,
        job_id=job_id,
        ac_no=ac_no,
        kind="normalize_station_name",
        created_by=created_by,
        confidence=prop_conf,
        source=source,
        evidence=prop_evidence,
        preview=preview,
        reason=prop_reason[:2000],
        ps_id=ps_id,
        village_id=village_id,
    )


def _finding_needs_ai(finding: dict[str, Any], ai_mode: str) -> bool:
    if ai_mode == "deterministic":
        return False
    if ai_mode == "full_ai":
        return True
    parse = finding.get("parse") or {}
    conf = float(parse.get("confidence") or 0)
    ambiguous = bool(parse.get("ambiguous"))
    return ambiguous or conf < HIGH_CONF


async def resolve_finding_with_ai(
    finding: dict[str, Any],
    *,
    ai_mode: str,
    ai_provider: str | None,
    ai_model: str | None,
    factory=None,
    on_result=None,
) -> Any | None:
    """Call Gemini/OpenAI outside any DB transaction (Neon idle-in-txn timeout is 5min)."""
    if not _finding_needs_ai(finding, ai_mode):
        return None
    repair = finding.get("script_repair") or {}
    if repair.get("encoding_type") == "unresolved_legacy_latin" and ai_mode != "full_ai":
        return None
    station_blob = repair.get("repaired_for_parse") or finding["station_name"]
    return await parse_with_ai(
        factory=factory,
        station_name=station_blob,
        booth_no=str(finding["sample_booth_no"]) if finding.get("sample_booth_no") is not None else None,
        village_name=finding.get("village_name"),
        village_id=finding.get("village_id"),
        ac_no=finding.get("ac_no"),
        provider=ai_provider,
        model=ai_model,
        on_result=on_result,
    )


async def draft_proposals_for_finding(
    session,
    *,
    job_id: UUID,
    finding: dict[str, Any],
    created_by: int,
    ai_mode: str,
    ai_provider: str | None,
    ai_model: str | None,
    ai_out: Any | None = None,
    skip_ai: bool = False,
) -> list[dict[str, Any]]:
    """Turn one audit finding into zero-or-more draft proposals.

    Prefer resolving AI via ``resolve_finding_with_ai`` *before* opening a DB
    transaction, then pass ``ai_out=...`` with ``skip_ai=True``.
    """
    parse = finding.get("parse") or {}
    conf = float(parse.get("confidence") or 0)
    source = "deterministic"
    station_name = parse.get("station_name")
    booth_name = parse.get("booth_name")
    locality_type = parse.get("locality_type")
    rationale = parse.get("rationale") or ""
    evidence = dict(parse.get("evidence") or {})
    repair = finding.get("script_repair") or {}
    evidence["script_repair"] = repair
    evidence["village_resolution"] = finding.get("village_resolution")
    evidence["finding"] = {
        "ps_id": finding["ps_id"],
        "has_room_token": finding.get("has_room_token"),
        "village_in_name": finding.get("village_in_name"),
        "encoding_suspected": finding.get("encoding_suspected"),
    }

    if not skip_ai and ai_out is None:
        ai_out = await resolve_finding_with_ai(
            finding, ai_mode=ai_mode, ai_provider=ai_provider, ai_model=ai_model
        )
    if ai_out is not None:
        source = "ai"
        station_name = ai_out.station_name or station_name
        booth_name = ai_out.booth_name or booth_name
        if ai_out.locality_type:
            locality_type = ai_out.locality_type
        conf = float(ai_out.confidence)
        rationale = ai_out.rationale or rationale
        evidence["ai"] = ai_out.model_dump()

    created: list[dict[str, Any]] = []
    ps_id = finding["ps_id"]
    ac_no = int(finding["ac_no"])
    original = (finding["station_name"] or "").strip()

    if repair.get("encoding_type") == "unresolved_legacy_latin":
        prop = await insert_draft_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            kind="unresolved_encoding",
            created_by=created_by,
            confidence=float(repair.get("encoding_confidence") or 0.2),
            source="script_decode",
            evidence=evidence,
            preview={
                "original_value": original,
                "proposed_value": None,
                "encoding_type": repair.get("encoding_type"),
                "decoded_unicode": None,
                "roman": None,
                "requires_investigation": True,
            },
            reason="Legacy Latin blob could not be verified as Kruti Dev 010; manual source review required.",
            ps_id=ps_id,
            village_id=finding.get("village_id"),
        )
        if prop:
            created.append(prop)

    from .script_repair import _looks_readable_english

    skip_kruti_draft = (
        repair.get("encoding_type") in ("krutidev_010", "krutidev_010_case_corrupted")
        and _looks_readable_english(original)
    )
    decoded_name = (
        ""
        if skip_kruti_draft
        else ((repair.get("decoded_unicode") or "").strip() if repair.get("verified_decode") else "")
    )
    if decoded_name and match_key(decoded_name) != match_key(original):
        decode_conf = float(repair.get("encoding_confidence") or 0.7)
        prop = await _draft_station_name_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            ps_id=ps_id,
            village_id=finding.get("village_id"),
            before_name=original,
            after_name=decoded_name,
            created_by=created_by,
            confidence=decode_conf,
            source="script_decode",
            evidence=evidence,
            reason=f"Verified script decode ({repair.get('strategy')}).",
            village_resolution=finding.get("village_resolution"),
            preview_extra={
                "encoding_type": repair.get("encoding_type"),
                "decoded_unicode": decoded_name,
                "roman": repair.get("roman"),
                "match_method": repair.get("strategy"),
            },
        )
        if prop:
            created.append(prop)

    enc = repair.get("encoding_type") or ""
    parsed_building = (parse.get("station_name") or "").strip()
    if (
        enc in ("unicode_devanagari", "mixed_devanagari_latin")
        and parsed_building
        and match_key(parsed_building) != match_key(original)
    ):
        prop = await _draft_station_name_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            ps_id=ps_id,
            village_id=finding.get("village_id"),
            before_name=original,
            after_name=parsed_building,
            created_by=created_by,
            confidence=max(conf, 0.75),
            source="script_decode",
            evidence=evidence,
            reason="Hindi/Devanagari compound split — building name only.",
            village_resolution=finding.get("village_resolution"),
            preview_extra={
                "encoding_type": enc,
                "decoded_unicode": repair.get("decoded_unicode"),
                "roman": repair.get("roman"),
            },
        )
        if prop:
            created.append(prop)

    if station_name and match_key(station_name) != match_key(original) and (
        not decoded_name or match_key(station_name) != match_key(decoded_name)
    ):
        prop = await _draft_station_name_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            ps_id=ps_id,
            village_id=finding.get("village_id"),
            before_name=original,
            after_name=station_name.strip(),
            created_by=created_by,
            confidence=conf,
            source=source,
            evidence=evidence,
            reason=rationale,
            village_resolution=finding.get("village_resolution"),
        )
        if prop:
            created.append(prop)

    booths = await _booths_for_station(session, ps_id)
    if booth_name and booths:
        for booth in booths:
            if booth.get("booth_name") and normalize_token(booth["booth_name"]) == normalize_token(booth_name):
                continue
            prop = await insert_draft_proposal(
                session,
                job_id=job_id,
                ac_no=ac_no,
                kind="set_booth_name",
                created_by=created_by,
                confidence=conf,
                source=source,
                evidence=evidence,
                preview={
                    "before_booth_name": booth.get("booth_name"),
                    "after_booth_name": booth_name,
                    "booth_no": booth["booth_no"],  # informational only; apply forbids mutation
                },
                reason=rationale[:2000],
                ps_id=ps_id,
                booth_id=int(booth["booth_id"]),
                village_id=finding.get("village_id"),
            )
            if prop:
                created.append(prop)
    elif booth_name and finding.get("sample_booth_id"):
        prop = await insert_draft_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            kind="set_booth_name",
            created_by=created_by,
            confidence=conf,
            source=source,
            evidence=evidence,
            preview={
                "before_booth_name": finding.get("sample_booth_name"),
                "after_booth_name": booth_name,
                "booth_no": finding.get("sample_booth_no"),
            },
            reason=rationale[:2000],
            ps_id=ps_id,
            booth_id=int(finding["sample_booth_id"]),
            village_id=finding.get("village_id"),
        )
        if prop:
            created.append(prop)

    # Locality type: unknown → village when evidence clear
    if (
        finding.get("village_id")
        and locality_type == "village"
        and (finding.get("locality_type") or "unknown") == "unknown"
        and conf >= HIGH_CONF
    ):
        prop = await insert_draft_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            kind="set_locality_type",
            created_by=created_by,
            confidence=conf,
            source=source,
            evidence=evidence,
            preview={
                "before_locality_type": finding.get("locality_type") or "unknown",
                "after_locality_type": "village",
                "village_name": finding.get("village_name"),
            },
            reason=rationale[:2000] or "Rural village evidence from compound name parse",
            ps_id=ps_id,
            village_id=int(finding["village_id"]),
        )
        if prop:
            created.append(prop)

    for br in finding.get("booth_repairs") or []:
        booth_id = int(br["booth_id"])
        b_repair = br.get("script_repair") or {}
        decoded_bn = (b_repair.get("decoded_unicode") or "").strip()
        before_bn = None
        for b in finding.get("booths") or []:
            if int(b["booth_id"]) == booth_id:
                before_bn = b.get("booth_name")
                break
        after_bn = None
        if decoded_bn and b_repair.get("verified_decode"):
            after_bn = decoded_bn
        elif decoded_bn and b_repair.get("encoding_type") in (
            "unicode_devanagari",
            "mixed_devanagari_latin",
        ):
            parsed_bn = parse_compound_name(
                station_name=b_repair.get("repaired_for_parse") or decoded_bn,
                village_name=None,
            )
            after_bn = parsed_bn.booth_name or parsed_bn.station_name
        if not after_bn or (before_bn and match_key(after_bn) == match_key(before_bn)):
            if b_repair.get("encoding_type") == "unresolved_legacy_latin":
                prop = await insert_draft_proposal(
                    session,
                    job_id=job_id,
                    ac_no=ac_no,
                    kind="unresolved_encoding",
                    created_by=created_by,
                    confidence=float(b_repair.get("encoding_confidence") or 0.2),
                    source="script_decode",
                    evidence={**evidence, "booth_script_repair": b_repair},
                    preview={
                        "original_value": before_bn,
                        "proposed_value": None,
                        "encoding_type": b_repair.get("encoding_type"),
                        "requires_investigation": True,
                    },
                    reason="Booth label encoding unresolved.",
                    ps_id=ps_id,
                    booth_id=booth_id,
                    village_id=finding.get("village_id"),
                )
                if prop:
                    created.append(prop)
            continue
        prop = await insert_draft_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            kind="set_booth_name",
            created_by=created_by,
            confidence=float(b_repair.get("encoding_confidence") or 0.7),
            source="script_decode",
            evidence={**evidence, "booth_script_repair": b_repair},
            preview={
                "before_booth_name": before_bn,
                "after_booth_name": after_bn,
                "encoding_type": b_repair.get("encoding_type"),
                "decoded_unicode": decoded_bn or after_bn,
                "roman": b_repair.get("roman"),
                "booth_no": br.get("booth_no"),
            },
            reason="Booth label script repair / Hindi split."[:2000],
            ps_id=ps_id,
            booth_id=booth_id,
            village_id=finding.get("village_id"),
        )
        if prop:
            created.append(prop)

    created.extend(
        await _draft_village_proposals(
            session,
            job_id=job_id,
            finding=finding,
            created_by=created_by,
            evidence=evidence,
            ps_id=ps_id,
            ac_no=ac_no,
        )
    )

    return created


async def _draft_village_proposals(
    session,
    *,
    job_id: UUID,
    finding: dict[str, Any],
    created_by: int,
    evidence: dict[str, Any],
    ps_id: int,
    ac_no: int,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    vr = finding.get("village_resolution") or {}
    best = vr.get("best")
    if vr.get("conflict") and best:
        detail = vr.get("conflict_detail") or {}
        prop = await insert_draft_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            kind="investigate_village_conflict",
            created_by=created_by,
            confidence=float(best.get("confidence") or 0.5),
            source="script_decode",
            evidence={**evidence, "conflict_detail": detail},
            preview={
                "original_value": detail.get("existing_village_name"),
                "proposed_value": detail.get("proposed_village_name"),
                "after_village_id": best.get("village_id"),
                "match_method": best.get("match_method"),
                "candidate_villages": vr.get("candidates"),
                "conflict": True,
                "requires_investigation": True,
            },
            reason="Parsed locality conflicts with an existing verified association; investigation required.",
            ps_id=ps_id,
            village_id=detail.get("existing_village_id"),
        )
        out.append(prop)
        return out

    if not best:
        return out

    match_method = str(best.get("match_method") or "")
    match_conf = float(best.get("confidence") or 0)
    target_vid = int(best["village_id"])
    strong_name_match = match_method in (
        "exact_normalized",
        "transliteration_exact",
        "fuzzy_normalized",
    )

    if finding.get("village_id") is None and strong_name_match and match_conf >= 0.85:
        prop = await insert_draft_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            kind="link_station_locality",
            created_by=created_by,
            confidence=match_conf,
            source="script_decode" if finding.get("encoding_suspected") else "deterministic",
            evidence=evidence,
            preview={
                "before_village_id": None,
                "after_village_id": target_vid,
                "village_name": best.get("village_name"),
                "match_method": match_method,
                "candidate_villages": vr.get("candidates"),
            },
            reason=f"Link station to village via {match_method}.",
            ps_id=ps_id,
            village_id=target_vid,
        )
        out.append(prop)

    from .village_resolve import resolution_as_dict, resolve_from_name_blob

    booths = finding.get("booths") or await _booths_for_station(session, ps_id)
    exact_methods = frozenset({"exact_normalized", "transliteration_exact"})

    for booth in booths:
        if booth.get("village_id") is not None:
            continue
        booth_id = int(booth["booth_id"])
        booth_no = booth.get("booth_no")
        booth_label = (booth.get("booth_name") or "").strip()

        booth_vr = None
        booth_best = None
        if len(booths) == 1 and match_method in exact_methods and match_conf >= 0.88:
            booth_best = best
            booth_vr = vr
        elif booth_label:
            booth_vr = resolution_as_dict(
                await resolve_from_name_blob(session, ac_no=ac_no, blob=booth_label, ps_id=ps_id)
            )
            booth_best = booth_vr.get("best")
        else:
            continue

        if not booth_best:
            continue
        b_method = str(booth_best.get("match_method") or "")
        b_conf = float(booth_best.get("confidence") or 0)
        if b_method not in exact_methods or b_conf < 0.88:
            continue
        b_vid = int(booth_best["village_id"])
        prop = await insert_draft_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            kind="link_booth_locality",
            created_by=created_by,
            confidence=b_conf,
            source="script_decode" if finding.get("encoding_suspected") else "deterministic",
            evidence={
                **evidence,
                "booth_no": booth_no,
                "booth_resolution": booth_vr,
                "evidence_scope": "single_booth" if len(booths) == 1 else "booth_name_blob",
            },
            preview={
                "before_village_id": None,
                "after_village_id": b_vid,
                "village_name": booth_best.get("village_name"),
                "match_method": b_method,
                "booth_no": booth_no,
                "candidate_villages": booth_vr.get("candidates") if booth_vr else vr.get("candidates"),
            },
            reason=(
                f"Link booth {booth_no} via per-booth evidence ({b_method}), "
                "not blind PS fan-out."
            )[:2000],
            ps_id=ps_id,
            booth_id=booth_id,
            village_id=b_vid,
        )
        out.append(prop)

    return out


def serialize_safe(row: dict[str, Any]) -> dict[str, Any]:
    return normalize_row_mapping(row)


def _ac_targets_from_job(job: dict[str, Any]) -> list[int] | None:
    """Return AC list when scope is ac; None means district and needs a DB lookup."""
    scope = job.get("scope_type") or "ac"
    if scope == "ac":
        if not job.get("ac_no"):
            raise ValueError("ac_no required for AC identity job")
        return [int(job["ac_no"])]
    if scope == "district":
        return None
    raise ValueError(f"unsupported scope_type {scope}")


async def run_identity_job(
    session,
    job: dict[str, Any],
    *,
    queue: PostgresIdentityQueue | None = None,
    progress_cb=None,
) -> dict[str, Any]:
    """
    Scan AC (or district children later) and insert draft proposals.
    Does not approve or apply. Identity handlers never touch geometry.

    Prefer ``execute_claimed_job`` for worker runs — it uses short transactions
    so Neon idle-in-transaction timeout cannot kill Full AI jobs.
    """
    queue = queue or get_identity_queue()
    job_id = job["job_id"] if isinstance(job["job_id"], UUID) else UUID(str(job["job_id"]))
    lease_id = job.get("lease_id")
    fencing = int(job.get("fencing_token") or 0)
    created_by = int(job["requested_by"])
    ai_mode = job.get("ai_mode") or "hybrid"
    ai_provider = job.get("ai_provider")
    ai_model = job.get("ai_model")

    async def _progress(pct: int, phase: str) -> None:
        if progress_cb:
            await progress_cb(pct, phase)
        elif lease_id is not None:
            await queue.report_progress(
                session,
                job_id=job_id,
                lease_id=lease_id if isinstance(lease_id, UUID) else UUID(str(lease_id)),
                fencing_token=fencing,
                progress=pct,
                phase=phase,
            )

    ac_targets = _ac_targets_from_job(job)
    if ac_targets is None:
        district_code = job.get("district_code")
        if not district_code:
            raise ValueError("district_code required for district identity job")
        ac_rows = await rows(
            session,
            "SELECT ac_no FROM public.ac WHERE district_code = :dc ORDER BY ac_no",
            dc=int(district_code),
        )
        ac_targets = [int(r["ac_no"]) for r in ac_rows]

    await _progress(5, f"Scanning {len(ac_targets)} AC(s)")
    all_proposals: list[str] = []
    findings_total = 0
    for idx, ac_no in enumerate(ac_targets):
        findings = await scan_ac(session, ac_no=ac_no)
        findings_total += len(findings)
        for f_idx, finding in enumerate(findings):
            props = await draft_proposals_for_finding(
                session,
                job_id=job_id,
                finding=finding,
                created_by=created_by,
                ai_mode=ai_mode,
                ai_provider=ai_provider,
                ai_model=ai_model,
            )
            all_proposals.extend(str(p["proposal_id"]) for p in props if p)
            if progress_cb or lease_id:
                pct = 5 + int(90 * ((idx + (f_idx + 1) / max(1, len(findings))) / max(1, len(ac_targets))))
                props_n = len(all_proposals)
                st_done = f_idx + 1
                st_total = len(findings)
                await _progress(
                    min(95, pct),
                    (
                        f"AC {ac_no}: {st_done}/{st_total} stations processed"
                        f" · {props_n} draft correction(s)"
                    ),
                )

    proposals_n = len(all_proposals)
    per_station = round(proposals_n / max(1, findings_total), 2)
    result = {
        "ac_nos": ac_targets,
        "findings": findings_total,
        "proposals_drafted": proposals_n,
        "stations_with_issues": findings_total,
        "corrections_drafted": proposals_n,
        "corrections_per_station": per_station,
        "proposal_ids": all_proposals[:500],
    }
    await _progress(
        100,
        (
            f"Scan complete: {findings_total} stations with issues"
            f" · {proposals_n} corrections drafted (~{per_station} per station)"
        ),
    )
    return result


async def execute_claimed_job(runtime, job, *, ai_factory=None, **kwargs):
    """Worker injects its process manager; compatibility callers own a bounded lifecycle."""
    if ai_factory is not None:
        return await _execute_claimed_job(runtime, job, ai_factory=ai_factory, **kwargs)
    factory = AiProviderFactory()
    try:
        return await _execute_claimed_job(runtime, job, ai_factory=factory, **kwargs)
    finally:
        await factory.close()


def _v2_source_key(context: dict, station: dict, provider: str, model: str,
                   prompt_version: str = V2_PROMPT_VERSION) -> str:
    """Bind a checkpoint to source identity, catalogue, prompt and provider."""
    source = {"prompt_version": prompt_version, "provider": provider, "model": model,
              "ac": context["ac"], "station": station,
              "village_catalogue": context["village_catalogue"]}
    return hashlib.sha256(json.dumps(source, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _uses_v2_contract(payload: dict) -> bool:
    """Unmarked queued and resumed jobs retain their original V1 path."""
    return payload.get("interpretation_contract") == "v2"


async def _run_v2_scan(runtime, *, job, payload, ac_targets, interpreter, ai_factory,
                       queue, job_id, lease_id, fencing, lease_seconds, created_by,
                       db_sem, check_cancel, progress_cb):
    """V2 branch inside the existing claimed-job lease, queue and heartbeat."""
    from ..gis_integrity.queue import JobCancelledError, LeaseLostError

    prompt_version = interpreter.prompt_version
    lock = asyncio.Lock()
    checkpoints = dict(payload.get("ai_v2_checkpoints") or {})
    failures = dict(payload.get("ai_v2_failures") or {})
    cursors = dict(payload.get("ai_v2_cursor") or {})
    processed = int(payload.get("processed_records") or 0)
    drafted = int(payload.get("proposals_drafted") or 0)
    unresolved = int(payload.get("unresolved_records") or 0)
    proposal_ids: list[str] = []
    unlinked_booth_count = 0

    async def save_state(state):
        async with lock:
            async with _identity_db_session(runtime, db_sem) as session:
                changed = await session.execute(sa_text(
                    "UPDATE public.polling_identity_jobs SET payload=payload || CAST(:state AS jsonb) "
                    "WHERE job_id=:jid AND lease_id=:lease AND fencing_token=:fence "
                    "AND status='running'"),
                    {"state": json.dumps(state), "jid": job_id, "lease": lease_id, "fence": fencing})
                if changed.rowcount != 1:
                    raise LeaseLostError("Lost V2 job ownership while saving state")

    async def save_usage(_metrics):
        await save_state({"ai_metrics": dict(interpreter.metrics)})

    interpreter.persist_usage = save_usage
    async with _identity_db_session(runtime, db_sem) as session:
        total = int(await session.scalar(sa_text(
            "SELECT count(*) FROM public.polling_stations WHERE ac_no=ANY(:acs)"), {"acs": ac_targets}) or 0)
    await save_state({"total_records": total})
    batch_size = max(1, min(30, int(payload.get("batch_size") or 30)))
    for ac_no in ac_targets:
        async with _identity_db_session(runtime, db_sem) as session:
            ac_row = await one(session, "SELECT name FROM public.ac WHERE ac_no=:ac", ac=ac_no)
            if ac_row is None:
                raise ValueError(f"AC {ac_no} does not exist")
            village_catalog = await rows(session,
                "SELECT village_id,ac_no,name,locality_type FROM public.villages WHERE ac_no=:ac ORDER BY village_id",
                ac=ac_no)
            unlinked_booth_count += int(await session.scalar(sa_text(
                "SELECT count(*) FROM public.election_booths WHERE ac_no=:ac AND ps_id IS NULL"),
                {"ac": ac_no}) or 0)
            source_peers = {}
            if prompt_version == V2_PROMPT_VERSION:
                source_stations = await rows(session,
                    "SELECT ps_id,name,village_id FROM public.polling_stations WHERE ac_no=:ac ORDER BY ps_id",
                    ac=ac_no)
                source_booths = await rows(session,
                    "SELECT ps_id,booth_id,booth_no,booth_name FROM public.election_booths "
                    "WHERE ac_no=:ac AND ps_id IS NOT NULL ORDER BY ps_id,booth_id",
                    ac=ac_no)
                source_peers = build_source_peer_hints(source_stations, source_booths)
        after = int(cursors.get(str(ac_no), 0))
        while True:
            check_cancel()
            async with _identity_db_session(runtime, db_sem) as session:
                findings = await scan_ac(session, ac_no=ac_no, include_all=True,
                                         after_ps_id=after, page_size=batch_size)
            if not findings:
                break
            stations = [{"ps_id": f["ps_id"], "original_name": f["station_name"],
                         "village_id": f.get("village_id"), "village_name": f.get("village_name"),
                         "booths": [{"booth_id": b["booth_id"], "booth_no": b.get("booth_no"),
                                     "original_name": b.get("booth_name"),
                                     "village_id": b.get("village_id"), "village_name": b.get("village_name")}
                                    for b in f.get("booths", [])],
                         **({"related_stations": source_peers[f["ps_id"]]}
                            if f["ps_id"] in source_peers else {})}
                        for f in findings]
            context = build_context(ac_no=ac_no, ac_name=ac_row["name"],
                                    stations=stations, village_catalogue=village_catalog)
            source_keys = {s["ps_id"]: _v2_source_key(context, s, interpreter.provider, interpreter.model,
                                                       prompt_version=prompt_version)
                           for s in context["stations"]}
            resolved: dict[int, V2IdentityResult] = {}
            pending = []
            for station in context["stations"]:
                ps_id = station["ps_id"]
                prior = checkpoints.get(f"{ac_no}:{ps_id}") or {}
                if (prior.get("contract") == "v2" and prior.get("prompt_version") == prompt_version
                        and prior.get("key") == source_keys[ps_id] and prior.get("status") == "resolved"):
                    try:
                        resolved[ps_id] = V2IdentityResult.model_validate(prior["result"])
                        continue
                    except (ValueError, TypeError, KeyError):
                        pass
                pending.append(station)

            async def save_results(accepted):
                for ps_id, value in accepted.items():
                    checkpoints[f"{ac_no}:{ps_id}"] = {
                        "contract": "v2", "prompt_version": prompt_version,
                        "ac_no": ac_no, "ps_id": ps_id, "key": source_keys[ps_id],
                        "provider": interpreter.provider, "model": interpreter.model,
                        "status": "resolved", "result": value.model_dump(),
                    }
                await save_state({"ai_v2_checkpoints": dict(checkpoints),
                                  "ai_metrics": dict(interpreter.metrics)})

            interpreter.persist_results = save_results
            if pending:
                pending_context = {**context, "stations": pending}
                resolved.update(await interpreter.interpret(pending_context, cancel_check=check_cancel))
            # Correlation is checked by the engine and again before drafting.
            expected = {s["ps_id"]: {b["booth_id"] for b in s["booths"]}
                        for s in context["stations"]}
            for ps_id, value in list(resolved.items()):
                if (value is None or ps_id not in expected or value.ps_id != ps_id
                        or {b.booth_id for b in value.booths} != expected[ps_id]):
                    resolved.pop(ps_id)

            async with lock:
                async with _identity_db_session(runtime, db_sem) as session:
                    owned = await one(session,
                        "SELECT job_id FROM public.polling_identity_jobs WHERE job_id=:jid "
                        "AND lease_id=:lease AND fencing_token=:fence AND status='running' "
                        "AND cancel_requested=false FOR UPDATE",
                        jid=job_id, lease=lease_id, fence=fencing)
                    if not owned:
                        raise LeaseLostError("Lost V2 job ownership before drafting")
                    for finding in findings:
                        ps_id = int(finding["ps_id"])
                        value = resolved.get(ps_id)
                        if value is None:
                            failures[f"{ac_no}:{ps_id}"] = {"status": "failed", "reason": interpreter.failure_reasons.get(ps_id, "AI result correlation invalid"),
                                                             "prompt_version": prompt_version}
                            unresolved += 1
                        else:
                            props = await draft_v2_ai_proposals(session, job_id=job_id, finding=finding,
                                output=value, created_by=created_by, provider=interpreter.provider,
                                model=interpreter.model, village_catalog=village_catalog,
                                prompt_version=prompt_version)
                            drafted += len(props)
                            proposal_ids.extend(str(p["proposal_id"]) for p in props if p)
                            if (value.station_name is None and value.locality_name is None
                                    and value.matched_village_id is None
                                    and all(b.booth_name is None for b in value.booths)):
                                unresolved += 1
                        checkpoints.pop(f"{ac_no}:{ps_id}", None)
                        processed += 1
                        after = ps_id
                        cursors[str(ac_no)] = ps_id
                    interpreter.metrics["failed_records"] = len(failures)
                    pct = min(95, 5 + int(90 * processed / max(1, total)))
                    phase = (f"AC {ac_no}: {processed}/{total} stations processed · "
                             f"{drafted} draft correction(s) · {len(failures)} failed")[:200]
                    state = {"ai_v2_cursor": dict(cursors), "ai_v2_checkpoints": dict(checkpoints),
                             "ai_v2_failures": dict(failures), "ai_metrics": dict(interpreter.metrics),
                             "processed_records": processed, "proposals_drafted": drafted,
                             "unresolved_records": unresolved, "total_records": total,
                             "prompt_version": prompt_version}
                    await session.execute(sa_text(
                        "UPDATE public.polling_identity_jobs SET progress=:pct, phase=:phase, "
                        "heartbeat_at=now(), lease_expires_at=now()+make_interval(secs => :lease_secs), "
                        "payload=payload || CAST(:state AS jsonb) "
                        "WHERE job_id=:jid AND lease_id=:lease AND fencing_token=:fence"),
                        {"pct": pct, "phase": phase, "state": json.dumps(state),
                         "jid": job_id, "lease": lease_id, "fence": fencing,
                         "lease_secs": lease_seconds})
            if get_job_infra_settings().redis_enabled:
                await publish_queue_progress("polling_identity", job_id=job_id,
                    progress=pct, phase=phase, ac_no=ac_no, seq=processed)

    async with _identity_db_session(runtime, db_sem) as session:
        proposals_n = int(await session.scalar(sa_text(
            "SELECT count(*) FROM public.polling_identity_proposals WHERE job_id=:jid "
            "OR evidence->'seen_on_job_ids' @> CAST(:seen AS jsonb)"),
            {"jid": job_id, "seen": json.dumps([str(job_id)])}) or 0)
        result = {"processing_mode": "adaptive_ai", "prompt_version": prompt_version,
                  "ac_nos": ac_targets, "total_records": total, "processed_records": processed,
                  "successful_records": max(0, processed - unresolved),
                  "failed_records": len(failures), "unresolved_records": unresolved,
                  "remaining_records": max(0, total - processed),
                  "unlinked_booth_count": unlinked_booth_count,
                  "proposals_drafted": proposals_n, "corrections_drafted": proposals_n,
                  "ai_metrics": dict(interpreter.metrics), "provider_diagnostics": ai_factory.diagnostics(),
                  "proposal_ids": proposal_ids[-500:]}
        check_cancel()
        owned = await one(session,
            "SELECT cancel_requested FROM public.polling_identity_jobs WHERE job_id=:jid "
            "AND lease_id=:lease AND fencing_token=:fence AND status='running' FOR UPDATE",
            jid=job_id, lease=lease_id, fence=fencing)
        if not owned:
            raise LeaseLostError("Lost V2 job ownership before completion")
        if owned.get("cancel_requested"):
            raise JobCancelledError("Cancellation requested before V2 completion")
        ok = await queue.complete(session, job_id=job_id, lease_id=lease_id,
                                  fencing_token=fencing, result=result)
        if not ok:
            raise LeaseLostError("Lost V2 job ownership before completion")


async def _execute_claimed_job(
    runtime,
    job: dict[str, Any],
    *,
    ai_factory: AiProviderFactory | None = None,
    ai_cache=None,
    queue: PostgresIdentityQueue | None = None,
    lease_seconds: int = 90,
    heartbeat_seconds: float = 15.0,
    db_sem: asyncio.Semaphore | None = None,
) -> None:
    """Full lease lifecycle for a claimed polling_identity job (worker entry).

    Uses short DB transactions per finding. AI HTTP calls run outside transactions
    so Neon's 5-minute idle_in_transaction_session_timeout cannot abort the job.
    """
    from ..gis_integrity.queue import JobCancelledError, LeaseLostError

    job = {**job, "payload": identity_job_payload(job)}
    payload = job["payload"]
    op = identity_job_op(job)
    ai_factory = ai_factory or AiProviderFactory()
    if op == "apply_ac":
        await _execute_apply_ac_job(
            runtime,
            job,
            queue=queue,
            lease_seconds=lease_seconds,
            heartbeat_seconds=heartbeat_seconds,
            db_sem=db_sem,
        )
        return
    if op == "retry_ai":
        await _execute_retry_ai_job(
            runtime,
            job,
            ai_factory=ai_factory,
            queue=queue,
            lease_seconds=lease_seconds,
            heartbeat_seconds=heartbeat_seconds,
            db_sem=db_sem,
        )
        return

    if op and op not in _IDENTITY_SCAN_OPS:
        queue = queue or get_identity_queue()
        job_id = job["job_id"] if isinstance(job["job_id"], UUID) else UUID(str(job["job_id"]))
        lease_id = job.get("lease_id")
        fencing = int(job.get("fencing_token") or 0)
        if lease_id is not None:
            lease_id = lease_id if isinstance(lease_id, UUID) else UUID(str(lease_id))
            async with _identity_db_session(runtime, db_sem) as session:
                await queue.fail_or_retry(
                    session,
                    job_id=job_id,
                    lease_id=lease_id,
                    fencing_token=fencing,
                    error=(
                        f"Unsupported polling_identity job op {op!r} on this worker "
                        "(deploy latest GIS worker; retry_ai must not run as AC scan)"
                    ),
                )
        logger.error("polling_identity job %s refused scan fallback for op=%r", job_id, op)
        return

    queue = queue or get_identity_queue()
    job_id = job["job_id"] if isinstance(job["job_id"], UUID) else UUID(str(job["job_id"]))
    lease_id = job["lease_id"] if isinstance(job["lease_id"], UUID) else UUID(str(job["lease_id"]))
    fencing = int(job["fencing_token"])
    created_by = int(job["requested_by"])
    ai_mode = job.get("ai_mode") or "hybrid"
    ai_provider = job.get("ai_provider")
    ai_model = job.get("ai_model")
    cancel_ev = asyncio.Event()

    def _check_cancel() -> None:
        if cancel_ev.is_set():
            raise JobCancelledError(f"Cancellation requested on polling_identity_job {job_id}")

    async def _beat_loop() -> None:
        interval = max(5.0, min(float(heartbeat_seconds), float(lease_seconds) / 3.0))
        while True:
            try:
                async with _identity_db_session(runtime, db_sem) as session:
                    await queue.heartbeat(
                        session,
                        job_id=job_id,
                        lease_id=lease_id,
                        fencing_token=fencing,
                        lease_seconds=lease_seconds,
                    )
            except JobCancelledError:
                cancel_ev.set()
                return
            except LeaseLostError:
                cancel_ev.set()
                return
            except Exception:
                logger.warning("Identity job heartbeat failed for %s", job_id, exc_info=True)
                return
            await asyncio.sleep(interval)

    async def progress_cb(pct: int, phase: str) -> None:
        _check_cancel()
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.report_progress(
                session,
                job_id=job_id,
                lease_id=lease_id,
                fencing_token=fencing,
                progress=pct,
                phase=phase,
                lease_seconds=lease_seconds,
            )

    beat = asyncio.create_task(_beat_loop(), name=f"identity-lease-{job_id}")
    try:
        await progress_cb(3, "Identity worker started")
        ac_targets = _ac_targets_from_job(job)
        if ac_targets is None:
            async with _identity_db_session(runtime, db_sem) as session:
                district_code = job.get("district_code")
                if not district_code:
                    raise ValueError("district_code required for district identity job")
                ac_rows = await rows(
                    session,
                    "SELECT ac_no FROM public.ac WHERE district_code = :dc ORDER BY ac_no",
                    dc=int(district_code),
                )
                ac_targets = [int(r["ac_no"]) for r in ac_rows]
        if _uses_v2_contract(payload):
            if (payload.get("processing_mode") != "adaptive_ai"
                    or payload.get("prompt_version") not in V2_SUPPORTED_PROMPT_VERSIONS):
                raise ValueError("Unsupported V2 interpretation contract or prompt version")
            interpreter = V2BatchInterpreter(
                ai_factory, provider=ai_provider, model=ai_model,
                prompt_version=payload["prompt_version"],
                max_tokens=int(payload.get("max_tokens", correction_defaults.MAX_TOKENS)),
                max_cost_usd=float(payload.get("max_cost_usd", correction_defaults.MAX_COST_USD)),
                deadline_seconds=int(payload.get("deadline_seconds", correction_defaults.DEADLINE_SECONDS)),
            )
            interpreter.metrics.update({k: v for k, v in (payload.get("ai_metrics") or {}).items()
                                        if k in interpreter.metrics})
            # A previous worker cannot leave an in-flight reservation after its
            # lease has ended. Clear stale reservation snapshots on recovery.
            interpreter.metrics["reserved_tokens"] = 0
            interpreter.metrics["reserved_cost_usd"] = 0.0
            if job.get("started_at"):
                started = job["started_at"]
                if isinstance(started, str):
                    started = datetime.fromisoformat(started)
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                remaining = int(payload.get("deadline_seconds", correction_defaults.DEADLINE_SECONDS)) - (datetime.now(timezone.utc)-started).total_seconds()
                interpreter.deadline = time.monotonic() + max(0, remaining)
            await _run_v2_scan(runtime, job=job, payload=payload, ac_targets=ac_targets,
                interpreter=interpreter, ai_factory=ai_factory, queue=queue, job_id=job_id,
                lease_id=lease_id, fencing=fencing, lease_seconds=lease_seconds,
                created_by=created_by, db_sem=db_sem, check_cancel=_check_cancel,
                progress_cb=progress_cb)
            return
        # Retain drafts and durable per-record checkpoints after a lease recovery.
        ai_first = payload.get("processing_mode") in ("ai_first", "deep_ai", "adaptive_ai")
        interpreter = BatchInterpreter(ai_factory, provider=ai_provider, model=ai_model, cache=ai_cache,
            job_id=job_id,
            batch_size=min(int(payload.get("batch_size", correction_defaults.LEGACY_MAX_BATCH_SIZE)), correction_defaults.LEGACY_MAX_BATCH_SIZE) if payload.get("processing_mode") == "adaptive_ai" else int(payload.get("batch_size", correction_defaults.LEGACY_MAX_BATCH_SIZE)),
            max_tokens=int(payload.get("max_tokens", correction_defaults.MAX_TOKENS)),
            max_cost_usd=float(payload.get("max_cost_usd", correction_defaults.MAX_COST_USD)),
            deadline_seconds=int(payload.get("deadline_seconds", correction_defaults.DEADLINE_SECONDS)))
        interpreter.metrics.update(payload.get("ai_metrics") or {})
        if job.get("started_at"):
            started = job["started_at"]
            if isinstance(started, str):
                started = datetime.fromisoformat(started)
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            remaining = int(payload.get("deadline_seconds", correction_defaults.DEADLINE_SECONDS)) - (datetime.now(timezone.utc)-started).total_seconds()
            interpreter.deadline = time.monotonic() + max(0, remaining)
        state_lock = asyncio.Lock()
        async def _persist_job_state(state: dict[str, Any], *, err_msg: str) -> None:
            async with state_lock:
                state_json = json.dumps(state)
                async with _identity_db_session(runtime, db_sem) as session:
                    changed = await session.execute(
                        sa_text("UPDATE public.polling_identity_jobs SET payload=payload || CAST(:state AS jsonb) WHERE job_id=:jid AND lease_id=:lease AND fencing_token=:fence AND cancel_requested=false"),
                        {"jid": job_id, "lease": lease_id, "fence": fencing, "state": state_json},
                    )
                    if changed.rowcount != 1:
                        raise LeaseLostError(err_msg)

        async def persist_usage(metrics):
            # Snapshot latest metrics inside state_lock so concurrent waves never overwrite newer usage backwards.
            await _persist_job_state({"ai_metrics": dict(interpreter.metrics or metrics)}, err_msg="Lost ownership while reserving AI budget")

        interpreter.persist_usage = persist_usage
        checkpoints = dict(payload.get("ai_checkpoints") or {})
        async def persist_results(records, correlated, provenance):
            async with state_lock:
                for record in records:
                    rid = record["record_id"]
                    checkpoints[rid] = {"key": interpreter.cache_key(record), "result": correlated[rid].model_dump(), "provenance": provenance}
                state_payload = {"ai_checkpoints": dict(checkpoints), "ai_metrics": dict(interpreter.metrics), "prompt_version": PROMPT_VERSION}
                state_json = json.dumps(state_payload)
                async with _identity_db_session(runtime, db_sem) as session:
                    changed = await session.execute(
                        sa_text("UPDATE public.polling_identity_jobs SET payload=payload || CAST(:state AS jsonb) WHERE job_id=:jid AND lease_id=:lease AND fencing_token=:fence AND cancel_requested=false"),
                        {"jid": job_id, "lease": lease_id, "fence": fencing, "state": state_json},
                    )
                    if changed.rowcount != 1:
                        raise LeaseLostError("Lost ownership saving AI results")
        interpreter.persist_results = persist_results
        cursors = dict(payload.get("ai_cursor") or {})
        processed = int(payload.get("processed_records", 0))
        drafted_total = int(payload.get("proposals_drafted", 0))
        if payload.get("prompt_version") not in (None, PROMPT_VERSION):
            checkpoints, cursors, processed = {}, {}, 0
        async with _identity_db_session(runtime, db_sem) as session:
            findings_total = int(await session.scalar(sa_text("SELECT count(*) FROM public.polling_stations WHERE ac_no=ANY(:acs)"), {"acs": ac_targets}) or 0)
            if ai_first:
                await session.execute(sa_text("UPDATE public.polling_identity_jobs SET payload=payload || CAST(:state AS jsonb) WHERE job_id=:jid AND lease_id=:lease AND fencing_token=:fence"),
                    {"jid": job_id, "lease": lease_id, "fence": fencing, "state": json.dumps({"total_records": findings_total})})
        batch_concurrency = max(1, min(int(getattr(ai_factory.config, "max_concurrency", 3) or 3), 3))
        page_size = min(100, max(20, interpreter.batch_size * batch_concurrency * 3)) if ai_first else 100
        async def finding_pages():
            for ac in ac_targets:
                after = int(cursors.get(str(ac), 0)) if ai_first else 0
                while True:
                    _check_cancel()
                    async with _identity_db_session(runtime, db_sem) as session:
                        # Page raw identities first: filtered legacy findings can be empty mid-AC.
                        ids = await rows(session, "SELECT ps_id FROM public.polling_stations WHERE ac_no=:ac AND ps_id>:after ORDER BY ps_id LIMIT :limit", ac=ac, after=after, limit=page_size)
                        if not ids:
                            break
                        page = await scan_ac(session, ac_no=ac, include_all=ai_first, after_ps_id=after, page_size=page_size)
                        catalog = await rows(session, "SELECT village_id,name FROM public.villages WHERE ac_no=:ac ORDER BY village_id", ac=ac) if ai_first else None
                    after = int(ids[-1]["ps_id"])
                    yield ac, page, catalog
        all_proposals: list[str] = []
        default_provider = ai_provider or ai_factory.config.default_provider
        default_model = ai_model or (ai_factory.config.gemini_model if default_provider == "gemini" else ai_factory.config.openai_model)
        verify_mode = payload.get("processing_mode") in ("deep_ai", "adaptive_ai")

        async def _interpret_one_batch(batch: list[dict[str, Any]]) -> dict[str, Any]:
            from .ai_contract import IdentityResult, context_for
            _check_cancel()
            missing = []
            resolved: dict[str, Any] = {}
            async with state_lock:
                for f in batch:
                    rid = context_for(f)["record_id"]
                    key = interpreter.cache_key(context_for(f))
                    prior = checkpoints.get(rid)
                    if prior and prior.get("key") == key:
                        resolved[rid] = IdentityResult.model_validate(prior["result"]) if prior.get("result") else None
                    else:
                        missing.append(f)
            if missing:
                resolved.update(await interpreter.interpret(missing, cancel_check=_check_cancel))
            if verify_mode:
                async with state_lock:
                    verify = [
                        f for f in batch
                        if (r := resolved.get(context_for(f)["record_id"]))
                        and not (checkpoints.get(context_for(f)["record_id"]) or {}).get("verified")
                        and (r.requires_review or r.overall_confidence < .85 or r.encoding_status in ("uncertain", "unresolved"))
                    ]
                if verify:
                    try:
                        for f in verify:
                            f["previous_interpretation"] = resolved[context_for(f)["record_id"]].model_dump()
                        for small in interpreter.batches(verify):
                            verified = await interpreter.interpret(small, cancel_check=_check_cancel, verification=True)
                            for f in small:
                                rid = context_for(f)["record_id"]
                                initial = resolved[rid]
                                value = verified.get(rid)
                                if value is None:
                                    initial.requires_review = True
                                    initial.issues_detected.append("VERIFICATION_FAILED")
                                    continue
                                if any((getattr(initial, field).action, getattr(initial, field).value) != (getattr(value, field).action, getattr(value, field).value) for field in ("station_name", "booth_name", "locality_name")):
                                    value.requires_review = True
                                    value.issues_detected.append("VERIFICATION_DISAGREEMENT")
                                resolved[rid] = value
                    finally:
                        for f in verify:
                            f.pop("previous_interpretation", None)
            async with state_lock:
                for f in batch:
                    rid = context_for(f)["record_id"]
                    value = resolved.get(rid)
                    prior = checkpoints.get(rid) or {}
                    checkpoints[rid] = {
                        "key": interpreter.cache_key(context_for(f)),
                        "result": value.model_dump() if value else None,
                        "provenance": interpreter.provenance.get(rid) or prior.get("provenance", {}),
                        "verified": verify_mode,
                    }
            return resolved

        async def _persist_wave_proposals(ac_no: int, completed_pairs: list[tuple[list[dict[str, Any]], dict[str, Any]]], village_catalog) -> None:
            nonlocal processed, drafted_total, all_proposals
            if not completed_pairs:
                return
            prev_processed = processed
            wave_findings = [f for batch, _ in completed_pairs for f in batch]
            resolved_map: dict[str, Any] = {}
            for _, resolved in completed_pairs:
                resolved_map.update(resolved)
            wave_props = 0
            async with state_lock:
                async with _identity_db_session(runtime, db_sem) as session:
                    owned = await one(session, "SELECT job_id FROM public.polling_identity_jobs WHERE job_id=:jid AND lease_id=:lease AND fencing_token=:fence AND status='running' AND cancel_requested=false FOR UPDATE", jid=job_id, lease=lease_id, fence=fencing)
                    if not owned:
                        raise LeaseLostError("Lost job ownership before proposal persistence")
                    for finding in wave_findings:
                        rid = f"{finding['ac_no']}:{finding['ps_id']}"
                        value = resolved_map.get(rid)
                        provenance = (checkpoints.get(rid) or {}).get("provenance") or {}
                        props = await draft_ai_proposals(
                            session,
                            job_id=job_id,
                            finding=finding,
                            output=value,
                            created_by=created_by,
                            village_catalog=village_catalog,
                            provider=provenance.get("provider") or default_provider,
                            model=provenance.get("model") or default_model,
                        )
                        all_proposals.extend(str(p["proposal_id"]) for p in props if p)
                        wave_props += len(props)
                        drafted_total += len(props)
                        cursors[str(ac_no)] = finding["ps_id"]
                        checkpoints.pop(rid, None)
                        processed += 1
                    all_proposals = all_proposals[-500:]
                    pct = min(95, 5 + int(90 * (processed / max(1, findings_total))))
                    phase_msg = f"AC {ac_no}: {processed}/{findings_total} stations processed · {drafted_total} draft correction(s)"
                    state_json = json.dumps({
                        "ai_cursor": dict(cursors),
                        "ai_checkpoints": dict(checkpoints),
                        "ai_metrics": dict(interpreter.metrics),
                        "processed_records": processed,
                        "proposals_drafted": drafted_total,
                    })
                    await session.execute(
                        sa_text(
                            "UPDATE public.polling_identity_jobs "
                            "SET progress = :prog, phase = :phase, heartbeat_at = now(), "
                            "lease_expires_at = now() + make_interval(secs => :lease_secs), "
                            "payload = payload || CAST(:state AS jsonb) "
                            "WHERE job_id = :jid"
                        ),
                        {"jid": job_id, "prog": pct, "phase": phase_msg[:200], "lease_secs": lease_seconds, "state": state_json},
                    )
            if get_job_infra_settings().redis_enabled:
                await publish_queue_progress("polling_identity", job_id=job_id, progress=pct, phase=phase_msg[:200], ac_no=ac_no, seq=processed)
                if wave_props > 0 and (processed // 30 != prev_processed // 30 or processed >= findings_total):
                    await publish_job_event(
                        domain="polling_identity",
                        job_id=job_id,
                        event_type="proposals.batch",
                        seq=min(99, processed),
                        payload={"drafted": wave_props, "total": drafted_total},
                        ac_no=ac_no,
                    )

        initial_ai_phase_sent = False
        async for ac_no, findings, village_catalog in finding_pages():
            if ai_first:
                if not initial_ai_phase_sent and processed == 0:
                    initial_ai_phase_sent = True
                    await progress_cb(5, f"AC {ac_no}: 0/{findings_total} stations · interpreting AI batches")
                batches = list(interpreter.batches(findings))
                for start in range(0, len(batches), batch_concurrency):
                    _check_cancel()
                    wave = batches[start:start + batch_concurrency]
                    tasks = [asyncio.create_task(_interpret_one_batch(batch)) for batch in wave]
                    wave_outcomes = await asyncio.gather(*tasks, return_exceptions=True)
                    contiguous_ok: list[tuple[list[dict[str, Any]], dict[str, Any]]] = []
                    first_exc: BaseException | None = None
                    for batch, outcome in zip(wave, wave_outcomes):
                        if isinstance(outcome, BaseException):
                            if first_exc is None:
                                first_exc = outcome
                        elif first_exc is None:
                            contiguous_ok.append((batch, outcome))
                    if contiguous_ok:
                        await _persist_wave_proposals(ac_no, contiguous_ok, village_catalog)
                    if first_exc is not None:
                        if not isinstance(first_exc, (LeaseLostError, JobCancelledError)):
                            with contextlib.suppress(Exception):
                                await _persist_job_state(
                                    {"ai_checkpoints": dict(checkpoints), "ai_metrics": dict(interpreter.metrics), "prompt_version": PROMPT_VERSION},
                                    err_msg="Lost ownership saving checkpoints after wave error",
                                )
                        raise first_exc
            else:
                for finding in findings:
                    _check_cancel()
                    used_ai = False
                    def record_ai_usage(result):
                        nonlocal used_ai
                        used_ai = True
                        interpreter.metrics["api_requests"] += 1
                        interpreter.metrics["provider_requests"] += 1
                        interpreter.metrics["tokens"] += result.total_tokens
                        interpreter.metrics["estimated_cost_usd"] += result.estimated_cost_usd or 0
                    ai_out = await resolve_finding_with_ai(
                        finding, ai_mode=ai_mode, ai_provider=ai_provider, ai_model=ai_model,
                        factory=ai_factory, on_result=record_ai_usage)
                    if used_ai:
                        await persist_usage(interpreter.metrics)
                    async with _identity_db_session(runtime, db_sem) as session:
                        props = await draft_proposals_for_finding(session, job_id=job_id, finding=finding,
                            created_by=created_by, ai_mode=ai_mode, ai_provider=ai_provider,
                            ai_model=ai_model, ai_out=ai_out, skip_ai=True)
                    all_proposals.extend(str(p["proposal_id"]) for p in props if p)
                    all_proposals = all_proposals[-500:]
                    processed += 1
                    if (
                        props
                        and get_job_infra_settings().redis_enabled
                        and (processed % 50 == 0 or processed == findings_total)
                    ):
                        await publish_job_event(
                            domain="polling_identity",
                            job_id=job_id,
                            event_type="proposals.batch",
                            seq=min(99, processed),
                            payload={"drafted": len(props), "total": len(all_proposals)},
                            ac_no=ac_no,
                        )
                    pct = 5 + int(90 * (processed / max(1, findings_total)))
                    proposals_n = len(all_proposals)
                    await progress_cb(
                        min(95, pct),
                        (
                            f"AC {ac_no}: {processed}/{findings_total} stations processed"
                            f" · {proposals_n} draft correction(s)"
                        ),
                    )

        async with _identity_db_session(runtime, db_sem) as session:
            proposals_n = int(await session.scalar(sa_text("SELECT count(*) FROM public.polling_identity_proposals WHERE job_id=:jid OR evidence->'seen_on_job_ids' @> CAST(:seen AS jsonb)"), {"jid": job_id, "seen": json.dumps([str(job_id)])}) or 0)
        per_station = round(proposals_n / max(1, findings_total), 2)
        result = {
            "ai_metrics": interpreter.metrics,
            "provider_diagnostics": ai_factory.diagnostics(),
            "processing_mode": payload.get("processing_mode", ai_mode),
            "prompt_version": PROMPT_VERSION if ai_first else "legacy",
            "ac_nos": ac_targets,
            "total_records": findings_total,
            "processed_records": processed,
            "failed_records": interpreter.metrics["failed_records"],
            "successful_records": max(0, processed-interpreter.metrics["failed_records"]),
            "remaining_records": max(0, findings_total-processed),
            "findings": findings_total,
            "proposals_drafted": proposals_n,
            "stations_with_issues": findings_total,
            "corrections_drafted": proposals_n,
            "corrections_per_station": per_station,
            "proposal_ids": all_proposals[:500],
        }
        await progress_cb(
            100,
            (
                f"Scan complete: {findings_total} stations with issues"
                f" · {proposals_n} corrections drafted (~{per_station} per station)"
            ),
        )
        async with _identity_db_session(runtime, db_sem) as session:
            ok = await queue.complete(
                session, job_id=job_id, lease_id=lease_id, fencing_token=fencing, result=result
            )
            if not ok:
                raise LeaseLostError(f"Could not complete identity job {job_id}")
    except ProviderPaused as exc:
        pause_reason = getattr(exc, "reason", "rate_limited")
        is_rate_limited = pause_reason == "rate_limited"
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.defer(
                session,
                job_id=job_id,
                lease_id=lease_id,
                fencing_token=fencing,
                delay=exc.delay,
                phase=getattr(exc, "phase", None),
                result={
                    "ai_metrics": interpreter.metrics,
                    "provider_diagnostics": ai_factory.diagnostics(),
                    "rate_limited": is_rate_limited,
                    "pause_reason": pause_reason,
                },
            )
    except BudgetExceeded as exc:
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.fail_or_retry(session, job_id=job_id, lease_id=lease_id, fencing_token=fencing, error=str(exc), retryable=False)
            if "spending budget limit reached" in str(exc):
                await session.execute(sa_text("UPDATE public.polling_identity_jobs SET phase='Paused — spending budget limit reached' WHERE job_id=:jid AND status='failed'"), {"jid": job_id})
    except JobCancelledError as exc:
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.mark_cancelled(
                session, job_id=job_id, lease_id=lease_id, fencing_token=fencing, reason=str(exc)
            )
    except LeaseLostError:
        logger.warning("Lost lease on polling_identity_job %s", job_id)
    except Exception as exc:
        logger.exception("polling_identity_job %s failed", job_id)
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.fail_or_retry(
                session,
                job_id=job_id,
                lease_id=lease_id,
                fencing_token=fencing,
                error=f"{type(exc).__name__}: {exc}",
            )
    finally:
        beat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beat


async def _execute_retry_ai_job(
    runtime,
    job: dict[str, Any],
    *,
    ai_factory=None,
    queue: PostgresIdentityQueue | None = None,
    lease_seconds: int = 90,
    heartbeat_seconds: float = 15.0,
    db_sem: asyncio.Semaphore | None = None,
) -> None:
    """Run provider AI for one draft correction (same worker as scan/apply)."""
    from fastapi import HTTPException
    from ..gis_integrity.queue import JobCancelledError, LeaseLostError
    from .ai_retry import AiRetryProviderError, invoke_retry_ai_outcome, load_retry_context, persist_retry_ai

    queue = queue or get_identity_queue()
    job_id = job["job_id"] if isinstance(job["job_id"], UUID) else UUID(str(job["job_id"]))
    lease_id = job["lease_id"] if isinstance(job["lease_id"], UUID) else UUID(str(job["lease_id"]))
    fencing = int(job["fencing_token"])
    created_by = int(job["requested_by"])
    payload = job.get("payload") or {}
    proposal_id = UUID(str(payload.get("proposal_id")))
    actor = actor_from_identity_job(job)
    if str(actor.get("username", "")).startswith("root_admin:"):
        async with _identity_db_session(runtime, db_sem) as session:
            row = await one(
                session,
                "SELECT username FROM public.root_admins WHERE root_admin_id = :id",
                id=created_by,
            )
            if row and row.get("username"):
                actor = {**actor, "username": str(row["username"])}
    cancel_ev = asyncio.Event()

    def _check_cancel() -> None:
        if cancel_ev.is_set():
            raise JobCancelledError(f"Cancellation requested on polling_identity_job {job_id}")

    async def _beat_loop() -> None:
        interval = max(5.0, min(float(heartbeat_seconds), float(lease_seconds) / 3.0))
        while True:
            try:
                async with _identity_db_session(runtime, db_sem) as session:
                    await queue.heartbeat(
                        session,
                        job_id=job_id,
                        lease_id=lease_id,
                        fencing_token=fencing,
                        lease_seconds=lease_seconds,
                    )
            except JobCancelledError:
                cancel_ev.set()
                return
            except LeaseLostError:
                cancel_ev.set()
                return
            except Exception:
                logger.warning("Identity AI-retry heartbeat failed for %s", job_id, exc_info=True)
                return
            await asyncio.sleep(interval)

    async def progress_cb(pct: int, phase: str) -> None:
        _check_cancel()
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.report_progress(
                session,
                job_id=job_id,
                lease_id=lease_id,
                fencing_token=fencing,
                progress=pct,
                phase=phase,
                lease_seconds=lease_seconds,
            )

    beat = asyncio.create_task(_beat_loop(), name=f"identity-ai-retry-lease-{job_id}")
    try:
        await progress_cb(5, "Loading correction context")
        async with _identity_db_session(runtime, db_sem) as session:
            ctx = await load_retry_context(session, proposal_id=proposal_id)
        await progress_cb(20, "Calling AI provider")
        outcome = await invoke_retry_ai_outcome(
            ctx,
            factory=ai_factory,
            notes=payload.get("admin_notes"),
            ai_provider=job.get("ai_provider"),
            ai_model=job.get("ai_model"),
        )
        if outcome.parsed is None:
            raise AiRetryProviderError(
                outcome.error or "AI parse failed or is disabled on the worker",
                retryable=outcome.retryable,
                status_code=outcome.status_code,
            )
        ai_out = outcome.parsed
        await progress_cb(75, "Saving AI result on proposal")
        async with _identity_db_session(runtime, db_sem) as session:
            updated = await persist_retry_ai(
                session,
                proposal_id=proposal_id,
                ctx=ctx,
                ai_out=ai_out,
                actor=actor,
                metadata=outcome.metadata,
            )
        result = {
            "op": "retry_ai",
            "proposal_id": str(proposal_id),
            "ac_no": ctx.ac_no,
            "proposal": updated,
        }
        await progress_cb(100, "AI retry complete")
        async with _identity_db_session(runtime, db_sem) as session:
            ok = await queue.complete(
                session,
                job_id=job_id,
                lease_id=lease_id,
                fencing_token=fencing,
                result=result,
            )
            if not ok:
                raise LeaseLostError(f"Could not complete identity AI-retry job {job_id}")
    except JobCancelledError as exc:
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.mark_cancelled(
                session, job_id=job_id, lease_id=lease_id, fencing_token=fencing, reason=str(exc)
            )
    except LeaseLostError:
        logger.warning("Lost lease on polling_identity AI-retry job %s", job_id)
    except AiRetryProviderError as exc:
        logger.warning("polling_identity AI-retry job %s provider failure (retryable=%s): %s", job_id, exc.retryable, exc)
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.fail_or_retry(
                session,
                job_id=job_id,
                lease_id=lease_id,
                fencing_token=fencing,
                error=str(exc),
                retryable=exc.retryable,
            )
    except HTTPException as exc:
        retryable = exc.status_code >= 500
        logger.warning("polling_identity AI-retry job %s HTTP %s: %s", job_id, exc.status_code, exc.detail)
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.fail_or_retry(
                session,
                job_id=job_id,
                lease_id=lease_id,
                fencing_token=fencing,
                error=f"HTTPException: {exc.status_code}: {exc.detail}",
                retryable=retryable,
            )
    except Exception as exc:
        logger.exception("polling_identity AI-retry job %s failed", job_id)
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.fail_or_retry(
                session,
                job_id=job_id,
                lease_id=lease_id,
                fencing_token=fencing,
                error=f"{type(exc).__name__}: {exc}",
            )
    finally:
        beat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beat


async def _execute_apply_ac_job(
    runtime,
    job: dict[str, Any],
    *,
    queue: PostgresIdentityQueue | None = None,
    lease_seconds: int = 90,
    heartbeat_seconds: float = 15.0,
    db_sem: asyncio.Semaphore | None = None,
) -> None:
    """Approve (optional) and apply all proposals for one AC — short transactions per proposal."""
    from ..gis_integrity.queue import JobCancelledError, LeaseLostError

    queue = queue or get_identity_queue()
    job_id = job["job_id"] if isinstance(job["job_id"], UUID) else UUID(str(job["job_id"]))
    lease_id = job["lease_id"] if isinstance(job["lease_id"], UUID) else UUID(str(job["lease_id"]))
    fencing = int(job["fencing_token"])
    created_by = int(job["requested_by"])
    payload = job.get("payload") or {}
    actor = actor_from_identity_job(job)
    if str(actor.get("username", "")).startswith("root_admin:"):
        async with _identity_db_session(runtime, db_sem) as session:
            row = await one(
                session,
                "SELECT username FROM public.root_admins WHERE root_admin_id = :id",
                id=created_by,
            )
            if row and row.get("username"):
                actor = {**actor, "username": str(row["username"])}
    ac_no = int(job.get("ac_no") or 0)
    if not ac_no:
        raise ValueError("ac_no required for apply_ac job")
    mode = payload.get("mode") or "approve_and_apply"
    approve_drafts_first = mode == "approve_and_apply"
    confirmation = str(payload.get("confirmation") or "")
    reason = str(payload.get("reason") or "AC-wide identity apply")
    scope_job_id = payload.get("job_id")
    scope_kind = payload.get("kind")
    scope_encoding = payload.get("encoding_filter")
    scoped_job_uuid = UUID(str(scope_job_id)) if scope_job_id else None
    cancel_ev = asyncio.Event()

    def _check_cancel() -> None:
        if cancel_ev.is_set():
            raise JobCancelledError(f"Cancellation requested on polling_identity_job {job_id}")

    async def _beat_loop() -> None:
        interval = max(5.0, min(float(heartbeat_seconds), float(lease_seconds) / 3.0))
        while True:
            try:
                async with _identity_db_session(runtime, db_sem) as session:
                    await queue.heartbeat(
                        session,
                        job_id=job_id,
                        lease_id=lease_id,
                        fencing_token=fencing,
                        lease_seconds=lease_seconds,
                    )
            except JobCancelledError:
                cancel_ev.set()
                return
            except LeaseLostError:
                cancel_ev.set()
                return
            except Exception:
                logger.warning("Identity apply job heartbeat failed for %s", job_id, exc_info=True)
                return
            await asyncio.sleep(interval)

    async def progress_cb(applied: int, *, phase: str, pct: int) -> None:
        _check_cancel()
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.report_progress(
                session,
                job_id=job_id,
                lease_id=lease_id,
                fencing_token=fencing,
                progress=pct,
                phase=phase,
                lease_seconds=lease_seconds,
            )

    beat = asyncio.create_task(_beat_loop(), name=f"identity-apply-lease-{job_id}")
    approved_bulk = 0
    applied = 0
    skipped = 0
    try:
        await progress_cb(0, phase=f"AC {ac_no}: prepare apply", pct=3)
        async with _identity_db_session(runtime, db_sem) as session:
            counts = await count_proposals_for_apply(
                session,
                ac_no=ac_no,
                approve_drafts_first=approve_drafts_first,
                job_id=scoped_job_uuid,
                kind=scope_kind,
                encoding_filter=scope_encoding,
            )
        to_apply = int(counts.get("to_apply") or 0)
        await progress_cb(0, phase=f"AC {ac_no}: applying {to_apply} proposal(s)", pct=5)

        async with _identity_db_session(runtime, db_sem) as session:
            refreshed = await corrections.refresh_scope_approval_timestamps(
                session,
                ac_no=ac_no,
                job_id=scoped_job_uuid,
                kind=scope_kind,
                encoding_filter=scope_encoding,
            )
        if refreshed:
            await progress_cb(
                0,
                phase=f"AC {ac_no}: refreshed approval window for {refreshed} proposal(s)",
                pct=6,
            )

        if approve_drafts_first:
            _check_cancel()
            async with _identity_db_session(runtime, db_sem) as session:
                approved_bulk = await approve_all_drafts_for_ac(
                    session,
                    actor=actor,
                    ac_no=ac_no,
                    confirmation=confirmation,
                    reason=reason,
                    job_id=scoped_job_uuid,
                    kind=scope_kind,
                    encoding_filter=scope_encoding,
                )
            await progress_cb(
                applied,
                phase=f"AC {ac_no}: approved {approved_bulk} draft(s)",
                pct=8,
            )

        while True:
            _check_cancel()
            async with _identity_db_session(runtime, db_sem) as session:
                row = await apply_one_approved_proposal(
                    session,
                    actor=actor,
                    ac_no=ac_no,
                    job_id=scoped_job_uuid,
                    kind=scope_kind,
                    encoding_filter=scope_encoding,
                    conflict_policy="reject_and_continue",
                    enforce_approval_ttl=False,
                )
            if row is None:
                break
            if row.get("skipped"):
                skipped += 1
            else:
                applied += 1
            processed = applied + skipped
            if processed == 1 or processed % 25 == 0 or processed >= to_apply:
                pct = 8 + int(87 * min(1.0, processed / max(1, to_apply)))
                await progress_cb(
                    applied,
                    phase=f"AC {ac_no}: applied {applied}, skipped {skipped} (of ~{to_apply})",
                    pct=min(95, pct),
                )

        result = {
            "op": "apply_ac",
            "ac_no": ac_no,
            "mode": mode,
            "approved_bulk": approved_bulk,
            "applied": applied,
            "skipped": skipped,
            "targeted": to_apply,
        }
        await progress_cb(applied, phase=f"AC {ac_no}: apply complete ({applied} applied)", pct=100)
        async with _identity_db_session(runtime, db_sem) as session:
            await record_admin_audit(
                session,
                acting_root_admin=actor,
                action="POLLING_IDENTITY_APPLY_AC",
                entity_type="polling_identity_proposals",
                entity_id=str(ac_no),
                previous_value={"job_id": str(job_id), "mode": mode},
                updated_value=result,
                reason=reason,
            )
            ok = await queue.complete(
                session, job_id=job_id, lease_id=lease_id, fencing_token=fencing, result=result
            )
            if not ok:
                raise LeaseLostError(f"Could not complete identity apply job {job_id}")
    except JobCancelledError as exc:
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.mark_cancelled(
                session, job_id=job_id, lease_id=lease_id, fencing_token=fencing, reason=str(exc)
            )
    except LeaseLostError:
        logger.warning("Lost lease on polling_identity apply job %s", job_id)
    except Exception as exc:
        logger.exception("polling_identity apply job %s failed", job_id)
        hint = (
            f" (partial progress before failure: applied={applied}, skipped={skipped})"
            if (applied or skipped)
            else ""
        )
        async with _identity_db_session(runtime, db_sem) as session:
            await queue.fail_or_retry(
                session,
                job_id=job_id,
                lease_id=lease_id,
                fencing_token=fencing,
                error=f"{type(exc).__name__}: {exc}{hint}",
            )
    finally:
        beat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beat
