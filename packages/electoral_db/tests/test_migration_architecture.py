"""Consolidated canonical Alembic migration architecture and safety guard tests."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from electoral_db.baseline import REVISION, verify_artifacts

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "packages/electoral_db"
ALEMBIC_INI = PACKAGE / "alembic.ini"
MIGRATIONS_DIR = PACKAGE / "migrations"


class ConsolidatedMigrationArchitectureTests(unittest.TestCase):
    def test_single_canonical_config_and_directory_exist(self) -> None:
        self.assertTrue(ALEMBIC_INI.is_file())
        self.assertTrue(MIGRATIONS_DIR.is_dir())
        self.assertFalse((ROOT / "alembic-legacy.ini").exists())
        self.assertFalse((PACKAGE / "legacy_migrations").exists())
        self.assertFalse((PACKAGE / "src/electoral_db/migration_lifecycle.py").exists())
        self.assertFalse((PACKAGE / "src/electoral_db/migration_safety.py").exists())
        self.assertIsNone(importlib.util.find_spec("electoral_db.migration_lifecycle"))
        self.assertIsNone(importlib.util.find_spec("electoral_db.migration_safety"))

    def test_alembic_ini_is_credential_free_and_points_to_migrations(self) -> None:
        text = ALEMBIC_INI.read_text()
        self.assertIsNone(re.search(r"(?im)^\s*sqlalchemy\.url\s*=", text))
        cfg = Config(str(ALEMBIC_INI))
        self.assertEqual(
            Path(cfg.get_main_option("script_location")).resolve(),
            MIGRATIONS_DIR.resolve(),
        )

    def test_single_head_and_preserved_parent_lineage(self) -> None:
        script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
        self.assertEqual(script.get_heads(), ["legacy_20261215_03"])
        revs = list(script.walk_revisions())
        self.assertEqual(
            [r.revision for r in revs],
            [
                "legacy_20261215_03",
                "legacy_20261215_02",
                "legacy_20261215_01",
                "legacy_20261214_12",
                "legacy_20261214_11",
                "legacy_20261214_10",
                "legacy_20261214_09",
                "legacy_20261214_08",
                "legacy_20261214_07",
                "legacy_20261211_06",
                "legacy_20261210_05",
                "legacy_20261210_04",
                "legacy_20261210_03",
                "legacy_20261210_02",
                "legacy_20261210_01",
            ],
        )
        expected_parents = {
            "legacy_20261215_03": "legacy_20261215_02",
            "legacy_20261215_02": "legacy_20261215_01",
            "legacy_20261215_01": "legacy_20261214_12",
            "legacy_20261214_12": "legacy_20261214_11",
            "legacy_20261214_11": "legacy_20261214_10",
            "legacy_20261214_10": "legacy_20261214_09",
            "legacy_20261214_09": "legacy_20261214_08",
            "legacy_20261214_08": "legacy_20261214_07",
            "legacy_20261214_07": "legacy_20261211_06",
            "legacy_20261211_06": "legacy_20261210_05",
            "legacy_20261210_01": None,
            "legacy_20261210_02": "legacy_20261210_01",
            "legacy_20261210_03": "legacy_20261210_02",
            "legacy_20261210_04": "legacy_20261210_03",
            "legacy_20261210_05": "legacy_20261210_04",
        }
        for rev_id, parent_id in expected_parents.items():
            rev = script.get_revision(rev_id)
            self.assertEqual(rev.down_revision, parent_id)
        for forbidden in ("20261208_01", "20261208_02", "20261209_03", "20261210_08"):
            self.assertNotIn(forbidden, [r.revision for r in revs])

    def test_frozen_baseline_artifacts_and_manifest_verify(self) -> None:
        self.assertEqual(REVISION, "legacy_20261210_01")
        manifest = json.loads((MIGRATIONS_DIR / "manifest.json").read_text())
        self.assertEqual(
            set(manifest),
            {
                "migrations/baseline.sql",
                "migrations/versions/legacy_20261210_01.py",
                "src/electoral_db/schema_signature.json",
            },
        )
        verify_artifacts()

    def test_blind_cli_stamp_and_upgrade_are_refused(self) -> None:
        cfg = Config(str(ALEMBIC_INI))
        with self.assertRaisesRegex(RuntimeError, "guarded electoral_db.baseline API"):
            command.stamp(cfg, "head")
        with self.assertRaisesRegex(RuntimeError, "guarded electoral_db.baseline API"):
            command.upgrade(cfg, "head")

    def test_refresh_orchestrator_uses_canonical_alembic_config(self) -> None:
        script_path = ROOT / "scripts/database/refresh_database.py"
        spec = importlib.util.spec_from_file_location("refresh_legacy_arch_test", script_path)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        lineage = mod.assert_legacy_lineage()
        self.assertEqual(lineage["baseline"], "legacy_20261210_01")
        self.assertEqual(lineage["head"], "legacy_20261215_03")
        self.assertEqual(lineage["heads"], ["legacy_20261215_03"])


if __name__ == "__main__":
    unittest.main()
