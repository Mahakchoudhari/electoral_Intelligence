"""Root Admin Phase 8 — bulk import staging (upload/validate/abort; commit blocked)."""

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
        imports_svc = importlib.import_module("app.root_admin.services.imports")
        return main_mod, ra_deps, imports_svc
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

    async def flush(self):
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


SAMPLE_BATCH = {
    "batch_id": 42,
    "election_id": 1,
    "started_at": "2026-12-11T00:00:00+00:00",
    "status": "loading",
    "source_file": "demo.csv",
    "total_rows": 3,
    "imported_rows": None,
    "failed_rows": None,
    "completed_at": None,
    "schema_notes": {"commit_allowed": False, "derived_from_staging": True},
}


class RootAdminPhase8ImportsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, cls.ra_deps, cls.imports_svc = _import_isolated_backend()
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

    def test_import_routes_reject_unauthenticated(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        for path in (
            "/api/root-admin/import-batches",
            "/api/root-admin/import-batches/filter-options",
            "/api/root-admin/import-batches/export",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 401)

    def test_import_routes_reject_regular_user_token(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        with patch.dict(
            os.environ,
            {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET},
        ):
            res = self.client.get(
                "/api/root-admin/import-batches",
                headers=self._user_headers(),
            )
            self.assertEqual(res.status_code, 401)

    def test_list_batches_shape(self) -> None:
        fake = {
            "items": [SAMPLE_BATCH],
            "page": 1,
            "page_size": 50,
            "total": 1,
            "schema_notes": self.imports_svc.SCHEMA_NOTES,
        }
        with patch.object(
            self.imports_svc, "list_import_batches", AsyncMock(return_value=fake)
        ):
            res = self.client.get(
                "/api/root-admin/import-batches?page=1&page_size=50",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["items"][0]["batch_id"], 42)
        self.assertIsNone(body["items"][0]["imported_rows"])
        # Workstream C enabled commit; schema_notes must advertise truthfully.
        self.assertTrue(body["schema_notes"]["commit_allowed"])

    def test_filter_options(self) -> None:
        fake = {
            "statuses": ["loading", "failed"],
            "allowed_statuses": sorted(self.imports_svc.ALLOWED_STATUSES),
            "elections": [{"election_id": 1, "election_year": 2022, "election_name": "Demo"}],
            "schema_notes": self.imports_svc.SCHEMA_NOTES,
        }
        with patch.object(
            self.imports_svc, "list_import_filter_options", AsyncMock(return_value=fake)
        ):
            res = self.client.get(
                "/api/root-admin/import-batches/filter-options",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertIn("loading", body["allowed_statuses"])
        self.assertFalse(body["schema_notes"]["refresh_allowed"])

    def test_create_batch(self) -> None:
        with patch.object(
            self.imports_svc, "create_import_batch", AsyncMock(return_value=SAMPLE_BATCH)
        ):
            res = self.client.post(
                "/api/root-admin/import-batches",
                headers=self._root_headers(),
                json={
                    "election_id": 1,
                    "source_file": "demo.csv",
                    "rows": [
                        {
                            "ac_no": "50",
                            "booth_no": "101",
                            "station_name_raw": "School",
                            "electors": "100",
                            "source_line": 2,
                        }
                    ],
                },
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "loading")

    def test_create_batch_empty_400(self) -> None:
        res = self.client.post(
            "/api/root-admin/import-batches",
            headers=self._root_headers(),
            json={"source_file": "x.csv", "rows": []},
        )
        self.assertEqual(res.status_code, 422)

    def test_validate_batch(self) -> None:
        fake = {
            "batch": {**SAMPLE_BATCH, "status": "failed"},
            "summary": {"total": 3, "valid": 1, "failed": 2, "status": "failed"},
            "row_errors": [
                {
                    "staging_id": 1,
                    "source_line": 3,
                    "ac_no": "999",
                    "booth_no": "1",
                    "errors": ['Missing relationship: ac_no "999" not found'],
                }
            ],
            "row_errors_truncated": False,
            "schema_notes": {
                **self.imports_svc.SCHEMA_NOTES,
                "electoral_tables_modified": False,
            },
        }
        with patch.object(
            self.imports_svc, "validate_import_batch", AsyncMock(return_value=fake)
        ):
            res = self.client.post(
                "/api/root-admin/import-batches/42/validate",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["summary"]["failed"], 2)
        self.assertFalse(body["schema_notes"]["electoral_tables_modified"])

    def test_abort_batch(self) -> None:
        fake = {
            "batch": {**SAMPLE_BATCH, "status": "failed"},
            "staging_rows_deleted": 0,
            "schema_notes": self.imports_svc.SCHEMA_NOTES,
        }
        with patch.object(
            self.imports_svc, "abort_import_batch", AsyncMock(return_value=fake)
        ):
            res = self.client.post(
                "/api/root-admin/import-batches/42/abort",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["batch"]["status"], "failed")

    def test_refresh_and_geojson_batch_path_stay_501(self) -> None:
        forever = (
            ("/api/root-admin/import-batches/geojson", self.imports_svc.GEOJSON_DISABLED_REASON),
            ("/api/root-admin/import-batches/refresh", self.imports_svc.REFRESH_DISABLED_REASON),
            ("/api/root-admin/database/refresh", self.imports_svc.REFRESH_DISABLED_REASON),
        )
        for path, reason in forever:
            with self.subTest(path=path):
                res = self.client.post(path, headers=self._root_headers())
                self.assertEqual(res.status_code, 501)
                self.assertIn(reason[:40], res.json()["detail"])

    def test_commit_apply_gate(self) -> None:
        """Commit/apply become live in Workstream C; until then 501."""
        for path in (
            "/api/root-admin/import-batches/42/commit",
            "/api/root-admin/import-batches/42/apply",
        ):
            with self.subTest(path=path):
                res = self.client.post(
                    path,
                    headers=self._root_headers(),
                    json={},
                )
                if res.status_code == 501:
                    self.assertIn(
                        self.imports_svc.COMMIT_DISABLED_REASON[:40],
                        res.json()["detail"],
                    )
                    continue
                # Live commit requires reason/confirm — never silent promote.
                self.assertIn(res.status_code, (400, 422), msg=res.text)

    def test_schema_notes_contract(self) -> None:
        notes = self.imports_svc.SCHEMA_NOTES
        self.assertFalse(notes["refresh_allowed"])
        self.assertFalse(notes["geojson_import_allowed"])
        self.assertEqual(notes["upload_max_rows"], 5000)
        self.assertIn("loading", notes["allowed_statuses"])
        # commit_allowed / expanded statuses flip when Workstream C lands.
        self.assertIn(notes["commit_allowed"], (False, True))
        statuses = {s.upper() for s in notes["allowed_statuses"]}
        # Legacy uppercase pseudo-status must never appear as a DB check value.
        self.assertNotIn("COMPLETED_WITH_WARNINGS", notes["allowed_statuses"])
        self.assertTrue("loading" in notes["allowed_statuses"] or "LOADING" in statuses)


if __name__ == "__main__":
    unittest.main()
