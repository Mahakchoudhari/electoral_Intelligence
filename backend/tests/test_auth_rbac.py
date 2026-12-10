"""Backend and Caller Service centralized RBAC boundary tests."""

import importlib
import os
import secrets
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch

from electoral_db.auth import (
    ROOT_ADMIN_TOKEN_ISSUER,
    REGULAR_TOKEN_ISSUER,
    encode_jwt_hs256,
)
from fastapi import Request
from fastapi.testclient import TestClient


REPO_ROOT = Path(__file__).resolve().parents[2]
REGULAR_SECRET = secrets.token_urlsafe(48)
ROOT_SECRET = secrets.token_urlsafe(48)


def _import_isolated_app(root_dir: Path):
    saved_modules = {k: sys.modules.pop(k) for k in list(sys.modules) if k == "app" or k.startswith("app.")}
    root_str = str(root_dir)
    sys.path.insert(0, root_str)
    try:
        main_mod = importlib.import_module("app.main")
        routes_mod = importlib.import_module("app.routes") if (root_dir / "app" / "routes.py").exists() else None
        return main_mod, routes_mod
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


class _DummyRuntime:
    def session(self):
        return _DummySession()


class BackendRbacTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, _ = _import_isolated_app(REPO_ROOT / "backend")
        cls.caller_main, cls.caller_routes = _import_isolated_app(REPO_ROOT / "caller-service")
        cls.analytics_app = cls.backend_main.app
        cls.caller_app = cls.caller_main.app

    def setUp(self) -> None:
        async def _override_analytics_db():
            yield _DummySession()

        async def _override_caller_db(request: Request):
            request.state.db_session = _DummySession()
            yield request.state.db_session

        self.analytics_app.dependency_overrides[self.backend_main.get_database_session] = _override_analytics_db
        self.caller_app.dependency_overrides[self.caller_routes.get_database_session] = _override_caller_db
        # Auth dependencies open ephemeral runtime.session() checkouts.
        self.analytics_app.state.database_runtime = _DummyRuntime()
        self.caller_app.state.database_runtime = _DummyRuntime()
        self.analytics_client = TestClient(self.analytics_app)
        self.caller_client = TestClient(self.caller_app)

    def tearDown(self) -> None:
        self.analytics_app.dependency_overrides.clear()
        self.caller_app.dependency_overrides.clear()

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

    def test_unauthenticated_requests_are_rejected_on_protected_routes(self) -> None:
        self.assertEqual(self.analytics_client.post("/graphql", json={"query": "{ __typename }"}).status_code, 401)
        self.assertEqual(self.analytics_client.get("/api/agent/status").status_code, 401)
        self.assertEqual(self.analytics_client.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.analytics_client.get("/api/root-admin/me").status_code, 401)
        self.assertEqual(self.caller_client.get("/api/caller/me").status_code, 401)
        self.assertEqual(self.caller_client.get("/api/caller/admin/activity").status_code, 401)

    def test_caller_only_user_denied_on_analytics_and_caller_admin_and_root_admin(self) -> None:
        token = self._make_user_token("7")
        caller_identity = {
            "actor_type": "user",
            "pid": 7,
            "username": "caller_only",
            "role": "caller",
            "roles": ["caller"],
            "portals": ["caller"],
            "portal_roles": {"caller": ["caller"]},
            "default_portal": "caller",
            "must_change_password": False,
        }
        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET}):
            with patch.object(self.backend_main, "verify_regular_user_token", AsyncMock(return_value=caller_identity)):
                self.assertEqual(
                    self.analytics_client.post(
                        "/graphql",
                        json={"query": "{ __typename }"},
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.analytics_client.get(
                        "/api/agent/status",
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.analytics_client.get(
                        "/api/root-admin/me",
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    401,
                )

            with patch.object(self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=caller_identity)):
                self.assertEqual(
                    self.caller_client.get(
                        "/api/caller/me",
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.caller_client.get(
                        "/api/caller/admin/activity",
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    403,
                )

    def test_analytics_only_user_denied_on_caller_endpoints(self) -> None:
        token = self._make_user_token("9")
        analytics_identity = {
            "actor_type": "user",
            "pid": 9,
            "username": "analytics_only",
            "role": "admin",
            "roles": ["admin"],
            "portals": ["analytics"],
            "portal_roles": {"analytics": ["admin"]},
            "default_portal": "analytics",
            "must_change_password": False,
        }
        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET}):
            with patch.object(self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=analytics_identity)):
                self.assertEqual(
                    self.caller_client.get(
                        "/api/caller/me",
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.caller_client.get(
                        "/api/caller/admin/activity",
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    403,
                )

    def test_caller_admin_only_denied_on_caller_workspace_and_analytics(self) -> None:
        token = self._make_user_token("11")
        caller_admin_identity = {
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
        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET}):
            with patch.object(
                self.backend_main, "verify_regular_user_token", AsyncMock(return_value=caller_admin_identity)
            ):
                self.assertEqual(
                    self.analytics_client.post(
                        "/graphql",
                        json={"query": "{ __typename }"},
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    403,
                )

            with patch.object(
                self.caller_routes, "verify_regular_user_token", AsyncMock(return_value=caller_admin_identity)
            ):
                # Shared supporting /me is allowed for any Caller-side portal assignment.
                self.assertEqual(
                    self.caller_client.get(
                        "/api/caller/me",
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.caller_client.get(
                        "/api/caller/admin/activity",
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    200,
                )
                # Caller workspace ops require the caller role — not inherited from Caller Admin.
                self.assertEqual(
                    self.caller_client.get(
                        "/api/caller/sampark-sutras",
                        headers={"Authorization": f"Bearer {token}"},
                    ).status_code,
                    403,
                )

    def test_root_admin_token_rejected_on_regular_and_caller_endpoints(self) -> None:
        root_token = self._make_root_token()
        root_identity = {
            "actor_type": "root_admin",
            "root_admin_id": 1,
            "username": "root_boss",
            "role": "root_admin",
            "roles": ["root_admin"],
            "portals": ["root-admin"],
            "default_portal": "root-admin",
            "must_change_password": False,
        }
        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET}):
            with patch.object(self.backend_main, "verify_root_admin_token", AsyncMock(return_value=root_identity)):
                res = self.analytics_client.get(
                    "/api/root-admin/me",
                    headers={"Authorization": f"Bearer {root_token}"},
                )
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.json()["username"], "root_boss")

            self.assertEqual(
                self.analytics_client.get(
                    "/api/auth/me",
                    headers={"Authorization": f"Bearer {root_token}"},
                ).status_code,
                401,
            )
            self.assertEqual(
                self.analytics_client.post(
                    "/graphql",
                    json={"query": "{ __typename }"},
                    headers={"Authorization": f"Bearer {root_token}"},
                ).status_code,
                401,
            )
            self.assertEqual(
                self.caller_client.get(
                    "/api/caller/me",
                    headers={"Authorization": f"Bearer {root_token}"},
                ).status_code,
                401,
            )
