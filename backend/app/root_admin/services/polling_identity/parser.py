"""Deterministic parser for compound polling station name blobs."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .text_keys import (
    ascii_digits,
    has_devanagari,
    keys_align,
    match_key,
    nfc,
    normalize_token,
    tail_token,
)

_ROOM_PATTERNS = (
    re.compile(
        r"\b(?:ROOM|KAMRA)\s*(?:NO\.?|NUMBER|#)?\s*([A-Z0-9]+)\b",
        re.I,
    ),
    re.compile(r"\bKAMRA\s+([A-Z0-9]+)\b", re.I),
)
_DEVA_ROOM_PATTERNS = (
    re.compile(
        r"(कमरा|कक्ष)\s*(?:संख्या|नं\.?|नंबर|#)?\s*([0-9०-९]+)",
        re.UNICODE,
    ),
    re.compile(r"(कमरा|कक्ष)\s+([0-9०-९]+)", re.UNICODE),
)

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[.,;:]+")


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


def extract_room_label_with_parts(blob: str) -> tuple[str | None, str, str, str]:
    """Return (booth_name, blob_with_room_removed, before_room, after_room)."""
    text = nfc(blob)
    for pattern in _ROOM_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        room_no = match.group(1).strip().upper()
        booth_name = f"ROOM NO {room_no}"
        before = _WS.sub(" ", text[: match.start()].strip())
        after = _WS.sub(" ", text[match.end() :].strip())
        remainder = _WS.sub(" ", (before + " " + after).strip())
        return booth_name, remainder, before, after
    for pattern in _DEVA_ROOM_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        room_no = ascii_digits(match.group(2).strip())
        label = match.group(1)
        booth_name = f"{label} {room_no}"
        before = _WS.sub(" ", text[: match.start()].strip())
        after = _WS.sub(" ", text[match.end() :].strip())
        remainder = _WS.sub(" ", (before + " " + after).strip())
        return booth_name, remainder, before, after
    stripped = text.strip()
    return None, stripped, stripped, ""


def extract_room_label(blob: str) -> tuple[str | None, str]:
    """Return (booth_name, blob_with_room_removed)."""
    booth_name, remainder, _, _ = extract_room_label_with_parts(blob)
    return booth_name, remainder


def strip_village_suffix(blob: str, village_name: str | None) -> tuple[str | None, str]:
    """If blob ends with the linked village name, strip it (Latin or Devanagari)."""
    if not village_name:
        return None, blob
    text = nfc(blob)
    village = village_name.strip()
    norm_village = normalize_token(village)
    if not norm_village or len(norm_village) < 2:
        return None, blob

    if not has_devanagari(text):
        norm_blob = normalize_token(text)
        if norm_blob == norm_village:
            return village, ""
        if norm_blob.endswith(" " + norm_village) or norm_blob.endswith(norm_village):
            pattern = re.compile(r"[,\s]*" + re.escape(village) + r"\s*$", re.I)
            remainder = _WS.sub(" ", pattern.sub("", text).strip())
            return village, remainder

    tail = tail_token(text)
    if tail and keys_align(tail, village):
        pattern = re.compile(r"[,\s]*" + re.escape(tail) + r"\s*$", re.UNICODE)
        remainder = _WS.sub(" ", pattern.sub("", text).strip())
        return village, remainder

    vk = match_key(village)
    bk = match_key(text)
    if vk and bk and (bk == vk or bk.endswith(" " + vk)):
        if tail:
            pattern = re.compile(r"[,\s]*" + re.escape(tail) + r"\s*$", re.UNICODE)
            remainder = _WS.sub(" ", pattern.sub("", text).strip())
            return village, remainder

    return None, blob


def locality_tail_hint(decoded: str | None, parse_locality: str | None = None) -> str | None:
    if parse_locality:
        return parse_locality
    text = (decoded or "").strip()
    if not text:
        return None
    tail = tail_token(text)
    return tail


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
    raw = nfc(station_name)
    if not raw:
        return ParseResult(rationale="empty station name", confidence=0.0)

    evidence: dict = {
        "original_name": raw,
        "village_name": village_name,
        "staging_blob": staging_blob,
    }

    booth_name, after_room, before_room_part, after_room_part = extract_room_label_with_parts(raw)
    evidence["booth_name"] = booth_name
    evidence["after_room"] = after_room
    evidence["before_room_part"] = before_room_part
    evidence["after_room_part"] = after_room_part

    locality: str | None = None
    after_locality = after_room
    if booth_name and after_room_part and village_name:
        loc_after, rem_after = strip_village_suffix(after_room_part, village_name)
        if loc_after:
            locality = loc_after
            after_locality = _WS.sub(" ", f"{before_room_part} {rem_after}".strip())
    if not locality and village_name:
        # Preserve village qualifier when it precedes the room token or no room token exists.
        probe = before_room_part if booth_name else raw
        loc_preserved, _ = strip_village_suffix(probe, village_name)
        if loc_preserved:
            locality = loc_preserved
            after_locality = after_room if booth_name else raw

    evidence["locality_from_suffix"] = locality
    evidence["after_locality"] = after_locality

    building = _WS.sub(" ", (after_locality or "").strip()).strip(" -,/")
    evidence["building"] = building

    building_key = match_key(building)
    raw_key = match_key(raw)

    # High confidence when we got room + village match + non-empty building
    if booth_name and locality and building and building_key and building_key != raw_key:
        return ParseResult(
            station_name=building,
            booth_name=booth_name,
            locality_name=locality,
            locality_type="village",
            confidence=0.92,
            ambiguous=False,
            rationale="deterministic room+village split preserving geographical identity",
            evidence=evidence,
        )

    # Room only (village already linked or no suffix match)
    if booth_name and building and building_key and building_key != raw_key:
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

    # Village qualifier present without room token: preserve geographical identity in station_name.
    if locality and raw:
        return ParseResult(
            station_name=raw,
            booth_name=None,
            locality_name=locality,
            locality_type="village",
            confidence=0.75,
            ambiguous=True,
            rationale="geographical identity preserved; no room token",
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
