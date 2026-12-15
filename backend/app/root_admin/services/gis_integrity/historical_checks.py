"""Historical integrity, boundary-vintage, provenance & admin classification checks.

Strictly inspects actual schema tables (ac, districts, villages, village_boundaries,
ac_boundary_versions, village_boundary_versions, village_boundary_village_links,
village_boundary_csv_match_review, elections, election_booths, polling_stations).
Never reintroduces retired ward/locality tables and never fabricates missing historical data.
"""
from __future__ import annotations

import hashlib
import re
import time
from typing import Any, Callable

from .common import one, rows

AddFn = Callable[..., None]

_URBAN_NAME_RE = re.compile(
    r"\b(ward|nagar\s*palika|nagar\s*panchayat|nagar\s*nigam|town\s*area|cantonment|municipal)\b|\((np|mb|ct|npp)\)",
    re.I,
)
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def _stable_fingerprint(
    category: str,
    entity_type: str,
    entity_id: int,
    *,
    ac_no: int | None = None,
    peer_ids: list[int] | None = None,
    extra: str = "",
) -> str:
    peers = ",".join(str(x) for x in sorted(peer_ids or []))
    raw = f"{category}|{entity_type}|{entity_id}|{ac_no or ''}|{peers}|{extra}"
    return hashlib.sha256(raw.encode()).hexdigest()[:40]


def _metric(check_metrics: dict[str, Any], name: str, started: float, *, count: int = 0, error: str | None = None, **extra: Any) -> None:
    check_metrics[name] = {
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "findings": count,
        "ok": error is None,
        "error": error,
        **extra,
    }


def _norm_name(val: Any) -> str:
    return " ".join(str(val or "").strip().lower().split())


def _parse_vintage_year(raw: Any) -> int | None:
    if raw is None:
        return None
    m = _YEAR_RE.search(str(raw))
    return int(m.group(1)) if m else None


