"""PostGIS dashboard queries and file-backed state boundaries."""

from __future__ import annotations

import json
import os
import csv
import re
from pathlib import Path
from typing import Any

from electoral_db.query import fetch_all, fetch_one
from electoral_db.database_compatibility import CompatibilityDataError, detect_party_vote_mode

csv.field_size_limit(10_000_000)


PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Party aggregates come from the verified legacy wide vote columns.
# Candidate-normalized compatibility remains separate; no candidate rows are inferred.
PARTY_ABBREVS = ("BJP", "RLD", "SP", "BSP", "INC", "AAP", "AIMIM", "ASP", "IND")

# GIS suffix variants that should merge with the settlement name in villages().
# Requires a stem before the suffix so pure "RF" / "R F" stay their own group.
_VB_STEM_SUFFIX_RE = re.compile(
    r"\s+(r\.?\s*f\.?|reserved\s+forest)\s*$",
    re.IGNORECASE,
)
_VB_SUFFIX_ONLY_RE = re.compile(
    r"^(r\.?\s*f\.?|reserved\s+forest)$",
    re.IGNORECASE,
)


def _village_name_stem(name: str | None) -> str:
    """Normalize village_boundaries.name for API feature grouping (Python mirror of SQL)."""
    raw = (name or "").strip().lower()
    if not raw:
        return ""
    if _VB_SUFFIX_ONLY_RE.match(raw):
        return re.sub(r"[^a-z0-9]", "", raw)
    stemmed = _VB_STEM_SUFFIX_RE.sub("", raw)
    return re.sub(r"[^a-z0-9]", "", stemmed)


def _village_boundary_stem_sql(name_expr: str = "vb.name") -> str:
    """SQL expression matching `_village_name_stem` for GROUP BY / join keys."""
    return f"""regexp_replace(
                      regexp_replace(
                          lower(trim(coalesce({name_expr}, ''))),
                          '\\s+(r\\.?\\s*f\\.?|reserved\\s+forest)\\s*$',
                          '',
                          'gi'
                      ),
                      '[^a-z0-9]', '', 'g'
                  )"""


def _empty_party_map() -> dict[str, int]:
    return {party: 0 for party in PARTY_ABBREVS}


def _derive_party_fields(
    party_votes: dict[str, int] | None,
    polled: int,
    *,
    available: bool | None = None,
) -> dict[str, Any]:
    votes = dict(party_votes) if party_votes else _empty_party_map()
    for party in PARTY_ABBREVS:
        votes.setdefault(party, 0)
    shares = {
        party: round(100.0 * count / polled, 2) if polled > 0 else 0.0
        for party, count in votes.items()
    }
    ranked = sorted(votes.items(), key=lambda item: -item[1])
    winner = ranked[0][0] if ranked and ranked[0][1] > 0 else None
    if available is None:
        available = any(count > 0 for count in votes.values())
    return {
        "party_votes": votes,
        "party_shares": shares,
        "winner": winner,
        "party_data_available": bool(available),
    }


async def _party_vote_source(session: Any) -> str:
    """Return ``nf``, ``legacy``, or ``none`` without fabricating availability."""
    if session is None:
        return 'none'
    return await detect_party_vote_mode(await session.connection())


async def _party_votes_loaded(session: Any) -> bool:
    """True when verified booth_votes OR populated legacy votes_* exist."""
    return (await _party_vote_source(session)) != "none"


_LEGACY_PARTY_COLUMNS = (
    ("BJP", "votes_bjp"),
    ("RLD", "votes_rld"),
    ("SP", "votes_samajwadi"),
    ("BSP", "votes_bsp"),
    ("INC", "votes_inc"),
    ("AAP", "votes_aap"),
    ("AIMIM", "votes_aimim"),
    ("ASP", "votes_asp"),
    ("IND", "votes_ind"),
)


async def _party_totals_by_key(
    session: Any,
    *,
    group_by: str,
    election_year: int | None = None,
    ac_no: str | None = None,
    village_ids: list[int] | None = None,
) -> dict[Any, dict[str, int]]:
    """Aggregate party votes from booth_votes (NF) or legacy booth_results.votes_*.

    group_by: 'state' | 'district' | 'ac' | 'village'
    Returns mapping key -> {abbreviation: votes}.
    """
    if group_by == "state":
        key_expr = "UPPER(TRIM(d.state_name))"
        extra_where = ""
        params: list[Any] = [election_year]
    elif group_by == "district":
        key_expr = "d.district_code::text"
        extra_where = ""
        params = [election_year]
    elif group_by == "ac":
        key_expr = "eb.ac_no"
        extra_where = ""
        params = [election_year]
        if ac_no is not None:
            extra_where = " AND eb.ac_no::text = $2"
            params.append(str(ac_no))
    elif group_by == "village":
        key_expr = "eb.village_id"
        extra_where = " AND eb.village_id IS NOT NULL"
        params = [election_year]
        if village_ids:
            extra_where += " AND eb.village_id = ANY($2::bigint[])"
            params.append(village_ids)
        if ac_no is not None:
            bind = f"${len(params) + 1}"
            extra_where += f" AND eb.ac_no::text = {bind}"
            params.append(str(ac_no))
    else:
        raise ValueError(f"Unsupported party group_by: {group_by}")

    source = await _party_vote_source(session)
    if source == "none":
        return {}
    if source == "legacy":
        # Sum all parties in one pass; unpivot only the small aggregated result.
        # The previous UNION scanned the same booths/results nine times.
        sums = ", ".join(
            f"COALESCE(SUM(br.{col}), 0)::bigint AS {col}"
            for _, col in _LEGACY_PARTY_COLUMNS
        )
        party_values = ", ".join(
            f"('{abbrev}'::text, totals.{col})" for abbrev, col in _LEGACY_PARTY_COLUMNS
        )
        rows = await fetch_all(
            session,
            f"""
            WITH latest_elec AS (
                SELECT e.election_id
                FROM elections e
                WHERE ($1::int IS NULL OR e.election_year = $1)
                ORDER BY e.election_year DESC, e.election_id DESC
                LIMIT 1
            ), party_totals AS (
                SELECT {key_expr} AS grp_key, {sums}
                FROM election_booths eb
                JOIN latest_elec le ON le.election_id = eb.election_id
                JOIN booth_results br ON br.booth_id = eb.booth_id
                JOIN ac a ON a.ac_no = eb.ac_no
                JOIN districts d ON d.district_code = a.district_code
                WHERE TRUE {extra_where}
                GROUP BY 1
            )
            SELECT totals.grp_key, party.party, party.votes
            FROM party_totals totals
            CROSS JOIN LATERAL (VALUES {party_values}) AS party(party, votes)
            """,
            *params,
        )
    else:
        rows = await fetch_all(
            session,
            f"""
            WITH latest_elec AS (
                SELECT e.election_id
                FROM elections e
                WHERE ($1::int IS NULL OR e.election_year = $1)
                ORDER BY e.election_year DESC, e.election_id DESC
                LIMIT 1
            )
            SELECT {key_expr} AS grp_key,
                   COALESCE(p.abbreviation, 'IND') AS party,
                   COALESCE(SUM(bv.votes), 0)::bigint AS votes
            FROM election_booths eb
            JOIN latest_elec le ON le.election_id = eb.election_id
            JOIN booth_votes bv ON bv.booth_id = eb.booth_id
            JOIN election_candidates ec
              ON ec.election_candidate_id = bv.election_candidate_id
             AND ec.election_id = eb.election_id
             AND ec.ac_no = eb.ac_no
            LEFT JOIN parties p ON p.party_id = ec.party_id
            JOIN ac a ON a.ac_no = eb.ac_no
            JOIN districts d ON d.district_code = a.district_code
            WHERE TRUE
              {extra_where}
            GROUP BY 1, 2
            """,
            *params,
        )
    out: dict[Any, dict[str, int]] = {}
    for row in rows:
        key = row["grp_key"]
        bucket = out.setdefault(key, _empty_party_map())
        party = row["party"] if row["party"] in PARTY_ABBREVS else "IND"
        bucket[party] = int(row["votes"] or 0)
    return out


def _configured_path(name: str, default: Path) -> Path:
    path = Path(os.getenv(name, default))
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


STATES_FILE = _configured_path(
    "GIS_STATES_FILE", PROJECT_ROOT / "INDIA" / "INDIA_STATES.geojson"
)
SPECIAL_DISTRICTS_FILE = _configured_path(
    "GIS_SPECIAL_DISTRICTS_FILE",
    Path(__file__).resolve().parent / "data_files" / "up_selected_16_districts.geojson",
)


