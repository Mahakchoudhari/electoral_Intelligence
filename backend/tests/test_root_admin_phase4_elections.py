"""Root Admin Phase 4 — elections, parties, candidates, nominations."""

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
        elections_svc = importlib.import_module("app.root_admin.services.elections")
        return main_mod, ra_deps, elections_svc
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


class RootAdminPhase4ElectionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, cls.ra_deps, cls.elections_svc = _import_isolated_backend()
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

    def test_election_routes_reject_unauthenticated(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        for path in (
            "/api/root-admin/elections",
            "/api/root-admin/parties",
            "/api/root-admin/candidates",
            "/api/root-admin/nominations",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 401)

    def test_election_routes_reject_regular_user_token(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        with patch.dict(
            os.environ,
            {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET},
        ):
            res = self.client.get(
                "/api/root-admin/elections",
                headers=self._user_headers(),
            )
            self.assertEqual(res.status_code, 401)

    def test_list_elections_shape(self) -> None:
        fake = {
            "items": [
                {
                    "election_id": 1,
                    "election_year": 2022,
                    "election_type": "assembly",
                    "election_name": None,
                    "display_name": "2022 assembly",
                    "booth_count": 100,
                    "ac_count": 10,
                    "result_count": 100,
                    "nomination_count": 0,
                    "year_type_locked": True,
                    "deletion_allowed": False,
                }
            ],
            "page": 1,
            "page_size": 50,
            "total": 1,
            "schema_notes": {
                "unique_constraint": "(election_year, election_type)",
                "deletion_allowed": False,
            },
        }
        with patch.object(self.elections_svc, "list_elections", AsyncMock(return_value=fake)):
            res = self.client.get(
                "/api/root-admin/elections?page=1&page_size=50",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 1)
        self.assertTrue(body["items"][0]["year_type_locked"])
        self.assertFalse(body["items"][0]["deletion_allowed"])

    def test_create_election_passes_payload(self) -> None:
        created = {
            "election_id": 99,
            "election_year": 2027,
            "election_type": "assembly",
            "election_name": "UP 2027",
            "booth_count": 0,
            "year_type_locked": False,
            "deletion_allowed": False,
        }
        mock = AsyncMock(return_value=created)
        with patch.object(self.elections_svc, "create_election", mock):
            res = self.client.post(
                "/api/root-admin/elections",
                headers=self._root_headers(),
                json={
                    "election_year": 2027,
                    "election_type": "assembly",
                    "election_name": "UP 2027",
                },
            )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["election_id"], 99)
        kwargs = mock.await_args.kwargs
        self.assertEqual(kwargs["election_year"], 2027)
        self.assertEqual(kwargs["election_type"], "assembly")

    def test_delete_election_disabled(self) -> None:
        res = self.client.delete(
            "/api/root-admin/elections/1",
            headers=self._root_headers(),
        )
        self.assertEqual(res.status_code, 501)

    def test_list_parties_empty_is_valid(self) -> None:
        fake = {
            "items": [],
            "page": 1,
            "page_size": 50,
            "total": 0,
            "schema_notes": {
                "normalized_table_populated": False,
                "historical_votes_source": "booth_results wide columns (not inferred from party names)",
                "deletion_allowed": False,
            },
        }
        with patch.object(self.elections_svc, "list_parties", AsyncMock(return_value=fake)):
            res = self.client.get("/api/root-admin/parties", headers=self._root_headers())
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 0)
        self.assertFalse(body["schema_notes"]["normalized_table_populated"])

    def test_create_party_passes_payload(self) -> None:
        created = {
            "party_id": 5,
            "name": "Sample Party",
            "abbreviation": "SP",
            "candidate_count": 0,
            "nomination_count": 0,
            "deletion_allowed": False,
        }
        mock = AsyncMock(return_value=created)
        with patch.object(self.elections_svc, "create_party", mock):
            res = self.client.post(
                "/api/root-admin/parties",
                headers=self._root_headers(),
                json={"name": "Sample Party", "abbreviation": "SP"},
            )
        self.assertEqual(res.status_code, 201)
        kwargs = mock.await_args.kwargs
        self.assertEqual(kwargs["name"], "Sample Party")
        self.assertEqual(kwargs["abbreviation"], "SP")

    def test_delete_party_disabled(self) -> None:
        res = self.client.delete("/api/root-admin/parties/1", headers=self._root_headers())
        self.assertEqual(res.status_code, 501)

    def test_list_candidates_shape(self) -> None:
        fake = {
            "items": [],
            "page": 1,
            "page_size": 50,
            "total": 0,
            "schema_notes": {
                "party_affiliation_locked_when_nominated": True,
                "deletion_allowed": False,
                "empty_is_valid": True,
            },
        }
        with patch.object(self.elections_svc, "list_candidates", AsyncMock(return_value=fake)):
            res = self.client.get("/api/root-admin/candidates", headers=self._root_headers())
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["schema_notes"]["empty_is_valid"])

    def test_create_candidate_passes_payload(self) -> None:
        created = {
            "candidate_id": 12,
            "name": "Test Candidate",
            "party_id": None,
            "nomination_count": 0,
            "party_locked": False,
        }
        mock = AsyncMock(return_value=created)
        with patch.object(self.elections_svc, "create_candidate", mock):
            res = self.client.post(
                "/api/root-admin/candidates",
                headers=self._root_headers(),
                json={"name": "Test Candidate"},
            )
        self.assertEqual(res.status_code, 201)
        kwargs = mock.await_args.kwargs
        self.assertEqual(kwargs["name"], "Test Candidate")
        self.assertIsNone(kwargs["party_id"])

    def test_list_nominations_uses_composite_key(self) -> None:
        fake = {
            "items": [
                {
                    "election_id": 1,
                    "ac_no": 2,
                    "candidate_id": 3,
                    "nomination_key": "1:2:3",
                    "votes_received": 100,
                    "candidate_name": "A",
                    "party_id": None,
                    "election_candidate_id_available": False,
                    "deletion_allowed": False,
                }
            ],
            "page": 1,
            "page_size": 50,
            "total": 1,
            "schema_notes": {
                "primary_key": "(election_id, ac_no, candidate_id)",
                "election_candidate_id_available": False,
            },
        }
        with patch.object(self.elections_svc, "list_nominations", AsyncMock(return_value=fake)):
            res = self.client.get("/api/root-admin/nominations", headers=self._root_headers())
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["items"][0]["nomination_key"], "1:2:3")
        self.assertFalse(body["schema_notes"]["election_candidate_id_available"])

    def test_create_nomination_passes_composite_payload(self) -> None:
        created = {
            "election_id": 1,
            "ac_no": 2,
            "candidate_id": 3,
            "nomination_key": "1:2:3",
            "votes_received": None,
        }
        mock = AsyncMock(return_value=created)
        with patch.object(self.elections_svc, "create_nomination", mock):
            res = self.client.post(
                "/api/root-admin/nominations",
                headers=self._root_headers(),
                json={"election_id": 1, "ac_no": 2, "candidate_id": 3},
            )
        self.assertEqual(res.status_code, 201)
        kwargs = mock.await_args.kwargs
        self.assertEqual(kwargs["election_id"], 1)
        self.assertEqual(kwargs["ac_no"], 2)
        self.assertEqual(kwargs["candidate_id"], 3)

    def test_patch_nomination_votes_only(self) -> None:
        updated = {
            "election_id": 1,
            "ac_no": 2,
            "candidate_id": 3,
            "votes_received": 55,
        }
        mock = AsyncMock(return_value=updated)
        with patch.object(self.elections_svc, "update_nomination", mock):
            res = self.client.patch(
                "/api/root-admin/nominations/1/2/3",
                headers=self._root_headers(),
                json={"votes_received": 55},
            )
        self.assertEqual(res.status_code, 200)
        kwargs = mock.await_args.kwargs
        self.assertEqual(kwargs["votes_received"], 55)


if __name__ == "__main__":
    unittest.main()
