"""Root Admin Workstream B — districts create, urban wards, booth corrections."""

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
from sqlalchemy.exc import IntegrityError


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

    def test_locality_boundary_links_are_batched_and_metadata_only(self) -> None:
        session = AsyncMock()
        result = MagicMock()
        result.mappings.return_value.all.return_value = [
            {"village_id": 1574, "objectid": 99, "name": "Parcel A", "ac_no": 1,
             "primary_village_id": 1574, "match_method": "primary_village_id", "confirmed": True},
            {"village_id": 1574, "objectid": 100, "name": "Parcel B", "ac_no": 1,
             "primary_village_id": 1575, "match_method": "fuzzy_norm_script", "confirmed": False},
            {"village_id": 1575, "objectid": 100, "name": "Parcel B", "ac_no": 1,
             "primary_village_id": 1575, "match_method": "existing_reviewed_link", "confirmed": True},
            {"village_id": 1575, "objectid": 100, "name": "Parcel B", "ac_no": 1,
             "primary_village_id": 1575, "match_method": "primary_village_id", "confirmed": True},
        ]
        session.execute.return_value = result
        linked = asyncio.run(self.geography_svc._village_boundary_links(session, [1573, 1574, 1575]))
        session.execute.assert_awaited_once()
        self.assertNotIn(1573, linked)
        self.assertEqual([b["objectid"] for b in linked[1574]], [99, 100])
        self.assertEqual(linked[1575][0]["objectid"], 100)
        self.assertFalse(linked[1574][1]["confirmed"])
        self.assertEqual(linked[1574][1]["primary_village_id"], 1575)
        self.assertEqual(len(linked[1575]), 1)
        self.assertEqual(linked[1575][0]["match_method"], "primary_village_id")
        sql = str(session.execute.call_args.args[0])
        self.assertIn("UNION", sql)
        self.assertIn("village_boundary_village_links", sql)
        self.assertNotIn("ST_AsGeoJSON", sql)
        session.reset_mock()
        self.assertEqual(asyncio.run(self.geography_svc._village_boundary_links(session, [])), {})
        session.execute.assert_not_called()

    def test_locality_geometry_route_and_missing_record(self) -> None:
        with patch.object(self.geography_svc, "get_village_geometry", new=AsyncMock(
            return_value={"village_id": 1574, "name": "Example", "ac_no": 1, "geometry": TINY_MULTIPOLYGON}
        )) as geometry:
            response = self.client.get(
                "/api/root-admin/villages/1574/geometry", headers=self._root_headers(),
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["geometry"]["type"], "MultiPolygon")
            geometry.return_value = None
            response = self.client.get(
                "/api/root-admin/villages/1574/geometry", headers=self._root_headers(),
            )
            self.assertEqual(response.status_code, 404)

    def test_constituency_options_returns_complete_catalog_in_one_query(self) -> None:
        session = AsyncMock()
        result = MagicMock()
        result.mappings.return_value.all.return_value = [
            {"ac_no": i, "name": f"AC {i}", "district_code": 1} for i in range(1, 404)
        ]
        session.execute.return_value = result
        data = asyncio.run(self.geography_svc.constituency_options(session))
        self.assertEqual(len(data["items"]), 403)
        self.assertEqual(data["total"], 403)
        session.execute.assert_awaited_once()
        sql = str(session.execute.call_args.args[0])
        self.assertNotIn("LIMIT", sql)
        self.assertNotIn("JOIN", sql)
        with patch.object(self.geography_svc, "constituency_options", new=AsyncMock(return_value=data)):
            response = self.client.get(
                "/api/root-admin/constituencies/options", headers=self._root_headers(),
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["total"], 403)

    def test_district_options_returns_lean_fields_only(self) -> None:
        session = AsyncMock()
        result = MagicMock()
        result.mappings.return_value.all.return_value = [
            {"district_code": 132, "district_lgd": 177, "name": "Saharanpur"},
            {"district_code": 133, "district_lgd": None, "name": "Muzaffarnagar"},
        ]
        session.execute.return_value = result
        data = asyncio.run(self.geography_svc.district_options(session))
        self.assertEqual(data["total"], 2)
        self.assertEqual(
            data["items"][0],
            {"district_code": 132, "district_lgd": 177, "name": "Saharanpur"},
        )
        self.assertEqual(set(data["items"][0].keys()), {"district_code", "district_lgd", "name"})
        session.execute.assert_awaited_once()
        sql = str(session.execute.call_args.args[0])
        self.assertNotIn("JOIN", sql)
        self.assertNotIn("ac_count", sql)
        self.assertNotIn("gis_boundary", sql)
        with patch.object(self.geography_svc, "district_options", new=AsyncMock(return_value=data)):
            response = self.client.get(
                "/api/root-admin/districts/options", headers=self._root_headers(),
            )
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["total"], 2)
            self.assertEqual(set(body["items"][0].keys()), {"district_code", "district_lgd", "name"})

    def test_locality_bulk_delete_route_validation(self) -> None:
        with patch.object(self.geography_svc, "bulk_delete_villages", new=AsyncMock(
            return_value={"deleted_count": 2, "village_ids": [21339, 21360]}
        )) as delete:
            response = self.client.post(
                "/api/root-admin/villages/bulk-delete", headers=self._root_headers(),
                json={"village_ids": [21339, 21360]},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["deleted_count"], 2)
            self.assertEqual(delete.call_args.kwargs["village_ids"], [21339, 21360])
            for ids in ([], [1, 1], [0], [-1], list(range(1, 102))):
                response = self.client.post(
                    "/api/root-admin/villages/bulk-delete", headers=self._root_headers(),
                    json={"village_ids": ids},
                )
                self.assertEqual(response.status_code, 422)
            self.assertEqual(delete.await_count, 1)

    def test_locality_bulk_delete_atomicity(self) -> None:
        from sqlalchemy.dialects import postgresql
        ids = list(range(1, 101))
        for case in ("valid", "linked", "missing", "audit_failure"):
            with self.subTest(case=case):
                session = AsyncMock()
                loaded = MagicMock()
                rows = [{"village_id": i, "name": f"Locality {i}", "ac_no": 6,
                         "village_code": None, "sentiment": None, "locality_type": "unknown"}
                        for i in ids]
                loaded.mappings.return_value.all.return_value = rows[:-1] if case == "missing" else rows
                original = Exception("foreign key violation")
                original.sqlstate = "23503"
                session.execute.side_effect = [loaded,
                    IntegrityError("DELETE", {}, original) if case == "linked" else MagicMock(),
                    RuntimeError("audit unavailable") if case == "audit_failure" else MagicMock()]
                call = self.geography_svc.bulk_delete_villages(
                    session, acting_root_admin=ROOT_IDENTITY, village_ids=ids,
                )
                if case == "valid":
                    result = asyncio.run(call)
                    self.assertEqual(result["deleted_count"], 100)
                    self.assertEqual(session.execute.await_count, 3)
                    session.commit.assert_awaited_once()
                    session.rollback.assert_not_awaited()
                    audit = session.execute.call_args_list[-1].args[0].compile(dialect=postgresql.dialect())
                    snapshots = [v for k, v in audit.params.items() if k.startswith("previous_value_")]
                    self.assertEqual(len(snapshots), 100)
                    self.assertEqual(snapshots[0]["name"], "Locality 1")
                else:
                    error = {"linked": self.geography_svc.LocalityInUseError, "missing": LookupError,
                             "audit_failure": RuntimeError}[case]
                    with self.assertRaises(error):
                        asyncio.run(call)
                    session.commit.assert_not_awaited()
                    session.rollback.assert_awaited_once()

    def test_locality_delete_route(self) -> None:
        with patch.object(self.geography_svc, "delete_village", new=AsyncMock(
            return_value={"village_id": 21339, "deleted": True}
        )) as delete:
            response = self.client.delete(
                "/api/root-admin/villages/21339", headers=self._root_headers(),
            )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["deleted"])
            self.assertEqual(delete.call_args.kwargs["village_id"], 21339)
        for exc, status in (
            (LookupError("missing"), 404),
            (self.geography_svc.LocalityInUseError("linked records"), 409),
        ):
            with patch.object(self.geography_svc, "delete_village", new=AsyncMock(side_effect=exc)):
                response = self.client.delete(
                    "/api/root-admin/villages/21339", headers=self._root_headers(),
                )
                self.assertEqual(response.status_code, status)

    def test_locality_delete_service_audit_and_linked_record_protection(self) -> None:
        for case in ("valid", "missing", "linked", "audit_failure"):
            with self.subTest(case=case):
                record = SimpleNamespace(
                    village_id=21339, ac_no=6, name="Test locality", village_code=None,
                    sentiment=None, locality_type="unknown",
                )
                session = AsyncMock()
                result = MagicMock()
                result.scalars.return_value.first.return_value = None if case == "missing" else record
                session.execute.return_value = result
                if case == "linked":
                    original = Exception("foreign key violation")
                    original.sqlstate = "23503"
                    session.flush.side_effect = IntegrityError("DELETE", {}, original)
                with patch.object(self.geography_svc, "record_admin_audit", new=AsyncMock()) as audit:
                    if case == "audit_failure":
                        audit.side_effect = RuntimeError("audit unavailable")
                    call = self.geography_svc.delete_village(
                        session, acting_root_admin=ROOT_IDENTITY, village_id=21339,
                    )
                    if case == "valid":
                        response = asyncio.run(call)
                        self.assertTrue(response["deleted"])
                        session.delete.assert_awaited_once_with(record)
                        session.commit.assert_awaited_once()
                        self.assertEqual(audit.call_args.kwargs["action"], "VILLAGE_DELETE")
                        self.assertEqual(audit.call_args.kwargs["previous_value"]["name"], "Test locality")
                    else:
                        error = {"missing": LookupError, "linked": self.geography_svc.LocalityInUseError,
                                 "audit_failure": RuntimeError}[case]
                        with self.assertRaises(error):
                            asyncio.run(call)
                        session.commit.assert_not_awaited()
                        if case == "missing":
                            session.delete.assert_not_awaited()
                        else:
                            session.rollback.assert_awaited_once()
                        if case != "audit_failure":
                            audit.assert_not_awaited()

    def test_locality_patch_accepts_ac_and_reason(self) -> None:
        with patch.object(self.geography_svc, "update_village", new=AsyncMock(
            return_value={"village_id": 2711, "ac_no": 5}
        )) as update:
            response = self.client.patch(
                "/api/root-admin/villages/2711", headers=self._root_headers(),
                json={"ac_no": 5, "reason": "Verified constituency"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(update.call_args.kwargs["ac_no"], 5)
            self.assertEqual(update.call_args.kwargs["reason"], "Verified constituency")
            response = self.client.patch(
                "/api/root-admin/villages/2711", headers=self._root_headers(),
                json={"ac_no": -1},
            )
            self.assertEqual(response.status_code, 422)

    def test_locality_ac_reassignment_validation_and_audit(self) -> None:
        for case in ("valid", "missing_reason", "missing_ac", "duplicate"):
            with self.subTest(case=case):
                record = SimpleNamespace(
                    village_id=2711, ac_no=6, name="SAKHAN KHURD", village_code="6_158",
                    sentiment="NEUTRAL", locality_type="village",
                )
                session = AsyncMock()
                loaded = MagicMock()
                loaded.scalars.return_value.first.return_value = record
                ac = MagicMock()
                ac.first.return_value = None if case == "missing_ac" else (5,)
                conflict = MagicMock()
                conflict.first.return_value = (999,) if case == "duplicate" else None
                session.execute.side_effect = [loaded, ac, conflict]
                after = {**vars(record), "ac_no": 5}
                with (
                    patch.object(self.geography_svc, "get_village", new=AsyncMock(return_value=after)),
                    patch.object(self.geography_svc, "record_admin_audit", new=AsyncMock()) as audit,
                ):
                    call = self.geography_svc.update_village(
                        session, acting_root_admin=ROOT_IDENTITY, village_id=2711,
                        ac_no=5, reason=" " if case == "missing_reason" else "Verified constituency",
                    )
                    if case == "valid":
                        result = asyncio.run(call)
                        self.assertEqual(result["ac_no"], 5)
                        self.assertEqual(record.village_id, 2711)
                        self.assertEqual(record.village_code, "6_158")
                        self.assertEqual(audit.call_args.kwargs["previous_value"]["ac_no"], 6)
                        self.assertEqual(audit.call_args.kwargs["updated_value"]["ac_no"], 5)
                        self.assertEqual(audit.call_args.kwargs["reason"], "Verified constituency")
                        session.commit.assert_awaited_once()
                    else:
                        with self.assertRaises(ValueError):
                            asyncio.run(call)
                        self.assertEqual(record.ac_no, 6)
                        session.commit.assert_not_awaited()
                        audit.assert_not_awaited()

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

    def test_retired_ward_list_and_create (self) -> None:
        response = self.client.get("/api/root-admin/urban-wards")
        self.assertEqual(response.status_code, 404)

    def test_retired_ward_patch_soft_deactivate (self) -> None:
        response = self.client.get("/api/root-admin/urban-wards")
        self.assertEqual(response.status_code, 404)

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
