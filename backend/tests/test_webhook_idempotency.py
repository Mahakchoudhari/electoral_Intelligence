"""Webhook idempotency contract: partial unique index + ORM upsert shape."""

from __future__ import annotations

import unittest

from electoral_db.models import Call


class WebhookIdempotencyContractTests(unittest.TestCase):
    def test_call_table_exposes_partial_unique_provider_call_id_index(self) -> None:
        matching = [
            index
            for index in Call.__table__.indexes
            if index.unique
            and [column.name for column in index.columns] == ["provider", "provider_call_id"]
        ]
        self.assertEqual(len(matching), 1)
        index = matching[0]
        self.assertEqual(index.name, "call_provider_call_id_key")
        where = index.dialect_options["postgresql"].get("where")
        self.assertIsNotNone(where)
        self.assertIn("provider_call_id IS NOT NULL", str(where))

    def test_webhook_gate_accepts_current_orm_index(self) -> None:
        """Mirrors backend/app/main.py readiness gate for the upsert path."""
        ready = any(
            index.unique
            and [column.name for column in index.columns] == ["provider", "provider_call_id"]
            for index in Call.__table__.indexes
        )
        self.assertTrue(ready)


if __name__ == "__main__":
    unittest.main()