async def detect_boundary_version_inconsistencies(
    session,
    *,
    ac_no: int,
    add: AddFn,
    check_metrics: dict[str, Any],
) -> None:
    """Compare live AC & village boundaries against their latest recorded version snapshots."""
    started = time.perf_counter()
    findings = 0
    try:
        ac_ver = await one(
            session,
            """
            SELECT a.ac_no, a.name AS cur_name, a.district_code AS cur_district,
                   v.version_no, v.name AS ver_name, v.district_code AS ver_district,
                   v.change_type,
                   (a.gis_boundary IS NOT NULL AND v.gis_boundary IS NOT NULL
                    AND ST_Equals(ST_MakeValid(a.gis_boundary), ST_MakeValid(v.gis_boundary))) AS geom_equal
            FROM public.ac a
            LEFT JOIN LATERAL (
                SELECT version_no, name, district_code, gis_boundary, change_type
                FROM public.ac_boundary_versions
                WHERE ac_no = a.ac_no
                ORDER BY version_no DESC
                LIMIT 1
            ) v ON true
            WHERE a.ac_no = :ac
            """,
            ac=ac_no,
        )

        vb_count_row = await one(
            session,
            """
            SELECT count(*) AS total_boundaries,
                   count(*) FILTER (WHERE EXISTS (
                       SELECT 1 FROM public.village_boundary_versions vbv WHERE vbv.objectid = vb.objectid
                   )) AS versioned_boundaries
            FROM public.village_boundaries vb
            WHERE vb.ac_no = :ac
            """,
            ac=ac_no,
        )
        total_vb = int((vb_count_row or {}).get("total_boundaries") or 0)
        versioned_vb = int((vb_count_row or {}).get("versioned_boundaries") or 0)

        # If neither AC nor village boundary versions exist, report verification blocked / insufficient_evidence.
        if (not ac_ver or ac_ver["version_no"] is None) and total_vb > 0 and versioned_vb == 0:
            fp = _stable_fingerprint("boundary_version_baseline_missing", "ac", ac_no, ac_no=ac_no, extra="no_versions")
            add(
                "boundary_version_baseline_missing",
                "info",
                "ac",
                ac_no,
                f"AC {ac_no} lacks historical boundary version snapshots",
                {
                    "fingerprint": fp,
                    "ac_no": ac_no,
                    "total_boundaries": total_vb,
                    "versioned_boundaries": 0,
                    "verification_status": "verification_blocked",
                    "missing_evidence": [
                        "ac_boundary_versions baseline snapshot",
                        "village_boundary_versions historical snapshots",
                    ],
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "capture_baseline_boundary_versions_do_not_fabricate",
                    "note": "Authoritative boundary version history is absent for this AC; historical comparison is blocked.",
                },
                eligible=False,
                classification="insufficient_evidence",
                fingerprint=fp,
            )
            findings += 1
            _metric(check_metrics, "boundary_version_inconsistencies", started, count=findings, verification_blocked=True)
            return

        if ac_ver and ac_ver["version_no"] is not None:
            drifts = []
            if _norm_name(ac_ver["cur_name"]) != _norm_name(ac_ver["ver_name"]):
                drifts.append("name_drift")
            if ac_ver["cur_district"] != ac_ver["ver_district"]:
                drifts.append("district_code_drift")
            if ac_ver["geom_equal"] is False:
                drifts.append("geometry_drift")
            if drifts:
                fp = _stable_fingerprint("boundary_version_inconsistency", "ac", ac_no, ac_no=ac_no, extra=",".join(drifts))
                add(
                    "boundary_version_inconsistency",
                    "warning",
                    "ac",
                    ac_no,
                    f"AC {ac_no} differs from latest ac_boundary_versions v{ac_ver['version_no']} ({', '.join(drifts)})",
                    {
                        "fingerprint": fp,
                        "ac_no": ac_no,
                        "latest_version_no": int(ac_ver["version_no"]),
                        "latest_change_type": ac_ver["change_type"],
                        "drifts": drifts,
                        "verification_status": "unverified",
                        "manual_review_required": True,
                        "correction_eligible": False,
                        "recommended_investigation_action": "reconcile_ac_boundary_version_snapshot",
                    },
                    eligible=False,
                    classification="boundary_version_inconsistency",
                    fingerprint=fp,
                )
                findings += 1

        vb_drifts = await rows(
            session,
            """
            SELECT vb.objectid, vb.name AS cur_name, vb.district_code AS cur_district,
                   vb.vil_lgd AS cur_lgd, vb.village_id AS cur_village_id,
                   lv.version_no, lv.name AS ver_name, lv.district_code AS ver_district,
                   lv.vil_lgd AS ver_lgd, lv.village_id AS ver_village_id,
                   lv.geometry_fingerprint AS ver_geom_fp,
                   encode(sha256(convert_to(COALESCE(encode(ST_AsEWKB(vb.gis_object),'hex'),'') || '|srid=' || COALESCE(ST_SRID(vb.gis_object)::text,'') || '|', 'UTF8')), 'hex') AS cur_geom_fp,
                   (vb.gis_object IS NOT NULL AND lv.gis_object IS NOT NULL
                    AND ST_Equals(ST_MakeValid(vb.gis_object), ST_MakeValid(lv.gis_object))) AS geom_equal
            FROM public.village_boundaries vb
            JOIN LATERAL (
                SELECT version_no, name, district_code, vil_lgd, village_id, gis_object, geometry_fingerprint
                FROM public.village_boundary_versions
                WHERE objectid = vb.objectid
                ORDER BY version_no DESC
                LIMIT 1
            ) lv ON true
            WHERE vb.ac_no = :ac
            ORDER BY vb.objectid
            LIMIT 1000
            """,
            ac=ac_no,
        )
        for r in vb_drifts:
            drifts = []
            if _norm_name(r["cur_name"]) != _norm_name(r["ver_name"]):
                drifts.append("name_drift")
            if r["cur_district"] != r["ver_district"]:
                drifts.append("district_code_drift")
            if r["cur_lgd"] != r["ver_lgd"]:
                drifts.append("vil_lgd_drift")
            if r["cur_village_id"] != r["ver_village_id"]:
                drifts.append("village_id_drift")
            if r["geom_equal"] is False or (r["ver_geom_fp"] and r["ver_geom_fp"] != r["cur_geom_fp"]):
                drifts.append("geometry_drift")
            if not drifts:
                continue
            fp = _stable_fingerprint("boundary_version_inconsistency", "boundary", int(r["objectid"]), ac_no=ac_no, extra=",".join(drifts))
            add(
                "boundary_version_inconsistency",
                "warning",
                "boundary",
                int(r["objectid"]),
                f"Boundary {r['cur_name'] or r['objectid']} drifted from version v{r['version_no']}",
                {
                    "fingerprint": fp,
                    "objectid": int(r["objectid"]),
                    "latest_version_no": int(r["version_no"]),
                    "drifts": drifts,
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "audit_unversioned_boundary_mutation",
                },
                eligible=False,
                classification="boundary_version_inconsistency",
                fingerprint=fp,
            )
            findings += 1

        _metric(check_metrics, "boundary_version_inconsistencies", started, count=findings)
    except Exception as exc:  # noqa: BLE001
        _metric(check_metrics, "boundary_version_inconsistencies", started, error=str(exc)[:500])
        raise


