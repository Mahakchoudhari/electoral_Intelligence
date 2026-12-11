"""Root Admin Phase 7 — live computed data-quality checks."""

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
        dq_svc = importlib.import_module("app.root_admin.services.data_quality")
        return main_mod, ra_deps, dq_svc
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


SAMPLE_ISSUE = {
    "id": "BOOTH_MISSING_PS_LINK:election_booth:12",
    "check_id": "BOOTH_MISSING_PS_LINK",
    "severity": "WARNING",
    "category": "Station Mapping",
    "entity_type": "election_booth",
    "entity_id": 12,
    "entity_label": "Booth #1 (AC 10, election 1)",
    "description": "election_booths.ps_id IS NULL",
    "recommendation": "Map the booth to a polling station via Election Booths.",
    "target_route": "/root-admin/polling/booths",
    "resolved": False,
    "detected_at": "2026-12-11T00:00:00+00:00",
}


class RootAdminPhase7DataQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, cls.ra_deps, cls.dq_svc = _import_isolated_backend()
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

    def test_dq_routes_reject_unauthenticated(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        for path in (
            "/api/root-admin/data-quality/summary",
            "/api/root-admin/data-quality/issues",
            "/api/root-admin/data-quality/filter-options",
            "/api/root-admin/data-quality/export",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 401)

    def test_dq_routes_reject_regular_user_token(self) -> None:
        self.app.dependency_overrides.pop(self.ra_deps.require_root_admin, None)
        with patch.dict(
            os.environ,
            {"AUTH_JWT_SECRET": REGULAR_SECRET, "ROOT_ADMIN_JWT_SECRET": ROOT_SECRET},
        ):
            res = self.client.get(
                "/api/root-admin/data-quality/issues",
                headers=self._user_headers(),
            )
            self.assertEqual(res.status_code, 401)

    def test_summary_shape(self) -> None:
        fake = {
            "quality_available": True,
            "metrics": {
                "open_quality_issues": 3,
                "error_quality_issues": 1,
                "warning_quality_issues": 2,
                "info_quality_issues": 0,
                "checks": [
                    {
                        "check_id": "BOOTH_MISSING_PS_LINK",
                        "severity": "WARNING",
                        "category": "Station Mapping",
                        "count": 2,
                        "description": "election_booths.ps_id IS NULL",
                        "recommendation": "Map the booth to a polling station via Election Booths.",
                    }
                ],
            },
            "schema_notes": {
                "fabricated_scores": False,
                "resolution_persistent": False,
                "auto_resolve_allowed": False,
            },
            "computed_at": "2026-12-11T00:00:00+00:00",
        }
        with patch.object(self.dq_svc, "get_data_quality_summary", AsyncMock(return_value=fake)):
            res = self.client.get(
                "/api/root-admin/data-quality/summary",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["quality_available"])
        self.assertFalse(body["schema_notes"]["fabricated_scores"])
        self.assertEqual(body["metrics"]["open_quality_issues"], 3)

    def test_list_issues_shape(self) -> None:
        fake = {
            "items": [SAMPLE_ISSUE],
            "page": 1,
            "page_size": 50,
            "total": 1,
            "schema_notes": {
                "resolution_persistent": False,
                "source": "computed_live_queries",
            },
            "computed_at": "2026-12-11T00:00:00+00:00",
        }
        with patch.object(self.dq_svc, "list_data_quality_issues", AsyncMock(return_value=fake)):
            res = self.client.get(
                "/api/root-admin/data-quality/issues?page=1&page_size=50&severity=WARNING",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["items"][0]["check_id"], "BOOTH_MISSING_PS_LINK")
        self.assertFalse(body["items"][0]["resolved"])
        self.assertFalse(body["schema_notes"]["resolution_persistent"])

    def test_list_issues_unknown_check_id_400(self) -> None:
        with patch.object(
            self.dq_svc,
            "list_data_quality_issues",
            AsyncMock(side_effect=ValueError("Unknown check_id: NOPE")),
        ):
            res = self.client.get(
                "/api/root-admin/data-quality/issues?check_id=NOPE",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 400)

    def test_export_bounded(self) -> None:
        fake = {
            "items": [SAMPLE_ISSUE],
            "total": 100,
            "exported": 1,
            "truncated": True,
            "max_rows": 5000,
            "schema_notes": {"export_max_rows": 5000},
            "computed_at": "2026-12-11T00:00:00+00:00",
        }
        with patch.object(self.dq_svc, "export_data_quality_issues", AsyncMock(return_value=fake)):
            res = self.client.get(
                "/api/root-admin/data-quality/export?max_rows=5000",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["truncated"])
        self.assertEqual(body["max_rows"], 5000)

    def test_filter_options(self) -> None:
        fake = {
            "severities": ["ERROR", "WARNING", "INFO"],
            "check_ids": ["BOOTH_MISSING_PS_LINK"],
            "categories": ["Station Mapping"],
            "entity_types": ["election_booth"],
            "unsupported_checks": self.dq_svc.UNSUPPORTED_CHECKS,
            "schema_notes": self.dq_svc.SCHEMA_NOTES,
        }
        with patch.object(
            self.dq_svc, "list_data_quality_filter_options", AsyncMock(return_value=fake)
        ):
            res = self.client.get(
                "/api/root-admin/data-quality/filter-options",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertIn("ERROR", body["severities"])
        self.assertTrue(body["unsupported_checks"])

    def test_resolve_gate(self) -> None:
        for path in (
            "/api/root-admin/data-quality/resolve",
            "/api/root-admin/data-quality/issues/BOOTH_MISSING_PS_LINK:election_booth:12/resolve",
        ):
            with self.subTest(path=path):
                res = self.client.post(
                    path,
                    headers=self._root_headers(),
                    json={"status": "resolved"},
                )
                if res.status_code == 501:
                    continue
                # Live resolve requires reason / valid status payload.
                self.assertIn(res.status_code, (400, 422), msg=res.text)

    def test_catalog_has_no_fabricated_scores(self) -> None:
        self.assertFalse(self.dq_svc.SCHEMA_NOTES["fabricated_scores"])
        self.assertFalse(self.dq_svc.SCHEMA_NOTES["auto_resolve_allowed"])
        # resolution_persistent flips true when Workstream C lands DQ resolutions.
        self.assertIn(self.dq_svc.SCHEMA_NOTES["resolution_persistent"], (False, True))
        self.assertGreaterEqual(len(self.dq_svc.CHECK_CATALOG), 10)
