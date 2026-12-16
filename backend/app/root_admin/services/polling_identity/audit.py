"""AC-scoped scan for compound / encoded polling station names needing identity repair."""
from __future__ import annotations

import re
from typing import Any

from .common import one, rows
from .parser import locality_tail_hint, parse_compound_name
from .script_repair import repair_as_dict
from .text_keys import has_devanagari, keys_align, tail_token
from .village_resolve import resolution_as_dict, resolve_locality

_ROOM_HINT = re.compile(r"\b(?:ROOM|KAMRA)\b", re.I)
_DEVANAGARI_ROOM = re.compile(r"(?:कमरा|कक्ष)\s*(?:संख्या|नं|#)?\s*[\d०-९]+", re.UNICODE)


def _finding_needed(
    *,
    name: str,
    repair: dict[str, Any],
    has_room: bool,
    village_in_name: bool,
    station_village_id: int | None,
    booth_rows: list[dict[str, Any]],
) -> bool:
    encoding_type = repair.get("encoding_type") or ""
    if repair.get("altered") or encoding_type in (
        "krutidev_010",
        "krutidev_010_case_corrupted",
        "unresolved_legacy_latin",
    ):
        return True
    if has_room or village_in_name:
        return True
    if encoding_type in ("unicode_devanagari", "mixed_devanagari_latin") and has_devanagari(name):
        if station_village_id is None or has_room:
            return True
    if station_village_id is None and any(r.get("village_id") is None for r in booth_rows):
        return True
    if any((r.get("booth_name") or "").strip() for r in booth_rows):
        for r in booth_rows:
            bn = (r.get("booth_name") or "").strip()
            br = repair_as_dict(bn)
            if br.get("altered") or br.get("encoding_type") in (
                "krutidev_010",
                "krutidev_010_case_corrupted",
                "unresolved_legacy_latin",
                "unicode_devanagari",
                "mixed_devanagari_latin",
            ):
                return True
    return False


