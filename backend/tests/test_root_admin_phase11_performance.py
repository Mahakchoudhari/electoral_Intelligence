"""Phase 11: Root Admin pool lifecycle + SQL pagination discipline."""

from __future__ import annotations

import asyncio
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, Request
from sqlalchemy.sql import Select


class _CountingRuntime:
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
                    raise TimeoutError("QueuePool limit reached")
                started = asyncio.get_running_loop().time()
                try:
                    await asyncio.wait_for(
                        self._condition.wait(), timeout=self.timeout - waited
                    )
                except TimeoutError as exc:
                    raise TimeoutError("QueuePool limit reached") from exc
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
        return {"checked_out": self.checked_out, "connection_ceiling": self.ceiling}


class RootAdminPhase11PerformanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_ephemeral_auth_releases_before_handler_checkout(self) -> None:
        from app.root_admin.dependencies import require_root_admin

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
        identity = {"must_change_password": False, "username": "root"}

        with patch(
            "app.root_admin.dependencies.extract_bearer_token", return_value="token"
        ):
            with patch(
                "app.root_admin.dependencies.verify_root_admin_token",
                AsyncMock(return_value=identity),
            ):
                with patch("app.root_admin.dependencies.assert_password_change_not_required"):
                    user = await require_root_admin(request, authorization="Bearer token")

        self.assertEqual(user["username"], "root")
        self.assertEqual(runtime.checked_out, 0)
        self.assertEqual(runtime.peak, 1)

        async with runtime.session():
            self.assertEqual(runtime.checked_out, 1)
        self.assertEqual(runtime.checked_out, 0)

    async def test_list_users_uses_limit_offset(self) -> None:
        from app.root_admin.services import users as users_service

        executed: list[object] = []

        class _Result:
            def scalars(self):
                return self

            def all(self):
                return []

            def scalar_one(self):
                return 0

        async def _execute(stmt):
            executed.append(stmt)
            return _Result()

        session = SimpleNamespace(execute=_execute)

        with patch.object(
            users_service, "_load_assignments_by_pid", AsyncMock(return_value={})
        ):
            with patch.object(
                users_service, "load_role_catalog", AsyncMock(return_value=[])
            ):
                payload = await users_service.list_users(session, page=2, page_size=10)

        self.assertEqual(payload["pagination"]["page"], 2)
        self.assertEqual(payload["pagination"]["page_size"], 10)
        self.assertTrue(any(isinstance(s, Select) for s in executed))
        # Final data query must carry LIMIT/OFFSET rather than hydrating all rows.
        limited = False
        for stmt in executed:
            if not isinstance(stmt, Select):
                continue
            compiled = str(stmt.compile(compile_kwargs={"literal_binds": False}))
            if "LIMIT" in compiled.upper() and "OFFSET" in compiled.upper():
                limited = True
                break
        self.assertTrue(limited, "list_users must emit SQL LIMIT/OFFSET")

    async def test_users_summary_uses_aggregates_not_full_hydrate(self) -> None:
        from app.root_admin.services import users as users_service

        execute_calls = 0

        class _Result:
            def scalar_one(self):
                return 0

        async def _execute(stmt):
            nonlocal execute_calls
            execute_calls += 1
            # Ensure we never select full CallCentreUser entity rows for summary.
            compiled = str(stmt.compile(compile_kwargs={"literal_binds": False})).upper()
            self.assertIn("COUNT", compiled)
            return _Result()

        session = SimpleNamespace(execute=_execute)
        summary = await users_service.users_summary(session)
        self.assertEqual(summary["total"], 0)
        self.assertGreaterEqual(execute_calls, 5)
        # No assignment hydrate helpers should be required for summary.
        self.assertNotIn("users", summary)

    async def test_page_size_clamped_to_100(self) -> None:
        from app.root_admin.services.users import _clamp_page

        page, size = _clamp_page(1, 500)
        self.assertEqual(page, 1)
        self.assertEqual(size, 100)

    async def test_dashboard_skips_expensive_dq_check(self) -> None:
        from app.root_admin.services import data_quality as dq

        seen: list[str] = []
        original = dict(dq._CHECK_FNS)

        async def _fake_sample(session, **kwargs):
            return []

        try:
            for check_id in list(dq._CHECK_FNS):
                if check_id == "GIS_BOUNDARY_INVALID_GEOMETRY":

                    async def _boom(session, check_id=check_id):
                        seen.append(check_id)
                        raise AssertionError("expensive check should be skipped")

                    dq._CHECK_FNS[check_id] = (_boom, _fake_sample)
                else:

                    async def _ok(session, check_id=check_id):
                        seen.append(check_id)
                        return 0

                    dq._CHECK_FNS[check_id] = (_ok, _fake_sample)

            # Summary subtracts persisted resolutions via session.execute; stub it.
            result = MagicMock()
            result.scalar_one.return_value = 0
            session = SimpleNamespace(execute=AsyncMock(return_value=result))
            payload = await dq.get_data_quality_summary(session, skip_expensive=True)
            self.assertIn(
                "GIS_BOUNDARY_INVALID_GEOMETRY", payload["metrics"]["skipped_checks"]
            )
            self.assertNotIn("GIS_BOUNDARY_INVALID_GEOMETRY", seen)
        finally:
            dq._CHECK_FNS.clear()
            dq._CHECK_FNS.update(original)


if __name__ == "__main__":
    unittest.main()