async def detect_election_year_boundary_vintage(
    session,
    *,
    ac_no: int,
    add: AddFn,
    check_metrics: dict[str, Any],
) -> None:
    """Check election years against boundary source vintages without fabricating missing history."""
    started = time.perf_counter()
    findings = 0
    try:
        el_rows = await rows(
            session,
            """
            SELECT e.election_id, e.election_year, e.election_type, count(eb.booth_id) AS booth_count
            FROM public.election_booths eb
            JOIN public.elections e ON e.election_id = eb.election_id
            WHERE eb.ac_no = :ac
            GROUP BY e.election_id, e.election_year, e.election_type
            ORDER BY e.election_year
            """,
            ac=ac_no,
        )
        ac_vintage = await one(
            session,
            """
            SELECT a.geojson_properties->>'year_stat' AS ac_year_stat,
                   d.source_properties->>'year_stat' AS dist_year_stat,
                   (SELECT array_agg(DISTINCT COALESCE(vb.source_properties->>'year_stat',''))
                    FROM public.village_boundaries vb WHERE vb.ac_no = a.ac_no) AS vb_year_stats
            FROM public.ac a
            LEFT JOIN public.districts d ON d.district_code = a.district_code
            WHERE a.ac_no = :ac
            """,
            ac=ac_no,
        )

        if not el_rows:
            fp = _stable_fingerprint("election_year_boundary_vintage", "ac", ac_no, ac_no=ac_no, extra="no_elections")
            add(
                "election_year_boundary_vintage",
                "info",
                "ac",
                ac_no,
                f"AC {ac_no} has no election booth records to verify boundary vintage",
                {
                    "fingerprint": fp,
                    "ac_no": ac_no,
                    "verification_status": "verification_blocked",
                    "missing_evidence": ["election_booths / elections records for AC"],
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "import_authoritative_election_booth_history",
                },
                eligible=False,
                classification="insufficient_evidence",
                fingerprint=fp,
            )
            findings += 1
            _metric(check_metrics, "election_year_boundary_vintage", started, count=findings, verification_blocked=True)
            return

        el_years = [int(r["election_year"]) for r in el_rows]
        vb_stats = [s for s in ((ac_vintage or {}).get("vb_year_stats") or []) if s]
        dist_stat = (ac_vintage or {}).get("dist_year_stat")
        ac_stat = (ac_vintage or {}).get("ac_year_stat")
        vintage_years = [y for y in (_parse_vintage_year(v) for v in [*vb_stats, dist_stat, ac_stat]) if y is not None]

        # Pre-2008 UP delimitation elections cannot safely be mapped onto post-2008 boundaries without historical delimitation layers.
        pre_delim_years = [y for y in el_years if y < 2008]
        if pre_delim_years:
            fp = _stable_fingerprint("election_year_boundary_mismatch", "ac", ac_no, ac_no=ac_no, extra="pre_2008")
            add(
                "election_year_boundary_mismatch",
                "warning",
                "ac",
                ac_no,
                f"AC {ac_no} contains pre-delimitation election years {pre_delim_years} against modern boundary",
                {
                    "fingerprint": fp,
                    "ac_no": ac_no,
                    "pre_delimitation_years": pre_delim_years,
                    "boundary_vintages": sorted(set(vb_stats + ([dist_stat] if dist_stat else []))),
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "verify_historical_delimitation_vintage_mapping",
                },
                eligible=False,
                classification="election_year_boundary_mismatch",
                fingerprint=fp,
            )
            findings += 1

        # Multiple conflicting boundary vintages inside the same AC alongside multi-year elections
        if len(set(vb_stats)) > 1:
            fp = _stable_fingerprint("election_year_boundary_mismatch", "ac", ac_no, ac_no=ac_no, extra="mixed_vb_vintage")
            add(
                "election_year_boundary_mismatch",
                "warning",
                "ac",
                ac_no,
                f"AC {ac_no} mixes multiple boundary source vintages {sorted(set(vb_stats))} across elections {el_years}",
                {
                    "fingerprint": fp,
                    "ac_no": ac_no,
                    "election_years": el_years,
                    "boundary_vintages": sorted(set(vb_stats)),
                    "district_year_stat": dist_stat,
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "align_boundary_vintage_metadata_with_election_years",
                },
                eligible=False,
                classification="election_year_boundary_mismatch",
                fingerprint=fp,
            )
            findings += 1
        elif not vintage_years:
            fp = _stable_fingerprint("election_year_boundary_vintage", "ac", ac_no, ac_no=ac_no, extra="no_vintage_year")
            add(
                "election_year_boundary_vintage",
                "info",
                "ac",
                ac_no,
                f"AC {ac_no} lacks boundary vintage year_stat metadata for elections {el_years}",
                {
                    "fingerprint": fp,
                    "ac_no": ac_no,
                    "election_years": el_years,
                    "verification_status": "verification_blocked",
                    "missing_evidence": ["boundary source_properties.year_stat / ac vintage metadata"],
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "record_authoritative_boundary_vintage_year",
                },
                eligible=False,
                classification="insufficient_evidence",
                fingerprint=fp,
            )
            findings += 1

        _metric(check_metrics, "election_year_boundary_vintage", started, count=findings)
    except Exception as exc:  # noqa: BLE001
        _metric(check_metrics, "election_year_boundary_vintage", started, error=str(exc)[:500])
        raise


