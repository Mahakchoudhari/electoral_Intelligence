"""Find source-record peers that can help one V2 call interpret a station.

Hints never establish a shared physical site or change a booth relationship.
All rows come from the same AC; a generic building type alone is insufficient.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Mapping, Sequence

from .text_keys import match_key

_ROOM = re.compile(
    r"\b(?:ROOM\s*(?:NO\.?\s*)?|R\s*(?:NO?\.?\s*)?|"
    r"KAMRA\s*(?:NO\.?\s*)?|KAKSH\s*(?:NO\.?\s*)?|"
    r"D0U0\s*)\d+\b|(?:कमरा|कक्ष)\s*[०-९0-9]+",
    re.IGNORECASE,
)


def _site_key(name: str | None) -> str:
    return match_key(_ROOM.sub(" ", name or ""))


def build_source_peer_hints(
    stations: Sequence[Mapping[str, Any]],
    booths: Sequence[Mapping[str, Any]] = (),
) -> dict[int, list[dict[str, Any]]]:
    """Return exact source-stem peers, partitioned by existing village when known.

    This is an evidence hint, not deduplication. Missing-village rows only match
    other missing-village rows with a specific (at least three-token) stem.
    """
    booth_by_ps: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for booth in booths:
        ps_id = booth.get("ps_id")
        if ps_id is not None:
            booth_by_ps[int(ps_id)].append({
                "booth_id": int(booth["booth_id"]),
                "eci_booth_number": booth.get("booth_no"),
                "original_name": booth.get("booth_name"),
            })

    groups: dict[tuple[int | None, str], list[Mapping[str, Any]]] = defaultdict(list)
    for station in stations:
        stem = _site_key(station.get("name"))
        if len(stem.split()) < 3:
            continue
        village = station.get("village_id")
        groups[(int(village) if village is not None else None, stem)].append(station)

    hints: dict[int, list[dict[str, Any]]] = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        for station in group:
            own_id = int(station["ps_id"])
            hints[own_id] = [
                {"ps_id": int(peer["ps_id"]),
                 "original_name": peer.get("name"),
                 "existing_village_id": peer.get("village_id"),
                 "booths": booth_by_ps.get(int(peer["ps_id"]), [])}
                for peer in group if int(peer["ps_id"]) != own_id
            ]
    return hints