def _load_geojson(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"GIS data file not found: {path}")
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as source:
            features = []
            for row in csv.DictReader(source):
                geometry_text = row.pop("_geometry_geojson", None)
                row.pop("_geometry_type", None)
                if not geometry_text:
                    continue
                features.append({
                    "type": "Feature",
                    "geometry": json.loads(geometry_text),
                    "properties": {key: value for key, value in row.items() if value not in (None, "")},
                })
        return {"type": "FeatureCollection", "features": features}
    with path.open(encoding="utf-8") as source:
        data = json.load(source)
    if data.get("type") != "FeatureCollection" or not isinstance(data.get("features"), list):
        raise ValueError(f"Invalid GeoJSON FeatureCollection: {path}")
    return data


async def states(session: Any = None, election_year: int | None = None) -> dict[str, Any]:
    states_data = _load_geojson(STATES_FILE)
    if session is None:
        return states_data
    try:
        rows = await fetch_all(session, """
            WITH latest_elec AS (
                SELECT e.election_id, e.election_year
                FROM elections e
                WHERE ($1::int IS NULL OR e.election_year = $1)
                ORDER BY e.election_year DESC, e.election_id DESC
                LIMIT 1
            )
            SELECT UPPER(TRIM(d.state_name)) AS state_name,
                   COALESCE(SUM(br.electors), 0)::bigint AS electors,
                   COALESCE(SUM(br.votes_polled), 0)::bigint AS votes_polled,
                   COALESCE(SUM(br.valid_votes), 0)::bigint AS valid_votes
            FROM districts d
            JOIN ac a ON a.district_code = d.district_code
            JOIN election_booths eb ON eb.ac_no = a.ac_no
            JOIN latest_elec le ON le.election_id = eb.election_id
            LEFT JOIN booth_results br ON br.booth_id = eb.booth_id
            WHERE d.state_name IS NOT NULL
            GROUP BY UPPER(TRIM(d.state_name))
        """, election_year)
        party_by_state: dict[Any, dict[str, int]] = {}
        party_available = await _party_votes_loaded(session)
        if party_available:
            party_by_state = await _party_totals_by_key(
                session, group_by="state", election_year=election_year
            )
        state_stats = {}
        for row in rows:
            polled = row["votes_polled"] or 0
            party_fields = _derive_party_fields(
                party_by_state.get(row["state_name"]),
                polled,
                available=party_available and row["state_name"] in party_by_state,
            )
            state_stats[row["state_name"]] = {
                "electors": row["electors"] or 0,
                "votes_polled": polled,
                "valid_votes": row["valid_votes"] or 0,
                **party_fields,
            }

        features = []
        for feature in states_data.get("features", []):
            props = dict(feature.get("properties") or {})
            sname = (props.get("STNAME") or props.get("ST_NAME") or props.get("state_name") or props.get("STATE") or "").strip().upper()
            if sname in state_stats:
                props.update(state_stats[sname])
            else:
                props.update(_derive_party_fields(None, 0, available=False))
                props["votes_polled"] = 0
                props["electors"] = 0
                props["valid_votes"] = 0
            features.append({**feature, "properties": props})
        return {**states_data, "features": features}
    except CompatibilityDataError:
        raise
    except Exception as exc:
        print("Error enriching states with votes:", exc)
        return states_data


async def districts(session: Any, state_name: str | None = None, election_year: int | None = None) -> dict[str, Any]:
    selected_districts = _load_geojson(SPECIAL_DISTRICTS_FILE)
    features = selected_districts.get("features", [])
    if state_name:
        selected_state = state_name.strip().casefold()
        features = [
            feature for feature in features
            if str(feature.get("properties", {}).get("stname", "")).strip().casefold() == selected_state
        ]

    if session is not None:
        try:
            rows = await fetch_all(session, """
                WITH latest_elec AS (
                    SELECT e.election_id, e.election_year
                    FROM elections e
                    WHERE ($1::int IS NULL OR e.election_year = $1)
                    ORDER BY e.election_year DESC, e.election_id DESC
                    LIMIT 1
                )
                SELECT d.district_code,
                       COALESCE(SUM(br.electors), 0)::bigint AS electors,
                       COALESCE(SUM(br.votes_polled), 0)::bigint AS votes_polled,
                       COALESCE(SUM(br.valid_votes), 0)::bigint AS valid_votes
                FROM districts d
                JOIN ac a ON a.district_code = d.district_code
                JOIN election_booths eb ON eb.ac_no = a.ac_no
                JOIN latest_elec le ON le.election_id = eb.election_id
                LEFT JOIN booth_results br ON br.booth_id = eb.booth_id
                GROUP BY d.district_code
            """, election_year)
            party_by_district: dict[Any, dict[str, int]] = {}
            party_available = await _party_votes_loaded(session)
            if party_available:
                party_by_district = await _party_totals_by_key(
                    session, group_by="district", election_year=election_year
                )
            dist_stats = {}
            for row in rows:
                polled = row["votes_polled"] or 0
                code = str(row["district_code"])
                party_fields = _derive_party_fields(
                    party_by_district.get(code),
                    polled,
                    available=party_available and code in party_by_district,
                )
                dist_stats[code] = {
                    "electors": row["electors"] or 0,
                    "votes_polled": polled,
                    "valid_votes": row["valid_votes"] or 0,
                    **party_fields,
                }

            enriched_features = []
            for feature in features:
                props = dict(feature.get("properties") or {})
                code = str(props.get("dtcode11") or props.get("DT_CODE") or props.get("Dist_LGD") or "").strip()
                normalized_code = code.lstrip("0") or "0"
                stats = dist_stats.get(code) or dist_stats.get(normalized_code)
                if stats:
                    props.update(stats)
                else:
                    props.update(_derive_party_fields(None, 0, available=False))
                    props["votes_polled"] = 0
                    props["electors"] = 0
                    props["valid_votes"] = 0
                enriched_features.append({**feature, "properties": props})
            features = enriched_features
        except CompatibilityDataError:
            raise
        except Exception as exc:
            print("Error enriching districts with votes:", exc)

    return {
        **selected_districts,
        "features": features,
    }


async def assemblies(
    session: Any,
    district_name: str | None = None,
    district_code: str | None = None,
    election_year: int | None = None,
) -> dict[str, Any]:
    """Return assembly boundaries from PostGIS, optionally filtered by district, with latest election party votes."""
    if session is None:
        raise RuntimeError("DATABASE_URL is required for assembly data")
    rows = await fetch_all(session,
        """WITH latest_elec AS (
               SELECT e.election_id, e.election_year
               FROM elections e
               WHERE ($3::int IS NULL OR e.election_year = $3)
               ORDER BY e.election_year DESC, e.election_id DESC
               LIMIT 1
           ), ac_votes AS (
               SELECT eb.ac_no,
                      COALESCE(SUM(br.electors), 0)::bigint AS electors,
                      COALESCE(SUM(br.votes_polled), 0)::bigint AS votes_polled,
                      COALESCE(SUM(br.valid_votes), 0)::bigint AS valid_votes
               FROM election_booths eb
               JOIN latest_elec le ON le.election_id = eb.election_id
               LEFT JOIN booth_results br ON br.booth_id = eb.booth_id
               GROUP BY eb.ac_no
           )
           SELECT a.ac_no, COALESCE(a.geojson_name, a.name) AS name,
                  a.district_code, d.name AS district_name,
                  ST_AsGeoJSON(ST_Force2D(a.gis_boundary)) AS geometry,
                  v.electors, v.votes_polled, v.valid_votes
           FROM ac a
           LEFT JOIN districts d USING (district_code)
           LEFT JOIN ac_votes v ON v.ac_no = a.ac_no
           WHERE ($1::text IS NULL OR lower(d.name) = lower($1))
             AND ($2::text IS NULL OR d.district_code::text = $2)
           ORDER BY a.ac_no""",
        district_name,
        district_code,
        election_year,
    )
    party_by_ac: dict[Any, dict[str, int]] = {}
    party_available = await _party_votes_loaded(session)
    if party_available:
        party_by_ac = await _party_totals_by_key(
            session, group_by="ac", election_year=election_year
        )
    features = []
    for row in rows:
        polled = row["votes_polled"] or 0
        electors = row["electors"] or 0
        ac_key = row["ac_no"]
        party_fields = _derive_party_fields(
            party_by_ac.get(ac_key),
            polled,
            available=party_available and ac_key in party_by_ac,
        )

        features.append({
            "type": "Feature",
            "geometry": json.loads(row["geometry"]) if row["geometry"] else None,
            "properties": {
                "ac_no": row["ac_no"],
                "ac_name": row["name"],
                "name": row["name"],
                "district_code": row["district_code"],
                "district_name": row["district_name"],
                "electors": electors,
                "votes_polled": polled,
                "valid_votes": row["valid_votes"] or 0,
                **party_fields,
            },
        })
    return {
        "type": "FeatureCollection",
        "features": features,
    }