async def detect_historical_association_conflicts(
    session,
    *,
    ac_no: int,
    add: AddFn,
    check_metrics: dict[str, Any],
) -> None:
    """Detect conflicts between direct village FK, multi-village links, CSV match reviews, and election booths."""
    started = time.perf_counter()
    findings = 0
    try:
        # 1. Boundaries with direct village_id conflicting with links or approved CSV review
        conflicts = await rows(
            session,
            """
            SELECT vb.objectid, vb.name AS boundary_name, vb.village_id AS direct_village_id,
                   dv.name AS direct_village_name,
                   l.village_id AS linked_village_id, lv.name AS linked_village_name,
                   l.source_election_years, l.source_csv_labels, l.match_method
            FROM public.village_boundaries vb
            JOIN public.villages dv ON dv.village_id = vb.village_id
            JOIN public.village_boundary_village_links l ON l.boundary_objectid = vb.objectid
            JOIN public.villages lv ON lv.village_id = l.village_id
            WHERE vb.ac_no = :ac
              AND vb.village_id IS NOT NULL
              AND l.village_id <> vb.village_id
              AND NOT EXISTS (
                  SELECT 1 FROM public.village_boundary_village_links l2
                  WHERE l2.boundary_objectid = vb.objectid AND l2.village_id = vb.village_id
              )
            ORDER BY vb.objectid, l.village_id
            LIMIT 500
            """,
            ac=ac_no,
        )
        for r in conflicts:
            fp = _stable_fingerprint(
                "historical_association_conflict",
                "boundary",
                int(r["objectid"]),
                ac_no=ac_no,
                peer_ids=[int(r["direct_village_id"]), int(r["linked_village_id"])],
                extra="direct_vs_link",
            )
            add(
                "historical_association_conflict",
                "warning",
                "boundary",
                int(r["objectid"]),
                f"Boundary {r['boundary_name']} direct village {r['direct_village_name']} conflicts with historical link {r['linked_village_name']}",
                {
                    "fingerprint": fp,
                    "objectid": int(r["objectid"]),
                    "conflict_kind": "direct_fk_vs_historical_link",
                    "direct_village_id": int(r["direct_village_id"]),
                    "direct_village_name": r["direct_village_name"],
                    "linked_village_id": int(r["linked_village_id"]),
                    "linked_village_name": r["linked_village_name"],
                    "source_election_years": r["source_election_years"],
                    "source_csv_labels": r["source_csv_labels"],
                    "match_method": r["match_method"],
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "reconcile_historical_village_link_and_direct_fk",
                },
                eligible=False,
                classification="historical_association_conflict",
                fingerprint=fp,
            )
            findings += 1

        # 2. Polling stations whose booths shifted village_id across election years
        ps_shifts = await rows(
            session,
            """
            SELECT eb.ps_id, p.name AS ps_name,
                   array_agg(DISTINCT eb.village_id ORDER BY eb.village_id) FILTER (WHERE eb.village_id IS NOT NULL) AS village_ids,
                   array_agg(DISTINCT e.election_year ORDER BY e.election_year) AS election_years
            FROM public.election_booths eb
            JOIN public.elections e ON e.election_id = eb.election_id
            JOIN public.polling_stations p ON p.ps_id = eb.ps_id
            WHERE eb.ac_no = :ac AND eb.ps_id IS NOT NULL AND eb.village_id IS NOT NULL
            GROUP BY eb.ps_id, p.name
            HAVING count(DISTINCT eb.village_id) > 1
            ORDER BY eb.ps_id
            LIMIT 500
            """,
            ac=ac_no,
        )
        for r in ps_shifts:
            vids = [int(v) for v in (r["village_ids"] or [])]
            fp = _stable_fingerprint(
                "historical_association_conflict",
                "polling_station",
                int(r["ps_id"]),
                ac_no=ac_no,
                peer_ids=vids,
                extra="ps_village_shift",
            )
            add(
                "historical_association_conflict",
                "info",
                "polling_station",
                int(r["ps_id"]),
                f"PS {r['ps_name']} maps to multiple villages {vids} across elections {r['election_years']}",
                {
                    "fingerprint": fp,
                    "ps_id": int(r["ps_id"]),
                    "ps_name": r["ps_name"],
                    "conflict_kind": "ps_village_shift_across_elections",
                    "village_ids": vids,
                    "election_years": r["election_years"],
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "verify_historical_polling_station_village_association",
                },
                eligible=False,
                classification="historical_association_conflict",
                fingerprint=fp,
            )
            findings += 1

        _metric(check_metrics, "historical_associations", started, count=findings)
    except Exception as exc:  # noqa: BLE001
        _metric(check_metrics, "historical_associations", started, error=str(exc)[:500])
        raise


