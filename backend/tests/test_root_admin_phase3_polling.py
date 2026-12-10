"""Root Admin Phase 3 — polling stations and election booths."""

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
        polling_svc = importlib.import_module("app.root_admin.services.polling")
        return main_mod, ra_deps, polling_svc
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


class RootAdminPhase3PollingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, cls.ra_deps, cls.polling_svc = _import_isolated_backend()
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

    def test_polling_routes_reject_unauthenticated(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        for path in (
            "/api/root-admin/polling-stations",
            "/api/root-admin/election-booths",
            "/api/root-admin/election-options",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 401)

    def test_polling_routes_reject_regular_user_token(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        with patch.dict(
            os.environ,
            {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET},
        ):
            res = self.client.get(
                "/api/root-admin/polling-stations",
                headers=self._user_headers(),
            )
            self.assertEqual(res.status_code, 401)

    def test_list_polling_stations_shape(self) -> None:
        fake = {
            "items": [
                {
                    "ps_id": 1,
                    "ac_no": 1,
                    "ac_name": "Behat",
                    "name": "Govt School",
                    "has_coords": False,
                    "location": None,
                    "lat": None,
                    "lng": None,
                    "booth_count": 2,
                    "station_code": None,
                    "address": None,
                    "station_code_available": False,
                    "address_available": False,
                }
            ],
            "page": 1,
            "page_size": 50,
            "total": 1,
            "schema_notes": {"station_code_available": False},
        }
        with patch.object(
            self.polling_svc, "list_polling_stations", AsyncMock(return_value=fake)
        ):
            res = self.client.get(
                "/api/root-admin/polling-stations?page=1&page_size=50",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 1)
        self.assertFalse(body["items"][0]["station_code_available"])
        self.assertIsNone(body["items"][0]["station_code"])

    def test_create_polling_station_passes_payload(self) -> None:
        created = {
            "ps_id": 99,
            "ac_no": 1,
            "name": "New Station",
            "has_coords": True,
            "lat": 29.0,
            "lng": 77.0,
        }
        mock = AsyncMock(return_value=created)
        with patch.object(self.polling_svc, "create_polling_station", mock):
            res = self.client.post(
                "/api/root-admin/polling-stations",
                headers=self._root_headers(),
                json={"ac_no": 1, "name": "New Station", "lat": 29.0, "lng": 77.0},
            )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["ps_id"], 99)
        kwargs = mock.await_args.kwargs
        self.assertEqual(kwargs["ac_no"], 1)
        self.assertEqual(kwargs["name"], "New Station")

    def test_delete_polling_station_disabled(self) -> None:
        res = self.client.delete(
            "/api/root-admin/polling-stations/1",
            headers=self._root_headers(),
        )
        self.assertEqual(res.status_code, 501)

    def test_list_election_booths_exposes_schema_limits(self) -> None:
        fake = {
            "items": [
                {
                    "booth_id": 10,
                    "election_id": 9,
                    "election_year": 2022,
                    "election_type": "assembly",
                    "election_name": "2022 assembly",
                    "ac_no": 1,
                    "ac_name": "Behat",
                    "booth_no": "12A",
                    "ps_id": 1,
                    "station_name": "School",
                    "village_id": None,
                    "village_name": None,
                    "locality_name": "Unmapped locality",
                    "area_type_available": False,
                    "ward_id_available": False,
                    "booth_history_available": False,
                }
            ],
            "page": 1,
            "page_size": 50,
            "total": 1,
            "schema_notes": {
                "area_type_available": False,
                "ward_id_available": False,
                "booth_history_available": False,
                "booth_no_type": "TEXT",
            },
        }
        with patch.object(
            self.polling_svc, "list_election_booths", AsyncMock(return_value=fake)
        ):
            res = self.client.get(
                "/api/root-admin/election-booths",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["items"][0]["booth_no"], "12A")
        self.assertFalse(body["schema_notes"]["ward_id_available"])
        self.assertEqual(body["schema_notes"]["booth_no_type"], "TEXT")

    def test_update_election_booth_mapping_only(self) -> None:
        updated = {
            "booth_id": 10,
            "ps_id": 5,
            "village_id": 7,
            "booth_no": "12A",
            "ac_no": 1,
        }
        mock = AsyncMock(return_value=updated)
        with patch.object(self.polling_svc, "update_election_booth", mock):
            res = self.client.patch(
                "/api/root-admin/election-booths/10",
                headers=self._root_headers(),
                json={"ps_id": 5, "village_id": 7},
            )
        self.assertEqual(res.status_code, 200)
        kwargs = mock.await_args.kwargs
        self.assertEqual(kwargs["booth_id"], 10)
        self.assertEqual(kwargs["ps_id"], 5)
        self.assertEqual(kwargs["village_id"], 7)

    def test_delete_election_booth_disabled(self) -> None:
        res = self.client.delete(
            "/api/root-admin/election-booths/10",
            headers=self._root_headers(),
        )
        self.assertEqual(res.status_code, 501)

    def test_election_options_shape(self) -> None:
        fake = {
            "items": [
                {
                    "election_id": 9,
                    "election_year": 2022,
                    "election_type": "assembly",
                    "election_name": "2022 assembly",
                }
            ],
            "total": 1,
        }
        with patch.object(
            self.polling_svc, "list_election_options", AsyncMock(return_value=fake)
        ):
            res = self.client.get(
                "/api/root-admin/election-options",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["total"], 1)


if __name__ == "__main__":
    unittest.main()
