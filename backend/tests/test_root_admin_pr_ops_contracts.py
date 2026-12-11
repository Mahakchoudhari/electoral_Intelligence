"""Root Admin production-readiness ops contracts (Workstream D).

Adaptive against parallel A/B/C landings:
- Forever-blocked ops always assert 501.
- New write surfaces skip with an explicit gap when still 501;
  when live, assert validation/authz routing contracts (services mocked).
"""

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
        gis_svc = importlib.import_module("app.root_admin.services.gis")
        geography_svc = importlib.import_module("app.root_admin.services.geography")
        results_svc = importlib.import_module("app.root_admin.services.results")
        imports_svc = importlib.import_module("app.root_admin.services.imports")
        dq_svc = importlib.import_module("app.root_admin.services.data_quality")
        audit_svc = importlib.import_module("app.root_admin.services.audit")
        settings_svc = importlib.import_module("app.root_admin.services.settings")
        return (
            main_mod,
            ra_deps,
            gis_svc,
            geography_svc,
            results_svc,
            imports_svc,
            dq_svc,
            audit_svc,
            settings_svc,
        )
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
    "username": "root_boss",
    "role": "root_admin",
    "roles": ["root_admin"],
    "portals": ["root-admin"],
    "default_portal": "root-admin",
    "must_change_password": False,
}


def _is_missing_route(response) -> bool:
    """True only for framework 404/405 (route absent), not domain entity-not-found."""
    if response.status_code == 405:
        return True
    if response.status_code != 404:
        return False
    try:
        detail = response.json().get("detail", "")
    except Exception:  # noqa: BLE001
        detail = response.text or ""
    if isinstance(detail, list):
        detail = str(detail)
    normalized = str(detail).strip().lower()
    # FastAPI/Starlette default when no route matches
    return normalized in {"not found", ""} or normalized.startswith("method not allowed")


def _skip_if_not_landed(response, *, workstream: str, feature: str) -> None:
    """Treat 501 / missing route (framework 404/405) as explicit product gaps.

    Domain 404s (e.g. boundary/batch not found under DummySession) mean the
    route is live — do not skip those.
    """
    if response.status_code == 501 or _is_missing_route(response):
        raise unittest.SkipTest(
            f"GAP [{workstream}]: {feature} not landed "
            f"(status={response.status_code})"
        )


class RootAdminPrOpsContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        (
            cls.backend_main,
            cls.ra_deps,
            cls.gis_svc,
            cls.geography_svc,
            cls.results_svc,
            cls.imports_svc,
            cls.dq_svc,
            cls.audit_svc,
            cls.settings_svc,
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

    # ------------------------------------------------------------------
    # Forever-blocked (must never become live through Root Admin)
    # ------------------------------------------------------------------

    def test_production_refresh_forever_501(self) -> None:
        for path in (
            "/api/root-admin/database/refresh",
            "/api/root-admin/import-batches/refresh",
        ):
            with self.subTest(path=path):
                res = self.client.post(path, headers=self._root_headers())
                self.assertEqual(res.status_code, 501, path)
                detail = str(res.json().get("detail", "")).lower()
                self.assertTrue(
                    "refresh" in detail or "ops-only" in detail or "not available" in detail,
                    msg=detail,
                )

    def test_demo_reset_forever_501(self) -> None:
        for path in (
            "/api/root-admin/settings/demo/reset",
            "/api/root-admin/settings/reset-demo",
        ):
            with self.subTest(path=path):
                res = self.client.post(path, headers=self._root_headers())
                self.assertEqual(res.status_code, 501, path)

    def test_audit_mutations_forever_501(self) -> None:
        for method, path in (
            ("post", "/api/root-admin/audit-logs"),
            ("patch", "/api/root-admin/audit-logs/1"),
            ("delete", "/api/root-admin/audit-logs/1"),
        ):
            with self.subTest(method=method, path=path):
                res = getattr(self.client, method)(path, headers=self._root_headers())
                self.assertEqual(res.status_code, 501)

    def test_booth_result_hard_delete_forever_501(self) -> None:
        res = self.client.delete(
            "/api/root-admin/booth-results/1604",
            headers=self._root_headers(),
        )
        self.assertEqual(res.status_code, 501)

    def test_import_batches_geojson_stays_501_or_redirects(self) -> None:
        """GIS GeoJSON import is Workstream A; /import-batches/geojson stays 501."""
        res = self.client.post(
            "/api/root-admin/import-batches/geojson",
            headers=self._root_headers(),
            json={"type": "FeatureCollection", "features": []},
        )
        self.assertEqual(res.status_code, 501)

    # ------------------------------------------------------------------
    # Workstream A — GIS write / versions / rollback
    # ------------------------------------------------------------------

    def test_gis_create_contract_when_live(self) -> None:
        probe = self.client.post(
            "/api/root-admin/boundaries",
            headers=self._root_headers(),
            json={},
        )
        _skip_if_not_landed(probe, workstream="A", feature="POST /boundaries")

        fake = {
            "objectid": 9001,
            "name": "Created Boundary",
            "ac_no": 10,
            "district_code": 1,
            "version_no": 1,
            "change_type": "create",
        }
        create_fn = getattr(self.gis_svc, "create_boundary", None)
        if create_fn is None:
            self.fail("POST /boundaries live but services.gis.create_boundary missing")
        with patch.object(self.gis_svc, "create_boundary", AsyncMock(return_value=fake)) as mocked:
            res = self.client.post(
                "/api/root-admin/boundaries",
                headers=self._root_headers(),
                json={
                    "name": "Created Boundary",
                    "ac_no": 10,
                    "district_code": 1,
                    "gis_object": TINY_MULTIPOLYGON,
                    "reason": "seed parcel",
                },
            )
        self.assertIn(res.status_code, (200, 201))
        self.assertEqual(res.json().get("objectid"), 9001)
        mocked.assert_awaited()

    def test_gis_patch_requires_expected_version_when_live(self) -> None:
        probe = self.client.patch(
            "/api/root-admin/boundaries/1",
            headers=self._root_headers(),
            json={"gis_object": TINY_MULTIPOLYGON, "expected_version_no": 1},
        )
        _skip_if_not_landed(probe, workstream="A", feature="PATCH /boundaries/{id}")

        update_fn = getattr(self.gis_svc, "update_boundary", None) or getattr(
            self.gis_svc, "patch_boundary", None
        )
        if update_fn is None:
            self.fail("PATCH /boundaries live but update/patch service missing")

        # Missing expected_version_no should 422 before service, or service raises.
        res = self.client.patch(
            "/api/root-admin/boundaries/1",
            headers=self._root_headers(),
            json={"gis_object": TINY_MULTIPOLYGON, "reason": "edit"},
        )
        self.assertIn(res.status_code, (409, 422), msg=res.text)

    def test_gis_versions_and_rollback_when_live(self) -> None:
        versions = self.client.get(
            "/api/root-admin/boundaries/1/versions",
            headers=self._root_headers(),
        )
        _skip_if_not_landed(
            versions, workstream="A", feature="GET /boundaries/{id}/versions"
        )

        list_fn = getattr(self.gis_svc, "list_boundary_versions", None) or getattr(
            self.gis_svc, "list_versions", None
        )
        if list_fn is None:
            self.fail("versions route live but list versions service missing")

        with patch.object(
            self.gis_svc,
            list_fn.__name__,
            AsyncMock(
                return_value={
                    "items": [{"version_no": 1, "change_type": "create"}],
                    "total": 1,
                }
            ),
        ):
            res = self.client.get(
                "/api/root-admin/boundaries/1/versions",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)

        # Empty body → 422 (reason + expected_version_no required)
        rollback = self.client.post(
            "/api/root-admin/boundaries/1/versions/1/rollback",
            headers=self._root_headers(),
            json={},
        )
        if rollback.status_code == 501 or _is_missing_route(rollback):
            rollback = self.client.post(
                "/api/root-admin/boundaries/1/rollback",
                headers=self._root_headers(),
                json={},
            )
            _skip_if_not_landed(rollback, workstream="A", feature="rollback")
        self.assertIn(rollback.status_code, (200, 422), msg=rollback.text)
        if rollback.status_code == 422:
            return
        rollback_fn = getattr(self.gis_svc, "rollback_boundary", None) or getattr(
            self.gis_svc, "rollback_boundary_version", None
        )
        if rollback_fn is None:
            self.fail("rollback route returned success path but service missing")

    def test_gis_validate_and_export_when_live(self) -> None:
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
        _skip_if_not_landed(
            validate, workstream="A", feature="POST /boundaries/validate"
        )
        self.assertIn(validate.status_code, (200, 422), msg=validate.text)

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
        if export.status_code == 501 or _is_missing_route(export):
            raise unittest.SkipTest(
                f"GAP [A]: export endpoint not landed (status={export.status_code})"
            )
        self.assertIn(export.status_code, (200, 404), msg=export.text)

    # ------------------------------------------------------------------
    # Workstream B — districts + wards + booth corrections
    # ------------------------------------------------------------------

    def test_district_create_requires_geometry_when_live(self) -> None:
        probe = self.client.post(
            "/api/root-admin/districts",
            headers=self._root_headers(),
            json={"district_code": 99991, "name": "NoGeom"},
        )
        _skip_if_not_landed(probe, workstream="B", feature="POST /districts")
        # Without geometry must be 422 (NOT NULL gis_boundary), never invent empty polygons
        self.assertEqual(probe.status_code, 422, msg=probe.text)

        create_fn = getattr(self.geography_svc, "create_district", None)
        if create_fn is None:
            self.fail("POST /districts live but create_district service missing")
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
                    "reason": "admin create",
                },
            )
        self.assertIn(res.status_code, (200, 201))
        mocked.assert_awaited()

    def test_urban_wards_crud_when_live(self) -> None:
        probe = self.client.get(
            "/api/root-admin/urban-wards?page=1&page_size=10",
            headers=self._root_headers(),
        )
        _skip_if_not_landed(probe, workstream="B", feature="GET /urban-wards")

        list_fn = getattr(self.geography_svc, "list_urban_wards", None) or getattr(
            self.geography_svc, "list_wards", None
        )
        if list_fn is None:
            raise unittest.SkipTest(
                "GAP [B]: urban-wards route responded but list service missing"
            )
        with patch.object(
            self.geography_svc,
            list_fn.__name__,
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
                }
            ),
        ):
            res = self.client.get(
                "/api/root-admin/urban-wards?page=1&page_size=10",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json().get("items"))

        create = self.client.post(
            "/api/root-admin/urban-wards",
            headers=self._root_headers(),
            json={"district_code": 1, "ward_name": "New Ward"},
        )
        if create.status_code == 501 or _is_missing_route(create):
            raise unittest.SkipTest(
                f"GAP [B]: urban-wards create not landed (status={create.status_code})"
            )
        create_fn = getattr(self.geography_svc, "create_urban_ward", None) or getattr(
            self.geography_svc, "create_ward", None
        )
        if create_fn is None:
            raise unittest.SkipTest(
                "GAP [B]: urban-wards create route live but service missing"
            )
        with patch.object(
            self.geography_svc,
            create_fn.__name__,
            AsyncMock(
                return_value={
                    "ward_id": 2,
                    "ward_name": "New Ward",
                    "district_code": 1,
                    "is_active": True,
                }
            ),
        ):
            res = self.client.post(
                "/api/root-admin/urban-wards",
                headers=self._root_headers(),
                json={"district_code": 1, "ward_name": "New Ward", "reason": "create"},
            )
        self.assertIn(res.status_code, (200, 201))

    def test_booth_correction_reason_gate_when_live(self) -> None:
        probe = self.client.patch(
            "/api/root-admin/booth-results/1604",
            headers=self._root_headers(),
            json={"votes_bjp": 10},
        )
        _skip_if_not_landed(probe, workstream="B", feature="PATCH /booth-results/{id}")
        # Missing reason must 422
        self.assertEqual(probe.status_code, 422, msg=probe.text)

        update_fn = getattr(self.results_svc, "update_booth_result", None) or getattr(
            self.results_svc, "correct_booth_result", None
        )
        if update_fn is None:
            self.fail("booth-results PATCH live but correction service missing")
        with patch.object(
            self.results_svc,
            update_fn.__name__,
            AsyncMock(return_value={"booth_id": 1604, "votes_bjp": 10}),
        ) as mocked:
            res = self.client.patch(
                "/api/root-admin/booth-results/1604",
                headers=self._root_headers(),
                json={
                    "votes_bjp": 10,
                    "reason": "transcription fix",
                    "expected": {"votes_bjp": 8},
                },
            )
        self.assertIn(res.status_code, (200, 201), msg=res.text)
        mocked.assert_awaited()

        history = self.client.get(
            "/api/root-admin/booth-results/1604/corrections",
            headers=self._root_headers(),
        )
        if history.status_code == 501 or _is_missing_route(history):
            raise unittest.SkipTest(
                f"GAP [B]: corrections history not landed (status={history.status_code})"
            )
        self.assertNotEqual(history.status_code, 501)

    # ------------------------------------------------------------------
    # Workstream C — import commit / DQ resolve / audit entity filters
    # ------------------------------------------------------------------

    def test_import_commit_success_fail_idempotency_when_live(self) -> None:
        probe = self.client.post(
            "/api/root-admin/import-batches/42/commit",
            headers=self._root_headers(),
            json={"reason": "promote staging", "confirm": True},
        )
        _skip_if_not_landed(
            probe, workstream="C", feature="POST /import-batches/{id}/commit"
        )

        commit_fn = getattr(self.imports_svc, "commit_import_batch", None)
        if commit_fn is None:
            self.fail("import commit live but commit_import_batch missing")

        # Missing reason → 422
        no_reason = self.client.post(
            "/api/root-admin/import-batches/42/commit",
            headers=self._root_headers(),
            json={},
        )
        self.assertIn(no_reason.status_code, (422, 400), msg=no_reason.text)

        with patch.object(
            self.imports_svc,
            "commit_import_batch",
            AsyncMock(
                return_value={
                    "batch": {"batch_id": 42, "status": "committed"},
                    "idempotent": False,
                }
            ),
        ) as mocked:
            ok = self.client.post(
                "/api/root-admin/import-batches/42/commit",
                headers=self._root_headers(),
                json={"reason": "promote staging", "confirm": True},
            )
        self.assertIn(ok.status_code, (200, 201))
        mocked.assert_awaited()

        with patch.object(
            self.imports_svc,
            "commit_import_batch",
            AsyncMock(
                return_value={
                    "batch": {"batch_id": 42, "status": "committed"},
                    "idempotent": True,
                }
            ),
        ):
            again = self.client.post(
                "/api/root-admin/import-batches/42/commit",
                headers=self._root_headers(),
                json={"reason": "promote staging", "confirm": True},
            )
        self.assertIn(again.status_code, (200, 201))
        body = again.json()
        self.assertTrue(
            body.get("idempotent") is True
            or (body.get("batch") or {}).get("status") == "committed"
        )

        with patch.object(
            self.imports_svc,
            "commit_import_batch",
            AsyncMock(side_effect=ValueError("staging invalid")),
        ):
            fail = self.client.post(
                "/api/root-admin/import-batches/42/commit",
                headers=self._root_headers(),
                json={"reason": "promote staging", "confirm": True},
            )
        self.assertIn(fail.status_code, (400, 409, 422), msg=fail.text)

    def test_dq_resolve_persistence_when_live(self) -> None:
        probe = self.client.post(
            "/api/root-admin/data-quality/issues/BOOTH_MISSING_PS_LINK:election_booth:12/resolve",
            headers=self._root_headers(),
            json={"status": "resolved", "reason": "verified link"},
        )
        _skip_if_not_landed(probe, workstream="C", feature="DQ issue resolve")

        resolve_fn = (
            getattr(self.dq_svc, "resolve_data_quality_issue", None)
            or getattr(self.dq_svc, "resolve_issue", None)
            or getattr(self.dq_svc, "upsert_resolution", None)
        )
        if resolve_fn is None:
            raise unittest.SkipTest("GAP [C]: DQ resolve route live but service missing")

        missing_reason = self.client.post(
            "/api/root-admin/data-quality/issues/BOOTH_MISSING_PS_LINK:election_booth:12/resolve",
            headers=self._root_headers(),
            json={"status": "resolved"},
        )
        self.assertIn(missing_reason.status_code, (422, 400), msg=missing_reason.text)

        with patch.object(
            self.dq_svc,
            resolve_fn.__name__,
            AsyncMock(
                return_value={
                    "issue_key": "BOOTH_MISSING_PS_LINK:election_booth:12",
                    "status": "resolved",
                }
            ),
        ):
            res = self.client.post(
                "/api/root-admin/data-quality/issues/BOOTH_MISSING_PS_LINK:election_booth:12/resolve",
                headers=self._root_headers(),
                json={
                    "status": "resolved",
                    "reason": "verified link",
                    "confirm": True,
                },
            )
        self.assertIn(res.status_code, (200, 201), msg=res.text)

        listing = self.client.get(
            "/api/root-admin/data-quality/resolutions?page=1&page_size=10",
            headers=self._root_headers(),
        )
        if listing.status_code == 501 or _is_missing_route(listing):
            raise unittest.SkipTest(
                f"GAP [C]: DQ resolutions list not landed (status={listing.status_code})"
            )
        self.assertEqual(listing.status_code, 200)

    def test_audit_entity_filters_accepted(self) -> None:
        """entity_type already on route; entity_id is C contract when columns land."""
        with patch.object(
            self.audit_svc,
            "list_audit_logs",
            AsyncMock(return_value={"items": [], "page": 1, "page_size": 10, "total": 0}),
        ) as mocked:
            res = self.client.get(
                "/api/root-admin/audit-logs?page=1&page_size=10&entity_type=village_boundary",
                headers=self._root_headers(),
            )
        self.assertEqual(res.status_code, 200)
        mocked.assert_awaited()
        kwargs = mocked.await_args.kwargs
        self.assertEqual(kwargs.get("entity_type"), "village_boundary")

        with patch.object(
            self.audit_svc,
            "list_audit_logs",
            AsyncMock(return_value={"items": [], "page": 1, "page_size": 10, "total": 0}),
        ) as mocked_id:
            res_id = self.client.get(
                "/api/root-admin/audit-logs?page=1&page_size=10"
                "&entity_type=village_boundary&entity_id=42",
                headers=self._root_headers(),
            )
        # FastAPI rejects unknown query params only if strict; otherwise 200 with ignored param.
        # When C wires entity_id, kwargs must receive it.
        self.assertIn(res_id.status_code, (200, 422), msg=res_id.text)
        if res_id.status_code == 200 and "entity_id" in (
            mocked_id.await_args.kwargs if mocked_id.await_args else {}
        ):
            self.assertEqual(mocked_id.await_args.kwargs.get("entity_id"), "42")

    def test_capabilities_reflect_blocked_forever_flags(self) -> None:
        caps = self.settings_svc.CAPABILITIES
        self.assertFalse(caps["modules"]["imports"]["production_refresh"])
        self.assertFalse(caps["modules"]["settings"]["demo_controls"])
        self.assertFalse(caps["security"]["demo_reset_available"])
        self.assertEqual(caps["limits"]["page_size_max"], 100)


if __name__ == "__main__":
    unittest.main()
