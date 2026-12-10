"""Root Admin Phase 12 — obsolete mock adapters removed from production paths."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VALIDATE = REPO_ROOT / "scripts" / "validation" / "validate_root_admin_no_mocks.py"
ROOT_ADMIN = REPO_ROOT / "frontend" / "src" / "modules" / "root-admin"


class Phase12MockRemovalTests(unittest.TestCase):
    def test_mocks_directory_removed(self):
        self.assertFalse(
            (ROOT_ADMIN / "mocks").exists(),
            "frontend/src/modules/root-admin/mocks must be deleted after live APIs",
        )

    def test_live_api_clients_present(self):
        api_dir = ROOT_ADMIN / "services" / "api"
        for name in (
            "dashboardApi.js",
            "usersApi.js",
            "geographyApi.js",
            "gisApi.js",
            "pollingApi.js",
            "electionsApi.js",
            "partiesApi.js",
            "candidatesApi.js",
            "resultsApi.js",
            "importsApi.js",
            "dataQualityApi.js",
            "auditLogsApi.js",
            "settingsApi.js",
            "http.js",
        ):
            self.assertTrue((api_dir / name).is_file(), f"missing live client {name}")

    def test_http_client_has_no_mock_import(self):
        text = (ROOT_ADMIN / "services" / "api" / "http.js").read_text(encoding="utf-8")
        self.assertNotIn("mockRepository", text)
        self.assertNotIn("setActingAdminUsername", text)

    def test_audit_logs_client_retires_operations_bag(self):
        text = (ROOT_ADMIN / "services" / "api" / "auditLogsApi.js").read_text(encoding="utf-8")
        self.assertNotIn("getMockState", text)
        self.assertNotIn("withSimulatedDelay", text)
        self.assertIn("listOperationsData is retired", text)

    def test_resource_hook_has_no_mock_subscription(self):
        text = (ROOT_ADMIN / "hooks" / "useRootAdminResource.js").read_text(encoding="utf-8")
        self.assertNotIn("subscribeMockRepository", text)
        self.assertNotIn("subscribeMock", text)

    def test_validation_script_passes(self):
        self.assertTrue(VALIDATE.is_file(), f"missing {VALIDATE}")
        proc = subprocess.run(
            [sys.executable, str(VALIDATE)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"validate_root_admin_no_mocks failed:\n{proc.stdout}\n{proc.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
