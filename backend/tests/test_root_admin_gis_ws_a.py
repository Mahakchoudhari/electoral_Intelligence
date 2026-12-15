"""Workstream A GIS route contracts (mocked services) + schema validation gates."""

from __future__ import annotations

import importlib
import asyncio
import secrets
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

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

    def test_editor_catalogs_are_metadata_only_and_one_query(self) -> None:
        session = AsyncMock()
        result = MagicMock()
        result.mappings.return_value.one.return_value = {
            "acs": [{"ac_no": 6, "name": "Example"}], "allBoundaries": [], "villages": [],
        }
        session.execute.return_value = result
        catalogs = asyncio.run(self.gis_svc.editor_catalogs(session, 6))
        self.assertEqual(catalogs["acs"][0]["ac_no"], 6)
        session.execute.assert_awaited_once()
        self.assertNotIn("gis_object", str(session.execute.call_args.args[0]))

    def test_editor_catalog_route_precedes_objectid_route(self) -> None:
        with patch.object(self.gis_svc, "editor_catalogs", new=AsyncMock(
            return_value={"acs": [], "allBoundaries": [], "villages": []}
        )) as catalogs:
            response = self.client.get(
                "/api/root-admin/boundaries/editor-catalogs?ac_no=6", headers=self._root_headers(),
            )
            self.assertEqual(response.status_code, 200, response.text)
            catalogs.assert_awaited_once()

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

    def test_bulk_delete_route_and_validation(self) -> None:
        items = [
            {"objectid": 9001, "expected_version_no": 2},
            {"objectid": 9002, "expected_version_no": 0},
        ]
        with patch.object(self.gis_svc, "bulk_delete_boundaries", new=AsyncMock(
            return_value={"deleted_count": 2, "objectids": [9001, 9002]}
        )) as delete:
            response = self.client.post(
                "/api/root-admin/boundaries/bulk-delete",
                headers=self._root_headers(), json={"boundaries": items},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["deleted_count"], 2)
            self.assertEqual(delete.call_args.kwargs["boundaries"], items)
            for invalid in ([], [items[0], items[0]], items * 51,
                            [{"objectid": 9001, "expected_version_no": -1}],
                            [{"objectid": 9001}]):
                response = self.client.post(
                    "/api/root-admin/boundaries/bulk-delete",
                    headers=self._root_headers(), json={"boundaries": invalid},
                )
                self.assertEqual(response.status_code, 422)
            self.assertEqual(delete.await_count, 1)

    def test_bulk_delete_commits_once_and_rolls_back_on_failure(self) -> None:
        from sqlalchemy.dialects import postgresql
        items = [{"objectid": i, "expected_version_no": 2} for i in range(1, 101)]
        for case in ("valid", "stale", "missing", "audit_failure"):
            with self.subTest(case=case):
                session = AsyncMock()
                rows = [{"objectid": i, "version_no": 3 if case == "stale" else 2}
                        for i in range(1, 101)]
                if case == "missing":
                    rows.pop()
                loaded = MagicMock()
                loaded.mappings.return_value.all.return_value = rows
                session.execute.side_effect = [loaded,
                    RuntimeError("audit unavailable") if case == "audit_failure" else MagicMock()]
                call = self.gis_svc.bulk_delete_boundaries(
                    session, acting_root_admin=ROOT_IDENTITY, boundaries=items,
                )
                if case == "valid":
                    response = asyncio.run(call)
                    self.assertEqual(response["deleted_count"], 100)
                    self.assertEqual(session.execute.await_count, 2)
                    session.commit.assert_awaited_once()
                    session.rollback.assert_not_awaited()
                    audit = session.execute.call_args_list[-1].args[0].compile(dialect=postgresql.dialect())
                    sql = str(audit)
                    self.assertIn("INSERT INTO root_admin_audit_logs", sql)
                    self.assertIn("DELETE FROM village_boundaries", sql)
                    self.assertIn("ST_AsGeoJSON", sql)
                    self.assertIn("json_build_object", sql)
                    self.assertNotIn("ST_Area", sql)
                else:
                    error = {"stale": self.gis_svc.GisConflictError, "missing": LookupError,
                             "audit_failure": RuntimeError}[case]
                    with self.assertRaises(error):
                        asyncio.run(call)
                    session.commit.assert_not_awaited()
                    session.rollback.assert_awaited_once()
                    if case in ("stale", "missing"):
                        self.assertEqual(session.execute.await_count, 1)

    def test_delete_boundary_route_and_validation(self) -> None:
        with patch.object(self.gis_svc, "delete_boundary", new=AsyncMock(
            return_value={"objectid": 9001, "deleted": True}
        )) as delete:
            response = self.client.delete(
                "/api/root-admin/boundaries/9001?expected_version_no=2",
                headers=self._root_headers(),
            )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["deleted"])
            self.assertEqual(delete.call_args.kwargs["expected_version_no"], 2)
            for query in ("", "?expected_version_no=-1"):
                invalid = self.client.delete(
                    f"/api/root-admin/boundaries/9001{query}",
                    headers=self._root_headers(),
                )
                self.assertEqual(invalid.status_code, 422)
            self.assertEqual(delete.await_count, 1)

    def test_delete_boundary_error_mapping(self) -> None:
        for exc, status in (
            (LookupError("missing"), 404),
            (self.gis_svc.GisConflictError("stale"), 409),
        ):
            with patch.object(self.gis_svc, "delete_boundary", new=AsyncMock(side_effect=exc)):
                response = self.client.delete(
                    "/api/root-admin/boundaries/9001?expected_version_no=2",
                    headers=self._root_headers(),
                )
                self.assertEqual(response.status_code, status)

    def test_delete_service_audits_before_commit_and_rejects_stale_version(self) -> None:
        session = AsyncMock()
        boundary = object()
        result = MagicMock()
        result.scalars.return_value.first.return_value = boundary
        session.execute.return_value = result
        snapshot = {"objectid": 9001, "name": "Test parcel", "gis_object": TINY_MULTIPOLYGON}
        with (
            patch.object(self.gis_svc, "_assert_expected_version", new=AsyncMock()) as version,
            patch.object(self.gis_svc, "_snapshot_dict", new=AsyncMock(return_value=snapshot)),
            patch.object(self.gis_svc, "record_admin_audit", new=AsyncMock()) as audit,
        ):
            response = asyncio.run(self.gis_svc.delete_boundary(
                session, acting_root_admin=ROOT_IDENTITY, objectid=9001, expected_version_no=2,
            ))
            self.assertTrue(response["deleted"])
            self.assertEqual(audit.call_args.kwargs["previous_value"], snapshot)
            self.assertEqual(audit.call_args.kwargs["action"], "GIS_BOUNDARY_DELETE")
            session.delete.assert_awaited_once_with(boundary)
            session.commit.assert_awaited_once()
            session.reset_mock()
            audit.reset_mock()
            version.side_effect = self.gis_svc.GisConflictError("stale")
            with self.assertRaises(self.gis_svc.GisConflictError):
                asyncio.run(self.gis_svc.delete_boundary(
                    session, acting_root_admin=ROOT_IDENTITY, objectid=9001, expected_version_no=1,
                ))
            session.delete.assert_not_awaited()
            session.commit.assert_not_awaited()
            audit.assert_not_awaited()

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

    def test_patch_accepts_ac_reassignment_without_geometry(self) -> None:
        with patch.object(self.gis_svc, "update_boundary", new=AsyncMock(
            return_value={"boundary": {"objectid": 2128, "ac_no": 5}}
        )) as update:
            response = self.client.patch(
                "/api/root-admin/boundaries/2128", headers=self._root_headers(),
                json={"expected_version_no": 0, "ac_no": 5, "reason": "Verified constituency"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(update.call_args.kwargs["ac_no"], 5)
            self.assertIsNone(update.call_args.kwargs["geometry"])
            invalid = self.client.patch(
                "/api/root-admin/boundaries/2128", headers=self._root_headers(),
                json={"expected_version_no": 0, "ac_no": -1},
            )
            self.assertEqual(invalid.status_code, 422)

    def test_ac_reassignment_preserves_geometry_and_records_history(self) -> None:
        for village_id in (None, 123):
            boundary = SimpleNamespace(
                objectid=2128, ac_no=6, district_code=100, village_id=2711,
                gis_object=TINY_MULTIPOLYGON,
            )
            session = AsyncMock()
            before = {"ac_no": 6, "district_code": 100, "village_id": 2711}
            after = {"ac_no": 5, "district_code": 101, "village_id": village_id}
            with (
                patch.object(self.gis_svc, "_load_boundary_row", new=AsyncMock(return_value=boundary)),
                patch.object(self.gis_svc, "_assert_expected_version", new=AsyncMock(return_value=0)),
                patch.object(self.gis_svc, "_resolve_fk_context", new=AsyncMock(return_value=(101, village_id))) as resolve,
                patch.object(self.gis_svc, "_snapshot_dict", new=AsyncMock(side_effect=[before, after])),
                patch.object(self.gis_svc, "_ensure_legacy_baseline", new=AsyncMock()) as baseline,
                patch.object(self.gis_svc, "_current_version_no", new=AsyncMock(return_value=1)),
                patch.object(self.gis_svc, "_insert_version", new=AsyncMock()) as history,
                patch.object(self.gis_svc, "record_admin_audit", new=AsyncMock()) as audit,
                patch.object(self.gis_svc, "get_boundary", new=AsyncMock(return_value={"boundary": after})),
            ):
                asyncio.run(self.gis_svc.update_boundary(
                    session, acting_root_admin=ROOT_IDENTITY, objectid=2128,
                    expected_version_no=0, ac_no=5, village_id=village_id,
                    reason="Verified constituency",
                ))
                self.assertEqual(boundary.ac_no, 5)
                self.assertEqual(boundary.district_code, 101)
                self.assertEqual(boundary.village_id, village_id)
                self.assertIs(boundary.gis_object, TINY_MULTIPOLYGON)
                self.assertEqual(resolve.call_args_list[0].kwargs["village_id"], village_id)
                baseline.assert_awaited_once()
                history.assert_awaited_once()
                self.assertEqual(audit.call_args.kwargs["previous_value"]["ac_no"], 6)
                self.assertEqual(audit.call_args.kwargs["updated_value"]["ac_no"], 5)
                session.commit.assert_awaited_once()

    def test_ac_reassignment_requires_reason_and_rejects_invalid_village(self) -> None:
        boundary = SimpleNamespace(ac_no=6, district_code=100, village_id=2711)
        session = AsyncMock()
        with (
            patch.object(self.gis_svc, "_load_boundary_row", new=AsyncMock(return_value=boundary)),
            patch.object(self.gis_svc, "_resolve_fk_context", new=AsyncMock(
                side_effect=self.gis_svc.GisValidationError("Village belongs to another AC")
            )),
        ):
            for reason in (None, "   ", "Verified constituency"):
                with self.assertRaises(self.gis_svc.GisValidationError):
                    asyncio.run(self.gis_svc.update_boundary(
                        session, acting_root_admin=ROOT_IDENTITY, objectid=2128,
                        expected_version_no=0, ac_no=5, village_id=2711, reason=reason,
                    ))
            self.assertEqual(boundary.ac_no, 6)
            session.commit.assert_not_awaited()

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
