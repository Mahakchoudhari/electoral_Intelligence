"""Match extracted locality tokens to existing AC village catalog (no auto-create)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import difflib
from typing import Any

from .common import rows
from .json_normalize import normalize_for_jsonb, normalize_row_mapping
from .parser import locality_tail_hint, parse_compound_name
from .script_repair import repair_as_dict
from .text_keys import match_key, normalize_token, to_roman_match_key


@dataclass
class VillageMatch:
    village_id: int
    village_name: str
    match_method: str
    confidence: float
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class VillageResolution:
    locality_token: str | None
    candidates: list[VillageMatch] = field(default_factory=list)
    best: VillageMatch | None = None
    conflict: bool = False
    conflict_detail: dict[str, Any] | None = None


def _norm_match_key(value: str | None) -> str:
    return normalize_token(value or "")


def _roman_key(value: str | None) -> str:
    return match_key(value) or to_roman_match_key(value) or _norm_match_key(value)


async def _spatial_village_candidates(session, *, ps_id: int, ac_no: int) -> list[VillageMatch]:
    found = await rows(
        session,
        """
        SELECT DISTINCT v.village_id, v.name
        FROM public.polling_stations ps
        JOIN public.village_boundaries vb
          ON ps.location IS NOT NULL
         AND ST_Contains(vb.gis_object, ps.location)
         AND vb.ac_no = ps.ac_no
        JOIN public.village_boundary_village_links l
          ON l.boundary_objectid = vb.objectid
        JOIN public.villages v
          ON v.village_id = l.village_id
         AND v.ac_no = ps.ac_no
        WHERE ps.ps_id = :pid
          AND ps.ac_no = :ac
        LIMIT 5
        """,
        pid=ps_id,
        ac=ac_no,
    )
    out: list[VillageMatch] = []
    for r in found:
        out.append(
            VillageMatch(
                village_id=int(r["village_id"]),
                village_name=str(r["name"]),
                match_method="spatial_contains",
                confidence=0.72,
                evidence={"ps_id": ps_id},
            )
        )
    return out


def build_ac_village_catalog(
    catalog_rows: Sequence[Mapping[str, Any] | Any],
    *,
    ac_no: int,
) -> dict[int, dict[str, Any]]:
    """Build an AC-scoped village_id -> normalized village dict lookup."""
    target_ac = int(ac_no)
    by_id: dict[int, dict[str, Any]] = {}
    for raw in catalog_rows:
        item = normalize_row_mapping(raw)
        raw_ac = item.get("ac_no")
        if raw_ac is not None and int(raw_ac) != target_ac:
            continue
        raw_vid = item.get("village_id")
        if isinstance(raw_vid, bool) or raw_vid is None:
            continue
        try:
            vid = int(raw_vid)
        except (TypeError, ValueError):
            continue
        if vid <= 0:
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        entry: dict[str, Any] = {"village_id": vid, "ac_no": target_ac, "name": name}
        if item.get("locality_type") is not None:
            entry["locality_type"] = str(item["locality_type"])
        by_id[vid] = entry
    return by_id


def validate_village_id_in_catalog(
    village_id: int | None,
    *,
    ac_no: int,
    catalog: Sequence[Mapping[str, Any] | Any] | Mapping[int, Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Return the AC-scoped village record if village_id is valid and listed, else None."""
    if village_id is None or isinstance(village_id, bool):
        return None
    try:
        vid = int(village_id)
    except (TypeError, ValueError):
        return None
    if vid <= 0:
        return None
    if isinstance(catalog, Mapping):
        raw = catalog.get(vid)
        if raw is None:
            return None
        item = normalize_row_mapping(raw)
        raw_ac = item.get("ac_no")
        if raw_ac is not None and int(raw_ac) != int(ac_no):
            return None
        return item
    by_id = build_ac_village_catalog(catalog, ac_no=ac_no)
    return by_id.get(vid)


