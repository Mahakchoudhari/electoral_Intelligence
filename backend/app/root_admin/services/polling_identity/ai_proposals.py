"""Translate validated AI decisions into existing human-reviewed proposal types."""
from __future__ import annotations

from .ai_contract import PROMPT_VERSION
from .common import rows
from .corrections import insert_draft_proposal
from .duplicate_validation import evaluate_station_name_duplicate
from .text_keys import match_key


async def draft_ai_proposals(session, *, job_id, finding, output, created_by, provider, model, village_catalog=None):
    ps_id, ac_no = finding["ps_id"], finding["ac_no"]
    # Recheck immutable identity after external processing; never trust returned IDs.
    live = await rows(session, "SELECT name,village_id FROM public.polling_stations WHERE ps_id=:pid AND ac_no=:ac", pid=ps_id, ac=ac_no)
    if not live or live[0]["name"] != finding["station_name"] or live[0]["village_id"] != finding.get("village_id"):
        return []
    evidence = {
        "original_raw_value": finding["station_name"], "script_repair": finding.get("script_repair"),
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
        await add("unresolved_encoding", {"original_value": finding["station_name"], "requires_investigation": True}, review=True)
        return proposals

    station = output.station_name
    if station.action == "set" and station.value.strip() != finding["station_name"]:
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
                "before_station_name": finding["station_name"],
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
        catalog = village_catalog if village_catalog is not None else await rows(session, "SELECT village_id,name FROM public.villages WHERE ac_no=:ac ORDER BY village_id", ac=ac_no)
        matches = [v for v in catalog if match_key(v["name"]) == match_key(locality.value)]
        if len(matches) == 1 and finding.get("village_id") is None:
            target = matches[0]
            await add("link_station_locality", {"before_village_id": None, "after_village_id": target["village_id"],
                "village_name": target["name"], "match_method": "exact_normalized"}, locality.confidence,
                village_id=target["village_id"], review=locality.confidence < .85)
        elif len(matches) != 1 or matches[0]["village_id"] != finding.get("village_id"):
            await add(
                "investigate_village_conflict",
                {
                    "original_value": finding.get("village_name"),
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
        await add("investigate_village_conflict", {"original_value": finding["station_name"],
            "requires_investigation": True, "issue": "Uncertain interpretation or proposed removal"}, review=True)
    return proposals
