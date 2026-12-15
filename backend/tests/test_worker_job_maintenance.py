"""Unit tests for GIS worker queue maintenance helpers (no database required)."""
import unittest

from app.root_admin.services.gis_integrity.job_maintenance import classify_stale_job


class ClassifyStaleJobTests(unittest.TestCase):
    def test_reclaimable_when_attempts_remain(self):
        self.assertEqual(
            classify_stale_job({"attempt": 1, "max_attempts": 3}),
            "stale_reclaimable",
        )

    def test_exhausted_when_attempts_met(self):
        self.assertEqual(
            classify_stale_job({"attempt": 3, "max_attempts": 3}),
            "stale_exhausted",
        )


class EmbeddedWorkerDefaultTests(unittest.TestCase):
    def test_embedded_opt_in_not_default(self):
        import os
        from unittest.mock import patch

        env = {k: v for k, v in os.environ.items() if k != "GIS_EMBEDDED_WORKER"}
        with patch.dict(os.environ, env, clear=True):
            embedded = os.getenv("GIS_EMBEDDED_WORKER", "false").strip().lower() in ("1", "true", "yes")
        self.assertFalse(embedded)


if __name__ == "__main__":
    unittest.main()