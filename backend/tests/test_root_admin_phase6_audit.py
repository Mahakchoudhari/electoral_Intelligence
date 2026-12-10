"""Root Admin Phase 6 — read-only audit logs governance console."""

from __future__ import annotations

import importlib
import os
import secrets
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from electoral_db.auth import (
    REGULAR_TOKEN_ISSUER,
    ROOT_ADMIN_TOKEN_ISSUER,
    encode_jwt_hs256,
)
from fastapi.testclient import TestClient


REPO_ROOT = Path(__file__).resolve().parents[2]
REGULAR_SECRET = secrets.token_urlsafe(48)
ROOT_SECRET = secrets.token_urlsafe(48)


def _import_isolated_backend():
    saved_modules = {
        k: sys.modules.pop(k) for k in list(sys.modules) if k == "app" or k.startswith("app.")
    }
    root_str = str(REPO_ROOT / "backend")
    sys.path.insert(0, root_str)
    try:
        main_mod = importlib.import_module("app.main")
        ra_deps = importlib.import_module("app.root_admin.dependencies")
        audit_svc = importlib.import_module("app.root_admin.services.audit")
        return main_mod, ra_deps, audit_svc
    finally:
        sys.path.remove(root_str)
        for k in list(sys.modules):
            if k == "app" or k.startswith("app."):
                sys.modules.pop(k, None)
        sys.modules.update(saved_modules)


class _DummyResult:
    def all(self):
        return []

    def mappings(self):
        return self

    def first(self):
        return None

    def scalars(self):
        return self

    def scalar_one(self):
        return 0

    def scalar_one_or_none(self):
        return None


