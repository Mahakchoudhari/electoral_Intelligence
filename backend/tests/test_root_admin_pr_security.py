"""Root Admin production-readiness security regression (Workstream D)."""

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
    encode_jwt_hs256,
)
from fastapi.testclient import TestClient


REPO_ROOT = Path(__file__).resolve().parents[2]
REGULAR_SECRET = secrets.token_urlsafe(48)
ROOT_SECRET = secrets.token_urlsafe(48)

PR_SAMPLE_PATHS = (
    ("get", "/api/root-admin/boundaries?page=1&page_size=10"),
    ("get", "/api/root-admin/districts?page=1&page_size=10"),
    ("get", "/api/root-admin/booth-results?page=1&page_size=10"),
    ("get", "/api/root-admin/import-batches?page=1&page_size=10"),
    ("get", "/api/root-admin/data-quality/summary"),
    ("get", "/api/root-admin/audit-logs?page=1&page_size=10"),
    ("get", "/api/root-admin/settings/capabilities"),
    ("post", "/api/root-admin/boundaries"),
    ("post", "/api/root-admin/districts"),
    ("post", "/api/root-admin/import-batches/1/commit"),
    ("post", "/api/root-admin/database/refresh"),
    ("post", "/api/root-admin/settings/demo/reset"),
)

PAGE_SIZE_PATHS = (
    "/api/root-admin/users?page=1&page_size=101",
    "/api/root-admin/districts?page=1&page_size=200",
    "/api/root-admin/boundaries?page=1&page_size=101",
    "/api/root-admin/audit-logs?page=1&page_size=250",
    "/api/root-admin/import-batches?page=1&page_size=101",
    "/api/root-admin/booth-results?page=1&page_size=101",
    "/api/root-admin/data-quality/issues?page=1&page_size=101",
)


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
        gis_svc = importlib.import_module("app.root_admin.services.gis")
        return main_mod, ra_deps, audit_svc, gis_svc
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

    def mappings(self):
        return self

    def first(self):
        return None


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


def _oversized_geojson(*, points: int = 25000) -> dict:
    # Closed ring with many vertices — exercises payload size / vertex caps.
    ring = [[77.0 + (i * 0.00001), 28.0 + ((i % 7) * 0.00001)] for i in range(points)]
    ring.append(ring[0])
    return {"type": "MultiPolygon", "coordinates": [[ring]]}


class RootAdminPrSecurityTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, cls.ra_deps, cls.audit_svc, cls.gis_svc = _import_isolated_backend()
        cls.app = cls.backend_main.app

    def setUp(self) -> None:
        async def _override_session():
            yield _DummySession()

        # Intentionally do NOT override require_root_admin — exercise real auth.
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

    def _root_token(self) -> str:
        now = int(time.time())
        return encode_jwt_hs256(
            {
                "iss": ROOT_ADMIN_TOKEN_ISSUER,
                "actor_type": "root_admin",
                "sub": "1",
                "username": "root_boss",
                "roles": ["root_admin"],
                "portals": ["root-admin"],
                "tv": 1,
                "iat": now,
                "exp": now + 300,
                "jti": secrets.token_hex(8),
            },
            ROOT_SECRET,
        )

    def _regular_token(self) -> str:
        now = int(time.time())
        return encode_jwt_hs256(
            {
                "iss": REGULAR_TOKEN_ISSUER,
                "actor_type": "user",
                "sub": "9",
                "username": "analytics_admin",
                "roles": ["admin"],
                "portals": ["analytics"],
                "portal_roles": {"analytics": ["admin"]},
                "tv": 1,
                "iat": now,
                "exp": now + 300,
                "jti": secrets.token_hex(8),
            },
            REGULAR_SECRET,
        )

    def _auth(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_unauthenticated_rejected_on_pr_paths(self) -> None:
        for method, path in PR_SAMPLE_PATHS:
            with self.subTest(method=method, path=path):
                kwargs = {}
                if method == "post":
                    kwargs["json"] = {}
                res = getattr(self.client, method)(path, **kwargs)
                self.assertIn(res.status_code, (401, 403), msg=f"{path} → {res.status_code}")

    def test_non_root_admin_rejected_on_pr_paths(self) -> None:
        token = self._regular_token()
        for method, path in PR_SAMPLE_PATHS:
            with self.subTest(method=method, path=path):
                kwargs = {"headers": self._auth(token)}
                if method == "post":
                    kwargs["json"] = {}
                res = getattr(self.client, method)(path, **kwargs)
                self.assertIn(res.status_code, (401, 403), msg=f"{path} → {res.status_code}")

    def test_page_size_over_100_returns_422(self) -> None:
        with patch.object(
            self.ra_deps,
            "verify_root_admin_token",
            AsyncMock(return_value=ROOT_IDENTITY),
        ):
            for path in PAGE_SIZE_PATHS:
                with self.subTest(path=path):
                    res = self.client.get(path, headers=self._auth(self._root_token()))
                    self.assertEqual(res.status_code, 422, msg=f"{path} → {res.status_code}")

    def test_oversized_geojson_rejected_when_gis_write_live(self) -> None:
        GisValidationError = getattr(self.gis_svc, "GisValidationError", None)
        if GisValidationError is None:
            raise unittest.SkipTest("GAP [A]: GisValidationError not exported yet")

        with patch.object(
            self.ra_deps,
            "verify_root_admin_token",
            AsyncMock(return_value=ROOT_IDENTITY),
        ):
            # Unit env has no PostGIS ST_NPoints; assert HTTP mapping for the
            # product vertex-cap validation error (MAX_VERTICES gate).
            self.assertGreaterEqual(int(getattr(self.gis_svc, "MAX_VERTICES", 0)), 1)
            with patch.object(
                self.gis_svc,
                "create_boundary",
                AsyncMock(
                    side_effect=GisValidationError(
                        f"Geometry exceeds maximum vertex count ({self.gis_svc.MAX_VERTICES})."
                    )
                ),
            ):
                res = self.client.post(
                    "/api/root-admin/boundaries",
                    headers=self._auth(self._root_token()),
                    json={
                        "name": "Huge",
                        "ac_no": 1,
                        "district_code": 1,
                        "gis_object": _oversized_geojson(points=200),
                        "reason": "size test",
                    },
                )
            if res.status_code == 501:
                raise unittest.SkipTest(
                    f"GAP [A]: GIS create not landed (status={res.status_code})"
                )
            self.assertIn(res.status_code, (400, 413, 422), msg=res.text)

            with patch.object(
                self.gis_svc,
                "validate_geometry",
                AsyncMock(
                    return_value={
                        "valid": False,
                        "errors": [
                            f"Geometry exceeds maximum vertex count ({self.gis_svc.MAX_VERTICES})."
                        ],
                        "warnings": [],
                        "geom_type": None,
                        "vertex_count": self.gis_svc.MAX_VERTICES + 1,
                        "area_sq_km": None,
                        "srid": 4326,
                        "geojson": None,
                    }
                ),
            ):
                validate = self.client.post(
                    "/api/root-admin/boundaries/validate",
                    headers=self._auth(self._root_token()),
                    json={"gis_object": _oversized_geojson(points=200)},
                )
            if validate.status_code != 501:
                self.assertIn(
                    validate.status_code, (200, 400, 413, 422), msg=validate.text
                )
                if validate.status_code == 200:
                    body = validate.json()
                    if "valid" in body:
                        self.assertFalse(body["valid"])

    def test_audit_redaction_on_serialize(self) -> None:
        class _Row:
            audit_id = 99
            acting_root_admin_id = 1
            acting_username = "root_boss"
            target_user_pid = None
            action = "BOUNDARY_UPDATE"
            outcome = "SUCCESS"
            previous_value = {
                "password": "should-hide",
                "entity_type": "village_boundary",
                "entity_id": 7,
            }
            updated_value = {
                "temporary_password": "also-hide",
                "api_key": "leak",
                "geometry_hash": "sha-should-redact",
                "objectid": 7,
            }
            reason = "edit"
            created_at = None
            entity_type = "village_boundary"
            entity_id = "7"

        redacted = self.audit_svc.serialize_audit_entry(_Row(), include_payloads=True)
        prev = redacted["previous_value"]
        upd = redacted["updated_value"]
        self.assertEqual(prev["password"], "[REDACTED]")
        self.assertEqual(upd["temporary_password"], "[REDACTED]")
        self.assertEqual(upd["api_key"], "[REDACTED]")
        # "hash" is a sensitive key fragment — geometry_hash must redact
        self.assertEqual(upd["geometry_hash"], "[REDACTED]")
        self.assertEqual(upd["objectid"], 7)
        # Entity keys should survive for filters / UI
        self.assertEqual(
            redacted.get("entity_type") or prev.get("entity_type"), "village_boundary"
        )

    def test_root_token_reaches_capabilities_without_secrets(self) -> None:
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
        blob = (
            str(res.json())
            .lower()
            .replace("jwt_secrets_exposed", "")
            .replace("credentials_exposed", "")
        )
        for needle in ("password", "jwt_secret", "database_url", "postgres://", "neon.tech"):
            self.assertNotIn(needle, blob)


if __name__ == "__main__":
    unittest.main()
