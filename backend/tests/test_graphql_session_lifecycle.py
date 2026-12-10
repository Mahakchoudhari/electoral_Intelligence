"""Regression: GraphQL auth must not hold a pool checkout during resolvers."""

from __future__ import annotations

import asyncio
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient


class _CountingRuntime:
    """Bounded checkout queue similar to SQLAlchemy QueuePool + pool_timeout."""

    def __init__(self, ceiling: int = 3, timeout: float = 2.0) -> None:
        self.ceiling = ceiling
        self.timeout = timeout
        self.checked_out = 0
        self.peak = 0
        self._condition = asyncio.Condition()

    @asynccontextmanager
    async def session(self):
        async with self._condition:
            waited = 0.0
            while self.checked_out >= self.ceiling:
                if waited >= self.timeout:
                    raise TimeoutError(
                        f"QueuePool limit of size 1 overflow {self.ceiling - 1} reached"
                    )
                started = asyncio.get_running_loop().time()
                try:
                    await asyncio.wait_for(
                        self._condition.wait(), timeout=self.timeout - waited
                    )
                except TimeoutError as exc:
                    raise TimeoutError(
                        f"QueuePool limit of size 1 overflow {self.ceiling - 1} reached"
                    ) from exc
                waited += asyncio.get_running_loop().time() - started
            self.checked_out += 1
            self.peak = max(self.peak, self.checked_out)
        try:
            yield object()
        finally:
            async with self._condition:
                self.checked_out -= 1
                self._condition.notify_all()

    def pool_status(self):
        return {
            "checked_out": self.checked_out,
            "connection_ceiling": self.ceiling,
        }


class GraphQLSessionLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_ephemeral_auth_releases_before_resolver_checkout(self) -> None:
        from app.main import require_analytics_user

        runtime = _CountingRuntime(ceiling=1)
        app = FastAPI()
        app.state.database_runtime = runtime

        scope = {
            "type": "http",
            "app": app,
            "headers": [],
            "method": "GET",
            "path": "/",
            "query_string": b"",
            "client": ("127.0.0.1", 123),
            "server": ("test", 80),
            "scheme": "http",
        }
        request = Request(scope)
        identity = {
            "portals": ["analytics"],
            "portal_roles": {"analytics": ["admin"]},
            "must_change_password": False,
        }

        with patch("app.main.extract_bearer_token", return_value="token"):
            with patch("app.main.verify_regular_user_token", AsyncMock(return_value=identity)):
                with patch("app.main.assert_password_change_not_required"):
                    user = await require_analytics_user(request, authorization="Bearer token")

        self.assertEqual(user["portals"], ["analytics"])
        self.assertEqual(runtime.checked_out, 0)
        self.assertEqual(runtime.peak, 1)

        # After auth returns, a resolver can still acquire the only connection.
        async with runtime.session():
            self.assertEqual(runtime.checked_out, 1)
        self.assertEqual(runtime.checked_out, 0)

    async def test_concurrent_resolvers_fit_in_bounded_pool_without_held_auth(self) -> None:
        runtime = _CountingRuntime(ceiling=3)

        async def resolver_work(_session):
            await asyncio.sleep(0.02)
            return {"ok": True}

        async def one_request():
            # Auth checkout (ephemeral)
            async with runtime.session():
                await asyncio.sleep(0.005)
            # Resolver checkout after auth released
            async with runtime.session() as session:
                return await resolver_work(session)

        for concurrency in (5, 10, 20):
            runtime.peak = 0
            results = await asyncio.gather(*[one_request() for _ in range(concurrency)])
            self.assertEqual(len(results), concurrency)
            self.assertEqual(runtime.checked_out, 0, f"leak after concurrency={concurrency}")
            self.assertLessEqual(runtime.peak, 3, f"peak exceeded ceiling at concurrency={concurrency}")

    async def test_held_auth_plus_resolver_exhausts_tiny_pool(self) -> None:
        """Documents the pre-fix failure mode: auth Depends held for whole request."""
        runtime = _CountingRuntime(ceiling=1, timeout=0.05)

        async def broken_request():
            async with runtime.session():  # auth held
                async with runtime.session():  # resolver needs second checkout
                    return True

        with self.assertRaises(TimeoutError):
            await broken_request()
        self.assertEqual(runtime.checked_out, 0)

    def test_health_includes_pool_status_when_runtime_present(self) -> None:
        from app.main import app

        runtime = _CountingRuntime()
        app.state.database_runtime = runtime
        client = TestClient(app)
        response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertIn("database_pool", body)
        self.assertEqual(body["database_pool"]["checked_out"], 0)


if __name__ == "__main__":
    unittest.main()