class _DummySession:
    def begin(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def execute(self, *_args, **_kwargs):
        return _DummyResult()

    async def commit(self):
        return None

    async def rollback(self):
        return None

    def add(self, *_args, **_kwargs):
        return None


class _DummyRuntime:
    def session(self):
        return _DummySession()


ROOT_IDENTITY = {
    "actor_type": "root_admin",
    "root_admin_id": 1,
    "username": "root_boss",
    "role": "root_admin",
    "roles": ["root_admin"],
    "portals": ["root-admin"],
    "default_portal": "root-admin",
    "must_change_password": False,
}


SAMPLE_ITEM = {
    "audit_id": 7,
    "acting_root_admin_id": 1,
    "acting_admin": "root_boss",
    "acting_username": "root_boss",
    "target_user_pid": 42,
    "action": "user.update",
    "outcome": "SUCCESS",
    "status": "SUCCESS",
    "entity_type": "user",
    "entity_id": 42,
    "entity_label": "pid=42",
    "reason": None,
    "notes": None,
    "timestamp": "2026-12-10T12:00:00+00:00",
    "created_at": "2026-12-10T12:00:00+00:00",
    "previous_value": {"username": "old"},
    "updated_value": {"username": "new", "password_hash": "[REDACTED]"},
    "mutations_allowed": False,
}


class RootAdminPhase6AuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, cls.ra_deps, cls.audit_svc = _import_isolated_backend()
        cls.app = cls.backend_main.app

    def setUp(self) -> None:
        async def _override_session():
            yield _DummySession()

        async def _override_root_admin():
            return ROOT_IDENTITY

        self.app.dependency_overrides[self.ra_deps.get_database_session] = _override_session
        self.app.dependency_overrides[self.ra_deps.require_root_admin] = _override_root_admin
        self.app.dependency_overrides[self.backend_main.get_database_session] = _override_session
        self.app.state.database_runtime = _DummyRuntime()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.app.dependency_overrides.clear()

    def _root_headers(self) -> dict[str, str]:
        now = int(time.time())
        token = encode_jwt_hs256(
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
        return {"Authorization": f"Bearer {token}"}

    def _user_headers(self) -> dict[str, str]:
        now = int(time.time())
        token = encode_jwt_hs256(
            {
                "iss": REGULAR_TOKEN_ISSUER,
                "actor_type": "user",
                "sub": "9",
                "tv": 1,
                "iat": now,
                "exp": now + 300,
            },
            REGULAR_SECRET,
        )
        return {"Authorization": f"Bearer {token}"}

    def test_audit_routes_reject_unauthenticated(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        for path in (
            "/api/root-admin/audit-logs",
            "/api/root-admin/audit-logs/filter-options",
            "/api/root-admin/audit-logs/export",
            "/api/root-admin/audit-logs/7",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 401)

    def test_audit_routes_reject_regular_user_token(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        with patch.dict(
            os.environ,
            {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET},
        ):
            res = self.client.get(
                "/api/root-admin/audit-logs",
                headers=self._user_headers(),
            )
            self.assertEqual(res.status_code, 401)

    def test_list_audit_logs_shape(self) -> None:
        fake = {
            "items": [SAMPLE_ITEM],
            "page": 1,
            "page_size": 50,
            "total": 1,
            "schema_notes": {
                "source_table": "root_admin_audit_logs",
                "mutations_allowed": False,
            },
        }
        with patch.object(self.audit_svc, "list_audit_logs", AsyncMock(return_value=fake)):
            res = self.client.get(
                "/api/root-admin/audit-logs?page=1&page_size=50&outcome=SUCCESS",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 1)
        self.assertFalse(body["items"][0]["mutations_allowed"])
        self.assertEqual(body["items"][0]["updated_value"]["password_hash"], "[REDACTED]")
        self.assertEqual(body["schema_notes"]["source_table"], "root_admin_audit_logs")

    def test_get_audit_log_not_found(self) -> None:
        with patch.object(self.audit_svc, "get_audit_log", AsyncMock(return_value=None)):
            res = self.client.get(
                "/api/root-admin/audit-logs/999999",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 404)

    def test_get_audit_log_detail(self) -> None:
        detail = {**SAMPLE_ITEM, "schema_notes": {"mutations_allowed": False}}
        with patch.object(self.audit_svc, "get_audit_log", AsyncMock(return_value=detail)):
            res = self.client.get(
                "/api/root-admin/audit-logs/7",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["audit_id"], 7)
        self.assertEqual(res.json()["entity_type"], "user")

    def test_export_audit_logs_bounded(self) -> None:
        fake = {
            "items": [SAMPLE_ITEM],
            "total": 100,
            "exported": 1,
            "truncated": True,
            "max_rows": 5000,
            "schema_notes": {"export_max_rows": 5000},
            "mutations_allowed": False,
        }
        mock = AsyncMock(return_value=fake)
        with patch.object(self.audit_svc, "export_audit_logs", mock):
            res = self.client.get(
                "/api/root-admin/audit-logs/export?max_rows=5000",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["truncated"])
        self.assertEqual(body["max_rows"], 5000)
        self.assertFalse(body["mutations_allowed"])

    def test_mutations_disabled(self) -> None:
        for method, path in (
            ("post", "/api/root-admin/audit-logs"),
            ("patch", "/api/root-admin/audit-logs/7"),
            ("delete", "/api/root-admin/audit-logs/7"),
        ):
            with self.subTest(method=method, path=path):
                res = getattr(self.client, method)(path, headers=self._root_headers())
                self.assertEqual(res.status_code, 501)

    def test_redact_sensitive_payload_keys(self) -> None:
        payload = {
            "username": "alice",
            "password": "secret123",
            "password_hash": "abc",
            "nested": {"api_key": "k", "ok": 1},
            "list": [{"token": "t"}, "plain"],
        }
        redacted = self.audit_svc.redact_audit_payload(payload)
        self.assertEqual(redacted["username"], "alice")
        self.assertEqual(redacted["password"], "[REDACTED]")
        self.assertEqual(redacted["password_hash"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["api_key"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["ok"], 1)
        self.assertEqual(redacted["list"][0]["token"], "[REDACTED]")
        self.assertEqual(redacted["list"][1], "plain")
