"""Unit tests for JSONB payload normalization (no database)."""
from __future__ import annotations

import sys
import unittest
from collections.abc import Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.root_admin.services.polling_identity.json_normalize import (  # noqa: E402
    JsonNormalizationError,
    normalize_for_jsonb,
    normalize_row_mapping,
)


class _FakeSqlRow(Mapping):
    """Non-dict mapping like SQLAlchemy RowMapping for JSONB normalization tests."""

    def __init__(self, data: dict):
        self._data = data

    def __getitem__(self, key):
        return self._data[key]

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)


class JsonNormalizeTests(unittest.TestCase):
    def test_rowmapping_in_nested_preview(self):
        row = _FakeSqlRow({"village_id": 12, "name": "Tidauli", "extra": None})
        payload = {
            "candidate_villages": [row],
            "nested": {"k": Decimal("1.25")},
        }
        out = normalize_for_jsonb(payload)
        self.assertEqual(
            out["candidate_villages"],
            [{"village_id": 12, "name": "Tidauli", "extra": None}],
        )
        self.assertEqual(out["nested"]["k"], "1.25")

    def test_scalar_types(self):
        uid = UUID("f2e500b0-6285-40fe-a510-4ef3d7d0ddd9")
        out = normalize_for_jsonb(
            {
                "when": datetime(2026, 1, 1, tzinfo=timezone.utc),
                "day": date(2026, 1, 2),
                "id": uid,
                "flag": True,
                "count": 3,
            }
        )
        self.assertEqual(out["id"], str(uid))
        self.assertEqual(out["when"], "2026-01-01T00:00:00+00:00")
        self.assertEqual(out["day"], "2026-01-02")

    def test_rejects_arbitrary_object(self):
        class Opaque:
            pass

        with self.assertRaises(JsonNormalizationError):
            normalize_for_jsonb({"bad": Opaque()})

    def test_rejects_non_finite_floats_and_supports_row_proxy(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(JsonNormalizationError):
                normalize_for_jsonb({"score": bad})

        class _FakeRowProxy:
            def __init__(self, mapping):
                self._mapping = mapping

        proxy = _FakeRowProxy(_FakeSqlRow({"ps_id": 5, "amount": Decimal("0.91")}))
        self.assertEqual(normalize_row_mapping(proxy), {"ps_id": 5, "amount": "0.91"})
        self.assertEqual(normalize_for_jsonb({"tags": frozenset(["a"])}), {"tags": ["a"]})


if __name__ == "__main__":
    unittest.main()