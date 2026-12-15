"""Scoped bulk eligibility + encoding filter (local DB)."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

from sqlalchemy.engine import make_url

URL = os.getenv("POLLING_IDENTITY_TEST_DATABASE_URL", "")
ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@unittest.skipUnless(URL, "Requires POLLING_IDENTITY_TEST_DATABASE_URL")
class ScopedBulkTests(unittest.IsolatedAsyncioTestCase):
    async def test_scope_summary_respects_encoding_filter(self) -> None:
        from electoral_db.session import create_runtime, DatabaseSettings
        from app.root_admin.services.polling_identity.analysis import count_scope_eligible

        target = make_url(URL)
        if (target.host, target.port) != ("127.0.0.1", 55434):
            raise RuntimeError("Refusing non-disposable integration-test target")
        os.environ["DATABASE_URL"] = URL
        runtime = create_runtime(DatabaseSettings.from_environment())
        async with runtime.transaction() as session:
            all_drafts = await count_scope_eligible(
                session, ac_no=1, job_id=None, kind=None, status="draft"
            )
            encoded = await count_scope_eligible(
                session,
                ac_no=1,
                job_id=None,
                kind=None,
                status="draft",
                encoding_filter="encoded",
            )
        self.assertGreaterEqual(int(all_drafts["eligible_count"]), int(encoded["eligible_count"]))
        await runtime.dispose()


if __name__ == "__main__":
    unittest.main()