"""AC-scoped scan for compound polling station names needing identity repair."""
from __future__ import annotations

import re
from typing import Any

from .common import rows
from .parser import normalize_token, parse_compound_name

_ROOM_HINT = re.compile(r"\b(?:ROOM|KAMRA)\b", re.I)


async def scan_ac(session, *, ac_no: int) -> list[dict[str, Any]]:
    """
    Return candidate rows where polling_stations.name looks compound
    (room tokens and/or village suffix present).
    """
    stations = await rows(
        session,
        """
        SELECT
            ps.ps_id,
            ps.ac_no,
            ps.name AS station_name,
            ps.village_id,
            v.name AS village_name,
            v.locality_type,
            (
                SELECT eb.booth_id
                FROM public.election_booths eb
                WHERE eb.ps_id = ps.ps_id
                ORDER BY eb.election_id DESC, eb.booth_id
                LIMIT 1
            ) AS sample_booth_id,
            (
                SELECT eb.booth_no
                FROM public.election_booths eb
                WHERE eb.ps_id = ps.ps_id
                ORDER BY eb.election_id DESC, eb.booth_id
                LIMIT 1
            ) AS sample_booth_no,
            (
                SELECT eb.booth_name
                FROM public.election_booths eb
                WHERE eb.ps_id = ps.ps_id
                ORDER BY eb.election_id DESC, eb.booth_id
                LIMIT 1
            ) AS sample_booth_name
        FROM public.polling_stations ps
        LEFT JOIN public.villages v ON v.village_id = ps.village_id
        WHERE ps.ac_no = :ac
        ORDER BY ps.ps_id
        """,
        ac=ac_no,
    )

    findings: list[dict[str, Any]] = []
    for row in stations:
        name = (row["station_name"] or "").strip()
        village_name = row["village_name"]
        has_room = bool(_ROOM_HINT.search(name))
        village_in_name = False
        if village_name:
            village_in_name = normalize_token(name).endswith(
                " " + normalize_token(village_name)
            ) or normalize_token(name) == normalize_token(village_name)

        # Skip clean names: no room token, name doesn't end with village, booth_name already set
        if not has_room and not village_in_name:
            continue
        if (
            not has_room
            and village_in_name
            and row.get("sample_booth_name")
            and normalize_token(name) != normalize_token(village_name)
        ):
            # Already partially cleaned except village suffix — still a candidate
            pass

        parsed = parse_compound_name(station_name=name, village_name=village_name)
        findings.append(
            {
                "ps_id": int(row["ps_id"]),
                "ac_no": int(row["ac_no"]),
                "station_name": name,
                "village_id": int(row["village_id"]) if row["village_id"] is not None else None,
                "village_name": village_name,
                "locality_type": row["locality_type"],
                "sample_booth_id": int(row["sample_booth_id"])
                if row["sample_booth_id"] is not None
                else None,
                "sample_booth_no": row["sample_booth_no"],
                "sample_booth_name": row["sample_booth_name"],
                "has_room_token": has_room,
                "village_in_name": village_in_name,
                "parse": {
                    "station_name": parsed.station_name,
                    "booth_name": parsed.booth_name,
                    "locality_name": parsed.locality_name,
                    "locality_type": parsed.locality_type,
                    "confidence": parsed.confidence,
                    "ambiguous": parsed.ambiguous,
                    "rationale": parsed.rationale,
                    "evidence": parsed.evidence,
                },
            }
        )
    return findings
