"""Aggregate scan stats for Root Admin preview (no extra pipeline)."""
from __future__ import annotations

from typing import Any


def summarize_findings(findings: list[dict[str, Any]]) -> dict[str, Any]:
    by_encoding: dict[str, int] = {}
    unresolved = 0
    conflicts = 0
    missing_station_village = 0
    missing_booth_village = 0
    for f in findings:
        enc = (f.get("script_repair") or {}).get("encoding_type") or "unknown"
        by_encoding[enc] = by_encoding.get(enc, 0) + 1
        vr = f.get("village_resolution") or {}
        if vr.get("conflict"):
            conflicts += 1
        if f.get("village_id") is None and vr.get("best"):
            missing_station_village += 1
        for b in f.get("booths") or []:
            if b.get("village_id") is None:
                missing_booth_village += 1
        if enc == "unresolved_legacy_latin":
            unresolved += 1
    return {
        "findings": len(findings),
        "by_encoding_type": by_encoding,
        "village_conflicts": conflicts,
        "stations_missing_village_with_candidate": missing_station_village,
        "booth_rows_missing_village": missing_booth_village,
        "unresolved_encoding_candidates": unresolved,
    }