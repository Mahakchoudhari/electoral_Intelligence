"""Unit tests for AC_DISTRICT_BOUNDARY_MISMATCH check and AC-wise boundary audit."""

from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]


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


class AcDistrictBoundaryAuditTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_main, cls.ra_deps, cls.dq_svc = _import_isolated_backend()
        cls.app = cls.backend_main.app

    def setUp(self) -> None:
        self.app.state.database_runtime = SimpleNamespace(
            session=lambda: SimpleNamespace(
                __aenter__=AsyncMock(return_value=SimpleNamespace()),
                __aexit__=AsyncMock(return_value=False),
            )
        )

    def tearDown(self) -> None:
        self.app.dependency_overrides.clear()

    def test_catalog_registers_ac_district_boundary_mismatch(self) -> None:
        self.assertIn("AC_DISTRICT_BOUNDARY_MISMATCH", self.dq_svc._CATALOG_BY_ID)
        self.assertIn("AC_DISTRICT_BOUNDARY_MISMATCH", self.dq_svc._CHECK_FNS)
        meta = self.dq_svc._CATALOG_BY_ID["AC_DISTRICT_BOUNDARY_MISMATCH"]
        self.assertEqual(meta["entity_type"], "ac")
        self.assertEqual(meta["severity"], "WARNING")

    async def test_count_and_sample_ac_district_mismatch(self) -> None:
        count_res = MagicMock()
        count_res.scalar_one.return_value = 1

        sample_row = SimpleNamespace(
            ac_no=10,
            ac_name="Shamli",
            district_code=704,
            district_name="Shamli",
            ac_total_km2=342.4638,
            intersection_km2=266.0475,
            outside_km2=76.4163,
            outside_pct=22.3137,
        )
        sample_res = MagicMock()
        sample_res.all.return_value = [sample_row]

        session = SimpleNamespace(execute=AsyncMock(side_effect=[count_res, sample_res]))
        cnt = await self.dq_svc._count_ac_district_mismatch(session)
        self.assertEqual(cnt, 1)

        items = await self.dq_svc._sample_ac_district_mismatch(session, limit=10, offset=0)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["issue_key"], "AC_DISTRICT_BOUNDARY_MISMATCH:ac:10")
        self.assertEqual(items[0]["entity_type"], "ac")
        self.assertEqual(items[0]["entity_id"], 10)
        self.assertIn("76.42 km²", items[0]["description"])
        self.assertIn("22.31%", items[0]["description"])

    async def test_audit_ac_district_boundary_returns_structured_audit(self) -> None:
        summary_res = MagicMock()
        summary_res.mappings.return_value.first.return_value = {
            "ac_no": 10,
            "ac_name": "Shamli",
            "district_code": 704,
            "district_name": "Shamli",
            "district_lgd": 660,
            "has_ac_boundary": True,
            "has_district_boundary": True,
            "ac_total_km2": 342.4638,
            "district_total_km2": 1263.7297,
            "intersection_km2": 266.0475,
            "outside_km2": 76.4163,
            "outside_geojson": '{"type":"MultiPolygon","coordinates":[]}',
        }
        ext_dists_res = MagicMock()
        ext_dists_res.mappings.return_value.all.return_value = [
            {
                "district_code": 133,
                "district_lgd": 172,
                "district_name": "Muzaffarnagar",
                "outside_in_district_km2": 76.3253,
            }
        ]
        vbs_res = MagicMock()
        vbs_res.mappings.return_value.all.return_value = [
            {
                "objectid": 510041,
                "name": "Kharad",
                "ac_no": 10,
                "district_code": 133,
                "vil_lgd": 111046,
                "village_id": None,
                "vb_area_km2": 11.2917,
                "overlap_ext_km2": 11.1484,
            }
        ]
        session = SimpleNamespace(
            execute=AsyncMock(side_effect=[summary_res, ext_dists_res, vbs_res])
        )
        audit = await self.dq_svc.audit_ac_district_boundary(
            session, 10, include_geojson=True
        )
        self.assertIsNotNone(audit)
        self.assertTrue(audit["mismatch_flagged"])
        self.assertAlmostEqual(audit["outside_km2"], 76.4163, places=3)
        self.assertAlmostEqual(audit["outside_pct"], 22.31, places=2)
        self.assertEqual(audit["outside_by_district"][0]["district_code"], 133)
        self.assertEqual(audit["contributing_villages"][0]["objectid"], 510041)
        self.assertEqual(audit["outside_geojson"]["type"], "MultiPolygon")

    def test_ac_boundary_audit_route_auth_and_response(self) -> None:
        client = TestClient(self.app)
        unauth = client.get("/api/root-admin/data-quality/ac/10/boundary-audit")
        self.assertEqual(unauth.status_code, 401)

        async def _override_session():
            yield SimpleNamespace()

        async def _override_root_admin():
            return ROOT_IDENTITY

        self.app.dependency_overrides[self.ra_deps.get_database_session] = _override_session
        self.app.dependency_overrides[self.ra_deps.require_root_admin] = _override_root_admin

        with patch.object(
            self.dq_svc,
            "audit_ac_district_boundary",
            AsyncMock(return_value={"ac_no": 10, "mismatch_flagged": True, "outside_pct": 22.31}),
        ):
            res = client.get("/api/root-admin/data-quality/ac/10/boundary-audit")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["mismatch_flagged"])

        with patch.object(
            self.dq_svc,
            "audit_ac_district_boundary",
            AsyncMock(return_value=None),
        ):
            res_404 = client.get("/api/root-admin/data-quality/ac/9999/boundary-audit")
        self.assertEqual(res_404.status_code, 404)