async def detect_rural_urban_classification_conflicts(
    session,
    *,
    ac_no: int,
    add: AddFn,
    check_metrics: dict[str, Any],
) -> None:
    """Detect conflicts between villages.locality_type and boundary source/naming indicators without ward tables."""
    started = time.perf_counter()
    findings = 0
    try:
        rows_data = await rows(
            session,
            """
            SELECT vb.objectid, vb.name AS boundary_name, vb.vil_lgd, vb.source_properties,
                   v.village_id, v.name AS village_name, v.locality_type
            FROM public.village_boundaries vb
            JOIN public.villages v ON v.village_id = vb.village_id
            WHERE vb.ac_no = :ac
              AND v.locality_type <> 'unknown'
            ORDER BY vb.objectid
            LIMIT 2000
            """,
            ac=ac_no,
        )
        for r in rows_data:
            loc = str(r["locality_type"] or "unknown").lower()
            props = r["source_properties"] if isinstance(r["source_properties"], dict) else {}
            tru = str(props.get("TRU") or props.get("urban_rural") or props.get("census_type") or "").strip().lower()
            src_loc = str(props.get("locality_type") or "").strip().lower()
            bname = str(r["boundary_name"] or "")
            vname = str(r["village_name"] or "")

            conflict_reason = None
            if loc == "village" and (
                tru in ("urban", "u")
                or src_loc in ("city_town", "ward", "urban")
                or _URBAN_NAME_RE.search(bname)
                or _URBAN_NAME_RE.search(vname)
            ):
                conflict_reason = "rural_locality_type_vs_urban_indicator"
            elif loc in ("city_town", "ward") and (
                tru in ("rural", "r") or src_loc == "village" or (r["vil_lgd"] is not None and not _URBAN_NAME_RE.search(bname) and tru == "rural")
            ):
                conflict_reason = "urban_locality_type_vs_rural_indicator"

            if not conflict_reason:
                continue
            fp = _stable_fingerprint(
                "rural_urban_classification_conflict",
                "boundary",
                int(r["objectid"]),
                ac_no=ac_no,
                peer_ids=[int(r["village_id"])],
                extra=conflict_reason,
            )
            add(
                "rural_urban_classification_conflict",
                "warning",
                "boundary",
                int(r["objectid"]),
                f"Rural/urban conflict on {bname} (villages.locality_type={loc})",
                {
                    "fingerprint": fp,
                    "objectid": int(r["objectid"]),
                    "village_id": int(r["village_id"]),
                    "village_name": vname,
                    "locality_type": loc,
                    "source_tru": tru or None,
                    "source_locality_type": src_loc or None,
                    "conflict_kind": conflict_reason,
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "verify_census_rural_urban_classification",
                },
                eligible=False,
                classification="rural_urban_classification_conflict",
                fingerprint=fp,
            )
            findings += 1

        _metric(check_metrics, "rural_urban_classification", started, count=findings)
    except Exception as exc:  # noqa: BLE001
        _metric(check_metrics, "rural_urban_classification", started, error=str(exc)[:500])
        raise


