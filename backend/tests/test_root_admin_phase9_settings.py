"""Root Admin Phase 9 — settings capabilities (no demo, no secrets)."""

from __future__ import annotations

import importlib
import secrets
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from electoral_db.auth import ROOT_ADMIN_TOKEN_ISSUER, encode_jwt_hs256
from fastapi.testclient import TestClient


REPO_ROOT = Path(__file__).resolve().parents[2]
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
        settings_svc = importlib.import_module("app.root_admin.services.settings")
        return main_mod, ra_deps, settings_svc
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


class RootAdminPhase9SettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, cls.ra_deps, cls.settings_svc = _import_isolated_backend()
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

    def test_capabilities_requires_auth(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        self.assertEqual(
            self.client.get("/api/root-admin/settings/capabilities").status_code, 401
        )

    def test_capabilities_shape(self) -> None:
        res = self.client.get(
            "/api/root-admin/settings/capabilities",
            headers=self._root_headers(),
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        caps = body["capabilities"]
        self.assertFalse(body["server_settings_table"])
        self.assertEqual(body["preferences_storage"], "browser_local")
        self.assertFalse(caps["security"]["demo_reset_available"])
        self.assertFalse(caps["security"]["simulated_latency_available"])
        self.assertFalse(caps["security"]["credentials_exposed"])
        self.assertTrue(caps["modules"]["imports"]["commit"])
        self.assertFalse(caps["modules"]["imports"]["geojson"])
        self.assertTrue(caps["modules"]["gis_boundaries"]["write"])
        self.assertTrue(caps["modules"]["gis_boundaries"]["advanced_editing"])
        self.assertTrue(caps["modules"]["booth_results"]["corrections"])
        self.assertTrue(caps["modules"]["geography"]["districts"]["create"])
        self.assertTrue(caps["modules"]["data_quality"]["resolve_persistent"])
        self.assertFalse(caps["modules"]["data_quality"]["fabricated_scores"])
        # Ensure no secret-like keys/values leaked.
        # Strip known-safe boolean flag names that contain secret-ish substrings.
        blob = (
            str(body)
            .lower()
            .replace("jwt_secrets_exposed", "")
            .replace("credentials_exposed", "")
        )
        for needle in ("password", "jwt_secret", "database_url", "api_key", "postgres://"):
            self.assertNotIn(needle, blob)
        self.assertFalse(caps["security"]["jwt_secrets_exposed"])

    def test_persist_and_demo_reset_disabled(self) -> None:
        for method, path in (
            ("post", "/api/root-admin/settings"),
            ("put", "/api/root-admin/settings"),
            ("patch", "/api/root-admin/settings"),
            ("post", "/api/root-admin/settings/demo/reset"),
            ("post", "/api/root-admin/settings/reset-demo"),
        ):
            with self.subTest(method=method, path=path):
                res = getattr(self.client, method)(path, headers=self._root_headers())
                self.assertEqual(res.status_code, 501)

    def test_capabilities_contract_constant(self) -> None:
        caps = self.settings_svc.CAPABILITIES
        self.assertFalse(caps["modules"]["settings"]["demo_controls"])
        self.assertTrue(caps["modules"]["settings"]["browser_local_preferences"])
        self.assertFalse(caps["modules"]["settings"]["persisted_server_settings"])


if __name__ == "__main__":
    unittest.main()
