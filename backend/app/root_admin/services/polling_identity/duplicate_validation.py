"""Village-aware duplicate validation for polling station identity corrections.

Never treats ``station_name`` as globally unique within an AC:
- Identical normalized names across different verified villages are allowed.
- Identical normalized names within the same village are flagged as potential
  duplicates requiring investigation (never auto-rejected or merged).
- Missing or ambiguous village associations are flagged for manual investigation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .common import rows
from .json_normalize import normalize_for_jsonb
from .text_keys import match_key, normalize_token


def _v2_proposal_review_map(
    *, ac_no: int, proposals: list[dict[str, Any]],
    stations: list[dict[str, Any]], booths: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Review active V2 names together; a shared name never means shared identity."""
    by_ps = {int(s["ps_id"]): s for s in stations}
    booth_by_ps: dict[int, list[dict[str, Any]]] = {}
    for booth in booths:
        if booth.get("ps_id") is not None:
            booth_by_ps.setdefault(int(booth["ps_id"]), []).append(booth)

    def verified_village(ps_id: int) -> int | None:
        station = by_ps.get(ps_id)
        if not station or station.get("village_id") is None:
            return None
        vid = int(station["village_id"])
        if station.get("village_ac_no") is None or int(station["village_ac_no"]) != ac_no:
            return None
        if any(b.get("village_id") is not None and int(b["village_id"]) != vid
               for b in booth_by_ps.get(ps_id, [])):
            return None
        return vid

    verified_by_ps = {ps_id: verified_village(ps_id) for ps_id in by_ps}
    current_by_key: dict[tuple[int, str], set[int]] = {}
    for ps_id, station in by_ps.items():
        vid = verified_by_ps[ps_id]
        if vid is not None:
            key = match_key(station.get("name"))
            if key:
                current_by_key.setdefault((vid, key), set()).add(ps_id)

    grouped: dict[tuple[int, str], list[dict[str, Any]]] = {}
    prepared = []
    for prop in proposals:
        if prop.get("kind") != "normalize_station_name":
            continue
        ev = prop.get("evidence") or {}
        validation = ev.get("validation") if isinstance(ev, dict) else None
        contract = prop.get("contract") or (
            validation.get("contract") if isinstance(validation, dict) else None
        )
        if contract != "v2":
            continue
        preview = prop.get("preview") or {}
        name = preview.get("after_station_name")
        if not isinstance(name, str) or not name.strip() or prop.get("ps_id") is None:
            continue
        pid = int(prop["ps_id"])
        vid = verified_by_ps.get(pid)
        key = match_key(name)
        acknowledged = bool(
            prop.get("collision_acknowledged")
            or (isinstance(ev, dict) and ev.get("collision_acknowledged"))
        )
        prepared.append((prop, pid, vid, key, acknowledged))
        if vid is not None and key:
            grouped.setdefault((vid, key), []).append(prop)

    result: dict[str, dict[str, Any]] = {}
    for prop, ps_id, vid, key, acknowledged in prepared:
        proposal_id = str(prop["proposal_id"])
        if vid is None:
            result[proposal_id] = {"status": "village_unresolved", "village_id": None,
                                   "normalized_name": key, "peer_ps_ids": [],
                                   "peer_proposal_ids": [], "current_ps_ids": []}
            continue
        if acknowledged:
            continue
        peers = [peer for peer in grouped.get((vid, key), [])
                 if int(peer["ps_id"]) != ps_id]
        current_ids = sorted(current_by_key.get((vid, key), set()) - {ps_id})
        if not peers and not current_ids:
            continue
        peer_ps_ids = sorted({int(peer["ps_id"]) for peer in peers})
        result[proposal_id] = {
            "status": "same_village_proposal_collision" if peers else "same_village_current_name_collision",
            "village_id": vid, "normalized_name": key,
            "peer_ps_ids": peer_ps_ids,
            "peer_proposal_ids": sorted(str(peer["proposal_id"]) for peer in peers),
            "current_ps_ids": current_ids,
        }
    return result