async def villages(session: Any, ac_no: str, election_year: int | None = None) -> dict[str, Any]:
    if session is None:
        raise RuntimeError("DATABASE_URL is required for village data")
    stem_sql = _village_boundary_stem_sql("vb.name")
    # Spatial screening vs AC reference boundary (Budhana-style; applies to every AC).
    spatial_rows = await fetch_all(session, """
        WITH reference AS MATERIALIZED (
            SELECT ST_MakeValid(gis_boundary) AS geometry FROM ac WHERE ac_no::text=$1
        ), parcels AS MATERIALIZED (
            SELECT objectid, ST_MakeValid(gis_object) AS geometry FROM village_boundaries
            WHERE ac_no::text=$1 AND ($1 <> '11' OR name !~ '^Locality [0-9]+$')
        )
        SELECT b.objectid,
          CASE WHEN ST_CoveredBy(b.geometry,a.geometry) THEN 100.0
               WHEN NOT ST_Intersects(b.geometry,a.geometry) THEN 0.0
               ELSE 100.0 * ST_Area(ST_CollectionExtract(
                 ST_Intersection(b.geometry,a.geometry),3)::geography)
                 / NULLIF(ST_Area(b.geometry::geography),0)
          END AS overlap_pct
        FROM parcels b CROSS JOIN reference a
    """, str(ac_no))
    ac_spatial: dict[int, Any] = {int(r["objectid"]): r["overlap_pct"] for r in spatial_rows}
    # Prefer settlement label over RF / Reserved Forest suffix variants when merging.
    preferred_name_sql = """COALESCE(
                      MIN(vb.name) FILTER (
                          WHERE NULLIF(TRIM(vb.name), '') IS NOT NULL
                            AND lower(trim(vb.name)) !~* '(^|[[:space:]])(r\\.?[[:space:]]*f\\.?|reserved[[:space:]]+forest)[[:space:]]*$'
                      ),
                      MIN(vb.name)
                  )"""
    rows = await fetch_all(session,
        f"""WITH latest_elec AS (
               SELECT e.election_id
               FROM elections e
               JOIN election_booths eb ON eb.election_id = e.election_id
               WHERE eb.ac_no::text = $1
                 AND ($2::int IS NULL OR e.election_year = $2)
               ORDER BY e.election_year DESC, e.election_id DESC
               LIMIT 1
           ), vb_grouped AS (
               SELECT MIN(vb.objectid) AS objectid,
                      {stem_sql} AS norm_name,
                      vb.ac_no,
                      {preferred_name_sql} AS name,
                      MIN(vb.alternate_name) AS alternate_name,
                      MIN(vb.vil_lgd) AS vil_lgd,
                      array_agg(DISTINCT vb.district_code) AS district_codes,
                      array_agg(DISTINCT d.name ORDER BY d.name) AS district_names,
                      MAX(v.sentiment) AS sentiment,
                      ST_AsGeoJSON(ST_Force2D(ST_Multi(ST_CollectionExtract(ST_Collect(DISTINCT vb.gis_object), 3)))) AS geometry,
                      array_agg(DISTINCT vb.objectid ORDER BY vb.objectid) AS source_objectids
               FROM village_boundaries vb
               JOIN districts d USING (district_code)
               LEFT JOIN villages v ON v.village_id = vb.village_id
               WHERE vb.ac_no::text = $1
                 AND ($1 <> '11' OR vb.name !~ '^Locality [0-9]+$')
               GROUP BY vb.ac_no, {stem_sql}
           ), v_distinct_links AS (
               SELECT DISTINCT
                      {stem_sql} AS norm_name,
                      COALESCE(l.village_id, vb.village_id) AS village_id
               FROM village_boundaries vb
               LEFT JOIN village_boundary_village_links l ON l.boundary_objectid = vb.objectid
               WHERE vb.ac_no::text = $1 AND COALESCE(l.village_id, vb.village_id) IS NOT NULL
           ), v_votes AS (
               SELECT vl.norm_name,
                      array_agg(DISTINCT vl.village_id ORDER BY vl.village_id) AS village_ids,
                      COUNT(DISTINCT eb.booth_id)::int AS booth_count,
                      COALESCE(SUM(br.electors), 0)::bigint AS electors,
                      COALESCE(SUM(br.votes_polled), 0)::bigint AS votes_polled,
                      COALESCE(SUM(br.valid_votes), 0)::bigint AS valid_votes
               FROM v_distinct_links vl
               JOIN election_booths eb ON eb.village_id = vl.village_id AND eb.ac_no::text = $1
               JOIN latest_elec le ON le.election_id = eb.election_id
               LEFT JOIN booth_results br ON br.booth_id = eb.booth_id
               GROUP BY vl.norm_name
           )
           SELECT g.objectid,
                  COALESCE(vv.village_ids[1], NULL) AS village_id,
                  COALESCE(vv.village_ids, ARRAY[]::bigint[]) AS village_ids,
                  g.ac_no, g.name, g.alternate_name, g.vil_lgd, g.district_codes, g.district_names,
                  g.sentiment, g.geometry, g.source_objectids,
                  COALESCE(vv.booth_count, 0) AS booth_count,
                  (vv.norm_name IS NOT NULL) AS has_booth_mapping,
                  COALESCE(vv.electors, 0) AS electors,
                  COALESCE(vv.votes_polled, 0) AS votes_polled,
                  COALESCE(vv.valid_votes, 0) AS valid_votes
           FROM vb_grouped g
           -- Always return AC village_boundaries. Empty urban seats (e.g. Saharanpur Nagar
           -- AC3) have no election_booths but still need ward polygons on the map.
           -- FE styles has_booth_mapping=false and hides no-booth outside_ac_reference.
           LEFT JOIN v_votes vv ON vv.norm_name = g.norm_name
           ORDER BY g.name, g.objectid""",
        str(ac_no),
        election_year,
    )

    # Fetch issues reported in this AC
    issue_rows = await fetch_all(session,
        """SELECT c.cid, c.summary, c.feedback, c.category, c.created_at,
                  COALESCE(c.village_id, ss.village_id) AS village_id,
                  COALESCE(v.name, 'Village ' || COALESCE(c.village_id, ss.village_id)) AS village_name,
                  ss.name AS contact_name,
                  ss.phone AS contact_phone
           FROM public."call" c
           LEFT JOIN sampark_sutra ss ON ss.sid = c.sid
           LEFT JOIN villages v ON v.village_id = COALESCE(c.village_id, ss.village_id)
           WHERE COALESCE(c.ac_no, ss.ac_no)::text = $1
             AND c.flag IN ('true', '1', 'yes', 'problem', 'substantive')
           ORDER BY c.created_at DESC, c.cid DESC""",
        str(ac_no),
    )
    issues_by_vid: dict[int, list[dict[str, Any]]] = {}
    issues_by_norm_name: dict[str, list[dict[str, Any]]] = {}
    matched_cids: set[int] = set()

    for i_row in issue_rows:
        i_dict = {
            "report_id": i_row["cid"],
            "occurred_at": i_row["created_at"].isoformat() if i_row["created_at"] else None,
            "summary": i_row["summary"],
            "feedback": i_row["feedback"],
            "category": i_row["category"],
            "village_id": i_row["village_id"],
            "village_name": i_row["village_name"],
            "contact_name": i_row["contact_name"],
            "contact_phone": i_row["contact_phone"],
        }
        vid = i_row["village_id"]
        if vid is not None:
            issues_by_vid.setdefault(int(vid), []).append(i_dict)
        vname = i_row["village_name"]
        if vname:
            norm_vn = re.sub(r'[^a-zA-Z0-9\u0900-\u097F]', '', str(vname)).lower()
            if norm_vn:
                issues_by_norm_name.setdefault(norm_vn, []).append(i_dict)

    party_by_village: dict[Any, dict[str, int]] = {}
    party_available = await _party_votes_loaded(session)
    if party_available:
        party_by_village = await _party_totals_by_key(
            session,
            group_by="village",
            election_year=election_year,
            ac_no=str(ac_no),
        )

    features = []
    for row in rows:
        polled = row["votes_polled"] or 0
        electors = row["electors"] or 0
        village_party = _empty_party_map()
        has_village_party = False
        for vid in (row["village_ids"] or []):
            bucket = party_by_village.get(vid) or party_by_village.get(int(vid))
            if not bucket:
                continue
            has_village_party = True
            for party, count in bucket.items():
                village_party[party] = village_party.get(party, 0) + int(count or 0)
        party_fields = _derive_party_fields(
            village_party if has_village_party else None,
            polled,
            available=party_available and has_village_party,
        )

        # Match issues to this boundary feature
        v_matched_issues: list[dict[str, Any]] = []
        seen_cids: set[int] = set()

        for vid in (row["village_ids"] or []):
            for iss in issues_by_vid.get(int(vid), []):
                if iss["report_id"] not in seen_cids:
                    seen_cids.add(iss["report_id"])
                    v_matched_issues.append(iss)
                    matched_cids.add(iss["report_id"])

        if row["village_id"] and row["village_id"] not in (row["village_ids"] or []):
            for iss in issues_by_vid.get(int(row["village_id"]), []):
                if iss["report_id"] not in seen_cids:
                    seen_cids.add(iss["report_id"])
                    v_matched_issues.append(iss)
                    matched_cids.add(iss["report_id"])

        for r_name in [row["name"], row["alternate_name"]]:
            if not r_name:
                continue
            norm_r = re.sub(r'[^a-zA-Z0-9\u0900-\u097F]', '', str(r_name)).lower()
            if not norm_r:
                continue
            for iss in issues_by_norm_name.get(norm_r, []):
                if iss["report_id"] not in seen_cids:
                    seen_cids.add(iss["report_id"])
                    v_matched_issues.append(iss)
                    matched_cids.add(iss["report_id"])
            if len(norm_r) >= 4:
                for norm_vn, iss_list in issues_by_norm_name.items():
                    if len(norm_vn) >= 4 and (norm_vn in norm_r or norm_r in norm_vn):
                        for iss in iss_list:
                            if iss["report_id"] not in seen_cids:
                                seen_cids.add(iss["report_id"])
                                v_matched_issues.append(iss)
                                matched_cids.add(iss["report_id"])

        features.append({
            "type": "Feature",
            "geometry": json.loads(row["geometry"]) if row["geometry"] else None,
            "properties": {
                "village_id": row["village_id"],
                "village_ids": row["village_ids"] or [],
                "objectid": row["objectid"],
                "ac_no": row["ac_no"],
                "village_name": row["name"],
                "name": row["name"],
                "alternate_name": row["alternate_name"],
                "vil_lgd": row["vil_lgd"],
                "district_codes": row["district_codes"],
                "district_names": row["district_names"],
                "source_objectids": row["source_objectids"],
                "sentiment": row["sentiment"],
                "booth_count": int(row["booth_count"] or 0),
                "has_booth_mapping": bool(row["has_booth_mapping"]),
                "electors": electors,
                "votes_polled": polled,
                "valid_votes": row["valid_votes"] or 0,
                **party_fields,
                "issues_count": len(v_matched_issues),
                "issues": v_matched_issues,
                "has_issues": len(v_matched_issues) > 0,
            },
        })

    for feature in features:
        props = feature["properties"]
        overlaps = [float(ac_spatial[oid]) for oid in (props.get("source_objectids") or [])
                    if ac_spatial.get(oid) is not None]
        overlap = min(overlaps) if overlaps else None
        spatial_status = (
            "unassessed" if overlap is None else
            "outside_ac_reference" if overlap < 1 else
            "boundary_discrepancy" if overlap < 95 else
            "inside_ac_reference"
        )
        props["ac_overlap_pct"] = round(overlap, 6) if overlap is not None else None
        props["spatial_status"] = spatial_status
        if str(ac_no) == "11":
            props.update({
                "geometry_verification": "unverified",
                "geometry_role": "reference_boundary",
                "verification_note": "Village identity and historical boundary alignment require review; overlap is screening only.",
            })
        elif spatial_status in ("outside_ac_reference", "boundary_discrepancy") and not props.get("has_booth_mapping"):
            props["geometry_verification"] = "unverified"
            props["verification_note"] = (
                "Polygon poorly fits the AC reference boundary and has no booth mapping; treat as suspect GIS."
            )

    # Add features for issue villages in this AC that had no polygon boundary
    unmatched_issues_by_vid: dict[int, list[dict[str, Any]]] = {}
    for i_row in issue_rows:
        if i_row["cid"] not in matched_cids:
            vid = i_row["village_id"] or 0
            unmatched_issues_by_vid.setdefault(vid, []).append({
                "report_id": i_row["cid"],
                "occurred_at": i_row["created_at"].isoformat() if i_row["created_at"] else None,
                "summary": i_row["summary"],
                "feedback": i_row["feedback"],
                "category": i_row["category"],
                "village_id": i_row["village_id"],
                "village_name": i_row["village_name"],
                "contact_name": i_row["contact_name"],
                "contact_phone": i_row["contact_phone"],
            })

    for uv_id, uv_issues in unmatched_issues_by_vid.items():
        uv_name = uv_issues[0]["village_name"] or f"Village {uv_id}"
        features.append({
            "type": "Feature",
            "geometry": None,
            "properties": {
                "village_id": uv_id,
                "village_ids": [uv_id] if uv_id else [],
                "objectid": uv_id if uv_id else (900000 + len(features)),
                "ac_no": str(ac_no),
                "village_name": uv_name,
                "name": uv_name,
                "alternate_name": None,
                "vil_lgd": None,
                "district_codes": [],
                "district_names": [],
                "source_objectids": [],
                "sentiment": None,
                "booth_count": 0,
                "has_booth_mapping": False,
                "electors": 0,
                "votes_polled": 0,
                "valid_votes": 0,
                **_derive_party_fields(None, 0, available=False),
                "issues_count": len(uv_issues),
                "issues": uv_issues,
                "has_issues": True,
            },
        })

    return {
        "type": "FeatureCollection",
        "features": features,
    }


