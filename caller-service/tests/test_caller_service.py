"""Unit, RBAC, and endpoint contract tests for Caller Service."""

from __future__ import annotations

from datetime import date, datetime, timezone
import importlib
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch

from electoral_db.auth import REGULAR_TOKEN_ISSUER, ROOT_ADMIN_TOKEN_ISSUER, encode_jwt_hs256
from fastapi import Request
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
CALLER_SERVICE_DIR = REPO_ROOT / "caller-service"
REGULAR_SECRET = "test-caller-regular-jwt-secret-0123456789abcdef"
ROOT_SECRET = "test-caller-root-admin-jwt-secret-abcdef0123456789"


def _import_caller_app():
    saved_modules = {
        k: sys.modules.pop(k)
        for k in list(sys.modules)
        if k == "app" or k.startswith("app.")
    }
    root_str = str(CALLER_SERVICE_DIR)
    sys.path.insert(0, root_str)
    try:
        main_mod = importlib.import_module("app.main")
        routes_mod = importlib.import_module("app.routes")
        return main_mod, routes_mod
    finally:
        sys.path.remove(root_str)
        for k in list(sys.modules):
            if k == "app" or k.startswith("app."):
                sys.modules.pop(k, None)
        sys.modules.update(saved_modules)


class _DummyResult:
    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def all(self):
        return self._rows

    def mappings(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None

    def one_or_none(self):
        return self._rows[0] if len(self._rows) == 1 else None

    def scalar_one_or_none(self):
        return self._rows[0] if len(self._rows) == 1 else None

    def scalar(self):
        return self._rows[0] if self._rows else None

    def scalars(self):
        return self


class _DummySession:
    def __init__(self, results=None, scalars=None):
        self._results = list(results or [])
        self._scalars = list(scalars or [])
        self.added = []
        self.deleted = []
        self.flushed = False
        self.committed = False
        self.rolled_back = False

    def begin(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.committed = True
        else:
            self.rolled_back = True
        return False

    async def execute(self, *_args, **_kwargs):
        if self._results:
            return _DummyResult(self._results.pop(0))
        return _DummyResult([])

    async def scalar(self, *_args, **_kwargs):
        if self._scalars:
            return self._scalars.pop(0)
        return 0

    def add(self, obj):
        self.added.append(obj)

    async def delete(self, obj):
        self.deleted.append(obj)

    async def flush(self):
        self.flushed = True
        for idx, obj in enumerate(self.added, start=1):
            if getattr(obj, "cid", None) is None and hasattr(obj, "cid"):
                obj.cid = 1000 + idx
            if getattr(obj, "sid", None) is None and hasattr(obj, "sid") and type(obj).__name__ == "SamparkSutra":
                obj.sid = 2000 + idx
            if getattr(obj, "log_id", None) is None and hasattr(obj, "log_id"):
                obj.log_id = 3000 + idx
            if getattr(obj, "created_at", None) is None and hasattr(obj, "created_at"):
                obj.created_at = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)

    async def commit(self):
        self.committed = True

    async def rollback(self):
        self.rolled_back = True


class _DummyRuntime:
    def session(self):
        return _DummySession()


class CallerServiceContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.caller_main, cls.caller_routes = _import_caller_app()
        cls.app = cls.caller_main.app

    def setUp(self) -> None:
        self.dummy_session = _DummySession()

        async def _override_db(request: Request):
            request.state.db_session = self.dummy_session
            yield self.dummy_session

        self.app.dependency_overrides[self.caller_routes.get_database_session] = _override_db
        self.app.state.database_runtime = _DummyRuntime()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.app.dependency_overrides.clear()

    def _make_user_token(self, sub: str = "1") -> str:
        now = int(time.time())
        return encode_jwt_hs256(
            {
                "iss": REGULAR_TOKEN_ISSUER,
                "actor_type": "user",
                "sub": sub,
                "tv": 1,
                "iat": now,
                "exp": now + 300,
            },
            REGULAR_SECRET,
        )

    def _make_root_token(self) -> str:
        now = int(time.time())
        return encode_jwt_hs256(
            {
                "iss": ROOT_ADMIN_TOKEN_ISSUER,
                "actor_type": "root_admin",
                "sub": "1",
                "tv": 1,
                "iat": now,
                "exp": now + 300,
            },
            ROOT_SECRET,
        )

    def test_target_districts_includes_hapur(self) -> None:
        self.assertIn("Hapur", self.caller_routes.TARGET_DISTRICT_NAMES)
        self.assertEqual(len(self.caller_routes.TARGET_DISTRICT_NAMES), 16)

    def test_response_status_normalization_and_validation(self) -> None:
        self.assertEqual(
            self.caller_routes.normalize_response_status("not recieve"),
            "NOT RECEIVE",
        )
        self.assertEqual(
            self.caller_routes.normalize_response_status("call_back"),
            "CALL BACK",
        )
        self.assertIsNone(self.caller_routes.normalize_response_status("   "))
        with self.assertRaises(Exception):
            self.caller_routes.normalize_response_status("BOGUS STATUS")

    def test_rbac_boundaries_for_caller_admin_and_caller(self) -> None:
        token = self._make_user_token("11")
        caller_admin_only = {
            "actor_type": "user",
            "pid": 11,
            "username": "caller_admin_only",
            "role": "admin",
            "roles": ["admin"],
            "portals": ["caller"],
            "portal_roles": {"caller": ["admin"]},
            "interfaces": ["caller_admin"],
            "default_interface": "caller_admin",
            "default_portal": "caller",
            "must_change_password": False,
        }
        caller_only = {
            "actor_type": "user",
            "pid": 7,
            "username": "caller_only",
            "role": "caller",
            "roles": ["caller"],
            "portals": ["caller"],
            "portal_roles": {"caller": ["caller"]},
            "interfaces": ["caller"],
            "default_interface": "caller",
            "default_portal": "caller",
            "must_change_password": False,
        }
        password_change_user = {**caller_only, "must_change_password": True}
        headers = {"Authorization": f"Bearer {token}"}

        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET}):
            # Caller Admin only: can view /me, /districts, /admin/activity, and contact profile/calls,
            # but CANNOT list /sampark-sutras or submit /calls.
            with patch.object(self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=caller_admin_only)):
                self.assertEqual(self.client.get("/api/caller/me", headers=headers).status_code, 200)
                self.assertEqual(self.client.get("/api/caller/districts", headers=headers).status_code, 200)
                self.assertEqual(self.client.get("/api/caller/admin/activity", headers=headers).status_code, 200)
                self.assertEqual(self.client.get("/api/caller/sampark-sutras", headers=headers).status_code, 403)
                self.assertEqual(
                    self.client.post(
                        "/api/caller/calls",
                        headers=headers,
                        json={"sid": 1, "ac_no": 50, "village_id": None, "has_problem": False},
                    ).status_code,
                    403,
                )
                # Contact profile & calls (404 from empty dummy result proves auth passed require_caller_portal)
                self.assertEqual(self.client.get("/api/caller/sampark-sutras/999", headers=headers).status_code, 404)
                self.assertEqual(self.client.get("/api/caller/sampark-sutras/999/calls", headers=headers).status_code, 200)

            # Caller only: denied on /admin/activity, /admin/export-report, /admin/users, /admin/verify-dialer-report
            with patch.object(self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=caller_only)):
                self.assertEqual(self.client.get("/api/caller/admin/activity", headers=headers).status_code, 403)
                self.assertEqual(self.client.get("/api/caller/admin/export-report", headers=headers).status_code, 403)
                self.assertEqual(
                    self.client.post("/api/caller/admin/verify-dialer-report?filename=a.csv", headers=headers, content=b"").status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        "/api/caller/admin/users",
                        headers=headers,
                        json={"username": "xuser", "password": "secret", "role": "caller"},
                    ).status_code,
                    403,
                )

            # Password change required blocks workspace & admin routes, allows /me
            with patch.object(self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=password_change_user)):
                self.assertEqual(self.client.get("/api/caller/me", headers=headers).status_code, 200)
                self.assertEqual(self.client.get("/api/caller/districts", headers=headers).status_code, 403)

            # Root admin token rejected on caller endpoints
            root_headers = {"Authorization": f"Bearer {self._make_root_token()}"}
            self.assertEqual(self.client.get("/api/caller/me", headers=root_headers).status_code, 401)

    def test_admin_activity_counts_distinct_villages_by_id_not_name(self) -> None:
        token = self._make_user_token("20")
        admin_identity = {
            "actor_type": "user",
            "pid": 20,
            "username": "admin_user",
            "role": "admin",
            "roles": ["admin"],
            "portals": ["caller"],
            "portal_roles": {"caller": ["admin"]},
            "interfaces": ["caller_admin"],
            "default_interface": "caller_admin",
            "default_portal": "caller",
            "must_change_password": False,
        }
        fake_rows = [
            {
                "caller_pid": 3,
                "sid": 101,
                "username": "aman",
                "work_date": date(2026, 12, 9),
                "cid": 5001,
                "call_time": "12:00",
                "created_at_formatted": "2026-12-09 12:00:00",
                "created_at": datetime(2026, 12, 9, 6, 30, tzinfo=timezone.utc),
                "summary": "Clear",
                "category": "Profile & Information",
                "feedback": "",
                "response_status": "VERIFIED",
                "provider": "caller-dashboard",
                "has_problem": False,
                "sampark_sutra_name": "Contact One",
                "sampark_sutra_phone": "9999900001",
                "village_id": 1001,
                "village_name": "Rampur",
                "assembly_name": "Bijnor",
                "ac_no": 22,
                "district_name": "Bijnor",
                "district_code": 134,
            },
            {
                "caller_pid": 3,
                "sid": 102,
                "username": "aman",
                "work_date": date(2026, 12, 9),
                "cid": 5002,
                "call_time": "11:00",
                "created_at_formatted": "2026-12-09 11:00:00",
                "created_at": datetime(2026, 12, 9, 5, 30, tzinfo=timezone.utc),
                "summary": "Road issue",
                "category": "Other",
                "feedback": "Needs repair",
                "response_status": "CALL BACK",
                "provider": "caller-dashboard",
                "has_problem": True,
                "sampark_sutra_name": "Contact Two",
                "sampark_sutra_phone": "9999900002",
                "village_id": 2002,
                "village_name": "Rampur",  # Same village name in different AC!
                "assembly_name": "Mathura",
                "ac_no": 84,
                "district_name": "Mathura",
                "district_code": 145,
            },
        ]
        self.dummy_session = _DummySession(
            results=[
                [{"pid": 3, "username": "aman"}, {"pid": 20, "username": "admin_user"}],
            ]
        )

        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET}):
            with patch.object(self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=admin_identity)):
                with patch.object(self.caller_routes, "fetch_filtered_admin_calls", AsyncMock(return_value=fake_rows)):
                    res = self.client.get("/api/caller/admin/activity", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["summary"]["calls_logged"], 2)
        self.assertEqual(body["summary"]["issues_reported"], 1)
        self.assertEqual(body["summary"]["clear_calls"], 1)
        self.assertEqual(body["summary"]["active_callers"], 1)
        self.assertEqual(body["summary"]["total_callers"], 2)
        self.assertEqual(body["summary"]["villages_covered"], 2)
        self.assertEqual(body["caller_stats"][0]["villages_count"], 2)

    def test_create_call_allows_null_village_id_and_rejects_missing_summary_on_problem(self) -> None:
        token = self._make_user_token("3")
        caller_identity = {
            "actor_type": "user",
            "pid": 3,
            "username": "aman",
            "role": "caller",
            "roles": ["caller"],
            "portals": ["caller"],
            "portal_roles": {"caller": ["caller"]},
            "interfaces": ["caller"],
            "default_interface": "caller",
            "default_portal": "caller",
            "must_change_password": False,
        }
        headers = {"Authorization": f"Bearer {token}"}
        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET}):
            with patch.object(self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=caller_identity)):
                bad = self.client.post(
                    "/api/caller/calls",
                    headers=headers,
                    json={"sid": 5, "ac_no": 84, "village_id": None, "has_problem": True, "summary": "   "},
                )
                self.assertEqual(bad.status_code, 422)

                self.dummy_session = _DummySession(results=[[(5, 84, None)]])
                ok = self.client.post(
                    "/api/caller/calls",
                    headers=headers,
                    json={
                        "sid": 5,
                        "ac_no": 84,
                        "village_id": None,
                        "has_problem": False,
                        "response_status": "not_receive",
                        "feedback": "Ringing",
                    },
                )
                self.assertEqual(ok.status_code, 201, ok.text)
                payload = ok.json()
                self.assertEqual(payload["response_status"], "NOT RECEIVE")
                self.assertEqual(payload["caller_pid"], 3)

    def _caller_identity(self, pid: int = 3, username: str = "aman") -> dict:
        return {
            "actor_type": "user",
            "pid": pid,
            "username": username,
            "role": "caller",
            "roles": ["caller"],
            "portals": ["caller"],
            "portal_roles": {"caller": ["caller"]},
            "interfaces": ["caller"],
            "default_interface": "caller",
            "default_portal": "caller",
            "must_change_password": False,
        }

    def _admin_identity(self, pid: int = 20, username: str = "admin_user") -> dict:
        return {
            "actor_type": "user",
            "pid": pid,
            "username": username,
            "role": "admin",
            "roles": ["admin"],
            "portals": ["caller"],
            "portal_roles": {"caller": ["admin"]},
            "interfaces": ["caller_admin"],
            "default_interface": "caller_admin",
            "default_portal": "caller",
            "must_change_password": False,
        }

    def test_audit_details_sanitize_credentials(self) -> None:
        cleaned = self.caller_routes._sanitize_audit_details(
            {
                "name": "Ravi",
                "hashed_password": "deadbeef",
                "salt": "abc",
                "nested": {"token": "secret", "phone": "999"},
            }
        )
        self.assertEqual(cleaned["name"], "Ravi")
        self.assertNotIn("hashed_password", cleaned)
        self.assertNotIn("salt", cleaned)
        self.assertEqual(cleaned["nested"]["phone"], "999")
        self.assertNotIn("token", cleaned["nested"])

    def test_create_contact_writes_created_audit_atomically(self) -> None:
        from electoral_db.models import SamparkSutra, SamparkSutraAuditLog

        token = self._make_user_token("3")
        caller = self._caller_identity()
        headers = {"Authorization": f"Bearer {token}"}
        village_row = {
            "village_id": 10,
            "village_name": "Rampur",
            "ac_name": "Bijnor",
            "district_name": "Bijnor",
        }
        self.dummy_session = _DummySession(results=[[None], [village_row]])
        self.app.dependency_overrides[self.caller_routes.get_database_session] = self._override_current_session()

        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET}):
            with patch.object(self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=caller)):
                res = self.client.post(
                    "/api/caller/sampark-sutras",
                    headers=headers,
                    json={
                        "name": "Ravi Kumar",
                        "phone": "9876500001",
                        "ac_no": 22,
                        "village_id": 10,
                        "fathers_name": "Ram",
                        "age": 34,
                    },
                )
        self.assertEqual(res.status_code, 201, res.text)
        self.assertTrue(self.dummy_session.committed)
        self.assertEqual(len(self.dummy_session.added), 2)
        contact = next(obj for obj in self.dummy_session.added if isinstance(obj, SamparkSutra))
        audit = next(obj for obj in self.dummy_session.added if isinstance(obj, SamparkSutraAuditLog))
        self.assertEqual(contact.phone, "9876500001")
        self.assertEqual(audit.action, "CREATED")
        self.assertEqual(audit.sid, contact.sid)
        self.assertEqual(audit.caller_pid, 3)
        self.assertEqual(audit.username, "aman")

    def test_delete_contact_rejects_when_historical_calls_exist(self) -> None:
        from electoral_db.models import SamparkSutra

        token = self._make_user_token("3")
        caller = self._caller_identity()
        headers = {"Authorization": f"Bearer {token}"}
        contact = SamparkSutra(
            sid=55,
            name="Keep Me",
            phone="9876500099",
            ac_no=22,
            village_id=10,
        )
        self.dummy_session = _DummySession(
            results=[[(contact, "Rampur", "Bijnor")]],
            scalars=[3],
        )
        self.app.dependency_overrides[self.caller_routes.get_database_session] = self._override_current_session()

        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET}):
            with patch.object(self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=caller)):
                res = self.client.delete("/api/caller/sampark-sutras/55", headers=headers)
        self.assertEqual(res.status_code, 409, res.text)
        self.assertIn("historical call", res.json()["detail"].lower())
        self.assertEqual(self.dummy_session.deleted, [])
        self.assertFalse(any(type(obj).__name__ == "SamparkSutraAuditLog" for obj in self.dummy_session.added))

    def test_delete_contact_writes_deleted_audit_and_retains_sid(self) -> None:
        from electoral_db.models import SamparkSutra, SamparkSutraAuditLog

        token = self._make_user_token("3")
        caller = self._caller_identity()
        headers = {"Authorization": f"Bearer {token}"}
        contact = SamparkSutra(
            sid=56,
            name="Gone",
            phone="9876500088",
            ac_no=22,
            village_id=None,
        )
        self.dummy_session = _DummySession(
            results=[[(contact, None, "Bijnor")]],
            scalars=[0],
        )
        self.app.dependency_overrides[self.caller_routes.get_database_session] = self._override_current_session()

        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET}):
            with patch.object(self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=caller)):
                res = self.client.delete("/api/caller/sampark-sutras/56?reason=duplicate", headers=headers)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(len(self.dummy_session.deleted), 1)
        audit = next(obj for obj in self.dummy_session.added if isinstance(obj, SamparkSutraAuditLog))
        self.assertEqual(audit.action, "DELETED")
        self.assertEqual(audit.sid, 56)
        self.assertEqual(audit.details["reason"], "duplicate")
        self.assertTrue(self.dummy_session.committed)

    def test_audit_logs_authorization_allows_caller_and_admin(self) -> None:
        token = self._make_user_token("7")
        headers = {"Authorization": f"Bearer {token}"}

        def _bind_empty_session():
            session = _DummySession(results=[[]])

            async def _override(request: Request):
                request.state.db_session = session
                yield session

            self.app.dependency_overrides[self.caller_routes.get_database_session] = _override

        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET}):
            with patch.object(
                self.caller_routes,
                "verify_regular_user_token",
                AsyncMock(return_value=self._caller_identity(pid=7, username="caller_only")),
            ):
                _bind_empty_session()
                self.assertEqual(
                    self.client.get("/api/caller/sampark-sutras/audit-logs", headers=headers).status_code,
                    200,
                )

            with patch.object(
                self.caller_routes,
                "verify_regular_user_token",
                AsyncMock(return_value=self._admin_identity()),
            ):
                _bind_empty_session()
                self.assertEqual(
                    self.client.get("/api/caller/sampark-sutras/audit-logs", headers=headers).status_code,
                    200,
                )

            analytics_only = {
                **self._caller_identity(),
                "portals": ["analytics"],
                "portal_roles": {"analytics": ["admin"]},
                "interfaces": ["analytics"],
                "default_interface": "analytics",
                "default_portal": "analytics",
            }
            with patch.object(
                self.caller_routes,
                "verify_regular_user_token",
                AsyncMock(return_value=analytics_only),
            ):
                _bind_empty_session()
                self.assertEqual(
                    self.client.get("/api/caller/sampark-sutras/audit-logs", headers=headers).status_code,
                    403,
                )

    def _override_current_session(self):
        session = self.dummy_session

        async def _override(request: Request):
            request.state.db_session = session
            yield session

        return _override
