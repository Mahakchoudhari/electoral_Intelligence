"""Unit tests for P2–P7 historical, boundary-vintage, provenance & classification checks."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.root_admin.services.gis_integrity.historical_checks import (  # noqa: E402
    detect_admin_entity_classification_conflicts,
    detect_boundary_version_inconsistencies,
    detect_election_year_boundary_vintage,
    detect_historical_association_conflicts,
    detect_rural_urban_classification_conflicts,
    detect_source_provenance_mismatches,
    run_historical_checks,
)


class _DummyMapping:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeSession:
    def __init__(self, responder):
        self._responder = responder
        self.sqls: list[str] = []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.sqls.append(sql)
        return _DummyMapping(self._responder(sql, params))


class GisHistoricalChecksTests(unittest.IsolatedAsyncioTestCase):
    def _collector(self):
        issues = []

        def add(category, severity, typ, entity_id, label, details, eligible=False, classification="requires_manual_verification", fingerprint=None):
            issues.append(
                {
                    "category": category,
                    "severity": severity,
                    "entity_type": typ,
                    "entity_id": entity_id,
                    "label": label,
                    "details": details,
                    "eligible": eligible,
                    "classification": classification,
                    "fingerprint": fingerprint or (details or {}).get("fingerprint"),
                }
            )

        return issues, add

    async def test_missing_historical_data_reports_insufficient_evidence_without_fabrication(self):
        def responder(sql: str, params):
            if "FROM public.ac a" in sql and "ac_boundary_versions" in sql:
                return [{"ac_no": 18, "cur_name": "AC18", "cur_district": 1, "version_no": None, "ver_name": None, "ver_district": None, "change_type": None, "geom_equal": None}]
            if "total_boundaries" in sql:
                return [{"total_boundaries": 120, "versioned_boundaries": 0}]
            if "FROM public.election_booths" in sql:
                return []
            return []

        s = _FakeSession(responder)
        issues, add = self._collector()
        metrics = {}
        await detect_boundary_version_inconsistencies(s, ac_no=18, add=add, check_metrics=metrics)
        await detect_election_year_boundary_vintage(s, ac_no=18, add=add, check_metrics=metrics)

        self.assertEqual(len(issues), 2)
        self.assertTrue(all(i["classification"] == "insufficient_evidence" for i in issues))
        self.assertTrue(all(i["details"]["verification_status"] == "verification_blocked" for i in issues))
        self.assertTrue(all(len(i["fingerprint"]) == 40 for i in issues))
        self.assertTrue(metrics["boundary_version_inconsistencies"]["verification_blocked"])
        self.assertTrue(metrics["election_year_boundary_vintage"]["verification_blocked"])

    async def test_all_historical_and_classification_conflicts_and_no_ward_tables(self):
        def responder(sql: str, params):
            if "FROM public.ac a" in sql and "ac_boundary_versions" in sql:
                return [{"ac_no": 18, "cur_name": "AC18", "cur_district": 1, "version_no": 2, "ver_name": "AC18 Old", "ver_district": 1, "change_type": "baseline", "geom_equal": False}]
            if "total_boundaries" in sql:
                return [{"total_boundaries": 10, "versioned_boundaries": 10}]
            if "FROM public.village_boundaries vb" in sql and "village_boundary_versions" in sql:
                return [{"objectid": 101, "cur_name": "V1", "cur_district": 1, "cur_lgd": 999, "cur_village_id": 5, "version_no": 1, "ver_name": "V1", "ver_district": 1, "ver_lgd": 998, "ver_village_id": 5, "ver_geom_fp": "abc", "cur_geom_fp": "def", "geom_equal": True}]
            if "FROM public.election_booths eb" in sql and "GROUP BY e.election_id" in sql:
                return [{"election_id": 1, "election_year": 2002, "election_type": "assembly", "booth_count": 100}]
            if "vb_year_stats" in sql:
                return [{"ac_year_stat": "2011_c", "dist_year_stat": "2011_c", "vb_year_stats": ["2011_c", "2021"]}]
            if "direct_fk_vs_historical_link" in sql or "village_boundary_village_links l" in sql:
                return [{"objectid": 102, "boundary_name": "V2", "direct_village_id": 10, "direct_village_name": "Alpha", "linked_village_id": 11, "linked_village_name": "Beta", "source_election_years": [2017], "source_csv_labels": ["Beta"], "match_method": "exact"}]
            if "HAVING count(DISTINCT eb.village_id) > 1" in sql:
                return [{"ps_id": 50, "ps_name": "PS 50", "village_ids": [10, 11], "election_years": [2017, 2022]}]
            if "v.locality_type" in sql:
                return [{"objectid": 103, "boundary_name": "Ward 12 Nagar Palika", "vil_lgd": 123, "source_properties": {"TRU": "Urban"}, "village_id": 12, "village_name": "Town Ward 12", "locality_type": "village"}]
            if "v.village_code::bigint <> vb.vil_lgd" in sql:
                return [{"objectid": 104, "boundary_name": "V4", "vil_lgd": 555, "village_id": 13, "village_name": "V4", "village_code": "556", "village_ac_no": 18, "boundary_ac_no": 18}]
            if "source_properties->>'Dist_LGD'" in sql:
                return [{"objectid": 105, "boundary_name": "V5", "district_code": 1, "district_lgd": 704, "district_name": "Shamli", "src_dist_lgd": "133"}]
            if "vb.source_properties IS NOT NULL" in sql:
                return [{"objectid": 106, "name": "V6", "alternate_name": None, "ac_no": 18, "district_code": 1, "source_properties": {"AC_NO": 19, "Vill_name": "OtherName", "year_stat": "2011_c"}, "db_state_name": "Uttar Pradesh"}]
            return []

        s = _FakeSession(responder)
        issues, add = self._collector()
        metrics = {}

        async def _prog(_v, _p):
            return None

        failed = await run_historical_checks(s, ac_no=18, add=add, progress=_prog, check_metrics=metrics)
        self.assertEqual(failed, [])

        classifications = {i["classification"] for i in issues}
        self.assertEqual(
            classifications,
            {
                "boundary_version_inconsistency",
                "election_year_boundary_mismatch",
                "historical_association_conflict",
                "rural_urban_classification_conflict",
                "admin_entity_classification_conflict",
                "source_provenance_mismatch",
            },
        )
        self.assertTrue(all(len(i["fingerprint"]) == 40 for i in issues))
        self.assertTrue(all(not i["eligible"] for i in issues))

        # Verify retired ward/locality tables are never referenced
        all_sql = "\n".join(s.sqls).lower()
        self.assertNotIn("urban_wards", all_sql)
        self.assertNotIn("from public.localities", all_sql)

    async def test_failure_isolation_per_check(self):
        class _BrokenSession:
            async def execute(self, stmt, params=None):
                raise RuntimeError("simulated DB timeout")

        issues, add = self._collector()
        metrics = {}

        async def _prog(_v, _p):
            return None

        failed = await run_historical_checks(_BrokenSession(), ac_no=18, add=add, progress=_prog, check_metrics=metrics)
        self.assertEqual(
            failed,
            [
                "boundary_version_inconsistencies",
                "election_year_boundary_vintage",
                "historical_associations",
                "rural_urban_classification",
                "admin_entity_classification",
                "source_provenance_mismatches",
            ],
        )
        self.assertTrue(all(not metrics[k]["ok"] for k in failed))


if __name__ == "__main__":
    unittest.main()