async def call_reports(
    session: Any,
    state: str | None = None,
    district_code: str | None = None,
    ac_no: str | None = None,
    village_ids: list[int] | None = None,
    level: str = "state",
    limit: int = 100,
    only_issues: bool = False,
) -> list[dict[str, Any]]:
    """Return substantive call reports for any selected geography, newest first."""
    if session is None:
        raise RuntimeError("DATABASE_URL is required for call reports")
    bounded_limit = min(max(int(limit), 1), 250)
    rows = await fetch_all(session,
        """SELECT c.cid, c.provider, c.provider_call_id, c.created_at,
                  c.summary, c.category, c.feedback, c.flag,
                  COALESCE(c.ac_no, ss.ac_no) AS ac_no,
                  COALESCE(c.village_id, ss.village_id) AS village_id,
                  a.name AS ac_name, d.name AS district_name,
                  COALESCE(v.name, vb.name) AS village_name,
                  ss.name AS contact_name,
                  ss.phone AS contact_phone
           FROM public."call" c
           LEFT JOIN sampark_sutra ss ON ss.sid = c.sid
           JOIN ac a ON a.ac_no = COALESCE(c.ac_no, ss.ac_no)
           LEFT JOIN districts d ON d.district_code = a.district_code
           LEFT JOIN villages v ON v.village_id = COALESCE(c.village_id, ss.village_id)
           LEFT JOIN LATERAL (
               SELECT MIN(vb.name) AS name
               FROM village_boundaries vb
               WHERE vb.village_id = COALESCE(c.village_id, ss.village_id)
                 AND vb.ac_no = COALESCE(c.ac_no, ss.ac_no)
           ) vb ON TRUE
           WHERE ($1::text IS NULL OR lower(d.state_name) = lower($1))
             AND ($2::text IS NULL OR d.district_code::text = $2)
             AND ($3::text IS NULL OR COALESCE(c.ac_no, ss.ac_no)::text = $3)
             AND ($4::text <> 'village' OR (
                 COALESCE(array_length($5::bigint[], 1), 0) > 0
                 AND COALESCE(c.village_id, ss.village_id) = ANY($5::bigint[])
             ))
             AND ($7::boolean IS FALSE OR c.flag IN ('true', '1', 'yes', 'problem', 'substantive'))
           ORDER BY c.created_at DESC, c.cid DESC
           LIMIT $6""",
        state, district_code, ac_no, level, village_ids or [], bounded_limit, only_issues,
    )
    return [
        {"report_id": row["cid"], "provider": row["provider"],
         "call_id": row["provider_call_id"], "occurred_at": row["created_at"].isoformat() if row["created_at"] else None,
         "issue": row["summary"], "category": row["category"],
         "has_problem": str(row["flag"] or "").lower() in ("true", "1", "yes", "problem", "substantive"),
         "feedback": row["feedback"], "ac_no": row["ac_no"], "village_id": row["village_id"],
         "area": row["village_name"] or row["ac_name"],
         "district": row["district_name"],
         "contact_name": row["contact_name"],
         "contact_phone": row["contact_phone"]}
        for row in rows
    ]


