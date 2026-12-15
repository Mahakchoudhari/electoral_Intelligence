"""Canonical correction identity (shared by backend + Alembic backfill)."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_WS = re.compile(r"\s+")


def _nfc(value: str | None) -> str:
    from unicodedata import normalize

    return normalize("NFC", (value or "").strip())


def _norm(value: str | None) -> str:
    if value is None:
        return ""
    return _WS.sub(" ", _nfc(value)).casefold()


def proposed_after_value(kind: str, preview: dict[str, Any]) -> str:
    p = preview or {}
    if kind == "normalize_station_name":
        return _norm(p.get("after_station_name"))
    if kind == "set_booth_name":
        return _norm(p.get("after_booth_name"))
    if kind == "set_locality_type":
        return _norm(p.get("after_locality_type"))
    if kind in ("link_station_locality", "link_booth_locality"):
        return str(p.get("after_village_id") or "")
    if kind == "unresolved_encoding":
        return _norm(p.get("encoding_type") or "unresolved")
    if kind == "investigate_village_conflict":
        return _norm(p.get("proposed_value") or p.get("original_value"))
    if kind == "merge_duplicate_station":
        return str(p.get("merge_into_ps_id") or "")
    return _norm(json.dumps(p, sort_keys=True, default=str)[:500])


def proposed_before_value(kind: str, preview: dict[str, Any]) -> str:
    p = preview or {}
    if kind == "normalize_station_name":
        return _norm(p.get("before_station_name"))
    if kind == "set_booth_name":
        return _norm(p.get("before_booth_name") or "")
    if kind == "set_locality_type":
        return _norm(p.get("before_locality_type") or "unknown")
    if kind in ("link_station_locality", "link_booth_locality"):
        return str(p.get("before_village_id") or "")
    return ""


def entity_tuple(
    kind: str,
    *,
    ps_id: int | None,
    booth_id: int | None,
    village_id: int | None,
) -> tuple[str, int | None, int | None, int | None]:
    if kind in ("normalize_station_name", "link_station_locality", "merge_duplicate_station"):
        return ("ps", ps_id, None, None)
    if kind in ("set_booth_name", "link_booth_locality"):
        return ("booth", None, booth_id, None)
    if kind == "set_locality_type":
        return ("village", None, None, village_id)
    if kind in ("investigate_village_conflict", "unresolved_encoding"):
        return ("ps", ps_id, booth_id, village_id)
    return ("mixed", ps_id, booth_id, village_id)


def correction_identity(
    *,
    ac_no: int,
    kind: str,
    ps_id: int | None,
    booth_id: int | None,
    village_id: int | None,
    preview: dict[str, Any],
) -> str:
    """Entity + kind + normalized before/after — stale source state gets a new identity."""
    after = proposed_after_value(kind, preview)
    before = proposed_before_value(kind, preview)
    entity, e_ps, e_booth, e_vil = entity_tuple(
        kind, ps_id=ps_id, booth_id=booth_id, village_id=village_id
    )
    payload = {
        "ac_no": int(ac_no),
        "kind": kind,
        "entity": entity,
        "ps_id": e_ps,
        "booth_id": e_booth,
        "village_id": e_vil,
        "before": before,
        "after": after,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


ACTIVE_STATUSES = frozenset({"draft", "approved"})