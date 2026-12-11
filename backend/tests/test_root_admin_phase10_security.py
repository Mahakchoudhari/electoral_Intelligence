"""Root Admin Phase 10 — security matrix (no auth dependency override)."""

from __future__ import annotations

import importlib
import secrets
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from electoral_db.auth import (
    REGULAR_TOKEN_ISSUER,
    ROOT_ADMIN_TOKEN_ISSUER,
    AccountBlockedError,
    PasswordChangeRequiredError,
    TokenValidationError,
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
        users_svc = importlib.import_module("app.root_admin.services.users")
        geography_svc = importlib.import_module("app.root_admin.services.geography")
        imports_svc = importlib.import_module("app.root_admin.services.imports")
        audit_svc = importlib.import_module("app.root_admin.services.audit")
        return main_mod, ra_deps, users_svc, geography_svc, imports_svc, audit_svc
    finally:
        sys.path.remove(root_str)
        for k in list(sys.modules):
            if k == "app" or k.startswith("app."):
                sys.modules.pop(k, None)
        sys.modules.update(saved_modules)


class _DummyResult:
    def scalars(self):
        return self

    def scalar_one(self):
        return 0

    def scalar_one_or_none(self):
        return None

    def all(self):
        return []


class _DummySession:
    def begin(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    async def execute(self, *_a, **_k):
        return _DummyResult()

    async def commit(self):
        return None

    async def rollback(self):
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


SAMPLE_PATHS = (
    ("get", "/api/root-admin/users"),
    ("get", "/api/root-admin/settings/capabilities"),
    ("get", "/api/root-admin/audit-logs/export?max_rows=10"),
    ("post", "/api/root-admin/import-batches"),
    ("post", "/api/root-admin/settings"),
)


class RootAdminPhase10SecurityTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        (
            cls.backend_main,
            cls.ra_deps,
            cls.users_svc,
            cls.geography_svc,
            cls.imports_svc,
            cls.audit_svc,
        ) = _import_isolated_backend()
        cls.app = cls.backend_main.app

    def setUp(self) -> None:
        async def _override_session():
            yield _DummySession()

        # Intentionally do NOT override require_root_admin — exercise real auth path.
        self.app.dependency_overrides[self.ra_deps.get_database_session] = _override_session
        self.app.dependency_overrides[self.backend_main.get_database_session] = _override_session
        self.app.state.database_runtime = _DummyRuntime()
        self.client = TestClient(self.app)
        self.env = patch.dict(
            "os.environ",
            {
                "AUTH_JWT_SECRET": REGULAR_SECRET,
                "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET,
            },
            clear=False,
        )
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.app.dependency_overrides.clear()

    def _root_token(self, *, exp_delta: int = 300, tv: int = 1) -> str:
        now = int(time.time())
        return encode_jwt_hs256(
            {
                "iss": ROOT_ADMIN_TOKEN_ISSUER,
                "actor_type": "root_admin",
                "sub": "1",
                "username": "root_boss",
                "roles": ["root_admin"],
                "portals": ["root-admin"],
                "tv": tv,
                "iat": now,
                "exp": now + exp_delta,
                "jti": secrets.token_hex(8),
            },
            ROOT_SECRET,
        )

    def _regular_token(self, *, portals=None, portal_roles=None) -> str:
        now = int(time.time())
        return encode_jwt_hs256(
            {
                "iss": REGULAR_TOKEN_ISSUER,
                "actor_type": "user",
                "sub": "9",
                "username": "analytics_admin",
                "roles": ["admin"],
                "portals": portals or ["analytics"],
                "portal_roles": portal_roles or {"analytics": ["admin"]},
                "tv": 1,
                "iat": now,
                "exp": now + 300,
                "jti": secrets.token_hex(8),
            },
            REGULAR_SECRET,
        )

    def _auth(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_anonymous_rejected_on_sample_paths(self) -> None:
        for method, path in SAMPLE_PATHS:
            with self.subTest(method=method, path=path):
                res = getattr(self.client, method)(path)
                self.assertIn(res.status_code, (401, 403))

    def test_regular_portal_tokens_rejected(self) -> None:
        tokens = {
            "analytics_admin": self._regular_token(),
            "caller_admin": self._regular_token(
                portals=["caller"],
                portal_roles={"caller": ["admin"]},
            ),
            "caller": self._regular_token(
                portals=["caller"],
                portal_roles={"caller": ["caller"]},
            ),
        }
        create_mock = AsyncMock(return_value={"batch_id": 1})
        with patch.object(self.imports_svc, "create_import_batch", create_mock):
            for label, token in tokens.items():
                for method, path in SAMPLE_PATHS:
                    with self.subTest(actor=label, method=method, path=path):
                        kwargs = {"headers": self._auth(token)}
                        if method == "post" and "import-batches" in path:
                            kwargs["json"] = {
                                "source_file": "x.csv",
                                "rows": [{"station_name_raw": "A"}],
                            }
                        res = getattr(self.client, method)(path, **kwargs)
                        self.assertIn(res.status_code, (401, 403))
        create_mock.assert_not_awaited()

    def test_invalid_and_expired_tokens_rejected(self) -> None:
        cases = {
            "garbage": "not-a-jwt",
            "wrong_secret": encode_jwt_hs256(
                {
                    "iss": ROOT_ADMIN_TOKEN_ISSUER,
                    "actor_type": "root_admin",
                    "sub": "1",
                    "tv": 1,
                    "iat": int(time.time()),
                    "exp": int(time.time()) + 300,
                },
                secrets.token_urlsafe(48),
            ),
            "expired": self._root_token(exp_delta=-60),
        }
        create_mock = AsyncMock()
        with patch.object(self.imports_svc, "create_import_batch", create_mock):
            for label, token in cases.items():
                with self.subTest(case=label):
                    res = self.client.post(
                        "/api/root-admin/import-batches",
                        headers=self._auth(token),
                        json={"source_file": "x.csv", "rows": [{"station_name_raw": "A"}]},
                    )
                    self.assertEqual(res.status_code, 401)
        create_mock.assert_not_awaited()

    def test_blocked_root_admin_rejected(self) -> None:
        create_mock = AsyncMock()
        with (
            patch.object(
                self.ra_deps,
                "verify_root_admin_token",
                AsyncMock(side_effect=AccountBlockedError("blocked")),
            ),
            patch.object(self.imports_svc, "create_import_batch", create_mock),
        ):
            res = self.client.post(
                "/api/root-admin/import-batches",
                headers=self._auth(self._root_token()),
                json={"source_file": "x.csv", "rows": [{"station_name_raw": "A"}]},
            )
        self.assertEqual(res.status_code, 403)
        create_mock.assert_not_awaited()

    def test_must_change_password_blocks_domain_apis(self) -> None:
        identity = {**ROOT_IDENTITY, "must_change_password": True}
        with patch.object(
            self.ra_deps,
            "verify_root_admin_token",
            AsyncMock(return_value=identity),
        ):
            res = self.client.get(
                "/api/root-admin/users",
                headers=self._auth(self._root_token()),
            )
        self.assertEqual(res.status_code, 403)
        self.assertIn("password", res.json()["detail"].lower())

    def test_root_capabilities_ok_without_secrets(self) -> None:
        with patch.object(
            self.ra_deps,
            "verify_root_admin_token",
            AsyncMock(return_value=ROOT_IDENTITY),
        ):
            res = self.client.get(
                "/api/root-admin/settings/capabilities",
                headers=self._auth(self._root_token()),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        blob = (
            str(body)
            .lower()
            .replace("jwt_secrets_exposed", "")
            .replace("credentials_exposed", "")
        )
        for needle in ("password", "jwt_secret", "database_url", "api_key", "postgres://"):
            self.assertNotIn(needle, blob)

    def test_settings_persist_501_for_root(self) -> None:
        with patch.object(
            self.ra_deps,
            "verify_root_admin_token",
            AsyncMock(return_value=ROOT_IDENTITY),
        ):
            res = self.client.post(
                "/api/root-admin/settings",
                headers=self._auth(self._root_token()),
                json={},
            )
        self.assertEqual(res.status_code, 501)

    def test_export_max_rows_bound(self) -> None:
        with patch.object(
            self.ra_deps,
            "verify_root_admin_token",
            AsyncMock(return_value=ROOT_IDENTITY),
        ):
            res = self.client.get(
                "/api/root-admin/audit-logs/export?max_rows=5001",
                headers=self._auth(self._root_token()),
            )
        self.assertEqual(res.status_code, 422)

    def test_privilege_escalation_rejected_on_user_create(self) -> None:
        with (
            patch.object(
                self.ra_deps,
                "verify_root_admin_token",
                AsyncMock(return_value=ROOT_IDENTITY),
            ),
            patch.object(self.users_svc, "create_user", AsyncMock()) as create_user,
        ):
            res = self.client.post(
                "/api/root-admin/users",
                headers=self._auth(self._root_token()),
                json={
                    "username": "root_sneaky",
                    "role": "root_admin",
                    "interfaces": ["root_admin"],
                },
            )
        self.assertEqual(res.status_code, 422)
        create_user.assert_not_awaited()

    def test_dangerous_ops_forever_501(self) -> None:
        """Production refresh + import-batches GeoJSON stay blocked forever in Root Admin.

        Commit/apply become Workstream C surfaces — covered adaptively in PR contract tests.
        """
        with patch.object(
            self.ra_deps,
            "verify_root_admin_token",
            AsyncMock(return_value=ROOT_IDENTITY),
        ):
            for path in (
                "/api/root-admin/import-batches/geojson",
                "/api/root-admin/import-batches/refresh",
                "/api/root-admin/database/refresh",
                "/api/root-admin/settings/demo/reset",
                "/api/root-admin/settings/reset-demo",
            ):
                with self.subTest(path=path):
                    res = self.client.post(path, headers=self._auth(self._root_token()))
                    self.assertEqual(res.status_code, 501)

    def test_source_file_path_rejected(self) -> None:
        # Parent-path segment basename "passwd" is alphanumeric — accepted as label only.
        self.assertEqual(self.imports_svc._sanitize_source_file("../etc/passwd"), "passwd")
        self.assertEqual(
            self.imports_svc._sanitize_source_file(r"C:\Windows\file.csv"),
            "file.csv",
        )
        self.assertEqual(self.imports_svc._sanitize_source_file("/tmp/demo.csv"), "demo.csv")
        with self.assertRaises(ValueError):
            self.imports_svc._sanitize_source_file("bad name.csv")
        with self.assertRaises(ValueError):
            self.imports_svc._sanitize_source_file("..")
        with self.assertRaises(ValueError):
            self.imports_svc._sanitize_source_file("")

    def test_user_activity_redacts_sensitive_keys(self) -> None:
        class _Row:
            audit_id = 7
            acting_root_admin_id = 1
            acting_username = "root_boss"
            target_user_pid = 3
            action = "USER_PASSWORD_RESET"
            outcome = "SUCCESS"
            previous_value = {"password": "secret-value", "username": "bob"}
            updated_value = {"temporary_password": "Tmp#leak", "must_change_password": True}
            reason = "reset"
            created_at = None

        redacted = self.audit_svc.serialize_audit_entry(_Row(), include_payloads=True)
        self.assertEqual(redacted["previous_value"]["password"], "[REDACTED]")
        self.assertEqual(redacted["updated_value"]["temporary_password"], "[REDACTED]")
        self.assertEqual(redacted["previous_value"]["username"], "bob")

    def test_revoked_token_version_rejected(self) -> None:
        create_mock = AsyncMock()
        with (
            patch.object(
                self.ra_deps,
                "verify_root_admin_token",
                AsyncMock(side_effect=TokenValidationError("invalidated")),
            ),
            patch.object(self.imports_svc, "create_import_batch", create_mock),
        ):
            res = self.client.post(
                "/api/root-admin/import-batches",
                headers=self._auth(self._root_token()),
                json={"source_file": "x.csv", "rows": [{"station_name_raw": "A"}]},
            )
        self.assertEqual(res.status_code, 401)
        create_mock.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
