"""Unit tests for canonical correction identity."""
from __future__ import annotations

import unittest

from electoral_db.polling_identity_identity import correction_identity


class CorrectionIdentityTests(unittest.TestCase):
    def test_before_value_changes_identity(self) -> None:
        preview_a = {"before_locality_type": "unknown", "after_locality_type": "village"}
        preview_b = {"before_locality_type": "city_town", "after_locality_type": "village"}
        id_a = correction_identity(
            ac_no=1,
            kind="set_locality_type",
            ps_id=None,
            booth_id=None,
            village_id=42,
            preview=preview_a,
        )
        id_b = correction_identity(
            ac_no=1,
            kind="set_locality_type",
            ps_id=None,
            booth_id=None,
            village_id=42,
            preview=preview_b,
        )
        self.assertNotEqual(id_a, id_b)


if __name__ == "__main__":
    unittest.main()