async def assembly_dashboard(session: Any, ac_no: str, election_year: int | None = None) -> dict[str, Any] | None:
    if session is None:
        raise RuntimeError("DATABASE_URL is required for dashboard metrics")
    row = await fetch_one(session,
        """WITH selected_ac AS (
               SELECT ac_no, name, geojson_name, district_code FROM ac WHERE ac_no::text = $1 LIMIT 1
           ), latest_election AS (
               SELECT e.election_id, e.election_year, e.election_name
               FROM elections e JOIN election_booths eb USING (election_id)
               WHERE eb.ac_no::text = $1
                 AND ($2::int IS NULL OR e.election_year = $2)
               ORDER BY e.election_year DESC, e.election_id DESC LIMIT 1
           ), metrics AS (
               SELECT COUNT(DISTINCT eb.booth_id)::bigint AS booth_records,
                      COALESCE(SUM(br.electors), 0)::bigint AS electors,
                      COALESCE(SUM(br.votes_polled), 0)::bigint AS total_votes,
                      COALESCE(SUM(br.valid_votes), 0)::bigint AS valid_votes
               FROM latest_election le
               JOIN election_booths eb ON eb.election_id = le.election_id AND eb.ac_no::text = $1
               LEFT JOIN booth_results br USING (booth_id)
           )
           SELECT sa.ac_no, COALESCE(sa.geojson_name,sa.name) AS ac_name, le.election_year, le.election_name,
                  d.name AS district_name,
                  m.booth_records, m.electors, m.total_votes, m.valid_votes
           FROM selected_ac sa LEFT JOIN latest_election le ON TRUE CROSS JOIN metrics m
           LEFT JOIN districts d ON d.district_code=sa.district_code""",
        str(ac_no),
        election_year,
    )
    if row is None:
        return None
    total = row["total_votes"] or 0
    electors = row["electors"] or 0
    bjp = 0
    rld = 0
    party_available = await _party_votes_loaded(session)
    if party_available:
        party_by_ac = await _party_totals_by_key(
            session, group_by="ac", election_year=election_year, ac_no=str(ac_no)
        )
        # Keys may be int or match ac_no type from Postgres.
        bucket = party_by_ac.get(row["ac_no"])
        if bucket is None and str(row["ac_no"]).isdigit():
            bucket = party_by_ac.get(int(row["ac_no"]))
        if bucket:
            bjp = int(bucket.get("BJP") or 0)
            rld = int(bucket.get("RLD") or 0)
    unavailable_band = {"booths": None, "percent": None}
    return {
        "overview": {"ac_no": row["ac_no"], "ac_name": row["ac_name"], "district_name": row["district_name"],
                     "election_year": row["election_year"], "election_name": row["election_name"]},
        # The source schema has no booth-band classification, so keep these
        # slots null for the current dashboard.
        "party_band_summary": {party: {band: dict(unavailable_band) for band in ("Red", "Amber", "Yellow", "Green")}
                               for party in ("BJP", "RLD")},
        "electors": electors,
        "party_data_available": bool(party_available and (bjp or rld)),
        "data_checks": {"booth_records": row["booth_records"] or 0, "total_votes": total,
                        "valid_votes": row["valid_votes"] or 0,
                        "bjp_votes": bjp, "bjp_vote_share": round(100 * bjp / total, 2) if total and party_available else None,
                        "rld_votes": rld, "rld_vote_share": round(100 * rld / total, 2) if total and party_available else None},
    }


