from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

from sqlalchemy.dialects import postgresql

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "caller-service"))
from app.routes import fetch_filtered_admin_calls


class _Mappings:
    def all(self):
        return []


class _Result:
    def mappings(self):
        return _Mappings()


class _Session:
    def __init__(self):
        self.statement = None

    async def execute(self, statement):
        self.statement = statement
        return _Result()


class CallerCoreQueryTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_report_core_query_keeps_dynamic_filters_and_order(self):
        session = _Session()
        result = await fetch_filtered_admin_calls(
            session,
            date_from=date(2022, 1, 1),
            date_to=date(2022, 12, 31),
            caller_pid=4,
            district_code=132,
            ac_nos=[52, 53],
            has_problem=True,
            response_statuses=["VERIFIED"],
            search="Meerut",
        )
        self.assertEqual(result, [])
        compiled = session.statement.compile(dialect=postgresql.dialect())
        sql = str(compiled).lower()
        for fragment in (
            "join call_centre_user",
            "left outer join sampark_sutra",
            "left outer join villages",
            "left outer join ac",
            "left outer join districts",
            "order by",
            "timezone",
            "ilike",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, sql)
        self.assertEqual(compiled.params["coalesce_2"], [52, 53])
        self.assertIn("response_status_1", compiled.params)


if __name__ == "__main__":
    unittest.main()
