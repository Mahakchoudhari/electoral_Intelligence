from __future__ import annotations

import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from starlette.requests import Request

from sqlalchemy.dialects import postgresql

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "caller-service"))
from app.routes import fetch_filtered_admin_calls, verify_dialer_report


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
            "call.sid",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, sql)
        self.assertEqual(compiled.params["coalesce_2"], [52, 53])
        self.assertIn("response_status_1", compiled.params)


class _QueryResult:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


class _DialerSession:
    def __init__(self):
        self.statement = None
        self.parameters = None

    async def execute(self, statement, parameters):
        self.statement = statement
        self.parameters = parameters
        return _QueryResult([{
            "cid": 41,
            "sid": 7,
            "created_at": datetime(2026, 12, 8, 4, 30),
            "local_created_at": datetime(2026, 12, 8, 10, 0),
            "response_status": "NOT RECEIVE",
            "feedback": None,
            "phone": "+91 98765 43210",
            "contact_name": "Synthetic Contact",
            "caller_username": "synthetic-caller",
        }])


def _request_with_body(body: bytes, session) -> Request:
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    request = Request({"type": "http", "method": "POST", "path": "/"}, receive)
    request.state.db_session = session
    return request


class DialerReportQueryTests(unittest.IsolatedAsyncioTestCase):
    async def test_dialer_verification_uses_bound_sqlalchemy_query_and_preserves_matching(self):
        session = _DialerSession()
        csv_body = (
            "Date Time,CallerID,Call Type,CallStatus\n"
            "2026-12-08 10:00:00,9876543210,Outgoing,Not Connected\n"
        ).encode()
        result = await verify_dialer_report(
            _request_with_body(csv_body, session),
            filename="synthetic.csv",
            _={"pid": 1, "role": "admin"},
        )

        self.assertEqual(result["counts"]["consistent"], 1)
        self.assertEqual(result["checks"], [])
        self.assertIn("ANY(:phones)", str(session.statement))
        self.assertNotIn("$1", str(session.statement))
        self.assertEqual(session.parameters["phones"], ["9876543210"])
        self.assertEqual(session.parameters["min_day"], date(2026, 12, 7))
        self.assertEqual(session.parameters["max_day"], date(2026, 12, 9))


if __name__ == "__main__":
    unittest.main()