def match_catalog_villages_by_name(
    locality_name: str | None,
    *,
    catalog: Sequence[Mapping[str, Any] | Any] | Mapping[int, Mapping[str, Any]],
    ac_no: int,
) -> list[dict[str, Any]]:
    """Return AC-scoped catalog villages whose normalized or cross-script key matches locality_name."""
    cleaned = (locality_name or "").strip()
    if not cleaned:
        return []
    t_norm = _norm_match_key(cleaned)
    t_roman = _roman_key(cleaned)
    by_id = (
        {int(k): normalize_row_mapping(v) for k, v in catalog.items() if v.get("ac_no") in (None, int(ac_no))}
        if isinstance(catalog, Mapping)
        else build_ac_village_catalog(catalog, ac_no=ac_no)
    )
    matches: list[dict[str, Any]] = []
    for vid in sorted(by_id):
        entry = by_id[vid]
        name = str(entry.get("name") or "")
        n_norm = _norm_match_key(name)
        n_roman = _roman_key(name)
        if (t_norm and t_norm == n_norm) or (t_roman and t_roman == n_roman):
            matches.append(entry)
    return matches


async def _booth_consensus(session, *, ps_id: int, ac_no: int) -> tuple[VillageMatch | None, list[dict[str, Any]]]:
    found = await rows(
        session,
        """
        SELECT eb.village_id, v.name, count(*) AS cnt
        FROM public.election_booths eb
        JOIN public.villages v ON v.village_id = eb.village_id AND v.ac_no = eb.ac_no
        WHERE eb.ps_id = :pid
          AND eb.ac_no = :ac
          AND eb.village_id IS NOT NULL
        GROUP BY eb.village_id, v.name
        ORDER BY cnt DESC, eb.village_id
        """,
        pid=ps_id,
        ac=ac_no,
    )
    distinct = [
        {"village_id": int(r["village_id"]), "village_name": str(r["name"]), "booth_count": int(r["cnt"] or 0)}
        for r in found
        if r.get("village_id") is not None
    ]
    if len(distinct) != 1:
        return None, distinct
    row = distinct[0]
    if row["booth_count"] < 1:
        return None, distinct
    return (
        VillageMatch(
            village_id=row["village_id"],
            village_name=row["village_name"],
            match_method="booth_consensus",
            confidence=0.68,
            evidence={"booth_count": row["booth_count"]},
        ),
        distinct,
    )


async def resolve_from_name_blob(
    session,
    *,
    ac_no: int,
    blob: str,
    ps_id: int | None = None,
    village_catalog: Sequence[Mapping[str, Any] | Any] | None = None,
) -> VillageResolution:
    """Per-booth or per-field resolution — does not reuse station-level match implicitly."""
    repair = repair_as_dict(blob)
    parse_blob = repair.get("repaired_for_parse") or blob
    parsed = parse_compound_name(station_name=parse_blob, village_name=None)
    token = locality_tail_hint(repair.get("decoded_unicode"), parsed.locality_name)
    return await resolve_locality(
        session,
        ac_no=ac_no,
        locality_token=token,
        ps_id=ps_id,
        linked_village_id=None,
        linked_village_name=None,
        village_catalog=village_catalog,
    )


