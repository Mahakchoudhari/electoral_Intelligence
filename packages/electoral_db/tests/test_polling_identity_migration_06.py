"""Validate legacy_20261215_06 upgrade/downgrade helpers on disposable Postgres."""
from __future__ import annotations

import os
import unittest

from sqlalchemy import create_engine, text


URL = os.getenv("POLLING_IDENTITY_TEST_DATABASE_URL", "")
if URL and "127.0.0.1:55434" not in URL:
    raise RuntimeError("Refusing non-local migration test target")


@unittest.skipUnless(URL, "Requires POLLING_IDENTITY_TEST_DATABASE_URL")
class PollingIdentityMigration06Tests(unittest.TestCase):
    def test_backfill_and_supersede_helpers(self) -> None:
        from electoral_db.polling_identity_backfill import run_legacy_dedup_upgrade

        engine = create_engine(URL.replace("+asyncpg", ""))
        with engine.begin() as conn:
            stats = run_legacy_dedup_upgrade(conn)
        self.assertIn("backfilled_identities", stats)
        self.assertIn("superseded_duplicate_active", stats)
        with engine.connect() as conn:
            dupes = conn.execute(
                text(
                    """
                    SELECT count(*) FROM (
                      SELECT correction_identity FROM polling_identity_proposals
                      WHERE correction_identity IS NOT NULL
                        AND status IN ('draft', 'approved')
                      GROUP BY correction_identity HAVING count(*) > 1
                    ) d
                    """
                )
            ).scalar_one()
        self.assertEqual(int(dupes or 0), 0)

    def test_migration_module_has_upgrade_downgrade(self) -> None:
        import importlib.util
        from pathlib import Path

        path = (
            Path(__file__).resolve().parents[1]
            / "migrations/versions/legacy_20261215_06_polling_identity_dedup.py"
        )
        spec = importlib.util.spec_from_file_location("legacy_20261215_06", path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertTrue(callable(mod.upgrade))
        self.assertTrue(callable(mod.downgrade))


if __name__ == "__main__":
    unittest.main()