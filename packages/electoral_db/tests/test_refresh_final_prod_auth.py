"""Isolated FINAL_PROD / NEW_PRE_PROD authorization regressions for refresh_legacy."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts/database/refresh_database.py"


def _load_refresh():
    spec = importlib.util.spec_from_file_location("refresh_legacy_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class RefreshFinalProdAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rl = _load_refresh()

    def test_parse_final_prod_identity_accepts_authorized_host(self):
        url = (
            f"postgresql://neondb_owner@{self.rl.AUTHORIZED_REMOTE_FINAL_PROD_HOST}:5432/"
            f"{self.rl.AUTHORIZED_REMOTE_FINAL_PROD_DB}?sslmode=require"
        )
        with mock.patch.object(self.rl, "Path") as path_cls:
            path_cls.return_value.is_file.return_value = False
            meta = self.rl.parse_remote_identity(url, mode="final_prod")
        self.assertEqual(meta["mode"], "final_prod")
        self.assertEqual(meta["host"], self.rl.AUTHORIZED_REMOTE_FINAL_PROD_HOST)
        self.assertEqual(meta["database"], self.rl.AUTHORIZED_REMOTE_FINAL_PROD_DB)

    def test_parse_final_prod_rejects_preprod_and_forbidden_hosts(self):
        cases = [
            (
                f"postgresql://u@{self.rl.AUTHORIZED_REMOTE_PREPROD_HOST}:5432/neondb",
                "final_prod",
            ),
            (
                "postgresql://u@ep-tiny-rice-biag0wpz.c-5.ap-southeast-1.aws.neon.tech:5432/neondb",
                "final_prod",
            ),
            (
                f"postgresql://u@{self.rl.AUTHORIZED_REMOTE_FINAL_PROD_HOST}-pooler.c-5.ap-southeast-1.aws.neon.tech:5432/neondb",
                "final_prod",
            ),
            (
                f"postgresql://u@{self.rl.AUTHORIZED_REMOTE_FINAL_PROD_HOST}:5432/postgres",
                "final_prod",
            ),
            (
                f"postgresql://u@{self.rl.AUTHORIZED_REMOTE_FINAL_PROD_HOST}:5432/neondb",
                "new_pre_prod",
            ),
        ]
        for url, mode in cases:
            with self.subTest(url=url, mode=mode), self.assertRaises(RuntimeError):
                with mock.patch.object(self.rl, "Path") as path_cls:
                    path_cls.return_value.is_file.return_value = False
                    self.rl.parse_remote_identity(url, mode=mode)

    def test_production_refresh_requires_exactly_one_authorization(self):
        argv_both = [
            "--production-refresh",
            "--source-dump",
            str(SCRIPT),
            "--expected-sha256",
            "abc",
            "--i-approve-replace-destination",
            "--authorize-preprod",
            self.rl.AUTHORIZED_REMOTE_APPROVAL,
            "--authorize-final-prod",
            self.rl.AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL,
        ]
        with mock.patch.object(self.rl, "require_tools"):
            with mock.patch.object(
                self.rl,
                "assert_legacy_lineage",
                return_value={"baseline": "x", "head": "y", "heads": ["y"]},
            ):
                with mock.patch.object(self.rl, "sha256_file", return_value="abc"):
                    code = self.rl.main(argv_both)
        self.assertEqual(code, 1)

    def test_production_refresh_refuses_without_expected_sha256(self):
        argv = [
            "--production-refresh",
            "--source-dump",
            str(SCRIPT),
            "--i-approve-replace-destination",
            "--authorize-final-prod",
            self.rl.AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL,
            "--destination-url",
            (
                f"postgresql://neondb_owner@{self.rl.AUTHORIZED_REMOTE_FINAL_PROD_HOST}:5432/"
                f"{self.rl.AUTHORIZED_REMOTE_FINAL_PROD_DB}?sslmode=require"
            ),
        ]
        with mock.patch.object(self.rl, "require_tools"):
            with mock.patch.object(
                self.rl,
                "assert_legacy_lineage",
                return_value={"baseline": "x", "head": "y", "heads": ["y"]},
            ):
                with mock.patch.object(self.rl, "sha256_file", return_value="deadbeef"):
                    code = self.rl.main(argv)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
