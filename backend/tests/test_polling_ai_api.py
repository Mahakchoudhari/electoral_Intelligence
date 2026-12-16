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

    async def test_invalid_limits_and_unknown_fields_rejected(self):
        for extra in ({"batch_size": 51}, {"max_cost_usd": 0}, {"unexpected": 1}):
            response = await self.client.post("/polling-identity/jobs", json={"ac_no": 11, **extra})
            self.assertEqual(response.status_code, 422)

    def test_checkpoint_payloads_not_exposed_to_browser(self):
        output = routes.public_identity_job({"payload": {"ai_checkpoints": {"11:1": {"raw": "source"}}, "processing_mode": "ai_first"}})
        self.assertNotIn("ai_checkpoints", output["payload"])
        self.assertEqual(output["checkpoint_records"], 1)