async def detect_admin_entity_classification_conflicts(
    session,
    *,
    ac_no: int,
    add: AddFn,
    check_metrics: dict[str, Any],
) -> None:
    """Detect conflicts across admin hierarchy (village_code vs vil_lgd, district_lgd, PS village AC)."""
    started = time.perf_counter()
    findings = 0
    try:
        lgd_code_rows = await rows(
            session,
            """
            SELECT vb.objectid, vb.name AS boundary_name, vb.vil_lgd,
                   v.village_id, v.name AS village_name, v.village_code, v.ac_no AS village_ac_no,
                   vb.ac_no AS boundary_ac_no
            FROM public.village_boundaries vb
            JOIN public.villages v ON v.village_id = vb.village_id
            WHERE vb.ac_no = :ac
              AND vb.vil_lgd IS NOT NULL
              AND v.village_code IS NOT NULL
              AND v.village_code ~ '^[0-9]{1,18}$'
              AND v.village_code::bigint <> vb.vil_lgd
            ORDER BY vb.objectid
            LIMIT 500
            """,
            ac=ac_no,
        )
        for r in lgd_code_rows:
            fp = _stable_fingerprint(
                "admin_entity_classification_conflict",
                "boundary",
                int(r["objectid"]),
                ac_no=ac_no,
                peer_ids=[int(r["village_id"])],
                extra="village_code_vs_vil_lgd",
            )
            add(
                "admin_entity_classification_conflict",
                "warning",
                "boundary",
                int(r["objectid"]),
                f"Admin LGD mismatch: {r['boundary_name']} vil_lgd={r['vil_lgd']} vs village_code={r['village_code']}",
                {
                    "fingerprint": fp,
                    "objectid": int(r["objectid"]),
                    "village_id": int(r["village_id"]),
                    "vil_lgd": int(r["vil_lgd"]),
                    "village_code": r["village_code"],
                    "conflict_kind": "village_code_vs_vil_lgd",
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "reconcile_lgd_code_across_village_and_boundary",
                },
                eligible=False,
                classification="admin_entity_classification_conflict",
                fingerprint=fp,
            )
            findings += 1

        # District LGD mismatch vs source_properties.Dist_LGD when boundary district matches AC district
        dist_lgd_rows = await rows(
            session,
            """
            SELECT vb.objectid, vb.name AS boundary_name, vb.district_code,
                   d.district_lgd, d.name AS district_name,
                   vb.source_properties->>'Dist_LGD' AS src_dist_lgd
            FROM public.village_boundaries vb
            JOIN public.districts d ON d.district_code = vb.district_code
            WHERE vb.ac_no = :ac
              AND d.district_lgd IS NOT NULL
              AND vb.source_properties->>'Dist_LGD' ~ '^[0-9]{1,18}$'
              AND (vb.source_properties->>'Dist_LGD')::bigint <> d.district_lgd
            ORDER BY vb.objectid
            LIMIT 500
            """,
            ac=ac_no,
        )
        for r in dist_lgd_rows:
            fp = _stable_fingerprint(
                "admin_entity_classification_conflict",
                "boundary",
                int(r["objectid"]),
                ac_no=ac_no,
                extra="dist_lgd_mismatch",
            )
            add(
                "admin_entity_classification_conflict",
                "warning",
                "boundary",
                int(r["objectid"]),
                f"District LGD mismatch on {r['boundary_name']}: DB={r['district_lgd']} vs source={r['src_dist_lgd']}",
                {
                    "fingerprint": fp,
                    "objectid": int(r["objectid"]),
                    "district_code": int(r["district_code"]),
                    "district_lgd": int(r["district_lgd"]),
                    "source_dist_lgd": r["src_dist_lgd"],
                    "conflict_kind": "district_lgd_mismatch",
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "verify_district_lgd_mapping",
                },
                eligible=False,
                classification="admin_entity_classification_conflict",
                fingerprint=fp,
            )
            findings += 1

        _metric(check_metrics, "admin_entity_classification", started, count=findings)
    except Exception as exc:  # noqa: BLE001
        _metric(check_metrics, "admin_entity_classification", started, error=str(exc)[:500])
        raise


