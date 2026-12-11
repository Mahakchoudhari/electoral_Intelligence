"""Workstream A GIS route contracts (mocked services) + schema validation gates."""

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

TINY_MULTIPOLYGON = {
    "type": "MultiPolygon",
    "coordinates": [
        [[[77.0, 28.0], [77.1, 28.0], [77.1, 28.1], [77.0, 28.1], [77.0, 28.0]]]
    ],
}


def _import_isolated_backend():
    saved_modules = {
        k: sys.modules.pop(k) for k in list(sys.modules) if k == "app" or k.startswith("app.")
    }
    root_str = str(REPO_ROOT / "backend")
    sys.path.insert(0, root_str)
    try:
        main_mod = importlib.import_module("app.main")
        ra_deps = importlib.import_module("app.root_admin.dependencies")
        gis_svc = importlib.import_module("app.root_admin.services.gis")
        return main_mod, ra_deps, gis_svc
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

    async def __aexit__(self, *_a):
        return False

    async def execute(self, *_a, **_k):
        return _DummyResult()

    async def commit(self):
        return None

    async def rollback(self):
        return None

    async def flush(self):
        return None

    def add(self, *_a, **_k):
        return None


class _DummyRuntime:
    def session(self):
        return _DummySession()


ROOT_IDENTITY = {
    "actor_type": "root_admin",
    "root_admin_id": 1,
    "username": "gis_ws_a_tester",
    "role": "root_admin",
    "roles": ["root_admin"],
    "portals": ["root-admin"],
    "default_portal": "root-admin",
    "must_change_password": False,
}


class RootAdminGisWsAContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, cls.ra_deps, cls.gis_svc = _import_isolated_backend()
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
        self.env = patch.dict(
            "os.environ",
            {"ROOT_ADMIN_JWT_SECRET": ROOT_SECRET},
            clear=False,
        )
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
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

    def test_write_endpoints_are_not_501(self) -> None:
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
        validate = self.client.post(
            "/api/root-admin/boundaries/validate",
            headers=self._root_headers(),
            json={},
        )
        self.assertNotEqual(create.status_code, 501)
        self.assertNotEqual(patch.status_code, 501)
        self.assertNotEqual(validate.status_code, 501)
        self.assertIn(create.status_code, (400, 422))
        self.assertIn(patch.status_code, (400, 409, 422))
        self.assertIn(validate.status_code, (400, 422))

    def test_create_accepts_gis_object_alias(self) -> None:
        fake = {
            "boundary": {
                "objectid": 9001,
                "name": "Created Boundary",
                "ac_no": 10,
                "version_no": 1,
            },
            "expected_version_no": 1,
            "read_only": False,
            "writable": True,
        }
        with patch.object(self.gis_svc, "create_boundary", AsyncMock(return_value=fake)) as mocked:
            res = self.client.post(
                "/api/root-admin/boundaries",
                headers=self._root_headers(),
                json={
                    "name": "Created Boundary",
                    "ac_no": 10,
                    "district_code": 1,
                    "gis_object": TINY_MULTIPOLYGON,
                    "reason": "seed",
                },
            )
        self.assertIn(res.status_code, (200, 201), msg=res.text)
        body = res.json()
        self.assertEqual((body.get("boundary") or body).get("objectid"), 9001)
        mocked.assert_awaited()
        kwargs = mocked.await_args.kwargs
        self.assertEqual(kwargs["geometry"]["type"], "MultiPolygon")

    def test_patch_requires_expected_version_no(self) -> None:
        res = self.client.patch(
            "/api/root-admin/boundaries/1",
            headers=self._root_headers(),
            json={"gis_object": TINY_MULTIPOLYGON, "reason": "edit"},
        )
        self.assertEqual(res.status_code, 422, msg=res.text)

    def test_patch_maps_conflict_to_409(self) -> None:
        with patch.object(
            self.gis_svc,
            "update_boundary",
            AsyncMock(side_effect=self.gis_svc.GisConflictError("stale")),
        ):
            res = self.client.patch(
                "/api/root-admin/boundaries/1",
                headers=self._root_headers(),
                json={
                    "expected_version_no": 1,
                    "gis_object": TINY_MULTIPOLYGON,
                    "reason": "edit",
                },
            )
        self.assertEqual(res.status_code, 409, msg=res.text)

    def test_validate_and_versions_and_rollback_gates(self) -> None:
        with patch.object(
            self.gis_svc,
            "validate_geometry",
            AsyncMock(
                return_value={
                    "valid": True,
                    "errors": [],
                    "warnings": [],
                    "geom_type": "MultiPolygon",
                    "vertex_count": 5,
                    "area_sq_km": 0.01,
                    "srid": 4326,
                    "geojson": TINY_MULTIPOLYGON,
                }
            ),
        ):
            validate = self.client.post(
                "/api/root-admin/boundaries/validate",
                headers=self._root_headers(),
                json={"gis_object": TINY_MULTIPOLYGON},
            )
        self.assertEqual(validate.status_code, 200, msg=validate.text)

        with patch.object(
            self.gis_svc,
            "list_versions",
            AsyncMock(return_value={"items": [{"version_no": 1, "change_type": "create"}], "total": 1}),
        ):
            versions = self.client.get(
                "/api/root-admin/boundaries/1/versions",
                headers=self._root_headers(),
            )
        self.assertEqual(versions.status_code, 200)

        rollback = self.client.post(
            "/api/root-admin/boundaries/1/versions/1/rollback",
            headers=self._root_headers(),
            json={},
        )
        self.assertEqual(rollback.status_code, 422, msg=rollback.text)

        fake = {
            "boundary": {"objectid": 1, "version_no": 2},
            "expected_version_no": 2,
            "read_only": False,
        }
        with patch.object(self.gis_svc, "rollback_boundary", AsyncMock(return_value=fake)):
            ok = self.client.post(
                "/api/root-admin/boundaries/1/rollback",
                headers=self._root_headers(),
                json={
                    "target_version_no": 1,
                    "expected_version_no": 1,
                    "reason": "restore",
                },
            )
        self.assertEqual(ok.status_code, 200, msg=ok.text)

    def test_export_import_snap_split_merge_routed(self) -> None:
        with patch.object(
            self.gis_svc,
            "export_boundary_geojson",
            AsyncMock(
                return_value={
                    "type": "Feature",
                    "properties": {"objectid": 1},
                    "geometry": TINY_MULTIPOLYGON,
                }
            ),
        ):
            export = self.client.get(
                "/api/root-admin/boundaries/1/export",
                headers=self._root_headers(),
            )
        self.assertEqual(export.status_code, 200)

        with patch.object(
            self.gis_svc,
            "import_geojson",
            AsyncMock(return_value={"imported": 1, "results": [], "reason": "x"}),
        ):
            imp = self.client.post(
                "/api/root-admin/boundaries/import",
                headers=self._root_headers(),
                json={
                    "geojson": {"type": "FeatureCollection", "features": []},
                    "reason": "import batch",
                    "apply": False,
                },
            )
        self.assertIn(imp.status_code, (200, 201), msg=imp.text)

        with patch.object(
            self.gis_svc,
            "snap_boundary",
            AsyncMock(return_value={"boundary": {"objectid": 1, "version_no": 2}}),
        ):
            snap = self.client.post(
                "/api/root-admin/boundaries/1/snap",
                headers=self._root_headers(),
                json={"expected_version_no": 1, "reason": "snap"},
            )
        self.assertEqual(snap.status_code, 200, msg=snap.text)

        with patch.object(
            self.gis_svc,
            "split_boundary",
            AsyncMock(return_value={"original": {"objectid": 1}, "created": []}),
        ):
            split = self.client.post(
                "/api/root-admin/boundaries/1/split",
                headers=self._root_headers(),
                json={
                    "expected_version_no": 1,
                    "reason": "split",
                    "blade": {"type": "LineString", "coordinates": [[77.0, 28.0], [77.1, 28.1]]},
                },
            )
        self.assertEqual(split.status_code, 200, msg=split.text)

        with patch.object(
            self.gis_svc,
            "merge_boundaries",
            AsyncMock(return_value={"target": {"objectid": 1}, "source": {"objectid": 2}}),
        ):
            merge = self.client.post(
                "/api/root-admin/boundaries/merge",
                headers=self._root_headers(),
                json={
                    "target_objectid": 1,
                    "source_objectid": 2,
                    "expected_version_no": 1,
                    "reason": "merge",
                },
            )
        self.assertEqual(merge.status_code, 200, msg=merge.text)

    def test_import_batches_geojson_remains_forbidden(self) -> None:
        res = self.client.post(
            "/api/root-admin/import-batches/geojson",
            headers=self._root_headers(),
            json={"type": "FeatureCollection", "features": []},
        )
        self.assertEqual(res.status_code, 501)


if __name__ == "__main__":
    unittest.main()
