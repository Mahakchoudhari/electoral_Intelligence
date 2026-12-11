"""Unit tests for villages() boundary name stem used to soft-merge RF variants."""

from __future__ import annotations

import unittest

from app.data import _village_boundary_stem_sql, _village_name_stem


class VillageNameStemTests(unittest.TestCase):
    def test_rf_and_reserved_forest_merge_with_settlement(self) -> None:
        self.assertEqual(_village_name_stem("Bah"), "bah")
        self.assertEqual(_village_name_stem("BAH RF"), "bah")
        self.assertEqual(_village_name_stem("BAH RESERVED FOREST"), "bah")
        self.assertEqual(
            {_village_name_stem(n) for n in ("Bah", "BAH RF", "BAH RESERVED FOREST")},
            {"bah"},
        )

    def test_spaced_rf_and_soni_khera(self) -> None:
        self.assertEqual(_village_name_stem("ASAWARI R F"), "asawari")
        self.assertEqual(_village_name_stem("Asawari"), "asawari")
        self.assertEqual(_village_name_stem("Soni Khera"), "sonikhera")
        self.assertEqual(_village_name_stem("SONIKHERA RF"), "sonikhera")

    def test_pure_rf_and_blank_stay_separate(self) -> None:
        self.assertEqual(_village_name_stem("RF"), "rf")
        self.assertEqual(_village_name_stem("R F"), "rf")
        self.assertEqual(_village_name_stem(""), "")
        self.assertEqual(_village_name_stem(None), "")
        self.assertNotEqual(_village_name_stem("RF"), _village_name_stem(""))

    def test_does_not_strip_bare_trailing_r(self) -> None:
        # Avoid false merges like Maur vs Mau from a bare "r" suffix rule.
        self.assertEqual(_village_name_stem("Maur"), "maur")
        self.assertEqual(_village_name_stem("Mau"), "mau")
        self.assertNotEqual(_village_name_stem("Maur"), _village_name_stem("Mau"))

    def test_stem_sql_contains_suffix_strip(self) -> None:
        sql = _village_boundary_stem_sql("vb.name")
        self.assertIn("reserved\\s+forest", sql)
        self.assertIn("vb.name", sql)
        self.assertIn("[^a-z0-9]", sql)


if __name__ == "__main__":
    unittest.main()
