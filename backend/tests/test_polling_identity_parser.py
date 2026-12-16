"""Unit tests for Polling Identity deterministic parser (Saidpura + edge cases)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.root_admin.services.polling_identity.parser import (  # noqa: E402
    extract_room_label,
    parse_compound_name,
    strip_village_suffix,
)


class PollingIdentityParserTests(unittest.TestCase):
    def test_saidpura_blob_splits_station_room_and_village(self):
        result = parse_compound_name(
            station_name="PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA",
            village_name="SAIDPURA",
        )
        self.assertFalse(result.ambiguous)
        self.assertGreaterEqual(result.confidence, 0.9)
        self.assertEqual(result.station_name, "PRATHMIK VIDHALAYA")
        self.assertEqual(result.booth_name, "ROOM NO 1")
        self.assertEqual(result.locality_name, "SAIDPURA")
        self.assertEqual(result.locality_type, "village")

    def test_kamra_pattern_normalized_to_room_no(self):
        booth, remainder = extract_room_label("PRIMARY SCHOOL KAMRA NO 2 RAMPUR")
        self.assertEqual(booth, "ROOM NO 2")
        self.assertIn("PRIMARY SCHOOL", remainder.upper())
        self.assertNotIn("KAMRA", remainder.upper())

    def test_village_suffix_strip_case_insensitive(self):
        locality, remainder = strip_village_suffix(
            "GOVT PRIMARY SCHOOL saidpura",
            "SAIDPURA",
        )
        self.assertEqual(locality.upper(), "SAIDPURA")
        self.assertEqual(remainder.upper(), "GOVT PRIMARY SCHOOL")

    def test_room_only_without_village_suffix_is_lower_confidence(self):
        result = parse_compound_name(
            station_name="PRIMARY SCHOOL ROOM NO 3",
            village_name=None,
        )
        self.assertEqual(result.booth_name, "ROOM NO 3")
        self.assertEqual(result.station_name, "PRIMARY SCHOOL")
        self.assertTrue(result.ambiguous or result.confidence < 0.75)

    def test_hindi_blob_splits_kamra_and_village(self):
        result = parse_compound_name(
            station_name="प्राथमिक विद्यालय कमरा १ गुजरपुर",
            village_name="Gujerpur",
        )
        self.assertEqual(result.booth_name, "कमरा 1")
        self.assertIn("विद्यालय", result.station_name or "")
        self.assertGreaterEqual(result.confidence, 0.75)
        self.assertEqual(result.locality_name, "Gujerpur")

    def test_hindi_kamra_extraction(self):
        booth, remainder = extract_room_label("प्राथमिक विद्यालय कमरा २ रामपुर")
        self.assertEqual(booth, "कमरा 2")
        self.assertIn("विद्यालय", remainder)

    def test_ambiguous_blob_without_room_or_village(self):
        result = parse_compound_name(
            station_name="COMPLEX BLOB WITHOUT CLEAR TOKENS XYZ",
            village_name=None,
        )
        self.assertTrue(result.ambiguous)
        self.assertLess(result.confidence, 0.5)
        self.assertIsNone(result.booth_name)

    def test_tidauli_preserves_geographical_qualifier_when_removing_kamra(self):
        result = parse_compound_name(
            station_name="UCCHA PRATHMIK VIDHALAY TIDAULI KAMRA NO 2",
            village_name="TIDAULI",
        )
        self.assertFalse(result.ambiguous)
        self.assertGreaterEqual(result.confidence, 0.9)
        self.assertEqual(result.station_name, "UCCHA PRATHMIK VIDHALAY TIDAULI")
        self.assertEqual(result.booth_name, "ROOM NO 2")
        self.assertEqual(result.locality_name, "TIDAULI")
        self.assertEqual(result.locality_type, "village")

    def test_tidauli_without_room_preserves_station_name_identity(self):
        result = parse_compound_name(
            station_name="UCCHA PRATHMIK VIDHALAY TIDAULI",
            village_name="TIDAULI",
        )
        self.assertEqual(result.station_name, "UCCHA PRATHMIK VIDHALAY TIDAULI")
        self.assertIsNone(result.booth_name)
        self.assertEqual(result.locality_name, "TIDAULI")


if __name__ == "__main__":
    unittest.main()
