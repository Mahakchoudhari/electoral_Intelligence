"""Phase 0 — executable BullMQ Python capability checks (requires local Redis)."""
from __future__ import annotations

import os
import unittest
import uuid


REDIS_URL = os.getenv("REDIS_URL", "").strip()
RUN = os.getenv("RUN_BULLMQ_INTEGRATION", "").strip().lower() in ("1", "true", "yes")


@unittest.skipUnless(RUN and REDIS_URL, "Set RUN_BULLMQ_INTEGRATION=1 and REDIS_URL for BullMQ smoke test")
class BullMqPythonCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_add_process_and_events(self) -> None:
        from bullmq import Queue, QueueEvents, Worker

        queue_name = f"ei-test-{uuid.uuid4().hex[:8]}"
        connection = {"connection": REDIS_URL, "prefix": "ei:test"}

        seen: list[str] = []

        async def processor(job, _token):
            seen.append(job.data.get("ping"))
            return {"ok": True}

        worker = Worker(queue_name, processor, connection)
        queue = Queue(queue_name, connection)
        events = QueueEvents(queue_name, connection)
        await events.waitUntilReady()

        finished = self.loop.create_future()

        async def on_completed(job_id, _result):
            if not finished.done():
                finished.set_result(job_id)

        events.on("completed", on_completed)

        job = await queue.add("smoke", {"ping": "pong"}, {"jobId": str(uuid.uuid4())})
        await self.wait_for(finished, timeout=15)
        self.assertEqual(seen, ["pong"])
        self.assertEqual(str(job.id), str(finished.result()))

        await worker.close()
        await events.close()
        await queue.close()


@unittest.skipUnless(not RUN, "Unit-only import check")
class BullMqImportTests(unittest.TestCase):
    def test_bullmq_importable(self) -> None:
        import bullmq  # noqa: F401