async def load_v2_proposal_review(
    session, *, ac_no: int, target: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Read active V2 proposals and current source identity in one AC/village scope."""
    scope = ""
    params: dict[str, Any] = {"ac": int(ac_no)}
    if target is not None:
        ps_id = target.get("ps_id")
        if ps_id is None:
            return {}
        target_rows = await rows(session,
            "SELECT ps.ps_id,ps.village_id,v.ac_no AS village_ac_no "
            "FROM public.polling_stations ps LEFT JOIN public.villages v ON v.village_id=ps.village_id "
            "WHERE ps.ac_no=:ac AND ps.ps_id=:pid", ac=ac_no, pid=int(ps_id))
        if not target_rows or target_rows[0]["village_id"] is None:
            return {str(target["proposal_id"]): {"status": "village_unresolved",
                    "village_id": None, "normalized_name": match_key((target.get("preview") or {}).get("after_station_name")),
                    "peer_ps_ids": [], "peer_proposal_ids": [], "current_ps_ids": []}}
        params["vid"] = int(target_rows[0]["village_id"])
        scope = " AND ps.village_id=:vid"
    stations = await rows(session,
        "SELECT ps.ps_id,ps.name,ps.village_id,v.ac_no AS village_ac_no "
        "FROM public.polling_stations ps LEFT JOIN public.villages v ON v.village_id=ps.village_id "
        "WHERE ps.ac_no=:ac" + scope, **params)
    proposals = await rows(session,
        "SELECT p.proposal_id,p.ps_id,p.kind,p.preview, "
        "p.evidence->'validation'->>'contract' AS contract, "
        "(p.evidence->'collision_acknowledged' = 'true'::jsonb) AS collision_acknowledged "
        "FROM public.polling_identity_proposals p "
        "LEFT JOIN public.polling_stations ps ON ps.ps_id=p.ps_id AND ps.ac_no=p.ac_no "
        "WHERE p.ac_no=:ac AND p.kind='normalize_station_name' "
        "AND p.status IN ('draft','approved')" + scope, **params)
    booth_scope = (" AND ps_id IN (SELECT ps_id FROM public.polling_stations "
                   "WHERE ac_no=:ac AND village_id=:vid)" if scope else "")
    booths = await rows(session,
        "SELECT ps_id,booth_id,booth_no,village_id FROM public.election_booths "
        "WHERE ac_no=:ac AND ps_id IS NOT NULL" + booth_scope, **params)
    result = _v2_proposal_review_map(ac_no=int(ac_no), proposals=[dict(p) for p in proposals],
                                     stations=[dict(s) for s in stations], booths=[dict(b) for b in booths])
    if target is not None:
        target_id = str(target["proposal_id"])
        return {target_id: result[target_id]} if target_id in result else {}
    return result


def station_name_keys(name: str | None) -> tuple[str, str, str]:
    """Return (casefolded_raw, normalized_token, transliterated_match_key)."""
    raw = (name or "").strip()
    return raw.casefold(), normalize_token(raw), match_key(raw)


def names_match(left: str | None, right: str | None) -> bool:
    """True when two station names match under raw, normalized, or script-aware keys."""
    l_raw, l_norm, l_key = station_name_keys(left)
    r_raw, r_norm, r_key = station_name_keys(right)
    if not l_raw or not r_raw:
        return False
    return (
        l_raw == r_raw
        or (bool(l_norm) and l_norm == r_norm)
        or (bool(l_key) and l_key == r_key)
    )


def is_ac_name_unique_violation(exc: BaseException) -> bool:
    """True when PostgreSQL raises UniqueViolation on uq_polling_station_ac_name."""
    orig = getattr(exc, "orig", None)
    pgcode = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if pgcode and str(pgcode) != "23505":
        return False
    msg = f"{exc} {orig or ''}".lower()
    return "uq_polling_station_ac_name" in msg or (
        pgcode == "23505" and "polling_stations" in msg
    )


def is_investigation_conflict_detail(detail: str | None) -> bool:
    """True when an apply conflict requires investigation rather than rejection."""
    low = (detail or "").lower()
    return any(
        marker in low
        for marker in (
            "manual investigation required",
            "requires manual investigation",
            "potential duplicate",
            "uq_polling_station_ac_name",
            "village association is missing",
            "village association is ambiguous",
            "same_village_proposal_collision",
            "same_village_current_name_collision",
            "village_unresolved",
        )
    )


def _assess_station_village(
    *,
    ac_no: int,
    station: dict[str, Any],
    booths: list[dict[str, Any]],
    village_resolution: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    vid_raw = station.get("village_id")
    vid = int(vid_raw) if vid_raw is not None else None
    v_ac_raw = station.get("village_ac_no")
    v_ac = int(v_ac_raw) if v_ac_raw is not None else None
    booth_vids = sorted({int(b["village_id"]) for b in booths if b.get("village_id") is not None})
    booth_acs = sorted({int(b["ac_no"]) for b in booths if b.get("ac_no") is not None})
    election_ids = sorted({int(b["election_id"]) for b in booths if b.get("election_id") is not None})
    booth_nos = [str(b["booth_no"]) for b in booths if b.get("booth_no") is not None][:20]
    vr_conflict = bool(isinstance(village_resolution, dict) and village_resolution.get("conflict"))
    vr_best_vid = (
        (village_resolution.get("best") or {}).get("village_id")
        if isinstance(village_resolution, dict) and isinstance(village_resolution.get("best"), dict)
        else None
    )

    reason: str | None = None
    if vid is None:
        status = "missing"
        reason = "station_village_id_missing"
    elif v_ac is not None and v_ac != int(ac_no):
        status = "ambiguous"
        reason = "station_village_ac_mismatch"
    elif any(bac != int(ac_no) for bac in booth_acs):
        status = "ambiguous"
        reason = "conflicting_booth_ac"
    elif len(booth_vids) > 1 or any(bvid != vid for bvid in booth_vids):
        status = "ambiguous"
        reason = "conflicting_booth_villages"
    elif vr_conflict or (vr_best_vid is not None and int(vr_best_vid) != vid):
        status = "ambiguous"
        reason = "village_resolution_conflict"
    else:
        status = "verified"

    info = {
        "ps_id": int(station["ps_id"]),
        "name": station.get("name"),
        "normalized_name": match_key(station.get("name")),
        "village_id": vid,
        "village_name": station.get("village_name"),
        "village_status": status,
        "village_status_reason": reason,
        "has_location": bool(station.get("has_location")),
        "booth_count": len(booths),
        "booth_village_ids": booth_vids,
        "election_ids": election_ids,
        "booth_nos": booth_nos,
    }
    return status, info


@dataclass(frozen=True)
class DuplicateEvaluation:
    ac_no: int
    ps_id: int
    proposed_name: str
    normalized_name: str
    status: str
    has_blocking_conflict: bool
    needs_investigation: bool
    primary_collision_ps_id: int | None
    blocking_message: str | None
    target: dict[str, Any] = field(default_factory=dict)
    blocking_matches: list[dict[str, Any]] = field(default_factory=list)
    other_village_matches: list[dict[str, Any]] = field(default_factory=list)

    def as_evidence(self) -> dict[str, Any]:
        return normalize_for_jsonb(
            {
                "ac_no": self.ac_no,
                "ps_id": self.ps_id,
                "proposed_name": self.proposed_name,
                "normalized_name": self.normalized_name,
                "status": self.status,
                "has_blocking_conflict": self.has_blocking_conflict,
                "needs_investigation": self.needs_investigation,
                "primary_collision_ps_id": self.primary_collision_ps_id,
                "target": self.target,
                "blocking_matches": self.blocking_matches,
                "other_village_matches": self.other_village_matches,
            }
        )


async def evaluate_station_name_duplicate(
    session,
    *,
    ac_no: int,
    ps_id: int,
    proposed_name: str,
    village_resolution: dict[str, Any] | None = None,
    prefetched_stations: list[dict[str, Any]] | None = None,
    prefetched_booths_by_ps: dict[int, list[dict[str, Any]]] | None = None,
) -> DuplicateEvaluation:
    """Evaluate potential duplicates for a proposed station name within an AC."""
    cleaned = (proposed_name or "").strip()
    norm_proposed = match_key(cleaned)

    if prefetched_stations is not None:
        station_rows = prefetched_stations
    else:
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

    target_row: dict[str, Any] | None = None
    candidates: list[dict[str, Any]] = []
    for raw_row in station_rows:
        row = dict(raw_row)
        if int(row["ps_id"]) == int(ps_id):
            target_row = row
        elif names_match(cleaned, row.get("name")):
            candidates.append(row)

    if target_row is None:
        return DuplicateEvaluation(
            ac_no=int(ac_no),
            ps_id=int(ps_id),
            proposed_name=cleaned,
            normalized_name=norm_proposed,
            status="station_not_found",
            has_blocking_conflict=True,
            needs_investigation=True,
            primary_collision_ps_id=None,
            blocking_message=f"Station {ps_id} not found on AC {ac_no}; manual investigation required.",
        )

    if prefetched_booths_by_ps is not None:
        booths_by_ps = prefetched_booths_by_ps
    else:
        relevant_pids = [int(target_row["ps_id"])] + [int(c["ps_id"]) for c in candidates]
        booth_rows = await rows(
            session,
            """
            SELECT ps_id, booth_id, election_id, booth_no, booth_name, village_id
            FROM public.election_booths
            WHERE ac_no = :ac AND ps_id = ANY(:pids)
            ORDER BY ps_id, election_id DESC, booth_id
            """,
            ac=int(ac_no),
            pids=relevant_pids,
        )
        booths_by_ps = {}
        for b in booth_rows:
            bd = dict(b)
            booths_by_ps.setdefault(int(bd["ps_id"]), []).append(bd)

    target_status, target_info = _assess_station_village(
        ac_no=int(ac_no),
        station=target_row,
        booths=booths_by_ps.get(int(ps_id), []),
        village_resolution=village_resolution,
    )
    target_elections = set(target_info["election_ids"])

    blocking_matches: list[dict[str, Any]] = []
    other_village_matches: list[dict[str, Any]] = []

    for cand in candidates:
        cid = int(cand["ps_id"])
        cand_status, cand_info = _assess_station_village(
            ac_no=int(ac_no),
            station=cand,
            booths=booths_by_ps.get(cid, []),
            village_resolution=None,
        )
        cand_elections = set(cand_info["election_ids"])
        overlapping_elections = sorted(target_elections & cand_elections)
        exact_raw_match = (cand.get("name") or "").strip().casefold() == cleaned.casefold()

        if target_status == "verified" and cand_status == "verified":
            if int(target_info["village_id"]) != int(cand_info["village_id"]):
                classification = "different_verified_village"
                other_village_matches.append(
                    {
                        **cand_info,
                        "classification": classification,
                        "exact_raw_match": exact_raw_match,
                        "overlapping_elections": overlapping_elections,
                    }
                )
                continue
            classification = "same_village_potential_duplicate"
        elif target_status == "missing" or cand_status == "missing":
            classification = "missing_village_association"
        else:
            classification = "ambiguous_village_association"

        blocking_matches.append(
            {
                **cand_info,
                "classification": classification,
                "exact_raw_match": exact_raw_match,
                "overlapping_elections": overlapping_elections,
            }
        )

    classifications = {m["classification"] for m in blocking_matches}
    if "same_village_potential_duplicate" in classifications:
        status = "same_village_potential_duplicate"
    elif "ambiguous_village_association" in classifications:
        status = "ambiguous_village_association"
    elif "missing_village_association" in classifications:
        status = "missing_village_association"
    elif target_status == "ambiguous":
        status = "ambiguous_village_association"
    elif other_village_matches:
        status = "different_verified_village"
    else:
        status = "unique"

    has_blocking = bool(blocking_matches)
    needs_investigation = has_blocking or target_status == "ambiguous"
    primary_id = int(blocking_matches[0]["ps_id"]) if blocking_matches else None

    blocking_message: str | None = None
    if needs_investigation:
        if status == "same_village_potential_duplicate":
            vname = target_info.get("village_name") or f"village_id={target_info.get('village_id')}"
            blocking_message = (
                f"Potential duplicate in same village ({vname}): {cleaned!r} matches "
                f"ps_id={primary_id} on AC {ac_no}; manual investigation required."
            )
        elif status == "missing_village_association":
            blocking_message = (
                f"Station name {cleaned!r} matches ps_id={primary_id} on AC {ac_no} "
                f"and village association is missing; manual investigation required."
            )
        elif primary_id is not None:
            blocking_message = (
                f"Station name {cleaned!r} matches ps_id={primary_id} on AC {ac_no} "
                f"with ambiguous village association; manual investigation required."
            )
        else:
            blocking_message = (
                f"Village association for ps_id={ps_id} on AC {ac_no} is ambiguous; "
                f"manual investigation required."
            )

    return DuplicateEvaluation(
        ac_no=int(ac_no),
        ps_id=int(ps_id),
        proposed_name=cleaned,
        normalized_name=norm_proposed,
        status=status,
        has_blocking_conflict=has_blocking,
        needs_investigation=needs_investigation,
        primary_collision_ps_id=primary_id,
        blocking_message=blocking_message,
        target=target_info,
        blocking_matches=blocking_matches,
        other_village_matches=other_village_matches,
    )
