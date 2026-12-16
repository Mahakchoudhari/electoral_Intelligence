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
            "potential duplicate",
            "uq_polling_station_ac_name",
            "village association is missing",
            "village association is ambiguous",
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
