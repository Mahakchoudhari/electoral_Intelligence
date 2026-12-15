"""Cross-script normalization keys for matching Hindi/Devanagari to Roman catalog names."""
from __future__ import annotations

import re
import unicodedata

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[.,;:]+")


def normalize_token(value: str | None) -> str:
    if not value:
        return ""
    cleaned = _PUNCT.sub(" ", value.upper())
    return _WS.sub(" ", cleaned).strip()
_DEVA_DIGIT_MAP = str.maketrans("०१२३४५६७८९", "0123456789")


def nfc(text: str | None) -> str:
    return unicodedata.normalize("NFC", (text or "").strip())


def ascii_digits(text: str) -> str:
    return (text or "").translate(_DEVA_DIGIT_MAP)


def has_devanagari(text: str | None) -> bool:
    return bool(_DEVANAGARI.search(text or ""))


def to_roman_match_key(text: str | None) -> str:
    if not text:
        return ""
    try:
        from indic_transliteration import sanscript
        from indic_transliteration.sanscript import transliterate
    except ImportError:
        return ""
    raw = nfc(text)
    if not has_devanagari(raw):
        return normalize_token(raw)
    roman = transliterate(raw, sanscript.DEVANAGARI, sanscript.ITRANS)
    return normalize_token(ascii_digits(roman))


def match_key(text: str | None) -> str:
    """Single comparison key: Roman catalog ↔ Devanagari blob."""
    raw = nfc(text)
    if not raw:
        return ""
    if has_devanagari(raw):
        key = to_roman_match_key(raw)
        if key:
            return key
    return normalize_token(raw)


def keys_align(a: str | None, b: str | None) -> bool:
    ka, kb = match_key(a), match_key(b)
    if not ka or not kb:
        return False
    return ka == kb or ka.endswith(" " + kb) or kb.endswith(" " + ka)


def tail_token(text: str | None) -> str | None:
    parts = [p for p in re.split(r"[\s,]+", nfc(text)) if p]
    if not parts:
        return None
    tail = parts[-1]
    if tail.isdigit() or re.fullmatch(r"[0-9०-৯]+", tail):
        return parts[-2] if len(parts) > 1 else tail
    return tail