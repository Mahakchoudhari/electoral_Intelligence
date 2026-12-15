"""Unit tests for polling_identity retry_ai worker dispatch, quota errors, & completion ordering."""
from __future__ import annotations

import contextlib
import json
import os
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

from app.root_admin.services.gis_integrity.ai_providers import (
    AiCallResult,
    AiProviderFactory,
    _is_retryable_exception,
)
from app.root_admin.services.polling_identity import ai, ai_retry, job_runner
from app.root_admin.services.polling_identity.ai import AiParseOutcome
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

    async def fail_or_retry(self, session, *, error: str, retryable: bool = True, **kwargs) -> str:
        self.events.append(("fail_or_retry", {"error": error, "retryable": retryable}))
        return "requeued" if retryable else "failed"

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

    def test_daily_quota_429_is_not_retryable_while_transient_rate_limit_is(self):
        quota_exc = RuntimeError(
            "429 RESOURCE_EXHAUSTED. You exceeded your current quota, please check your plan and billing details. "
            "Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, "
            "limit: 500, model: gemini-3.1-flash-lite. Please retry in 18h36m42.365739036s."
        )
        self.assertFalse(_is_retryable_exception(quota_exc))
        self.assertTrue(_is_retryable_exception(RuntimeError("429 Too Many Requests: rate limit exceeded")))

    async def test_parse_with_ai_outcome_formats_quota_error_without_retrying(self):
        quota_res = AiCallResult(
            provider="gemini",
            model="gemini-3.1-flash-lite",
            ok=False,
            retryable=False,
            error=(
                "ClientError: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, "
                "'message': 'You exceeded your current quota, please check your plan and billing details. "
                "Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, "
                "limit: 500, model: gemini-3.1-flash-lite. Please retry in 18h36m42.365739036s.'}}"
            ),
        )
        with patch.dict(os.environ, {"GIS_AI_ENABLED": "true", "GEMINI_API_KEY": "AIzaSyMockedKey0000000000000000"}):
            with patch.object(AiProviderFactory, "invoke_with_retry", new=AsyncMock(return_value=quota_res)):
                outcome = await ai.parse_with_ai_outcome(station_name="PURV VIDHALAYE", ac_no=2)

        self.assertIsNone(outcome.parsed)
        self.assertFalse(outcome.retryable)
        self.assertEqual(outcome.status_code, 429)
        self.assertIn("quota exhausted", outcome.error.lower())
        self.assertIn("gemini-3.1-flash-lite", outcome.error)
        self.assertIn("18h36m42", outcome.error)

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
        self.assertIn("future_worker_op", queue.events[0][1]["error"])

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
            patch.object(
                ai_retry,
                "invoke_retry_ai_outcome",
                new=AsyncMock(return_value=AiParseOutcome(parsed=fake_ai_out)),
            ),
            patch.object(ai_retry, "persist_retry_ai", new=AsyncMock(return_value=fake_updated)),
        ):
            await job_runner._execute_retry_ai_job(_FakeRuntime(), job, queue=queue)

        event_names = [name for name, _ in queue.events]
        self.assertEqual(event_names[-2:], ["progress", "complete"])
        self.assertEqual(queue.events[-2][1], (100, "AI retry complete"))

    async def test_retry_ai_quota_failure_marks_non_retryable_with_clear_error(self):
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
        quota_outcome = AiParseOutcome(
            parsed=None,
            error="AI provider quota exhausted for gemini-3.1-flash-lite; retry in 18h36m42s.",
            retryable=False,
            status_code=429,
        )

        with (
            patch.object(ai_retry, "load_retry_context", new=AsyncMock(return_value=fake_ctx)),
            patch.object(ai_retry, "invoke_retry_ai_outcome", new=AsyncMock(return_value=quota_outcome)),
        ):
            await job_runner._execute_retry_ai_job(_FakeRuntime(), job, queue=queue)

        self.assertEqual(queue.events[-1][0], "fail_or_retry")
        payload = queue.events[-1][1]
        self.assertFalse(payload["retryable"])
        self.assertIn("quota exhausted", payload["error"].lower())


if __name__ == "__main__":
    unittest.main()