async def poll_results(
    session: Any,
    state_name: str | None = None,
    district_code: str | None = None,
    ac_no: str | None = None,
    village_id: int | None = None,
    level: str = "state",
    election_year: int | None = None,
    village_ids: list[int] | None = None,
    summary_only: bool = False,
) -> dict[str, Any]:
    """Aggregate the latest available election results for a hierarchy scope."""
    if session is None:
        raise RuntimeError("DATABASE_URL is required for poll results")
    row = await fetch_one(session,
        """WITH scoped_booths AS (
               SELECT eb.election_id, eb.booth_id
               FROM election_booths eb
               JOIN ac a USING (ac_no)
               JOIN districts d USING (district_code)
               WHERE ($1::text IS NULL OR lower(d.state_name) = lower($1))
                 AND ($2::text IS NULL OR d.district_code::text = $2)
                 AND ($3::text IS NULL OR eb.ac_no::text = $3)
                 AND ($4::text <> 'village' OR (
                     COALESCE(array_length($6::bigint[], 1), 0) > 0
                     AND eb.village_id = ANY($6::bigint[])
                 ))
           ), latest_election AS (
               SELECT e.election_id, e.election_year, e.election_type, e.election_name
               FROM elections e
               WHERE EXISTS (SELECT 1 FROM scoped_booths sb WHERE sb.election_id = e.election_id)
                 AND ($5::int IS NULL OR e.election_year = $5)
               ORDER BY e.election_year DESC, e.election_id DESC
               LIMIT 1
           )
           SELECT le.election_id, le.election_year, le.election_type, le.election_name,
                  COUNT(sb.booth_id)::bigint AS booth_records,
                  COUNT(br.booth_id)::bigint AS booths_with_results,
                  COALESCE(SUM(br.electors), 0)::bigint AS electors,
                  COALESCE(SUM(br.votes_polled), 0)::bigint AS votes_polled,
                  COALESCE(SUM(br.valid_votes), 0)::bigint AS valid_votes,
                  COALESCE(SUM(br.votes_nota), 0)::bigint AS votes_nota,
                  COALESCE(SUM(br.votes_other_nota), 0)::bigint AS votes_other_nota
           FROM latest_election le
           LEFT JOIN scoped_booths sb ON sb.election_id = le.election_id
           LEFT JOIN booth_results br USING (booth_id)
           GROUP BY le.election_id, le.election_year, le.election_type, le.election_name""",
        state_name,
        district_code,
        ac_no,
        level,
        election_year,
        village_ids or ([village_id] if village_id is not None else None),
    )

    effective_village_ids = village_ids or ([village_id] if village_id is not None else None)
    scoped_issues: list[dict[str, Any]] = []
    if not summary_only:
        scoped_issues_rows = await fetch_all(session,
            """SELECT c.cid, c.created_at, c.summary, c.category, c.feedback,
                      COALESCE(c.ac_no, ss.ac_no) AS ac_no,
                      COALESCE(c.village_id, ss.village_id) AS village_id,
                      a.name AS ac_name,
                      COALESCE(v.name, 'Village ' || COALESCE(c.village_id, ss.village_id)) AS village_name,
                      ss.name AS contact_name,
                      ss.phone AS contact_phone
               FROM public."call" c
               LEFT JOIN sampark_sutra ss ON ss.sid = c.sid
               LEFT JOIN villages v ON v.village_id = COALESCE(c.village_id, ss.village_id)
               LEFT JOIN ac a ON a.ac_no = COALESCE(c.ac_no, ss.ac_no)
               LEFT JOIN districts d ON d.district_code = a.district_code
               WHERE c.flag IN ('true', '1', 'yes', 'problem', 'substantive')
                 AND ($1::text IS NULL OR lower(d.state_name) = lower($1))
                 AND ($2::text IS NULL OR d.district_code::text = $2)
                 AND ($3::text IS NULL OR COALESCE(c.ac_no, ss.ac_no)::text = $3)
                 AND ($4::text <> 'village' OR (
                     COALESCE(array_length($5::bigint[], 1), 0) > 0
                     AND COALESCE(c.village_id, ss.village_id) = ANY($5::bigint[])
                 ))
               ORDER BY c.created_at DESC, c.cid DESC
               LIMIT 100""",
            state_name,
            district_code,
            ac_no,
            level,
            effective_village_ids,
        )
        scoped_issues = [
            {
                "report_id": r["cid"],
                "occurred_at": r["created_at"].isoformat() if r["created_at"] else None,
                "summary": r["summary"],
                "category": r["category"],
                "feedback": r["feedback"],
                "ac_no": str(r["ac_no"]) if r["ac_no"] is not None else None,
                "ac_name": r["ac_name"],
                "village_id": r["village_id"],
                "village_name": r["village_name"],
                "contact_name": r["contact_name"],
                "contact_phone": r["contact_phone"],
            }
            for r in scoped_issues_rows
        ]

    if row is None:
        return {
            "election": None,
            "booth_records": 0,
            "booths_with_results": 0,
            "electors": 0,
            "votes_polled": 0,
            "valid_votes": 0,
            "party_votes": [],
            "party_data_available": False,
            "booths": [],
            "issues_count": len(scoped_issues),
            "issues": scoped_issues,
        }

    total_votes = row["votes_polled"] or 0
    party_available = False if summary_only else await _party_votes_loaded(session)
    party_totals = _empty_party_map()
    if party_available:
        # Scope party totals to the same geography used for turnout.
        if level == "village" and effective_village_ids:
            buckets = await _party_totals_by_key(
                session,
                group_by="village",
                election_year=election_year or row["election_year"],
                village_ids=list(effective_village_ids),
                ac_no=ac_no,
            )
            for bucket in buckets.values():
                for party, count in bucket.items():
                    party_totals[party] = party_totals.get(party, 0) + int(count or 0)
        elif level == "ac" and ac_no:
            buckets = await _party_totals_by_key(
                session,
                group_by="ac",
                election_year=election_year or row["election_year"],
                ac_no=str(ac_no),
            )
            for bucket in buckets.values():
                for party, count in bucket.items():
                    party_totals[party] = party_totals.get(party, 0) + int(count or 0)
        elif level == "district" and district_code:
            buckets = await _party_totals_by_key(
                session,
                group_by="district",
                election_year=election_year or row["election_year"],
            )
            code = str(district_code)
            bucket = buckets.get(code) or buckets.get(code.lstrip("0") or "0")
            if bucket:
                party_totals = bucket
        else:
            buckets = await _party_totals_by_key(
                session,
                group_by="state",
                election_year=election_year or row["election_year"],
            )
            if state_name:
                key = state_name.strip().upper()
                bucket = buckets.get(key)
                if bucket:
                    party_totals = bucket
            else:
                for bucket in buckets.values():
                    for party, count in bucket.items():
                        party_totals[party] = party_totals.get(party, 0) + int(count or 0)

    candidate_parties = [(party, int(party_totals.get(party) or 0)) for party in PARTY_ABBREVS]
    nota_votes = int(row["votes_nota"] or row["votes_other_nota"] or 0)
    if nota_votes > 0:
        candidate_parties.append(("NOTA", nota_votes))
    parties = [p for p in candidate_parties if p[1] > 0]
    parties.sort(key=lambda p: -p[1])
    # Party shares UI is only meaningful when verified booth_votes rows exist.
    # NOTA alone comes from booth_results.votes_nota and must not flip
    # party_data_available — otherwise empty NF party tables look "loaded".
    verified_party_rows = [p for p in parties if p[0] != "NOTA"]
    party_data_available = bool(party_available and verified_party_rows)
    # Do not invent placeholder BJP/RLD rows when turnout exists but party
    # candidate votes were never loaded into Better NF tables.

    booths_list: list[dict[str, Any]] = []
    booth_party_by_id: dict[Any, list[dict[str, Any]]] = {}
    if level == "village" and effective_village_ids and row["election_id"]:
        booth_rows = await fetch_all(session,
            """SELECT eb.booth_id,
                      eb.booth_no::text AS booth_no,
                      COALESCE(NULLIF(trim(ps.name), ''), 'Booth ' || eb.booth_no) AS station_name,
                      NULLIF(trim(eb.booth_name), '') AS booth_name,
                      eb.village_id,
                      COALESCE(v.name, 'Unassigned') AS village_name,
                      COALESCE(br.electors, 0) AS electors,
                      COALESCE(br.votes_polled, 0) AS votes_polled,
                      COALESCE(br.valid_votes, 0) AS valid_votes,
                      COALESCE(br.votes_nota, br.votes_other_nota, 0) AS votes_nota
               FROM election_booths eb
               LEFT JOIN polling_stations ps ON ps.ps_id = eb.ps_id
               LEFT JOIN villages v ON v.village_id = eb.village_id
               LEFT JOIN booth_results br ON br.booth_id = eb.booth_id
               WHERE eb.election_id = $1
                 AND eb.village_id = ANY($2::bigint[])
               ORDER BY eb.booth_no NULLS LAST,
                        eb.booth_no,
                        eb.booth_id""",
            row["election_id"],
            effective_village_ids,
        )
        if party_available and await _party_vote_source(session) == "legacy":
            booth_party_rows = await fetch_all(session,
                """SELECT eb.booth_id, p.party, p.votes
                   FROM election_booths eb JOIN booth_results br USING (booth_id)
                   CROSS JOIN LATERAL (VALUES ('BJP', br.votes_bjp), ('RLD', br.votes_rld), ('SP', br.votes_samajwadi), ('BSP', br.votes_bsp), ('INC', br.votes_inc), ('AAP', br.votes_aap), ('AIMIM', br.votes_aimim), ('ASP', br.votes_asp), ('IND', br.votes_ind)) p(party,votes)
                   WHERE eb.election_id=$1 AND eb.village_id = ANY($2::bigint[]) AND p.votes IS NOT NULL""",
                row["election_id"], effective_village_ids)
            for pr in booth_party_rows:
                booth_party_by_id.setdefault(pr["booth_id"], []).append(
                    {"party":pr["party"],"votes":int(pr["votes"])})
        elif party_available:
            booth_party_rows = await fetch_all(
                session,
                """SELECT bv.booth_id,
                          COALESCE(p.abbreviation, 'IND') AS party,
                          COALESCE(SUM(bv.votes), 0)::bigint AS votes
                   FROM booth_votes bv
                   JOIN election_booths eb ON eb.booth_id = bv.booth_id
                   JOIN election_candidates ec
                     ON ec.election_candidate_id = bv.election_candidate_id
                    AND ec.election_id = eb.election_id
                    AND ec.ac_no = eb.ac_no
                   LEFT JOIN parties p ON p.party_id = ec.party_id
                   WHERE eb.election_id = $1
                     AND eb.village_id = ANY($2::bigint[])
                   GROUP BY bv.booth_id, COALESCE(p.abbreviation, 'IND')""",
                row["election_id"],
                effective_village_ids,
            )
            for pr in booth_party_rows:
                booth_party_by_id.setdefault(pr["booth_id"], []).append(
                    {"party": pr["party"], "votes": int(pr["votes"] or 0)}
                )
    elif level == "ac" and ac_no and row["election_id"]:
        booth_rows = await fetch_all(session,
            """SELECT eb.booth_id,
                      eb.booth_no::text AS booth_no,
                      COALESCE(NULLIF(trim(ps.name), ''), 'Booth ' || eb.booth_no) AS station_name,
                      NULLIF(trim(eb.booth_name), '') AS booth_name,
                      eb.village_id,
                      COALESCE(v.name, 'Unassigned') AS village_name,
                      COALESCE(br.electors, 0) AS electors,
                      COALESCE(br.votes_polled, 0) AS votes_polled,
                      COALESCE(br.valid_votes, 0) AS valid_votes,
                      COALESCE(br.votes_nota, br.votes_other_nota, 0) AS votes_nota
               FROM election_booths eb
               LEFT JOIN polling_stations ps ON ps.ps_id = eb.ps_id
               LEFT JOIN villages v ON v.village_id = eb.village_id
               LEFT JOIN booth_results br ON br.booth_id = eb.booth_id
               WHERE eb.election_id = $1
                 AND eb.ac_no::text = $2
               ORDER BY eb.booth_no NULLS LAST,
                        eb.booth_no,
                        eb.booth_id""",
            row["election_id"],
            str(ac_no),
        )
        if party_available and await _party_vote_source(session) == "legacy":
            booth_party_rows = await fetch_all(session,
                """SELECT eb.booth_id, p.party, p.votes
                   FROM election_booths eb JOIN booth_results br USING (booth_id)
                   CROSS JOIN LATERAL (VALUES ('BJP', br.votes_bjp), ('RLD', br.votes_rld), ('SP', br.votes_samajwadi), ('BSP', br.votes_bsp), ('INC', br.votes_inc), ('AAP', br.votes_aap), ('AIMIM', br.votes_aimim), ('ASP', br.votes_asp), ('IND', br.votes_ind)) p(party,votes)
                   WHERE eb.election_id=$1 AND eb.ac_no::text = $2 AND p.votes IS NOT NULL""",
                row["election_id"], str(ac_no))
            for pr in booth_party_rows:
                booth_party_by_id.setdefault(pr["booth_id"], []).append(
                    {"party":pr["party"],"votes":int(pr["votes"])})
        elif party_available:
            booth_party_rows = await fetch_all(
                session,
                """SELECT bv.booth_id,
                          COALESCE(p.abbreviation, 'IND') AS party,
                          COALESCE(SUM(bv.votes), 0)::bigint AS votes
                   FROM booth_votes bv
                   JOIN election_booths eb ON eb.booth_id = bv.booth_id
                   JOIN election_candidates ec
                     ON ec.election_candidate_id = bv.election_candidate_id
                    AND ec.election_id = eb.election_id
                    AND ec.ac_no = eb.ac_no
                   LEFT JOIN parties p ON p.party_id = ec.party_id
                   WHERE eb.election_id = $1
                     AND eb.ac_no::text = $2
                   GROUP BY bv.booth_id, COALESCE(p.abbreviation, 'IND')""",
                row["election_id"],
                str(ac_no),
            )
            for pr in booth_party_rows:
                booth_party_by_id.setdefault(pr["booth_id"], []).append(
                    {"party": pr["party"], "votes": int(pr["votes"] or 0)}
                )
    else:
        booth_rows = []

    for b_row in booth_rows:
        b_electors = b_row["electors"] or 0
        b_polled = b_row["votes_polled"] or 0
        b_valid = b_row["valid_votes"] or 0
        b_total = b_valid or b_polled or 0
        b_active = []
        for entry in booth_party_by_id.get(b_row["booth_id"], []):
            p_votes = entry["votes"]
            if p_votes > 0:
                b_active.append({
                    "party": entry["party"],
                    "votes": p_votes,
                    "share_percent": round(100 * p_votes / b_total, 2) if b_total else None,
                })
        booth_verified = list(b_active)
        nota = int(b_row["votes_nota"] or 0)
        if nota > 0:
            b_active.append({
                "party": "NOTA",
                "votes": nota,
                "share_percent": round(100 * nota / b_total, 2) if b_total else None,
            })
        b_active.sort(key=lambda p: -p["votes"])

        turnout = round(100 * b_polled / b_electors, 1) if b_electors and b_polled else None

        station_name = b_row.get("station_name")
        room_label = b_row.get("booth_name")
        # Prefer room label under booth #; keep station name separate when split applied.
        display_name = room_label or station_name
        booths_list.append({
            "booth_id": b_row["booth_id"],
            "booth_no": str(b_row["booth_no"]),
            "booth_name": display_name,
            "room_label": room_label,
            "station_name": station_name,
            "village_id": b_row["village_id"],
            "village_name": b_row["village_name"],
            "electors": b_electors,
            "votes_polled": b_polled,
            "valid_votes": b_valid,
            "turnout_percent": turnout,
            "leading_party": booth_verified[0] if booth_verified else None,
            # Omit NOTA-only booth party lists when verified candidate votes are absent.
            "party_votes": b_active if (party_available and booth_verified) else [],
            "party_data_available": bool(party_available and booth_verified),
        })

    return {
        "election": {
            "election_id": row["election_id"],
            "year": row["election_year"],
            "type": row["election_type"],
            "name": row["election_name"],
        },
        "booth_records": row["booth_records"] or 0,
        "booths_with_results": row["booths_with_results"] or 0,
        "electors": row["electors"] or 0,
        "votes_polled": total_votes,
        "valid_votes": row["valid_votes"] or 0,
        "party_data_available": party_data_available,
        "vote_data_kind": "party_aggregate",
        "candidate_data_available": False,
        "candidate_data_unavailable_reason": "The legacy snapshot has no candidate-level results.",
        "party_votes": [
            {
                "party": name,
                "votes": votes or 0,
                "share_percent": round(100 * (votes or 0) / total_votes, 2) if total_votes else None,
            }
            for name, votes in (parties if party_data_available else [])
        ],
        "booths": booths_list,
        "issues_count": len(scoped_issues),
        "issues": scoped_issues,
    }


