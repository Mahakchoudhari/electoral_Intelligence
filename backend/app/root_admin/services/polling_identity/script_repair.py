"""Deterministic legacy-script repair for polling station / booth name blobs.

Kruti Dev 010 is case-sensitive. ALL-CAPS storage (e.g. from exports or SQL UPPER())
breaks decoding — recover via controlled lowercasing before Kruti conversion.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .text_keys import has_devanagari as _has_devanagari_key
from .text_keys import nfc, normalize_token, to_roman_match_key

_LATIN = re.compile(r"[A-Za-z]")
_ALL_CAPS_LATIN = re.compile(r"^[A-Z0-9\s|.;,:'\"ƒƑ\\/&()-]+$")
_ROOM_EN = re.compile(
    r"\b(?:ROOM|KAMRA|VIDYALAYA|VIDHALAYA|VIDHALAYE|SCHOOL|PRIMARY|PRATHMIK|INTER|COLLEGE|BUILDING)\b",
    re.I,
)
# Common ECI roll transliteration — Latin, not Kruti-in-disguise.
_ECI_LATIN = re.compile(
    r"\b(?:ROOM|KAMRA|KAKSH|BHAG|PURV|PURVI|PURVA|MADHYAMIK|VIDHALAY|VIDYALAY|VIDHALAYE|"
    r"PRIMARY|PRATHMIK|INTER|COLLEGE|SCHOOL|NUMBER|GIC|G\.I\.C)\b",
    re.I,
)
_KRUTI_MARKER = re.compile(r"[|;ƒƑ]")

_MIN_DECODE_CONFIDENCE = 0.55
_MIN_DEVANAGARI_RATIO = 0.35


@dataclass
class ScriptRepairResult:
    original: str
    repaired_for_parse: str
    decoded_unicode: str | None = None
    roman: str | None = None
    encoding_type: str = "readable"
    encoding_confidence: float = 1.0
    strategy: str = "passthrough"
    altered: bool = False
    verified_decode: bool = False
    evidence: dict[str, Any] = field(default_factory=dict)


def _devanagari_ratio(text: str) -> float:
    if not text:
        return 0.0
    deva = sum(1 for c in text if "\u0900" <= c <= "\u097f")
    return deva / max(1, len(text))


def _has_devanagari(text: str) -> bool:
    return _has_devanagari_key(text)


def _looks_readable_english(text: str) -> bool:
    raw = (text or "").strip()
    if not raw or _has_devanagari(raw):
        return False
    if _ROOM_EN.search(raw) or _ECI_LATIN.search(raw):
        return True
    norm = normalize_token(raw)
    if not norm:
        return False
    words = norm.split()
    if len(words) <= 6 and all(w.isalpha() and len(w) >= 2 for w in words):
        # Short Latin phrases with vowels — likely intentional English/Hinglish labels
        vowel_words = sum(1 for w in words if re.search(r"[AEIOU]", w))
        return vowel_words >= max(1, len(words) // 2)
    # Long ALL-CAPS ECI station blobs (e.g. PURV VIDHALAYE … KAKSH NUMBER 1 …)
    if len(words) >= 4:
        vowel_words = sum(1 for w in words if re.search(r"[AEIOU]", w))
        if vowel_words >= max(2, int(len(words) * 0.35)):
            return True
    return False


def _to_roman(devanagari: str) -> str | None:
    key = to_roman_match_key(devanagari)
    return key or None


def _try_kruti(text: str, strategy: str) -> dict[str, Any] | None:
    try:
        from krutidev_unicode import convert_with_report, detect_encoding, to_unicode
    except ImportError:
        return None

    trimmed = (text or "").strip()
    if not trimmed:
        return None

    detection = detect_encoding(trimmed)
    report = convert_with_report(trimmed, "kruti-to-unicode")
    decoded = (report.get("text") or to_unicode(trimmed) or "").strip()
    stats = report.get("stats") or {}
    unknown = report.get("unknown") or []
    deva_chars = int(stats.get("devanagari") or 0)
    total_chars = int(stats.get("chars") or len(trimmed))

    ratio = deva_chars / max(1, total_chars)
    if not decoded or ratio < _MIN_DEVANAGARI_RATIO:
        return None
    if decoded == trimmed:
        return None

    confidence = min(0.95, 0.45 + ratio * 0.5)
    if detection.get("kind") == "kruti":
        confidence = min(0.95, confidence + float(detection.get("confidence") or 0) * 0.25)
    if unknown:
        confidence = max(0.0, confidence - 0.08 * len(unknown))

    return {
        "decoded": decoded,
        "strategy": strategy,
        "encoding_type": "krutidev_010"
        if strategy != "krutidev_lowercased"
        else "krutidev_010_case_corrupted",
        "confidence": confidence,
        "detection": detection,
        "unknown": unknown,
        "stats": stats,
        "verified_decode": confidence >= _MIN_DECODE_CONFIDENCE and not unknown,
    }


def _suspect_legacy_latin(text: str) -> bool:
    raw = (text or "").strip()
    if not raw or _has_devanagari(raw):
        return False
    if _looks_readable_english(raw):
        return False
    latin = len(_LATIN.findall(raw))
    if latin < 4:
        return False
    if _ALL_CAPS_LATIN.match(raw) and not _ROOM_EN.search(raw):
        return True
    if _KRUTI_MARKER.search(raw):
        return True
    return False


def repair_text_blob(text: str | None) -> ScriptRepairResult:
    """Repair one name blob for downstream parsing. Never mutates DB — analysis only."""
    original = (text or "").strip()
    if not original:
        return ScriptRepairResult(
            original="",
            repaired_for_parse="",
            encoding_type="empty",
            encoding_confidence=0.0,
            strategy="empty",
        )

    normalized = nfc(original)
    if _has_devanagari(normalized):
        roman = _to_roman(normalized)
        enc = (
            "mixed_devanagari_latin"
            if _LATIN.search(normalized)
            else "unicode_devanagari"
        )
        return ScriptRepairResult(
            original=original,
            repaired_for_parse=normalized,
            decoded_unicode=normalized,
            roman=roman,
            encoding_type=enc,
            encoding_confidence=0.96 if enc == "unicode_devanagari" else 0.9,
            strategy="unicode_passthrough",
            evidence={"devanagari_ratio": round(_devanagari_ratio(normalized), 3)},
        )

    if _looks_readable_english(original):
        return ScriptRepairResult(
            original=original,
            repaired_for_parse=original,
            encoding_type="readable_english",
            encoding_confidence=0.92,
            strategy="readable_passthrough",
        )

    attempts: list[dict[str, Any]] = []
    for strategy, candidate in (
        ("krutidev_original", original),
        ("krutidev_lowercased", original.lower()),
    ):
        kr = _try_kruti(candidate, strategy)
        if kr:
            attempts.append(kr)

    if not attempts and _suspect_legacy_latin(original):
        return ScriptRepairResult(
            original=original,
            repaired_for_parse=original,
            encoding_type="unresolved_legacy_latin",
            encoding_confidence=0.25,
            strategy="unresolved",
            evidence={"suspect_legacy_latin": True},
        )

    if not attempts:
        return ScriptRepairResult(
            original=original,
            repaired_for_parse=original,
            encoding_type="readable_latin",
            encoding_confidence=0.7,
            strategy="latin_passthrough",
        )

    best = max(attempts, key=lambda a: float(a.get("confidence") or 0))
    decoded = str(best["decoded"])
    roman = _to_roman(decoded)
    confidence = float(best["confidence"])
    verified = bool(best.get("verified_decode")) and confidence >= _MIN_DECODE_CONFIDENCE
    # Kruti on lowercased ALL-CAPS often invents Devanagari from real English transliteration.
    if (
        verified
        and best.get("encoding_type") == "krutidev_010_case_corrupted"
        and _looks_readable_english(original)
    ):
        verified = False
        confidence = min(confidence, 0.35)

    return ScriptRepairResult(
        original=original,
        repaired_for_parse=decoded,
        decoded_unicode=decoded,
        roman=roman,
        encoding_type=str(best["encoding_type"]),
        encoding_confidence=confidence,
        strategy=str(best["strategy"]),
        altered=True,
        verified_decode=verified,
        evidence={
            "kruti_detection": best.get("detection"),
            "kruti_stats": best.get("stats"),
            "kruti_unknown": best.get("unknown"),
            "attempted_strategies": [a["strategy"] for a in attempts],
            "devanagari_ratio": round(_devanagari_ratio(decoded), 3),
        },
    )


def repair_as_dict(text: str | None) -> dict[str, Any]:
    r = repair_text_blob(text)
    return {
        "original": r.original,
        "repaired_for_parse": r.repaired_for_parse,
        "decoded_unicode": r.decoded_unicode,
        "roman": r.roman,
        "encoding_type": r.encoding_type,
        "encoding_confidence": r.encoding_confidence,
        "strategy": r.strategy,
        "altered": r.altered,
        "verified_decode": r.verified_decode,
        "evidence": r.evidence,
    }


_NON_AUTO_APPROVE_KINDS = frozenset(
    {"investigate_village_conflict", "unresolved_encoding", "merge_duplicate_station"}
)

BULK_SAFE_MIN_CONFIDENCE = 0.75


def proposal_blocks_bulk_apply(kind: str, confidence: float | None, preview: dict | None) -> bool:
    if kind in _NON_AUTO_APPROVE_KINDS:
        return True
    prev = preview or {}
    if prev.get("conflict"):
        return True
    if prev.get("requires_investigation"):
        return True
    if confidence is not None and float(confidence) < BULK_SAFE_MIN_CONFIDENCE:
        return True
    return False