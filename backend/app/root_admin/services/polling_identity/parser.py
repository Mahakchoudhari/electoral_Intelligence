"""Deterministic parser for compound polling station name blobs."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_ROOM_PATTERNS = (
    re.compile(
        r"\b(?:ROOM|KAMRA)\s*(?:NO\.?|NUMBER|#)?\s*([A-Z0-9]+)\b",
        re.I,
    ),
    re.compile(r"\bKAMRA\s+([A-Z0-9]+)\b", re.I),
)

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[.,;:]+")


def normalize_token(value: str | None) -> str:
    if not value:
        return ""
    cleaned = _PUNCT.sub(" ", value.upper())
    return _WS.sub(" ", cleaned).strip()


@dataclass
class ParseResult:
    station_name: str | None = None
    booth_name: str | None = None
    locality_name: str | None = None
    locality_type: str | None = None
    confidence: float = 0.0
    ambiguous: bool = True
    rationale: str = ""
    evidence: dict = field(default_factory=dict)


def extract_room_label(blob: str) -> tuple[str | None, str]:
    """Return (booth_name, blob_with_room_removed)."""
    text = blob or ""
    for pattern in _ROOM_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        room_no = match.group(1).strip().upper()
        booth_name = f"ROOM NO {room_no}"
        remainder = (text[: match.start()] + " " + text[match.end() :]).strip()
        remainder = _WS.sub(" ", remainder)
        return booth_name, remainder
    return None, text.strip()


def strip_village_suffix(blob: str, village_name: str | None) -> tuple[str | None, str]:
    """If blob ends with the linked village name, strip it."""
    if not village_name:
        return None, blob
    norm_blob = normalize_token(blob)
    norm_village = normalize_token(village_name)
    if not norm_village or len(norm_village) < 2:
        return None, blob
    if norm_blob == norm_village:
        return village_name.strip(), ""
    if norm_blob.endswith(" " + norm_village) or norm_blob.endswith(norm_village):
        # Strip using original casing length via regex on original blob
        pattern = re.compile(
            r"[,\s]*" + re.escape(village_name.strip()) + r"\s*$",
            re.I,
        )
        remainder = pattern.sub("", blob).strip()
        remainder = _WS.sub(" ", remainder)
        return village_name.strip(), remainder
    return None, blob


def parse_compound_name(
    *,
    station_name: str,
    village_name: str | None = None,
    staging_blob: str | None = None,
) -> ParseResult:
    """
    Split a compound station blob into station + booth_name + locality.

    Target example:
      PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA + village SAIDPURA
      → station=PRATHMIK VIDHALAYA, booth_name=ROOM NO 1, locality=SAIDPURA
    """
    raw = (station_name or "").strip()
    if not raw:
        return ParseResult(rationale="empty station name", confidence=0.0)

    evidence: dict = {
        "original_name": raw,
        "village_name": village_name,
        "staging_blob": staging_blob,
    }

    booth_name, after_room = extract_room_label(raw)
    evidence["booth_name"] = booth_name
    evidence["after_room"] = after_room

    locality, after_locality = strip_village_suffix(after_room, village_name)
    evidence["locality_from_suffix"] = locality
    evidence["after_locality"] = after_locality

    building = _WS.sub(" ", (after_locality or "").strip())
    # Also try stripping village from original when room was absent
    if not locality and village_name:
        loc2, rem2 = strip_village_suffix(raw if not booth_name else after_room, village_name)
        if loc2:
            locality = loc2
            building = rem2
            if booth_name:
                # re-extract room from rem2 path already handled
                pass

    building = _WS.sub(" ", building).strip(" -,/")
    evidence["building"] = building

    # High confidence when we got room + village suffix + non-empty building
    if booth_name and locality and building and normalize_token(building) != normalize_token(raw):
        return ParseResult(
            station_name=building,
            booth_name=booth_name,
            locality_name=locality,
            locality_type="village",
            confidence=0.92,
            ambiguous=False,
            rationale="deterministic room+village suffix split",
            evidence=evidence,
        )

    # Room only (village already linked or no suffix match)
    if booth_name and building and normalize_token(building) != normalize_token(raw):
        conf = 0.78 if locality or village_name else 0.65
        return ParseResult(
            station_name=building,
            booth_name=booth_name,
            locality_name=locality or (village_name.strip() if village_name else None),
            locality_type="village" if (locality or village_name) else None,
            confidence=conf,
            ambiguous=conf < 0.75,
            rationale="deterministic room strip; locality inferred from link"
            if village_name and not locality
            else "deterministic room strip",
            evidence=evidence,
        )

    # Village suffix only (no room)
    if locality and building and normalize_token(building) != normalize_token(raw):
        return ParseResult(
            station_name=building,
            booth_name=None,
            locality_name=locality,
            locality_type="village",
            confidence=0.7,
            ambiguous=True,
            rationale="village suffix stripped; no room token — AI may refine",
            evidence=evidence,
        )

    return ParseResult(
        station_name=None,
        booth_name=booth_name,
        locality_name=locality or (village_name.strip() if village_name else None),
        locality_type=None,
        confidence=0.35,
        ambiguous=True,
        rationale="ambiguous compound blob; needs AI or manual review",
        evidence=evidence,
    )