async def resolve_locality(
    session,
    *,
    ac_no: int,
    locality_token: str | None,
    ps_id: int | None = None,
    linked_village_id: int | None = None,
    linked_village_name: str | None = None,
    village_catalog: Sequence[Mapping[str, Any] | Any] | None = None,
) -> VillageResolution:
    token = (locality_token or "").strip() or None
    if village_catalog is not None:
        catalog_map = build_ac_village_catalog(village_catalog, ac_no=ac_no)
        catalog = [catalog_map[vid] for vid in sorted(catalog_map)]
    else:
        raw_catalog = await rows(
            session,
            """
            SELECT village_id, name, locality_type
            FROM public.villages
            WHERE ac_no = :ac
            ORDER BY village_id
            """,
            ac=ac_no,
        )
        catalog_map = build_ac_village_catalog(raw_catalog, ac_no=ac_no)
        catalog = [catalog_map[vid] for vid in sorted(catalog_map)]

    resolution = VillageResolution(locality_token=token)
    if not catalog:
        return resolution

    keys: list[tuple[int, str, str, str]] = []
    for row in catalog:
        vid = int(row["village_id"])
        name = str(row["name"])
        keys.append((vid, name, _norm_match_key(name), _roman_key(name)))

    if token:
        t_norm = _norm_match_key(token)
        t_roman = _roman_key(token)
        for vid, name, n_norm, n_roman in keys:
            if t_norm and t_norm == n_norm:
                resolution.candidates.append(
                    VillageMatch(
                        village_id=vid,
                        village_name=name,
                        match_method="exact_normalized",
                        confidence=0.94,
                    )
                )
            elif t_roman and t_roman == n_roman:
                resolution.candidates.append(
                    VillageMatch(
                        village_id=vid,
                        village_name=name,
                        match_method="transliteration_exact",
                        confidence=0.9,
                        evidence={"token_roman": t_roman},
                    )
                )
        if not resolution.candidates and t_norm:
            scored: list[tuple[float, VillageMatch]] = []
            for vid, name, n_norm, n_roman in keys:
                ratio = difflib.SequenceMatcher(None, t_norm, n_norm).ratio()
                r_ratio = (
                    difflib.SequenceMatcher(None, t_roman, n_roman).ratio()
                    if t_roman and n_roman
                    else 0.0
                )
                best_ratio = max(ratio, r_ratio)
                if best_ratio >= 0.86:
                    scored.append(
                        (
                            best_ratio,
                            VillageMatch(
                                village_id=vid,
                                village_name=name,
                                match_method="fuzzy_normalized",
                                confidence=min(0.82, 0.55 + best_ratio * 0.3),
                                evidence={"ratio": round(best_ratio, 3)},
                            ),
                        )
                    )
            scored.sort(key=lambda x: -x[0])
            resolution.candidates.extend(m for _, m in scored[:5])

    if ps_id is not None:
        spatial = await _spatial_village_candidates(session, ps_id=ps_id, ac_no=ac_no)
        for m in spatial:
            if m.village_id in catalog_map and not any(c.village_id == m.village_id for c in resolution.candidates):
                resolution.candidates.append(m)

    booth_distinct: list[dict[str, Any]] = []
    if ps_id is not None and not resolution.candidates:
        consensus, booth_distinct = await _booth_consensus(session, ps_id=ps_id, ac_no=ac_no)
        if consensus and consensus.village_id in catalog_map:
            resolution.candidates.append(consensus)

    if resolution.candidates:
        resolution.candidates.sort(key=lambda c: (-c.confidence, c.village_id))
        resolution.best = resolution.candidates[0]
        top_conf = resolution.best.confidence
        tie_window = 0.03 if resolution.best.match_method == "fuzzy_normalized" else 1e-6
        tied = [
            c
            for c in resolution.candidates
            if c.village_id == resolution.best.village_id or (top_conf - c.confidence) <= tie_window
        ]
        if len({c.village_id for c in tied}) > 1:
            resolution.conflict = True
            resolution.conflict_detail = {
                "reason": "ambiguous_village_candidates",
                "candidate_village_ids": [c.village_id for c in tied],
                "candidate_village_names": [c.village_name for c in tied],
            }

    if len(booth_distinct) > 1:
        resolution.conflict = True
        resolution.conflict_detail = {
            "reason": "conflicting_booth_villages",
            "booth_villages": booth_distinct,
        }

    if linked_village_id is not None:
        linked_vid = int(linked_village_id)
        if linked_vid not in catalog_map:
            resolution.conflict = True
            resolution.conflict_detail = {
                "reason": "linked_village_not_in_ac",
                "existing_village_id": linked_vid,
                "existing_village_name": linked_village_name,
                "ac_no": int(ac_no),
            }
        elif resolution.best and linked_vid != resolution.best.village_id:
            resolution.conflict = True
            resolution.conflict_detail = {
                "reason": "linked_village_conflict",
                "existing_village_id": linked_vid,
                "existing_village_name": linked_village_name,
                "proposed_village_id": resolution.best.village_id,
                "proposed_village_name": resolution.best.village_name,
            }
    return resolution


def resolution_as_dict(resolution: VillageResolution) -> dict[str, Any]:
    def _m(m: VillageMatch | None) -> dict[str, Any] | None:
        if m is None:
            return None
        return {
            "village_id": m.village_id,
            "village_name": m.village_name,
            "match_method": m.match_method,
            "confidence": m.confidence,
            "evidence": m.evidence,
        }

    return normalize_for_jsonb(
        {
            "locality_token": resolution.locality_token,
            "candidates": [_m(c) for c in resolution.candidates],
            "best": _m(resolution.best),
            "conflict": resolution.conflict,
            "conflict_detail": resolution.conflict_detail,
        }
    )