async def election_years(
    session: Any,
    state_name: str | None = None,
    district_code: str | None = None,
    ac_no: str | None = None,
    village_id: int | None = None,
    level: str = "state",
    village_ids: list[int] | None = None,
) -> list[int]:
    """Return election years with booths in the requested hierarchy scope."""
    if session is None:
        raise RuntimeError("DATABASE_URL is required for election years")
    rows = await fetch_all(session,
        """SELECT DISTINCT e.election_year
           FROM elections e
           JOIN election_booths eb USING (election_id)
           JOIN ac a USING (ac_no)
           JOIN districts d USING (district_code)
           WHERE ($1::text IS NULL OR lower(d.state_name) = lower($1))
             AND ($2::text IS NULL OR d.district_code::text = $2)
             AND ($3::text IS NULL OR eb.ac_no::text = $3)
             AND ($4::text <> 'village' OR (
                 COALESCE(array_length($5::bigint[], 1), 0) > 0
                 AND eb.village_id = ANY($5::bigint[])
             ))
           ORDER BY e.election_year DESC""",
        state_name, district_code, ac_no, level,
        village_ids or ([village_id] if village_id is not None else None),
    )
    return [row["election_year"] for row in rows]


SELECTED_16_DISTRICT_CODES = (
    132, 133, 134, 135, 137, 138, 139, 140, 141, 142, 143, 144, 145, 146, 704, 705
)

async def constituencies(session: Any, district_code: str | None = None) -> list[dict[str, Any]]:
    """Return list of constituencies for the 16 selected UP districts, optionally filtered by district."""
    if session is None:
        return []

    codes_tuple = tuple(int(c) for c in SELECTED_16_DISTRICT_CODES)
    if district_code:
        try:
            d_int = int(district_code)
            if d_int in codes_tuple:
                codes_tuple = (d_int,)
        except (ValueError, TypeError):
            pass

    codes_sql = ",".join(str(c) for c in codes_tuple)
    rows = await fetch_all(session,
        f"""SELECT a.ac_no,
                  COALESCE(a.geojson_name, a.name) AS name,
                  a.district_code,
                  COALESCE(d.name, 'District ' || a.district_code) AS district_name,
                  COUNT(eb.booth_id)::int AS booth_count
           FROM ac a
           JOIN districts d ON d.district_code = a.district_code
           LEFT JOIN election_booths eb ON eb.ac_no = a.ac_no
           WHERE a.district_code IN ({codes_sql})
           GROUP BY a.ac_no, a.geojson_name, a.name, a.district_code, d.name
           ORDER BY d.name ASC, (COUNT(eb.booth_id) > 0) DESC, a.ac_no ASC"""
    )
    return [
        {
            "ac_no": str(row["ac_no"]),
            "name": row["name"],
            "district_code": str(row["district_code"]) if row["district_code"] is not None else None,
            "district_name": row["district_name"],
            "booth_count": row["booth_count"],
        }
        for row in rows
    ]



