"""Unit tests for composite_ac_repair transfer-issue dedupe (no database)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.root_admin.services.gis_integrity.corrections import dedupe_transfer_issues  # noqa: E402


def _transfer(target: int, oids: list[int], *, issue_id=None) -> dict:
    return {
        "issue_id": issue_id or uuid4(),
        "category": "ac_territory_transfer_candidate",
        "eligible": True,
        "status": "open",
        "details": {
            "target_ac_no": target,
            "boundary_objectids": oids,
        },
    }


class CompositeTransferDedupeTests(unittest.TestCase):
    def test_identical_transfers_collapse_to_one(self):
        a = _transfer(6, [519973, 520383])
        b = _transfer(6, [520383, 519973])  # same set, different order
        unique = dedupe_transfer_issues([a, b])
        self.assertEqual(len(unique), 1)
        self.assertEqual(unique[0]["issue_id"], a["issue_id"])

    def test_distinct_targets_remain_separate(self):
        a = _transfer(6, [1, 2])
        b = _transfer(7, [1, 2])
        unique = dedupe_transfer_issues([a, b])
        self.assertEqual(len(unique), 2)

    def test_same_target_different_oids_remain_separate(self):
        a = _transfer(6, [1, 2])
        b = _transfer(6, [1, 3])
        unique = dedupe_transfer_issues([a, b])
        self.assertEqual(len(unique), 2)


if __name__ == "__main__":
    unittest.main()
