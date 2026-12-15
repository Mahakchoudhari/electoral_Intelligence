"""Regression coverage for scoped map aggregation without database writes."""
import unittest
from unittest.mock import AsyncMock, patch

from app import data


class MapAggregatePerformanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_party_totals_use_one_scan_and_preserve_scope(self):
        for group, filters, parameters in (
            ("state", {}, (2022,)),
            ("district", {}, (2022,)),
            ("ac", {"ac_no": "6"}, (2022, "6")),
            ("village", {"ac_no": "6", "village_ids": [2711]}, (2022, [2711], "6")),
        ):
            with (
                self.subTest(group=group),
                patch.object(data, "_party_vote_source", new=AsyncMock(return_value="legacy")),
                patch.object(data, "fetch_all", new=AsyncMock(return_value=[
                    {"grp_key": 2711, "party": "BJP", "votes": 753},
                    {"grp_key": 2711, "party": "RLD", "votes": 27},
                ])) as fetch,
            ):
                result = await data._party_totals_by_key(
                    object(), group_by=group, election_year=2022, **filters,
                )
                self.assertEqual(result[2711]["BJP"], 753)
                self.assertEqual(result[2711]["RLD"], 27)
                fetch.assert_awaited_once()
                sql = fetch.call_args.args[1]
                self.assertEqual(sql.count("JOIN booth_results br"), 1)
                self.assertNotIn("UNION ALL", sql)
                self.assertEqual(fetch.call_args.args[2:], parameters)

    async def test_unavailable_party_data_does_not_become_verified_zero_votes(self):
        with (
            patch.object(data, "_party_vote_source", new=AsyncMock(return_value="none")),
            patch.object(data, "fetch_all", new=AsyncMock()) as fetch,
        ):
            result = await data._party_totals_by_key(object(), group_by="village", ac_no="6")
            self.assertEqual(result, {})
            fetch.assert_not_called()
