"""Translate validated AI decisions into existing human-reviewed proposal types."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .ai_contract import PROMPT_VERSION, V2_PROMPT_VERSION, V2IdentityResult
from .common import rows
from .corrections import insert_draft_proposal
from .duplicate_validation import evaluate_station_name_duplicate
from .json_normalize import normalize_for_jsonb, normalize_row_mapping
from .text_keys import keys_align, match_key
from .village_resolve import (
    build_ac_village_catalog,
    match_catalog_villages_by_name,
    validate_village_id_in_catalog,
)


def _finding_station_fields(finding: Mapping[str, Any]) -> tuple[int, int, str, int | None, str | None]:
    ps_id = int(finding["ps_id"])
    ac_no = int(finding["ac_no"])
    station_name = finding["station_name"] if "station_name" in finding else finding["original_name"]
    village_id = finding.get("village_id") if "village_id" in finding else finding.get("existing_village_id")
    village_name = finding.get("village_name") if "village_name" in finding else finding.get("existing_village_name")
    return ps_id, ac_no, str(station_name), (int(village_id) if village_id is not None else None), village_name


def _is_v2_output(output: Any) -> bool:
    if isinstance(output, V2IdentityResult):
        return True
    return isinstance(output, Mapping) and "ps_id" in output and "booths" in output


async def draft_ai_proposals(
    session,
    *,
    job_id,
    finding,
    output,
    created_by,
    provider,
    model,
    village_catalog=None,
):
    if _is_v2_output(output):
        v2_out = output if isinstance(output, V2IdentityResult) else V2IdentityResult.model_validate(dict(output))
        return await draft_v2_ai_proposals(
            session,
            job_id=job_id,
            finding=finding,
            output=v2_out,
            created_by=created_by,
            provider=provider,
            model=model,
            village_catalog=village_catalog,
        )
    return await _draft_v1_ai_proposals(
        session,
        job_id=job_id,
        finding=finding,
        output=output,
        created_by=created_by,
        provider=provider,
        model=model,
        village_catalog=village_catalog,
    )


async def _draft_v1_ai_proposals(
    session,
    *,
    job_id,
    finding,
    output,
    created_by,
    provider,
    model,
    village_catalog=None,
):
    ps_id, ac_no, finding_station_name, finding_village_id, finding_village_name = _finding_station_fields(finding)
    # Recheck immutable identity after external processing; never trust returned IDs.
    live = await rows(session, "SELECT name,village_id FROM public.polling_stations WHERE ps_id=:pid AND ac_no=:ac", pid=ps_id, ac=ac_no)
    if not live or live[0]["name"] != finding_station_name or live[0]["village_id"] != finding_village_id:
        return []
    evidence = {
        "original_raw_value": finding_station_name, "script_repair": finding.get("script_repair"),
        "prompt_version": PROMPT_VERSION, "provider": provider, "model": model,
        "ai": output.model_dump() if output else None,
        "needs_review": output is None or output.requires_review or output.overall_confidence < .75
            or output.encoding_status in ("uncertain", "unresolved"),
        "validation": {"station_ac_identity": True, "source_consistent": True},
    }
    proposals = []

    async def add(kind, preview, confidence=0.0, *, booth_id=None, village_id=None, review=False, extra_evidence=None):
        prop_evidence = {**evidence, **(extra_evidence or {}), "needs_review": evidence["needs_review"] or review}
        prop = await insert_draft_proposal(session, job_id=job_id, ac_no=ac_no, kind=kind,
            created_by=created_by, confidence=confidence, source="ai",
            evidence=prop_evidence,
            preview=preview, reason=output.rationale if output else "AI interpretation failed; manual investigation required.",
            ps_id=ps_id, booth_id=booth_id, village_id=village_id)
        if prop:
            proposals.append(prop)

    if output is None:
        await add("unresolved_encoding", {"original_value": finding_station_name, "requires_investigation": True}, review=True)
        return proposals

    station = output.station_name
    if station.action == "set" and station.value.strip() != finding_station_name:
        proposed_station = station.value.strip()
        dup = await evaluate_station_name_duplicate(
            session,
            ac_no=ac_no,
            ps_id=ps_id,
            proposed_name=proposed_station,
            village_resolution=finding.get("village_resolution"),
        )
        station_conf = min(station.confidence, 0.55) if dup.needs_investigation else station.confidence
        await add(
            "normalize_station_name",
            {
                "before_station_name": finding_station_name,
                "after_station_name": proposed_station,
                "decoded_unicode": (finding.get("script_repair") or {}).get("decoded_unicode"),
                "conflict": dup.has_blocking_conflict,
                "collision_ps_id": dup.primary_collision_ps_id,
                "requires_investigation": dup.needs_investigation,
                "duplicate_status": dup.status,
            },
            station_conf,
            review=dup.needs_investigation or station.confidence < .75,
            extra_evidence={"duplicate_evaluation": dup.as_evidence()},
        )

    room = output.booth_name
    booths = finding.get("booths") or []
    if room.action == "set":
        # One station may serve several distinct electoral parts; never fan out a sample room.
        if len(booths) == 1:
            b = booths[0]
            verified = await rows(session, "SELECT booth_id FROM public.election_booths WHERE booth_id=:bid AND ps_id=:pid AND ac_no=:ac AND booth_name IS NOT DISTINCT FROM :before",
                bid=b["booth_id"], pid=ps_id, ac=ac_no, before=b.get("booth_name"))
            copied_identifier = room.value.strip() == str(b.get("booth_no", "")).strip()
            if verified:
                await add("set_booth_name", {"before_booth_name": b.get("booth_name"), "after_booth_name": room.value.strip()},
                    room.confidence, booth_id=b["booth_id"], review=copied_identifier or room.confidence < .75)
        else:
            await add("investigate_village_conflict", {"original_value": finding.get("sample_booth_name"),
                "proposed_value": room.value, "requires_investigation": True, "issue": "Multiple booths require individual room evidence"}, review=True)

    locality = output.locality_name
    if locality.action == "set":
        # Only exact cross-script matches to existing villages in this AC are actionable.
        raw_catalog = village_catalog if village_catalog is not None else await rows(session, "SELECT village_id,name FROM public.villages WHERE ac_no=:ac ORDER BY village_id", ac=ac_no)
        catalog_map = build_ac_village_catalog(raw_catalog, ac_no=ac_no)
        matches = match_catalog_villages_by_name(locality.value, catalog=catalog_map, ac_no=ac_no)
        if len(matches) == 1 and finding_village_id is None:
            target = matches[0]
            await add("link_station_locality", {"before_village_id": None, "after_village_id": target["village_id"],
                "village_name": target["name"], "match_method": "exact_normalized"}, locality.confidence,
                village_id=target["village_id"], review=locality.confidence < .85)
        elif len(matches) != 1 or matches[0]["village_id"] != finding_village_id:
            await add(
                "investigate_village_conflict",
                {
                    "original_value": finding_village_name,
                    "proposed_value": locality.value,
                    "requires_investigation": True,
                    "candidate_villages": [
                        {"village_id": int(v["village_id"]), "name": str(v["name"])}
                        for v in matches
                    ],
                },
                locality.confidence,
                review=True,
            )

    if any(getattr(output, field).action == "remove" for field in ("station_name", "booth_name", "locality_name")) or (
        not proposals and evidence["needs_review"]):
        await add("investigate_village_conflict", {"original_value": finding_station_name,
            "requires_investigation": True, "issue": "Uncertain interpretation or proposed removal"}, review=True)
    return proposals


async def draft_v2_ai_proposals(
    session,
    *,
    job_id,
    finding: Mapping[str, Any],
    output: V2IdentityResult,
    created_by: int,
    provider: str,
    model: str,
    village_catalog=None,
    prompt_version: str = V2_PROMPT_VERSION,
):
    """Validate a V2IdentityResult against live DB rows and AC-scoped village catalogue."""
    ps_id, ac_no, finding_station_name, finding_village_id, finding_village_name = _finding_station_fields(finding)
    if int(output.ps_id) != ps_id:
        return []

    live = await rows(
        session,
        "SELECT ps_id, ac_no, name, village_id FROM public.polling_stations WHERE ps_id=:pid AND ac_no=:ac",
        pid=ps_id,
        ac=ac_no,
    )
    if not live or live[0]["name"] != finding_station_name or live[0]["village_id"] != finding_village_id:
        return []

    finding_booths = list(finding.get("booths") or [])
    live_booth_rows = (
        await rows(
            session,
            """
            SELECT booth_id, ps_id, ac_no, booth_no, booth_name, village_id
            FROM public.election_booths
            WHERE ps_id = :pid AND ac_no = :ac
            ORDER BY election_id DESC, booth_id
            """,
            pid=ps_id,
            ac=ac_no,
        )
        if (output.booths or finding_booths)
        else []
    )
    live_booths_by_id = {int(b["booth_id"]): normalize_row_mapping(b) for b in live_booth_rows}

    if village_catalog is not None:
        catalog_by_id = build_ac_village_catalog(village_catalog, ac_no=ac_no)
    else:
        raw_catalog = await rows(
            session,
            "SELECT village_id, ac_no, name, locality_type FROM public.villages WHERE ac_no=:ac ORDER BY village_id",
            ac=ac_no,
        )
        catalog_by_id = build_ac_village_catalog(raw_catalog, ac_no=ac_no)

    conf = float(output.confidence)
    base_evidence = normalize_for_jsonb(
        {
            "original_raw_value": finding_station_name,
            "script_repair": finding.get("script_repair"),
            "prompt_version": prompt_version,
            "provider": provider,
            "model": model,
            "ai": output.model_dump(),
            "needs_review": conf < 0.75,
            "validation": {"station_ac_identity": True, "source_consistent": True, "contract": "v2"},
        }
    )
    proposals: list[dict[str, Any]] = []

    async def add(
        kind: str,
        preview: dict[str, Any],
        confidence: float = 0.0,
        *,
        booth_id: int | None = None,
        village_id: int | None = None,
        review: bool = False,
        reason: str = "Polling Identity V2 AI decision.",
        extra_evidence: dict[str, Any] | None = None,
    ) -> None:
        prop_evidence = normalize_for_jsonb(
            {
                **base_evidence,
                **(extra_evidence or {}),
                "needs_review": bool(base_evidence["needs_review"] or review),
            }
        )
        prop = await insert_draft_proposal(
            session,
            job_id=job_id,
            ac_no=ac_no,
            kind=kind,
            created_by=created_by,
            confidence=confidence,
            source="ai",
            evidence=prop_evidence,
            preview=preview,
            reason=reason,
            ps_id=ps_id,
            booth_id=booth_id,
            village_id=village_id,
        )
        if prop:
            proposals.append(prop)

    # 1. Village matching and catalogue validation
    matched_vid = int(output.matched_village_id) if output.matched_village_id is not None else None
    proposed_locality = (output.locality_name or "").strip() or None
    booth_vids = sorted({int(b["village_id"]) for b in live_booths_by_id.values() if b.get("village_id") is not None})
    catalog_name_matches = match_catalog_villages_by_name(proposed_locality, catalog=catalog_by_id, ac_no=ac_no)
    vr = finding.get("village_resolution")
    vr_conflict = isinstance(vr, dict) and bool(vr.get("conflict"))
    village_conflict = False
    conflict_reasons: list[str] = []

    if matched_vid is not None:
        target = validate_village_id_in_catalog(matched_vid, ac_no=ac_no, catalog=catalog_by_id)
        if target is None:
            village_conflict = True
            await add(
                "investigate_village_conflict",
                {
                    "original_value": finding_village_name,
                    "proposed_value": proposed_locality or f"village_id:{matched_vid}",
                    "invalid_matched_village_id": matched_vid,
                    "requires_investigation": True,
                    "conflict": True,
                    "issue": "AI selected village_id not found in supplied AC village catalogue",
                    "candidate_villages": [
                        {"village_id": int(v["village_id"]), "name": str(v["name"])}
                        for v in catalog_name_matches
                    ],
                },
                min(conf, 0.55),
                village_id=None,
                review=True,
                reason=f"AI selected village_id={matched_vid} is not in AC {ac_no} catalogue; investigation required.",
            )
        else:
            if proposed_locality and not (
                match_key(proposed_locality) == match_key(target["name"])
                or keys_align(proposed_locality, target["name"])
            ):
                conflict_reasons.append("locality_name_mismatch_with_matched_village")
            if len(catalog_name_matches) > 1:
                conflict_reasons.append("ambiguous_catalog_name_matches")
            if any(bvid != matched_vid for bvid in booth_vids):
                conflict_reasons.append("conflicting_booth_villages")
            if finding_village_id is not None and int(finding_village_id) != matched_vid:
                conflict_reasons.append("conflicts_with_existing_station_village")
            if vr_conflict:
                conflict_reasons.append("village_resolution_conflict")

            if conflict_reasons:
                village_conflict = True
                safe_existing_vid = (
                    int(finding_village_id)
                    if validate_village_id_in_catalog(finding_village_id, ac_no=ac_no, catalog=catalog_by_id)
                    else None
                )
                await add(
                    "investigate_village_conflict",
                    {
                        "original_value": finding_village_name,
                        "proposed_value": proposed_locality or target["name"],
                        "before_village_id": finding_village_id,
                        "after_village_id": matched_vid,
                        "requires_investigation": True,
                        "conflict": True,
                        "issue": ", ".join(conflict_reasons),
                        "candidate_villages": [
                            {"village_id": int(target["village_id"]), "name": str(target["name"])}
                        ],
                    },
                    min(conf, 0.55),
                    village_id=safe_existing_vid,
                    review=True,
                    reason=f"Ambiguous or conflicting village association ({', '.join(conflict_reasons)}).",
                )
            else:
                if finding_village_id is None:
                    await add(
                        "link_station_locality",
                        {
                            "before_village_id": None,
                            "after_village_id": matched_vid,
                            "village_name": target["name"],
                            "match_method": "ai_catalog_match",
                            **({"locality_name": proposed_locality} if proposed_locality else {}),
                        },
                        conf,
                        village_id=matched_vid,
                        review=conf < 0.85,
                        reason=f"Link station to AC-verified village {target['name']} ({matched_vid}).",
                    )
                if output.locality_type != "unknown":
                    cur_lt = target.get("locality_type")
                    if cur_lt is None and finding_village_id == matched_vid:
                        cur_lt = finding.get("locality_type")
                    if cur_lt is None:
                        vrow = await rows(
                            session,
                            "SELECT locality_type FROM public.villages WHERE village_id=:vid AND ac_no=:ac",
                            vid=matched_vid,
                            ac=ac_no,
                        )
                        cur_lt = vrow[0]["locality_type"] if vrow else None
                    if cur_lt is not None and str(cur_lt) != output.locality_type:
                        await add(
                            "set_locality_type",
                            {
                                "before_locality_type": str(cur_lt),
                                "after_locality_type": output.locality_type,
                                "village_name": target["name"],
                            },
                            conf,
                            village_id=matched_vid,
                            review=(str(cur_lt) != "unknown" or conf < 0.75),
                            reason=f"Classify locality {target['name']} as {output.locality_type}.",
                        )
    else:
        if len(booth_vids) > 1 or (
            finding_village_id is not None and any(bvid != int(finding_village_id) for bvid in booth_vids)
        ):
            village_conflict = True
            await add(
                "investigate_village_conflict",
                {
                    "original_value": finding_village_name or finding_station_name,
                    "proposed_value": proposed_locality,
                    "booth_village_ids": booth_vids,
                    "requires_investigation": True,
                    "conflict": True,
                    "issue": "Conflicting booth village associations",
                },
                min(conf, 0.55),
                review=True,
                reason="Booths on this station belong to conflicting villages; investigation required.",
            )
        elif proposed_locality and finding_village_id is None and (
            catalog_name_matches or output.locality_type in ("village", "unknown")
        ):
            village_conflict = True
            await add(
                "investigate_village_conflict",
                {
                    "original_value": finding_village_name,
                    "proposed_value": proposed_locality,
                    "requires_investigation": True,
                    "issue": "Locality detected without unique AC catalogue match",
                    "candidate_villages": [
                        {"village_id": int(v["village_id"]), "name": str(v["name"])}
                        for v in catalog_name_matches
                    ],
                },
                min(conf, 0.55),
                review=True,
                reason=f"Locality {proposed_locality!r} could not be uniquely linked; investigation required.",
            )
        elif proposed_locality and finding_village_id is not None and finding_village_name:
            if not (
                match_key(proposed_locality) == match_key(finding_village_name)
                or keys_align(proposed_locality, finding_village_name)
            ):
                village_conflict = True
                await add(
                    "investigate_village_conflict",
                    {
                        "original_value": finding_village_name,
                        "proposed_value": proposed_locality,
                        "before_village_id": finding_village_id,
                        "requires_investigation": True,
                        "conflict": True,
                        "issue": "Extracted locality conflicts with currently linked village",
                        "candidate_villages": [
                            {"village_id": int(v["village_id"]), "name": str(v["name"])}
                            for v in catalog_name_matches
                        ],
                    },
                    min(conf, 0.55),
                    village_id=finding_village_id if validate_village_id_in_catalog(finding_village_id, ac_no=ac_no, catalog=catalog_by_id) else None,
                    review=True,
                    reason="Extracted locality conflicts with linked village; investigation required.",
                )

    # 2. Station name proposal (never merge stations by name; village-aware duplicate check)
    effective_vr = (
        {"conflict": True, "conflict_detail": {"reason": "v2_village_conflict"}}
        if village_conflict
        else vr
    )
    proposed_station = (output.station_name or "").strip()
    if proposed_station and proposed_station != finding_station_name:
        dup = await evaluate_station_name_duplicate(
            session,
            ac_no=ac_no,
            ps_id=ps_id,
            proposed_name=proposed_station,
            village_resolution=effective_vr if isinstance(effective_vr, dict) else None,
        )
        station_conf = min(conf, 0.55) if dup.needs_investigation else conf
        await add(
            "normalize_station_name",
            {
                "before_station_name": finding_station_name,
                "after_station_name": proposed_station,
                "decoded_unicode": (finding.get("script_repair") or {}).get("decoded_unicode"),
                "conflict": dup.has_blocking_conflict,
                "collision_ps_id": dup.primary_collision_ps_id,
                "requires_investigation": dup.needs_investigation,
                "duplicate_status": dup.status,
            },
            station_conf,
            review=dup.needs_investigation or conf < 0.75,
            reason=dup.blocking_message or "Polling Identity V2 station name normalization.",
            extra_evidence={"duplicate_evaluation": dup.as_evidence()},
        )

    # 3. Per-booth proposals (preserve booth_id, booth_no, and multi-booth independence)
    finding_booths_by_id = {int(b["booth_id"]): b for b in finding_booths if b.get("booth_id") is not None}
    seen_booth_ids: set[int] = set()
    duplicate_booth_ids: list[int] = []
    unknown_booth_ids: list[int] = []
    valid_booths: list[tuple[int, str | None]] = []

    for b_out in output.booths:
        bid = int(b_out.booth_id)
        if bid in seen_booth_ids:
            duplicate_booth_ids.append(bid)
            continue
        seen_booth_ids.add(bid)
        if bid not in live_booths_by_id:
            unknown_booth_ids.append(bid)
            continue
        if finding_booths_by_id and bid not in finding_booths_by_id:
            unknown_booth_ids.append(bid)
            continue
        valid_booths.append((bid, b_out.booth_name))

    expected_booth_ids = set(finding_booths_by_id) if finding_booths_by_id else set(live_booths_by_id)
    missing_booth_ids = sorted(expected_booth_ids - seen_booth_ids)
    if duplicate_booth_ids or unknown_booth_ids or missing_booth_ids:
        await add(
            "investigate_village_conflict",
            {
                "original_value": finding_station_name,
                "proposed_value": "booth_correlation_mismatch",
                "requires_investigation": True,
                "issue": "AI booth_id list does not match station booths",
                "duplicate_booth_ids": duplicate_booth_ids,
                "unknown_booth_ids": unknown_booth_ids,
                "missing_booth_ids": missing_booth_ids,
            },
            min(conf, 0.55),
            review=True,
            reason="AI booth correlation mismatch; manual investigation required.",
        )

    for bid, raw_booth_name in valid_booths:
        live_booth = live_booths_by_id[bid]
        if finding_booths_by_id:
            fb = finding_booths_by_id[bid]
            expected_bn = fb["booth_name"] if "booth_name" in fb else fb.get("original_name")
            if live_booth.get("booth_name") != expected_bn:
                continue
        proposed_bn = (raw_booth_name or "").strip()
        if not proposed_bn:
            continue
        current_bn = (live_booth.get("booth_name") or "").strip()
        if proposed_bn == current_bn:
            continue
        booth_no_str = str(live_booth.get("booth_no") or "").strip()
        copied_identifier = bool(booth_no_str and proposed_bn == booth_no_str)
        await add(
            "set_booth_name",
            {
                "before_booth_name": live_booth.get("booth_name"),
                "after_booth_name": proposed_bn,
                "booth_no": live_booth.get("booth_no"),
            },
            conf,
            booth_id=bid,
            review=copied_identifier or conf < 0.75,
            reason=(
                f"Proposed room label {proposed_bn!r} matches official ECI booth_no {booth_no_str!r}; review required."
                if copied_identifier
                else f"Polling Identity V2 booth room label for booth_no={booth_no_str or bid}."
            ),
        )

    if not proposals and (base_evidence["needs_review"] or conf < 0.75):
        await add(
            "investigate_village_conflict",
            {
                "original_value": finding_station_name,
                "requires_investigation": True,
                "issue": "Low confidence or unresolved V2 interpretation",
            },
            conf,
            review=True,
            reason="Low confidence V2 interpretation; manual investigation required.",
        )

    return proposals