async def detect_source_provenance_mismatches(
    session,
    *,
    ac_no: int,
    add: AddFn,
    check_metrics: dict[str, Any],
) -> None:
    """Detect explicit provenance contradictions in source_properties vs live attributes."""
    started = time.perf_counter()
    findings = 0
    try:
        rows_data = await rows(
            session,
            """
            SELECT vb.objectid, vb.name, vb.alternate_name, vb.ac_no, vb.district_code, vb.source_properties,
                   d.state_name AS db_state_name
            FROM public.village_boundaries vb
            LEFT JOIN public.districts d ON d.district_code = vb.district_code
            WHERE vb.ac_no = :ac
              AND vb.source_properties IS NOT NULL
            ORDER BY vb.objectid
            LIMIT 2000
            """,
            ac=ac_no,
        )
        for r in rows_data:
            props = r["source_properties"] if isinstance(r["source_properties"], dict) else {}
            if not props:
                continue
            mismatches: list[str] = []

            src_ac = props.get("AC_NO") if props.get("AC_NO") is not None else props.get("ac_no")
            if src_ac is not None and str(src_ac).strip().isdigit() and int(str(src_ac).strip()) != int(r["ac_no"]):
                mismatches.append(f"source_ac_no={src_ac}!={r['ac_no']}")

            src_vname = props.get("Vill_name")
            cur_name = _norm_name(r["name"])
            alt_name = _norm_name(r["alternate_name"])
            if (
                src_vname
                and cur_name
                and not cur_name.startswith("locality ")
                and _norm_name(src_vname) != cur_name
                and (not alt_name or _norm_name(src_vname) != alt_name)
            ):
                mismatches.append("source_vill_name_mismatch")

            src_state = props.get("State_Name") or props.get("STATE_NAME")
            if src_state and r["db_state_name"] and _norm_name(src_state) != _norm_name(r["db_state_name"]):
                mismatches.append("source_state_mismatch")

            if not mismatches:
                continue
            fp = _stable_fingerprint(
                "source_provenance_mismatch",
                "boundary",
                int(r["objectid"]),
                ac_no=ac_no,
                extra=",".join(sorted(mismatches)),
            )
            add(
                "source_provenance_mismatch",
                "warning",
                "boundary",
                int(r["objectid"]),
                f"Provenance mismatch on {r['name'] or r['objectid']} ({', '.join(mismatches)})",
                {
                    "fingerprint": fp,
                    "objectid": int(r["objectid"]),
                    "mismatches": mismatches,
                    "source_vill_name": src_vname,
                    "source_ac_no": src_ac,
                    "source_year_stat": props.get("year_stat"),
                    "source_origin": props.get("source"),
                    "verification_status": "unverified",
                    "manual_review_required": True,
                    "correction_eligible": False,
                    "recommended_investigation_action": "reconcile_source_provenance_metadata",
                },
                eligible=False,
                classification="source_provenance_mismatch",
                fingerprint=fp,
            )
            findings += 1

        _metric(check_metrics, "source_provenance_mismatches", started, count=findings)
    except Exception as exc:  # noqa: BLE001
        _metric(check_metrics, "source_provenance_mismatches", started, error=str(exc)[:500])
        raise


async def run_historical_checks(
    session,
    *,
    ac_no: int,
    add: AddFn,
    progress,
    check_metrics: dict[str, Any],
) -> list[str]:
    """Run all P2–P7 historical & classification checks with per-check failure isolation."""
    failed: list[str] = []
    checks = [
        ("boundary_version_inconsistencies", detect_boundary_version_inconsistencies),
        ("election_year_boundary_vintage", detect_election_year_boundary_vintage),
        ("historical_associations", detect_historical_association_conflicts),
        ("rural_urban_classification", detect_rural_urban_classification_conflicts),
        ("admin_entity_classification", detect_admin_entity_classification_conflicts),
        ("source_provenance_mismatches", detect_source_provenance_mismatches),
    ]
    await progress(90, "Checking historical & classification integrity")
    for name, fn in checks:
        try:
            await fn(session, ac_no=ac_no, add=add, check_metrics=check_metrics)
        except Exception:  # noqa: BLE001
            failed.append(name)
    return failed