async def scan_ac(session, *, ac_no: int, include_all: bool = False, after_ps_id: int = 0, page_size: int | None = None) -> list[dict[str, Any]]:
    """Return stations needing script repair, parsing, and/or village resolution."""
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
            (ps.location IS NOT NULL) AS has_station_coords
        FROM public.polling_stations ps
        LEFT JOIN public.villages v ON v.village_id = ps.village_id
        WHERE ps.ac_no = :ac AND ps.ps_id > :after
        ORDER BY ps.ps_id
        LIMIT :page_size
        """,
        ac=ac_no, after=after_ps_id, page_size=page_size,
    )

    booth_by_ps: dict[int, list[dict[str, Any]]] = {}
    booth_rows = await rows(
        session,
        """
        SELECT DISTINCT ON (eb.ps_id, eb.booth_id)
            eb.ps_id,
            eb.booth_id,
            eb.booth_no,
            eb.booth_name,
            eb.village_id,
            v.name AS village_name
        FROM public.election_booths eb
        LEFT JOIN public.villages v ON v.village_id = eb.village_id
        WHERE eb.ac_no = :ac
          AND eb.ps_id = ANY(:station_ids)
        ORDER BY eb.ps_id, eb.booth_id, eb.election_id DESC
        """,
        ac=ac_no, station_ids=[int(r["ps_id"]) for r in stations],
    )
    for row in booth_rows:
        ps_id = int(row["ps_id"])
        booth_by_ps.setdefault(ps_id, []).append(dict(row))

    findings: list[dict[str, Any]] = []
    for row in stations:
        name = row["station_name"] or ""
        village_name = row["village_name"]
        ps_id = int(row["ps_id"])
        booths = booth_by_ps.get(ps_id, [])

        repair = repair_as_dict(name)
        parse_blob = repair.get("repaired_for_parse") or name
        has_room = bool(_ROOM_HINT.search(name)) or bool(_DEVANAGARI_ROOM.search(parse_blob))
        village_in_name = False
        if village_name:
            village_in_name = keys_align(parse_blob, village_name) or keys_align(name, village_name)
            if not village_in_name:
                tail = tail_token(parse_blob) or tail_token(name)
                village_in_name = bool(tail and keys_align(tail, village_name))

        station_village_id = int(row["village_id"]) if row["village_id"] is not None else None
        if not include_all and not _finding_needed(
            name=name,
            repair=repair,
            has_room=has_room,
            village_in_name=village_in_name,
            station_village_id=station_village_id,
            booth_rows=booths,
        ):
            continue

        parsed = parse_compound_name(station_name=parse_blob, village_name=village_name)
        locality_token = locality_tail_hint(
            repair.get("decoded_unicode") or parsed.station_name or parse_blob,
            parsed.locality_name,
        )
        village_resolution = None if include_all else await resolve_locality(
            session,
            ac_no=int(row["ac_no"]),
            locality_token=locality_token,
            ps_id=ps_id,
            linked_village_id=station_village_id,
            linked_village_name=village_name,
        )

        booth_repairs = []
        for b in booths:
            bn = (b.get("booth_name") or "").strip()
            if not bn:
                continue
            br = repair_as_dict(bn)
            if br.get("encoding_type") not in (
                "readable_english",
                "readable_latin",
                "empty",
            ) or br.get("altered"):
                booth_repairs.append(
                    {
                        "booth_id": int(b["booth_id"]),
                        "booth_no": b.get("booth_no"),
                        "script_repair": br,
                    }
                )

        sample = booths[0] if booths else {}
        findings.append(
            {
                "ps_id": ps_id,
                "ac_no": int(row["ac_no"]),
                "station_name": name,
                "village_id": station_village_id,
                "village_name": village_name,
                "locality_type": row["locality_type"],
                "has_station_coords": bool(row.get("has_station_coords")),
                "sample_booth_id": int(sample["booth_id"]) if sample.get("booth_id") else None,
                "sample_booth_no": sample.get("booth_no"),
                "sample_booth_name": sample.get("booth_name"),
                "booths": booths,
                "booth_repairs": booth_repairs,
                "has_room_token": has_room,
                "village_in_name": village_in_name,
                "encoding_suspected": repair.get("encoding_type")
                not in (
                    "readable_english",
                    "unicode_devanagari",
                    "mixed_devanagari_latin",
                    "readable_latin",
                    "empty",
                )
                and repair.get("altered"),
                "script_repair": repair,
                "village_resolution": resolution_as_dict(village_resolution) if village_resolution else {},
                "parse": {
                    "station_name": parsed.station_name,
                    "booth_name": parsed.booth_name,
                    "locality_name": parsed.locality_name or locality_token,
                    "locality_type": parsed.locality_type,
                    "confidence": parsed.confidence,
                    "ambiguous": parsed.ambiguous,
                    "rationale": parsed.rationale,
                    "evidence": parsed.evidence,
                },
            }
        )
    return findings


async def _finding_for_station_row(
    session,
    row: dict[str, Any],
    booths: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build one scan finding (always, for AI retry — does not apply ``_finding_needed``)."""
    name = row["station_name"] or ""
    village_name = row.get("village_name")
    ps_id = int(row["ps_id"])
    repair = repair_as_dict(name)
    parse_blob = repair.get("repaired_for_parse") or name
    has_room = bool(_ROOM_HINT.search(name)) or bool(_DEVANAGARI_ROOM.search(parse_blob))
    village_in_name = False
    if village_name:
        village_in_name = keys_align(parse_blob, village_name) or keys_align(name, village_name)
        if not village_in_name:
            tail = tail_token(parse_blob) or tail_token(name)
            village_in_name = bool(tail and keys_align(tail, village_name))
    station_village_id = int(row["village_id"]) if row.get("village_id") is not None else None

    parsed = parse_compound_name(station_name=parse_blob, village_name=village_name)
    locality_token = locality_tail_hint(
        repair.get("decoded_unicode") or parsed.station_name or parse_blob,
        parsed.locality_name,
    )
    village_resolution = await resolve_locality(
        session,
        ac_no=int(row["ac_no"]),
        locality_token=locality_token,
        ps_id=ps_id,
        linked_village_id=station_village_id,
        linked_village_name=village_name,
    )

    booth_repairs = []
    for b in booths:
        bn = (b.get("booth_name") or "").strip()
        if not bn:
            continue
        br = repair_as_dict(bn)
        if br.get("encoding_type") not in (
            "readable_english",
            "readable_latin",
            "empty",
        ) or br.get("altered"):
            booth_repairs.append(
                {
                    "booth_id": int(b["booth_id"]),
                    "booth_no": b.get("booth_no"),
                    "script_repair": br,
                }
            )

    sample = booths[0] if booths else {}
    return {
        "ps_id": ps_id,
        "ac_no": int(row["ac_no"]),
        "station_name": name,
        "village_id": station_village_id,
        "village_name": village_name,
        "locality_type": row.get("locality_type"),
        "has_station_coords": bool(row.get("has_station_coords")),
        "sample_booth_id": int(sample["booth_id"]) if sample.get("booth_id") else None,
        "sample_booth_no": sample.get("booth_no"),
        "sample_booth_name": sample.get("booth_name"),
        "booths": booths,
        "booth_repairs": booth_repairs,
        "has_room_token": has_room,
        "village_in_name": village_in_name,
        "encoding_suspected": repair.get("encoding_type")
        not in (
            "readable_english",
            "unicode_devanagari",
            "mixed_devanagari_latin",
            "readable_latin",
            "empty",
        )
        and repair.get("altered"),
        "script_repair": repair,
        "village_resolution": resolution_as_dict(village_resolution),
        "parse": {
            "station_name": parsed.station_name,
            "booth_name": parsed.booth_name,
            "locality_name": parsed.locality_name or locality_token,
            "locality_type": parsed.locality_type,
            "confidence": parsed.confidence,
            "ambiguous": parsed.ambiguous,
            "rationale": parsed.rationale,
            "evidence": parsed.evidence,
        },
    }


async def scan_station_finding(session, *, ac_no: int, ps_id: int) -> dict[str, Any] | None:
    """One station for per-proposal AI retry (no full-AC scan)."""
    row = await one(
        session,
        """
        SELECT
            ps.ps_id,
            ps.ac_no,
            ps.name AS station_name,
            ps.village_id,
            v.name AS village_name,
            v.locality_type,
            (ps.location IS NOT NULL) AS has_station_coords
        FROM public.polling_stations ps
        LEFT JOIN public.villages v ON v.village_id = ps.village_id
        WHERE ps.ac_no = :ac AND ps.ps_id = :ps
        """,
        ac=ac_no,
        ps=ps_id,
    )
    if not row:
        return None
    booths = await rows(
        session,
        """
        SELECT DISTINCT ON (eb.ps_id, eb.booth_id)
            eb.ps_id,
            eb.booth_id,
            eb.booth_no,
            eb.booth_name,
            eb.village_id,
            v.name AS village_name
        FROM public.election_booths eb
        LEFT JOIN public.villages v ON v.village_id = eb.village_id
        WHERE eb.ac_no = :ac AND eb.ps_id = :ps
        ORDER BY eb.ps_id, eb.booth_id, eb.election_id DESC
        """,
        ac=ac_no,
        ps=ps_id,
    )
    return await _finding_for_station_row(session, dict(row), [dict(b) for b in booths])