"""Outbox SQL helpers (no Redis)."""
from __future__ import annotations

import unittest

from app.job_infra.bullmq_bridge import bullmq_job_id
from uuid import uuid4


class OutboxUnitTests(unittest.TestCase):
    def test_bullmq_job_id_includes_generation(self) -> None:
        jid = uuid4()
        self.assertEqual(bullmq_job_id(jid, 2), f"{jid}:2")