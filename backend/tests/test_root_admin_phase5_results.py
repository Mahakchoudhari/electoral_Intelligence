"""Root Admin Phase 5 — read-only booth results console."""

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
        results_svc = importlib.import_module("app.root_admin.services.results")
        return main_mod, ra_deps, results_svc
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
    "booth_id": 1604,
    "election_id": 9,
    "election_year": 2022,
    "election_type": "assembly",
    "election_name": None,
    "ac_no": 87,
    "ac_name": "Test AC",
    "booth_no": "117",
    "electors": None,
    "votes_polled": 710,
    "valid_votes": 701,
    "turnout_pct": None,
    "votes_other_nota": 104,
    "votes_nota": 0,
    "party_votes": [
        {"party_key": "bjp", "label": "BJP", "votes": 597, "share": None},
        {"party_key": "rld", "label": "RLD", "votes": 0, "share": None},
    ],
    "votes_itemised": None,
    "votes_itemised_available": False,
    "candidate_votes_available": False,
    "mutations_allowed": True,
    "corrections_allowed": True,
}


class RootAdminPhase5ResultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, cls.ra_deps, cls.results_svc = _import_isolated_backend()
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

    def test_results_routes_reject_unauthenticated(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        for path in (
            "/api/root-admin/booth-results",
            "/api/root-admin/booth-results/filter-options",
            "/api/root-admin/booth-results/export",
            "/api/root-admin/booth-results/1604",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 401)

    def test_results_routes_reject_regular_user_token(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        with patch.dict(
            os.environ,
            {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET},
        ):
            res = self.client.get(
                "/api/root-admin/booth-results",
                headers=self._user_headers(),
            )
            self.assertEqual(res.status_code, 401)

    def test_list_booth_results_shape(self) -> None:
        fake = {
            "items": [SAMPLE_ITEM],
            "page": 1,
            "page_size": 50,
            "total": 1,
            "schema_notes": {
                "vote_storage": "booth_results_wide_columns",
                "booth_votes_available": False,
                "mutations_allowed": True,
                "corrections_allowed": True,
            },
        }
        with patch.object(self.results_svc, "list_booth_results", AsyncMock(return_value=fake)):
            res = self.client.get(
                "/api/root-admin/booth-results?page=1&page_size=50&election_id=9",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 1)
        self.assertTrue(body["items"][0]["mutations_allowed"])
        self.assertFalse(body["items"][0]["candidate_votes_available"])
        self.assertEqual(body["schema_notes"]["vote_storage"], "booth_results_wide_columns")

    def test_get_booth_result_not_found(self) -> None:
        with patch.object(self.results_svc, "get_booth_result", AsyncMock(return_value=None)):
            res = self.client.get(
                "/api/root-admin/booth-results/999999",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 404)

    def test_get_booth_result_detail(self) -> None:
        detail = {**SAMPLE_ITEM, "schema_notes": {"mutations_allowed": False}}
        with patch.object(self.results_svc, "get_booth_result", AsyncMock(return_value=detail)):
            res = self.client.get(
                "/api/root-admin/booth-results/1604",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["booth_id"], 1604)
        self.assertEqual(len(res.json()["party_votes"]), 2)

    def test_export_booth_results_bounded(self) -> None:
        fake = {
            "items": [SAMPLE_ITEM],
            "total": 68532,
            "exported": 1,
            "truncated": True,
            "max_rows": 5000,
            "schema_notes": {"export_max_rows": 5000},
            "mutations_allowed": True,
        }
        mock = AsyncMock(return_value=fake)
        with patch.object(self.results_svc, "export_booth_results", mock):
            res = self.client.get(
                "/api/root-admin/booth-results/export?election_id=9&max_rows=5000",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["truncated"])
        self.assertEqual(body["max_rows"], 5000)
        self.assertTrue(body["mutations_allowed"])

    def test_mutations_gates(self) -> None:
        # Hard DELETE remains forever-blocked.
        delete_res = self.client.delete(
            "/api/root-admin/booth-results/1604",
            headers=self._root_headers(),
        )
        self.assertEqual(delete_res.status_code, 501)

        # POST create remains forbidden; PATCH is controlled correction (reason required).
        post_res = self.client.post(
            "/api/root-admin/booth-results",
            headers=self._root_headers(),
        )
        self.assertEqual(post_res.status_code, 501, msg=post_res.text)

        patch_res = self.client.patch(
            "/api/root-admin/booth-results/1604",
            headers=self._root_headers(),
            json={"votes_bjp": 1},
        )
        self.assertEqual(patch_res.status_code, 422, msg=patch_res.text)

    def test_party_votes_helper_omits_null_columns(self) -> None:
        results_mod = self.results_svc
        row = {
            "booth_id": 1,
            "election_id": 9,
            "election_year": 2022,
            "election_type": "assembly",
            "election_name": None,
            "ac_no": 87,
            "ac_name": "X",
            "booth_no": "1",
            "electors": 1000,
            "votes_polled": 800,
            "valid_votes": 790,
            "votes_bjp": 500,
            "votes_rld": 0,
            "votes_samajwadi": None,
            "votes_bsp": None,
            "votes_inc": None,
            "votes_aap": None,
            "votes_aimim": None,
            "votes_ind": None,
            "votes_asp": None,
            "votes_nota": 10,
            "votes_other_nota": 90,
            "share_bjp": None,
            "share_rld": None,
            "share_samajwadi": None,
            "share_bsp": None,
            "share_inc": None,
            "share_aap": None,
            "share_aimim": None,
            "share_ind": None,
            "share_asp": None,
            "share_nota": None,
        }
        parties = results_mod._party_votes_from_row(row)
        keys = {p["party_key"] for p in parties}
        self.assertIn("bjp", keys)
        self.assertIn("rld", keys)
        self.assertIn("nota", keys)
        self.assertNotIn("samajwadi", keys)
        item = results_mod._result_item(row)
        self.assertEqual(item["turnout_pct"], 80.0)
        self.assertTrue(item["mutations_allowed"])
        self.assertTrue(item["corrections_allowed"])
        self.assertFalse(item["create_allowed"])
        self.assertFalse(item["delete_allowed"])
        self.assertIsNone(item["votes_itemised"])
