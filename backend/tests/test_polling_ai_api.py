"""Focused HTTP compatibility smoke tests; no application lifespan or database."""
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import AsyncClient, ASGITransport
from app.root_admin.routes import polling_identity as routes
from app.root_admin.dependencies import require_root_admin, get_database_session


class ApiCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = FastAPI()
        self.app.include_router(routes.router)
        self.session = AsyncMock()
        async def actor():
            return {"root_admin_id": 1, "username": "test"}
        async def session():
            return self.session
        self.app.dependency_overrides[require_root_admin] = actor
        self.app.dependency_overrides[get_database_session] = session
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://isolated-test")

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_ai_first_maps_explicitly_without_changing_legacy_modes(self):
        for mode, stored in (("ai_first", "full_ai"), ("deep_ai", "full_ai"), ("hybrid", "hybrid"), ("deterministic", "deterministic")):
            enqueue = AsyncMock(return_value={"job_id": str(uuid4()), "status": "queued"})
            with patch.object(routes, "ensure_schema", AsyncMock()), patch.object(routes._queue, "enqueue", enqueue), patch.object(routes, "notify_outbox_relay"):
                response = await self.client.post("/polling-identity/jobs", json={"ac_no": 11, "ai_mode": mode, "batch_size": 20})
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(enqueue.call_args.kwargs["ai_mode"], stored)
            self.assertEqual(enqueue.call_args.kwargs["payload"]["processing_mode"], mode)

    async def test_default_job_is_budgeted_adaptive_openai(self):
        enqueue = AsyncMock(return_value={"job_id": str(uuid4()), "status": "queued"})
        with patch.object(routes, "ensure_schema", AsyncMock()), patch.object(routes._queue, "enqueue", enqueue), patch.object(routes, "notify_outbox_relay"):
            response = await self.client.post("/polling-identity/jobs", json={"ac_no": 7})
        self.assertEqual(response.status_code, 202, response.text)
        submitted = enqueue.call_args.kwargs
        self.assertEqual(submitted["ai_mode"], "full_ai")
        self.assertEqual(submitted["ai_provider"], "openai")
        self.assertEqual(submitted["ai_model"], "gpt-6-luna")
        self.assertEqual(submitted["payload"]["processing_mode"], "adaptive_ai")
        self.assertEqual(submitted["payload"]["batch_size"], 30)
        self.assertEqual(submitted["payload"]["max_cost_usd"], 0.5)
        config = await self.client.get("/polling-identity/config")
        self.assertEqual(config.json()["correction_defaults"]["max_cost_usd"], 0.5)
        self.assertEqual(config.json()["default_batch_size"], 30)
        self.assertEqual(config.json()["correction_defaults"]["max_batch_size"], 30)

    async def test_budget_paused_job_requires_increased_limit_to_resume(self):
        job_id = uuid4()
        current = {"job_id": job_id, "status": "failed", "phase": "Paused — spending budget limit reached",
                   "payload": {"processing_mode": "adaptive_ai", "max_cost_usd": 0.5}, "ac_no": 7}
        updated = {**current, "status": "queued", "dispatch_generation": 2,
                   "payload": {**current["payload"], "max_cost_usd": 1.0}}
        with patch.object(routes, "ensure_schema", AsyncMock()), patch.object(routes, "one", AsyncMock(side_effect=[current, current, updated])), patch.object(routes, "notify_outbox_relay"), patch("app.job_infra.queue_hooks.on_job_enqueued", AsyncMock()), patch("app.root_admin.services.audit.record_admin_audit", AsyncMock()):
            blocked = await self.client.post(f"/polling-identity/jobs/{job_id}/resume", json={})
            allowed = await self.client.post(f"/polling-identity/jobs/{job_id}/resume", json={"max_cost_usd": 1.0})
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(allowed.status_code, 202, allowed.text)

    async def test_invalid_limits_and_unknown_fields_rejected(self):
        for extra in ({"batch_size": 51}, {"max_cost_usd": 0}, {"unexpected": 1}):
            response = await self.client.post("/polling-identity/jobs", json={"ac_no": 11, **extra})
            self.assertEqual(response.status_code, 422)

    def test_checkpoint_payloads_not_exposed_to_browser(self):
        from app.root_admin.services.gis_integrity.job_maintenance import _public_active_identity
        row = {"result": {"provider_diagnostics": {"internal": "private"}, "processed_records": 3},
               "payload": {"ai_checkpoints": {"11:1": {"raw": "v1 source"}},
                           "ai_v2_checkpoints": {"11:2": {"raw": "v2 source"}},
                           "ai_v2_failures": {"11:3": {"reason": "failure"}},
                           "ai_v2_cursor": {"11": 3}, "processing_mode": "adaptive_ai"}}
        output = routes.public_identity_job(row)
        worker_output = _public_active_identity(row)
        for result in (output, worker_output):
            self.assertNotIn("ai_checkpoints", result["payload"])
            self.assertNotIn("ai_v2_checkpoints", result["payload"])
            self.assertNotIn("ai_v2_failures", result["payload"])
            self.assertNotIn("ai_v2_cursor", result["payload"])
            self.assertEqual(result["checkpoint_records"], 2)
            self.assertEqual(result["failed_station_count"], 1)
            self.assertNotIn("provider_diagnostics", result["result"])

    async def test_switching_to_gemini_resolves_model_and_resume_can_switch_provider(self):
        enqueue = AsyncMock(return_value={"job_id": str(uuid4()), "status": "queued"})
        with patch.object(routes, "ensure_schema", AsyncMock()), patch.object(routes._queue, "enqueue", enqueue), patch.object(routes, "notify_outbox_relay"):
            response = await self.client.post("/polling-identity/jobs", json={"ac_no": 11, "ai_provider": "gemini"})
        self.assertEqual(response.status_code, 202, response.text)
        submitted = enqueue.call_args.kwargs
        self.assertEqual(submitted["ai_provider"], "gemini")
        self.assertTrue(submitted["ai_model"] and submitted["ai_model"].startswith("gemini-"))

        job_id = uuid4()
        current = {"job_id": job_id, "status": "cancelled", "phase": "Cancelled", "ai_provider": "gemini",
                   "ai_model": "gemini-2.5-flash", "payload": {"processing_mode": "adaptive_ai", "max_cost_usd": 0.5}, "ac_no": 11}
        updated = {**current, "status": "queued", "ai_provider": "openai", "ai_model": "gpt-6-luna", "dispatch_generation": 2}
        one_mock = AsyncMock(side_effect=[current, updated])
        with patch.object(routes, "ensure_schema", AsyncMock()), patch.object(routes, "one", one_mock), patch.object(routes, "notify_outbox_relay"), patch("app.job_infra.queue_hooks.on_job_enqueued", AsyncMock()), patch("app.root_admin.services.audit.record_admin_audit", AsyncMock()):
            resumed = await self.client.post(f"/polling-identity/jobs/{job_id}/resume", json={"ai_provider": "openai"})
        self.assertEqual(resumed.status_code, 202, resumed.text)
        update_kwargs = one_mock.await_args_list[1].kwargs
        self.assertEqual(update_kwargs["provider"], "openai")
        self.assertEqual(update_kwargs["model"], "gpt-6-luna")
