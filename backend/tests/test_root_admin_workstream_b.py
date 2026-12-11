"""Root Admin Workstream B — districts create, urban wards, booth corrections."""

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
        [
            [
                [77.0, 28.0],
                [77.1, 28.0],
                [77.1, 28.1],
                [77.0, 28.1],
                [77.0, 28.0],
            ]
        ]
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
        geography_svc = importlib.import_module("app.root_admin.services.geography")
        results_svc = importlib.import_module("app.root_admin.services.results")
        return main_mod, ra_deps, geography_svc, results_svc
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


class RootAdminWorkstreamBTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        (
            cls.backend_main,
            cls.ra_deps,
            cls.geography_svc,
            cls.results_svc,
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

    def test_district_create_without_geometry_422(self) -> None:
        res = self.client.post(
            "/api/root-admin/districts",
            headers=self._root_headers(),
            json={"district_code": 99991, "name": "NoGeom"},
        )
        self.assertEqual(res.status_code, 422, msg=res.text)

    def test_district_create_with_geometry_calls_service(self) -> None:
        fake = {
            "district_code": 99992,
            "name": "WithGeom",
            "has_geometry": True,
        }
        with patch.object(
            self.geography_svc, "create_district", AsyncMock(return_value=fake)
        ) as mocked:
            res = self.client.post(
                "/api/root-admin/districts",
                headers=self._root_headers(),
                json={
                    "district_code": 99992,
                    "name": "WithGeom",
                    "gis_boundary": TINY_MULTIPOLYGON,
                },
            )
        self.assertEqual(res.status_code, 201, msg=res.text)
        self.assertEqual(res.json()["district_code"], 99992)
        mocked.assert_awaited()

    def test_urban_wards_list_and_create(self) -> None:
        with patch.object(
            self.geography_svc,
            "list_urban_wards",
            AsyncMock(
                return_value={
                    "items": [
                        {
                            "ward_id": 1,
                            "ward_name": "Ward 1",
                            "district_code": 1,
                            "is_active": True,
                        }
                    ],
                    "page": 1,
                    "page_size": 10,
                    "total": 1,
                    "available": True,
                }
            ),
        ):
            listing = self.client.get(
                "/api/root-admin/urban-wards?page=1&page_size=10",
                headers=self._root_headers(),
            )
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["total"], 1)

        with patch.object(
            self.geography_svc,
            "create_urban_ward",
            AsyncMock(
                return_value={
                    "ward_id": 2,
                    "ward_name": "New Ward",
                    "district_code": 1,
                    "is_active": True,
                }
            ),
        ) as mocked:
            created = self.client.post(
                "/api/root-admin/urban-wards",
                headers=self._root_headers(),
                json={"district_code": 1, "ward_name": "New Ward"},
            )
        self.assertEqual(created.status_code, 201, msg=created.text)
        mocked.assert_awaited()

    def test_urban_ward_patch_soft_deactivate(self) -> None:
        with patch.object(
            self.geography_svc,
            "update_urban_ward",
            AsyncMock(
                return_value={
                    "ward_id": 2,
                    "ward_name": "New Ward",
                    "district_code": 1,
                    "is_active": False,
                }
            ),
        ) as mocked:
            res = self.client.patch(
                "/api/root-admin/urban-wards/2",
                headers=self._root_headers(),
                json={"is_active": False},
            )
        self.assertEqual(res.status_code, 200, msg=res.text)
        self.assertFalse(res.json()["is_active"])
        mocked.assert_awaited()

    def test_booth_correction_requires_reason(self) -> None:
        res = self.client.patch(
            "/api/root-admin/booth-results/1604",
            headers=self._root_headers(),
            json={"votes_bjp": 10},
        )
        self.assertEqual(res.status_code, 422, msg=res.text)

    def test_booth_correction_success(self) -> None:
        with patch.object(
            self.results_svc,
            "correct_booth_result",
            AsyncMock(
                return_value={
                    "booth_id": 1604,
                    "votes_bjp": 10,
                    "corrections_applied": [
                        {"field_name": "votes_bjp", "previous_value": 9, "new_value": 10}
                    ],
                    "reason": "transcription fix",
                }
            ),
        ) as mocked:
            res = self.client.patch(
                "/api/root-admin/booth-results/1604",
                headers=self._root_headers(),
                json={
                    "votes_bjp": 10,
                    "reason": "transcription fix",
                    "expected": {"votes_bjp": 9},
                },
            )
        self.assertEqual(res.status_code, 200, msg=res.text)
        self.assertEqual(res.json()["booth_id"], 1604)
        mocked.assert_awaited()

    def test_booth_corrections_history(self) -> None:
        with patch.object(
            self.results_svc,
            "list_booth_result_corrections",
            AsyncMock(
                return_value={
                    "items": [
                        {
                            "correction_id": 1,
                            "booth_id": 1604,
                            "field_name": "votes_bjp",
                            "previous_value": 9,
                            "new_value": 10,
                            "reason": "transcription fix",
                            "acting_root_admin_id": 1,
                            "acting_username": "root_boss",
                            "created_at": "2026-12-11T00:00:00+00:00",
                        }
                    ],
                    "page": 1,
                    "page_size": 50,
                    "total": 1,
                    "booth_id": 1604,
                }
            ),
        ):
            res = self.client.get(
                "/api/root-admin/booth-results/1604/corrections",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200, msg=res.text)
        self.assertEqual(res.json()["total"], 1)

    def test_booth_create_and_delete_remain_501(self) -> None:
        post = self.client.post(
            "/api/root-admin/booth-results",
            headers=self._root_headers(),
        )
        delete = self.client.delete(
            "/api/root-admin/booth-results/1604",
            headers=self._root_headers(),
        )
        self.assertEqual(post.status_code, 501)
        self.assertEqual(delete.status_code, 501)

    def test_correction_schema_rejects_empty_reason(self) -> None:
        from pydantic import ValidationError

        saved_modules = {
            k: sys.modules.pop(k) for k in list(sys.modules) if k == "app" or k.startswith("app.")
        }
        root_str = str(REPO_ROOT / "backend")
        sys.path.insert(0, root_str)
        try:
            schemas = importlib.import_module("app.root_admin.schemas.results")
            BoothResultCorrectionIn = schemas.BoothResultCorrectionIn

            with self.assertRaises(ValidationError):
                BoothResultCorrectionIn(
                    reason="   ", votes_bjp=1, expected={"votes_bjp": 0}
                )

            with self.assertRaises(ValidationError):
                BoothResultCorrectionIn(reason="ok", votes_bjp=1)

            parsed = BoothResultCorrectionIn(
                reason=" ok ", votes_bjp=1, expected={"votes_bjp": 0}
            )
            self.assertEqual(parsed.reason, "ok")
        finally:
            sys.path.remove(root_str)
            for k in list(sys.modules):
                if k == "app" or k.startswith("app."):
                    sys.modules.pop(k, None)
            sys.modules.update(saved_modules)


if __name__ == "__main__":
    unittest.main()
