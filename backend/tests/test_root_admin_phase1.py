"""Root Admin Phase 1 — dashboard, geography, GIS, and authz matrix tests."""

from __future__ import annotations

import asyncio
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
    """Import backend app modules in isolation; keep refs after sys.modules cleanup."""
    saved_modules = {
        k: sys.modules.pop(k) for k in list(sys.modules) if k == "app" or k.startswith("app.")
    }
    root_str = str(REPO_ROOT / "backend")
    sys.path.insert(0, root_str)
    try:
        main_mod = importlib.import_module("app.main")
        ra_deps = importlib.import_module("app.root_admin.dependencies")
        dashboard_svc = importlib.import_module("app.root_admin.services.dashboard")
        geography_svc = importlib.import_module("app.root_admin.services.geography")
        gis_svc = importlib.import_module("app.root_admin.services.gis")
        return main_mod, ra_deps, dashboard_svc, geography_svc, gis_svc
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


class RootAdminPhase1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        (
            cls.backend_main,
            cls.ra_deps,
            cls.dashboard_svc,
            cls.geography_svc,
            cls.gis_svc,
        ) = _import_isolated_backend()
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

    # ------------------------------------------------------------------
    # Authz matrix
    # ------------------------------------------------------------------

    def test_phase1_routes_reject_unauthenticated(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        paths = [
            "/api/root-admin/dashboard/summary",
            "/api/root-admin/districts",
            "/api/root-admin/constituencies",
            "/api/root-admin/localities",
            "/api/root-admin/boundaries",
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 401)

    def test_phase1_routes_reject_analytics_admin_token(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET}):
            res = self.client.get(
                "/api/root-admin/dashboard/summary",
                headers=self._user_headers(),
            )
            self.assertEqual(res.status_code, 401)

    def test_phase1_routes_reject_caller_token(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        with patch.dict(os.environ, {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET}):
            res = self.client.get(
                "/api/root-admin/districts",
                headers=self._user_headers(),
            )
            self.assertEqual(res.status_code, 401)

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------

    def test_dashboard_summary_shape(self) -> None:
        fake = {
            "metrics": {
                "totalUsers": 3,
                "activeUsers": 2,
                "blockedUsers": 1,
                "mustChangePassword": 0,
                "districts": 10,
                "constituencies": 20,
                "villages": 100,
                "urbanWards": None,
                "urbanWardsAvailable": False,
                "boundaries": 50,
                "pollingStations": 1,
                "electionBooths": 2,
                "elections": 1,
                "parties": 4,
                "candidates": 8,
                "boothResults": 0,
                "importBatches": 1,
                "openQualityIssues": 0,
                "errorQualityIssues": 0,
                "qualityAvailable": True,
            },
            "recentActivity": [],
            "recentBatches": [],
            "topIssues": [],
            "availability": {
                "urbanWards": False,
                "dataQuality": True,
                "reason": {
                    "urbanWards": "urban_wards table not in active schema",
                },
            },
        }
        with patch.object(
            self.dashboard_svc, "dashboard_summary", AsyncMock(return_value=fake)
        ):
            res = self.client.get("/api/root-admin/dashboard/summary", headers=self._root_headers())
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertIn("metrics", body)
        self.assertFalse(body["metrics"]["urbanWardsAvailable"])
        self.assertTrue(body["metrics"]["qualityAvailable"])
        self.assertEqual(body["topIssues"], [])
        self.assertFalse(body["availability"]["urbanWards"])
        self.assertTrue(body["availability"]["dataQuality"])

    # ------------------------------------------------------------------
    # Districts
    # ------------------------------------------------------------------

    def test_list_districts_paginated_shape(self) -> None:
        fake = {
            "items": [
                {
                    "district_code": 1,
                    "name": "Demo",
                    "district_lgd": None,
                    "state_code": "27",
                    "state_name": "Maharashtra",
                    "ac_count": 2,
                    "locality_count": 5,
                    "has_geometry": True,
                }
            ],
            "page": 1,
            "page_size": 50,
            "total": 1,
            "states": [{"state_code": "27", "state_name": "Maharashtra"}],
        }
        with patch.object(
            self.geography_svc, "list_districts", AsyncMock(return_value=fake)
        ):
            res = self.client.get(
                "/api/root-admin/districts?page=1&page_size=50",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 1)
        self.assertNotIn("gis_boundary", body["items"][0])
        self.assertIn("has_geometry", body["items"][0])

    def test_patch_district_happy_path(self) -> None:
        fake = {
            "district_code": 1,
            "name": "Updated",
            "district_lgd": 123,
            "state_code": "27",
            "state_name": "Maharashtra",
            "ac_count": 2,
            "locality_count": 5,
            "has_geometry": True,
        }
        with patch.object(
            self.geography_svc, "update_district", AsyncMock(return_value=fake)
        ) as mocked:
            res = self.client.patch(
                "/api/root-admin/districts/1",
                headers=self._root_headers(),
                json={"name": "Updated", "district_lgd": 123},
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["name"], "Updated")
        mocked.assert_awaited_once()

    def test_create_district_geometry_gate(self) -> None:
        """Phase-1 was 501; PR Workstream B enables create only with valid geometry."""
        res = self.client.post(
            "/api/root-admin/districts",
            headers=self._root_headers(),
            json={"name": "Nope", "district_code": 999},
        )
        if res.status_code == 501:
            return
        # Live create must reject missing gis_boundary (NOT NULL), never invent empty polygons.
        self.assertEqual(res.status_code, 422, msg=res.text)

    # ------------------------------------------------------------------
    # Constituencies
    # ------------------------------------------------------------------

    def test_list_constituencies_ward_count_unavailable(self) -> None:
        fake = {
            "items": [
                {
                    "ac_no": 10,
                    "name": "AC Demo",
                    "district_code": 1,
                    "village_count": 3,
                    "booth_count": 1,
                    "ward_count": None,
                    "ward_count_available": False,
                }
            ],
            "page": 1,
            "page_size": 50,
            "total": 1,
        }
        with patch.object(
            self.geography_svc, "list_constituencies", AsyncMock(return_value=fake)
        ):
            res = self.client.get(
                "/api/root-admin/constituencies",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        item = res.json()["items"][0]
        self.assertIsNone(item["ward_count"])
        self.assertFalse(item["ward_count_available"])

    def test_create_constituency_happy_path(self) -> None:
        fake = {
            "ac_no": 99,
            "name": "New AC",
            "district_code": 1,
            "village_count": 0,
            "booth_count": 0,
            "ward_count": None,
            "ward_count_available": False,
        }
        with patch.object(
            self.geography_svc, "create_constituency", AsyncMock(return_value=fake)
        ):
            res = self.client.post(
                "/api/root-admin/constituencies",
                headers=self._root_headers(),
                json={"ac_no": 99, "name": "New AC", "district_code": 1},
            )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["ac_no"], 99)

    # ------------------------------------------------------------------
    # Localities / wards
    # ------------------------------------------------------------------

    def test_wards_available_contract(self) -> None:
        """Workstream B: urban_wards are live; localities?type=ward returns available=True."""
        fake = {
            "available": True,
            "items": [
                {
                    "ward_id": 1,
                    "ward_name": "Ward 1",
                    "district_code": 1,
                    "is_active": True,
                    "type": "ward",
                }
            ],
            "page": 1,
            "page_size": 25,
            "total": 1,
            "type": "ward",
        }
        with patch.object(
            self.geography_svc,
            "list_localities",
            AsyncMock(return_value=fake),
        ):
            res = self.client.get(
                "/api/root-admin/localities?type=ward",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["available"])
        self.assertEqual(len(body["items"]), 1)

    def test_ward_list_delegates_to_urban_wards(self) -> None:
        with patch.object(
            self.geography_svc,
            "list_urban_wards",
            AsyncMock(
                return_value={
                    "items": [],
                    "page": 1,
                    "page_size": 50,
                    "total": 0,
                    "available": True,
                }
            ),
        ) as mocked:
            result = asyncio.run(
                self.geography_svc.list_localities(_DummySession(), type="ward")  # type: ignore[arg-type]
            )
        mocked.assert_awaited()
        self.assertTrue(result["available"])
        self.assertEqual(result["items"], [])

    def test_list_villages_shape(self) -> None:
        fake = {
            "available": True,
            "type": "village",
            "items": [
                {
                    "village_id": 1,
                    "name": "Demo Village",
                    "ac_no": 10,
                    "district_code": 1,
                    "booth_count": 2,
                }
            ],
            "page": 1,
            "page_size": 50,
            "total": 1,
        }
        with patch.object(
            self.geography_svc, "list_localities", AsyncMock(return_value=fake)
        ):
            res = self.client.get(
                "/api/root-admin/localities?type=village",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["available"])

    # ------------------------------------------------------------------
    # GIS read-only
    # ------------------------------------------------------------------

    def test_list_boundaries_excludes_geometry_blob(self) -> None:
        fake = {
            "items": [
                {
                    "objectid": 7,
                    "name": "Boundary A",
                    "ac_no": 10,
                    "village_id": 1,
                    "geom_type": "POLYGON",
                    "is_valid": True,
                    "vertex_count": 12,
                    "area_sqm": 1000.0,
                    "has_geometry": True,
                }
            ],
            "page": 1,
            "page_size": 50,
            "total": 1,
        }
        with patch.object(self.gis_svc, "list_boundaries", AsyncMock(return_value=fake)):
            res = self.client.get(
                "/api/root-admin/boundaries",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        item = res.json()["items"][0]
        self.assertNotIn("gis_object", item)
        self.assertNotIn("geojson", item)
        self.assertIn("geom_type", item)

    def test_gis_writes_phase1_or_validation_gate(self) -> None:
        """Phase-1 GIS writes were 501; PR Workstream A replaces with validation gates."""
        create = self.client.post(
            "/api/root-admin/boundaries",
            headers=self._root_headers(),
            json={"name": "Nope"},
        )
        patch = self.client.patch(
            "/api/root-admin/boundaries/1",
            headers=self._root_headers(),
            json={"name": "Nope"},
        )
        if create.status_code == 501 and patch.status_code == 501:
            return
        # When live, incomplete payloads must not invent geometry / silent success.
        self.assertIn(create.status_code, (400, 422), msg=create.text)
        self.assertIn(patch.status_code, (400, 409, 422), msg=patch.text)

    def test_get_boundary_preview_mode(self) -> None:
        fake = {
            "objectid": 7,
            "name": "Boundary A",
            "ac_no": 10,
            "village_id": 1,
            "geom_type": "POLYGON",
            "is_valid": True,
            "gis_object": {"type": "Polygon", "coordinates": []},
            "geojson_mode": "preview",
            "read_only": True,
        }
        with patch.object(self.gis_svc, "get_boundary", AsyncMock(return_value=fake)) as mocked:
            res = self.client.get(
                "/api/root-admin/boundaries/7?include_geojson=preview",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["geojson_mode"], "preview")
        mocked.assert_awaited_once()
        kwargs = mocked.await_args.kwargs
        self.assertEqual(kwargs.get("include_geojson"), "preview")


if __name__ == "__main__":
    unittest.main()
