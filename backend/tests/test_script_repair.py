"""Unit tests for polling identity script repair (Kruti Dev + case corruption)."""
from __future__ import annotations

import unittest

from app.root_admin.services.polling_identity.script_repair import repair_text_blob


class ScriptRepairTests(unittest.TestCase):
    def test_readable_english_unchanged(self) -> None:
        raw = "PRATHMIK VIDHALAYA ROOM NO. 1 SAIDPURA"
        r = repair_text_blob(raw)
        self.assertFalse(r.altered)
        self.assertEqual(r.encoding_type, "readable_english")
        self.assertEqual(r.repaired_for_parse, raw)

    def test_unicode_devanagari_passthrough(self) -> None:
        raw = "प्राथमिक विद्यालय कमरा १ गुजरपुर"
        r = repair_text_blob(raw)
        self.assertEqual(r.encoding_type, "unicode_devanagari")
        self.assertEqual(r.repaired_for_parse, raw)

    def test_kruti_lowercase_corruption_sample_tail(self) -> None:
        """Screen sample: ALL CAPS is not Kruti; lowercasing recovers partial Devanagari tail."""
        raw = "KO FO KY DZOLAO 1 XQTTJIQJ"
        r = repair_text_blob(raw)
        self.assertTrue(r.altered)
        self.assertIn(r.encoding_type, ("krutidev_010_case_corrupted", "krutidev_010"))
        self.assertIsNotNone(r.decoded_unicode)
        self.assertIn("गुज", r.decoded_unicode or "")

    def test_simulated_full_kruti_after_lowercase(self) -> None:
        try:
            from krutidev_unicode import to_kruti
        except ImportError:
            self.skipTest("krutidev-unicode not installed")
        kr = to_kruti("प्राथमिक विद्यालय कमरा १ गुजरपुर")
        corrupted = kr.lower()
        r = repair_text_blob(corrupted)
        self.assertTrue(r.altered)
        self.assertTrue(r.verified_decode or r.encoding_confidence >= 0.55)
        self.assertIn("गुजरपुर", r.decoded_unicode or "")


if __name__ == "__main__":
    unittest.main()