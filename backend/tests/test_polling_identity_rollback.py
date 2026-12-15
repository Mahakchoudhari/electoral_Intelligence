"""Rollback safety for link_booth_locality (unit-level apply/rollback helpers)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.root_admin.services.polling_identity.corrections import PROPOSAL_KINDS  # noqa: E402
from app.root_admin.services.polling_identity.script_repair import (  # noqa: E402
    proposal_blocks_bulk_apply,
)


class RollbackPolicyTests(unittest.TestCase):
    def test_new_kinds_registered(self) -> None:
        self.assertIn("link_booth_locality", PROPOSAL_KINDS)
        self.assertIn("unresolved_encoding", PROPOSAL_KINDS)
        self.assertIn("investigate_village_conflict", PROPOSAL_KINDS)

    def test_investigate_blocks_bulk_apply(self) -> None:
        self.assertTrue(
            proposal_blocks_bulk_apply(
                "investigate_village_conflict", 0.99, {"conflict": True}
            )
        )

    def test_high_conf_exact_applyable(self) -> None:
        self.assertFalse(
            proposal_blocks_bulk_apply(
                "link_booth_locality",
                0.9,
                {"match_method": "exact_normalized"},
            )
        )


if __name__ == "__main__":
    unittest.main()