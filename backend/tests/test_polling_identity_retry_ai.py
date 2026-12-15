"""Unit tests for polling_identity retry_ai worker dispatch & completion ordering."""
from __future__ import annotations

import contextlib
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.root_admin.services.polling_identity import ai_retry, job_runner
from app.root_admin.services.polling_identity.common import identity_job_op, identity_job_payload


class _FakeRuntime:
    @contextlib.asynccontextmanager
    async def transaction(self):
        yield object()


class _FakeQueue:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    async def heartbeat(self, session, **kwargs) -> bool:
        return True

    async def report_progress(self, session, *, progress: int, phase: str, **kwargs) -> None:
        self.events.append(("progress", (progress, phase)))

    async def complete(self, session, *, result: dict, **kwargs) -> bool:
        self.events.append(("complete", result))
        return True

    async def fail_or_retry(self, session, *, error: str, **kwargs) -> str:
        self.events.append(("fail_or_retry", error))
        return "failed"

    async def mark_cancelled(self, session, *, reason: str, **kwargs) -> None:
        self.events.append(("cancelled", reason))


class PollingIdentityRetryAiDispatchTests(unittest.IsolatedAsyncioTestCase):
    def test_identity_job_payload_handles_dict_and_json_string(self):
        self.assertEqual(identity_job_op({"payload": {"op": "retry_ai"}}), "retry_ai")
        self.assertEqual(
            identity_job_op({"payload": json.dumps({"op": "retry_ai", "proposal_id": "x"})}),
            "retry_ai",
        )
        self.assertEqual(identity_job_payload({"payload": "not-json"}), {})
        self.assertEqual(identity_job_op({"payload": None}), "")

    async def test_execute_claimed_job_routes_retry_ai_without_scan_fallback(self):
        job = {
            "job_id": uuid4(),
            "lease_id": uuid4(),
            "fencing_token": 1,
            "requested_by": 2,
            "payload": json.dumps({"op": "retry_ai", "proposal_id": str(uuid4())}),
        }
        with (
            patch.object(job_runner, "_execute_retry_ai_job", new=AsyncMock()) as mock_retry,
            patch.object(job_runner, "scan_ac", new=AsyncMock()) as mock_scan,
        ):
            await job_runner.execute_claimed_job(_FakeRuntime(), job, queue=_FakeQueue())
            mock_retry.assert_awaited_once()
            mock_scan.assert_not_awaited()

    async def test_execute_claimed_job_refuses_unknown_op_instead_of_running_scan(self):
        queue = _FakeQueue()
        job = {
            "job_id": uuid4(),
            "lease_id": uuid4(),
            "fencing_token": 1,
            "requested_by": 2,
            "payload": {"op": "future_worker_op"},
        }
        with patch.object(job_runner, "scan_ac", new=AsyncMock()) as mock_scan:
            await job_runner.execute_claimed_job(_FakeRuntime(), job, queue=queue)
            mock_scan.assert_not_awaited()
        self.assertEqual(len(queue.events), 1)
        self.assertEqual(queue.events[0][0], "fail_or_retry")
        self.assertIn("future_worker_op", queue.events[0][1])

    async def test_retry_ai_reports_100_before_queue_complete(self):
        queue = _FakeQueue()
        proposal_id = uuid4()
        job = {
            "job_id": uuid4(),
            "lease_id": uuid4(),
            "fencing_token": 1,
            "requested_by": 2,
            "ai_provider": None,
            "ai_model": None,
            "payload": {
                "op": "retry_ai",
                "proposal_id": str(proposal_id),
                "requested_by_username": "rootadmin@example.com",
            },
        }
        fake_ctx = SimpleNamespace(ac_no=2)
        fake_ai_out = SimpleNamespace(station_name="PURV VIDHALAYE")
        fake_updated = {"proposal_id": str(proposal_id), "status": "draft"}

        with (
            patch.object(ai_retry, "load_retry_context", new=AsyncMock(return_value=fake_ctx)),
            patch.object(ai_retry, "invoke_retry_ai", new=AsyncMock(return_value=fake_ai_out)),
            patch.object(ai_retry, "persist_retry_ai", new=AsyncMock(return_value=fake_updated)),
        ):
            await job_runner._execute_retry_ai_job(_FakeRuntime(), job, queue=queue)

        event_names = [name for name, _ in queue.events]
        self.assertEqual(event_names[-2:], ["progress", "complete"])
        self.assertEqual(queue.events[-2][1], (100, "AI retry complete"))


if __name__ == "__main__":
    unittest.main()
