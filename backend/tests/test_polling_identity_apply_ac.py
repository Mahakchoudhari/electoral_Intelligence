"""AC-wide apply trigger — confirmation contract (no DB)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.root_admin.services.polling_identity.corrections import check_apply_confirmation


class PollingIdentityApplyAcTests(unittest.TestCase):
    def test_confirmation_exact(self):
        check_apply_confirmation("APPLY AC 1", 1)

    def test_confirmation_rejects_typo(self):
        with self.assertRaises(HTTPException) as ctx:
            check_apply_confirmation("APPLY AC 2", 1)
        self.assertEqual(ctx.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()