async def calling_stats(
    session: Any,
    ac_no: str | None = None,
    village_id: int | None = None,
    district_code: str | None = None,
    include_feeds: bool = True,
) -> dict[str, Any]:
    """Return comprehensive calling telephony metrics, category breakdown, daily trends, and recent calls."""
    if session is None:
        raise RuntimeError("DATABASE_URL is required for calling stats")

    # Overall KPIs
    overall = await fetch_one(session,
        """SELECT
               COUNT(*)::int AS total_calls,
               COUNT(CASE WHEN flag IN ('true', '1', 'yes', 'problem', 'substantive') THEN 1 END)::int AS issues_reported,
               COUNT(CASE WHEN flag NOT IN ('true', '1', 'yes', 'problem', 'substantive') OR flag IS NULL THEN 1 END)::int AS clear_calls,
               COUNT(DISTINCT ac_no)::int AS acs_covered,
               COUNT(DISTINCT village_id)::int AS villages_covered,
               COUNT(DISTINCT sid)::int AS unique_contacts_called
           FROM public.\"call\""""
    )

    # Filtered KPIs if ac_no, village_id, or district_code specified
    filtered = None
    if ac_no is not None or village_id is not None or district_code is not None:
        filtered_row = await fetch_one(session,
            """SELECT
                   COUNT(*)::int AS total_calls,
                   COUNT(CASE WHEN c.flag IN ('true', '1', 'yes', 'problem', 'substantive') THEN 1 END)::int AS issues_reported,
                   COUNT(CASE WHEN c.flag NOT IN ('true', '1', 'yes', 'problem', 'substantive') OR c.flag IS NULL THEN 1 END)::int AS clear_calls,
                   COUNT(DISTINCT COALESCE(c.village_id, ss.village_id))::int AS villages_covered,
                   COUNT(DISTINCT c.sid)::int AS unique_contacts_called
               FROM public.\"call\" c
               LEFT JOIN sampark_sutra ss ON ss.sid = c.sid
               LEFT JOIN ac a ON a.ac_no = COALESCE(c.ac_no, ss.ac_no)
               LEFT JOIN districts d ON d.district_code = a.district_code
               WHERE ($1::text IS NULL OR COALESCE(c.ac_no, ss.ac_no)::text = $1)
                 AND ($2::bigint IS NULL OR COALESCE(c.village_id, ss.village_id) = $2)
                 AND ($3::text IS NULL OR d.district_code::text = $3)""",
            ac_no, village_id, district_code,
        )
        if filtered_row:
            tot = filtered_row["total_calls"]
            iss = filtered_row["issues_reported"]
            filtered = {
                "total_calls": tot,
                "issues_reported": iss,
                "clear_calls": filtered_row["clear_calls"],
                "issue_rate_percent": round(100.0 * iss / tot, 1) if tot > 0 else 0.0,
                "villages_covered": filtered_row["villages_covered"],
                "unique_contacts_called": filtered_row["unique_contacts_called"],
            }

    if not include_feeds:
        total_c = overall["total_calls"] if overall else 0
        issues_c = overall["issues_reported"] if overall else 0
        return {
            "overall": {
                "total_calls": total_c,
                "issues_reported": issues_c,
                "clear_calls": overall["clear_calls"] if overall else 0,
                "issue_rate_percent": round(100.0 * issues_c / total_c, 1) if total_c > 0 else 0.0,
                "acs_covered": overall["acs_covered"] if overall else 0,
                "villages_covered": overall["villages_covered"] if overall else 0,
                "unique_contacts_called": overall["unique_contacts_called"] if overall else 0,
            },
            "filtered": filtered,
            "categories": [],
            "daily_trends": [],
            "ac_breakdown": [],
            "recent_calls": [],
            "issues": [],
        }

    # Category distribution
    categories = await fetch_all(session,
        """SELECT COALESCE(NULLIF(trim(category), ''), 'General / Uncategorized') AS category,
                  COUNT(*)::int AS count
           FROM public.\"call\"
           GROUP BY 1
           ORDER BY count DESC"""
    )
    total_calls_all = overall["total_calls"] if overall else 0
    cat_list = [
        {
            "category": row["category"],
            "count": row["count"],
            "percentage": round(100.0 * row["count"] / total_calls_all, 1) if total_calls_all else 0.0,
        }
        for row in categories
    ]

    # Daily trends (last 30 days of activity)
    daily = await fetch_all(session,
        """SELECT TO_CHAR(created_at, 'YYYY-MM-DD') AS call_date,
                  COUNT(*)::int AS total,
                  COUNT(CASE WHEN flag IN ('true', '1', 'yes', 'problem', 'substantive') THEN 1 END)::int AS issues,
                  COUNT(CASE WHEN flag NOT IN ('true', '1', 'yes', 'problem', 'substantive') OR flag IS NULL THEN 1 END)::int AS clear
           FROM public.\"call\"
           GROUP BY 1
           ORDER BY call_date ASC"""
    )
    daily_list = [
        {
            "call_date": row["call_date"],
            "total": row["total"],
            "issues": row["issues"],
            "clear": row["clear"],
        }
        for row in daily
    ]

    # AC-wise breakdown
    ac_rows = await fetch_all(session,
        """SELECT c.ac_no,
                  COALESCE(a.name, 'AC ' || c.ac_no) AS ac_name,
                  COUNT(*)::int AS total,
                  COUNT(CASE WHEN c.flag IN ('true', '1', 'yes', 'problem', 'substantive') THEN 1 END)::int AS issues
           FROM public.\"call\" c
           LEFT JOIN ac a ON a.ac_no = c.ac_no
           WHERE c.ac_no IS NOT NULL
           GROUP BY c.ac_no, a.name
           ORDER BY total DESC"""
    )
    ac_list = [
        {
            "ac_no": str(row["ac_no"]),
            "ac_name": row["ac_name"],
            "total": row["total"],
            "issues": row["issues"],
            "clear": row["total"] - row["issues"],
        }
        for row in ac_rows
    ]

    # Dedicated Issues Feed (with caller remarks / feedback)
    issue_rows = await fetch_all(session,
        """SELECT c.cid, c.created_at, c.summary, c.category, c.feedback, c.flag,
                  COALESCE(c.ac_no, ss.ac_no) AS ac_no,
                  COALESCE(c.village_id, ss.village_id) AS village_id,
                  a.name AS ac_name,
                  d.district_code,
                  d.name AS district_name,
                  COALESCE(v.name, vb.name, 'Village ' || COALESCE(c.village_id, ss.village_id)) AS village_name,
                  ss.name AS contact_name,
                  ss.phone AS contact_phone
           FROM public.\"call\" c
           LEFT JOIN sampark_sutra ss ON ss.sid = c.sid
           LEFT JOIN ac a ON a.ac_no = COALESCE(c.ac_no, ss.ac_no)
           LEFT JOIN districts d ON d.district_code = a.district_code
           LEFT JOIN villages v ON v.village_id = COALESCE(c.village_id, ss.village_id)
           LEFT JOIN LATERAL (
               SELECT MIN(vb.name) AS name
               FROM village_boundaries vb
               WHERE vb.village_id = COALESCE(c.village_id, ss.village_id)
                 AND vb.ac_no = COALESCE(c.ac_no, ss.ac_no)
           ) vb ON TRUE
           WHERE c.flag IN ('true', '1', 'yes', 'problem', 'substantive')
             AND ($1::text IS NULL OR COALESCE(c.ac_no, ss.ac_no)::text = $1)
             AND ($2::bigint IS NULL OR COALESCE(c.village_id, ss.village_id) = $2)
             AND ($3::text IS NULL OR d.district_code::text = $3)
           ORDER BY c.created_at DESC, c.cid DESC
           LIMIT 250""",
        ac_no, village_id, district_code,
    )
    issues_list = [
        {
            "report_id": row["cid"],
            "occurred_at": row["created_at"].isoformat() if row["created_at"] else None,
            "summary": row["summary"],
            "category": row["category"],
            "feedback": row["feedback"],
            "has_problem": True,
            "ac_no": str(row["ac_no"]) if row["ac_no"] is not None else None,
            "ac_name": row["ac_name"],
            "district_code": str(row["district_code"]) if row["district_code"] is not None else None,
            "district_name": row["district_name"],
            "village_id": row["village_id"],
            "village_name": row["village_name"],
            "contact_name": row["contact_name"],
            "contact_phone": row["contact_phone"],
        }
        for row in issue_rows
    ]

    # Recent calls feed (increased limit to 100)
    recent_rows = await fetch_all(session,
        """SELECT c.cid, c.created_at, c.summary, c.category, c.feedback, c.flag,
                  COALESCE(c.ac_no, ss.ac_no) AS ac_no,
                  COALESCE(c.village_id, ss.village_id) AS village_id,
                  a.name AS ac_name,
                  d.district_code,
                  d.name AS district_name,
                  COALESCE(v.name, vb.name, 'Village ' || COALESCE(c.village_id, ss.village_id)) AS village_name,
                  ss.name AS contact_name,
                  ss.phone AS contact_phone
           FROM public.\"call\" c
           LEFT JOIN sampark_sutra ss ON ss.sid = c.sid
           LEFT JOIN ac a ON a.ac_no = COALESCE(c.ac_no, ss.ac_no)
           LEFT JOIN districts d ON d.district_code = a.district_code
           LEFT JOIN villages v ON v.village_id = COALESCE(c.village_id, ss.village_id)
           LEFT JOIN LATERAL (
               SELECT MIN(vb.name) AS name
               FROM village_boundaries vb
               WHERE vb.village_id = COALESCE(c.village_id, ss.village_id)
                 AND vb.ac_no = COALESCE(c.ac_no, ss.ac_no)
           ) vb ON TRUE
           WHERE ($1::text IS NULL OR COALESCE(c.ac_no, ss.ac_no)::text = $1)
             AND ($2::bigint IS NULL OR COALESCE(c.village_id, ss.village_id) = $2)
             AND ($3::text IS NULL OR d.district_code::text = $3)
           ORDER BY c.created_at DESC, c.cid DESC
           LIMIT 100""",
        ac_no, village_id, district_code,
    )
    recent_list = [
        {
            "report_id": row["cid"],
            "occurred_at": row["created_at"].isoformat() if row["created_at"] else None,
            "summary": row["summary"],
            "category": row["category"],
            "feedback": row["feedback"],
            "has_problem": str(row["flag"] or "").lower() in ("true", "1", "yes", "problem", "substantive"),
            "ac_no": str(row["ac_no"]) if row["ac_no"] is not None else None,
            "ac_name": row["ac_name"],
            "district_code": str(row["district_code"]) if row["district_code"] is not None else None,
            "district_name": row["district_name"],
            "village_id": row["village_id"],
            "village_name": row["village_name"],
            "contact_name": row["contact_name"],
            "contact_phone": row["contact_phone"],
        }
        for row in recent_rows
    ]

    total_c = overall["total_calls"] if overall else 0
    issues_c = overall["issues_reported"] if overall else 0
    return {
        "overall": {
            "total_calls": total_c,
            "issues_reported": issues_c,
            "clear_calls": overall["clear_calls"] if overall else 0,
            "issue_rate_percent": round(100.0 * issues_c / total_c, 1) if total_c > 0 else 0.0,
            "acs_covered": overall["acs_covered"] if overall else 0,
            "villages_covered": overall["villages_covered"] if overall else 0,
            "unique_contacts_called": overall["unique_contacts_called"] if overall else 0,
        },
        "filtered": filtered,
        "categories": cat_list,
        "daily_trends": daily_list,
        "ac_breakdown": ac_list,
        "recent_calls": recent_list,
        "issues": issues_list,
    }
