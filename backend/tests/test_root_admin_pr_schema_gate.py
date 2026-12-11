"""Schema gate for production-readiness QA — local disposable PostGIS only.

Connects to 127.0.0.1:55434/legacy_p2_api by default. Never Neon / NEW_PRE_PROD.
Skips cleanly when the disposable DB is unavailable (unit CI without PostGIS).
"""

from __future__ import annotations

import os
import unittest

DEFAULT_DB = "postgresql://postgres:postgres@127.0.0.1:55434/legacy_p2_api"
REQUIRED_TABLES = (
    "village_boundary_versions",
    "urban_wards",
    "booth_result_corrections",
    "data_quality_resolutions",
)
REQUIRED_COLUMNS = (
    ("import_batches", "committed_at"),
    ("import_batches", "committed_by_root_admin_id"),
    ("root_admin_audit_logs", "entity_type"),
    ("root_admin_audit_logs", "entity_id"),
)


def _db_url() -> str:
    return os.environ.get("ROOT_ADMIN_E2E_DATABASE_URL") or DEFAULT_DB


def _is_forbidden_remote(url: str) -> bool:
    lowered = url.lower()
    needles = (
        "neon.tech",
        "amazonaws.com",
        "final_prod",
        "live_prod",
        "supabase",
    )
    return any(n in lowered for n in needles)


class RootAdminPrSchemaGateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        url = _db_url()
        if _is_forbidden_remote(url):
            self.fail("Refusing schema gate against remote/Neon URL")
        if "55434" not in url and not os.environ.get("ROOT_ADMIN_ALLOW_NON_DISPOSABLE_DB"):
            raise unittest.SkipTest(
                "Schema gate expects disposable local DB on :55434 "
                "(set ROOT_ADMIN_ALLOW_NON_DISPOSABLE_DB=1 only for explicit local overrides)"
            )
        try:
            from electoral_db import DatabaseSettings, create_runtime
        except Exception as exc:  # pragma: no cover
            raise unittest.SkipTest(f"electoral_db unavailable: {exc}") from exc

        os.environ["DATABASE_URL"] = url
        settings = DatabaseSettings.from_environment()
        if settings is None:
            raise unittest.SkipTest("DATABASE_URL not configured")
        self.runtime = create_runtime(settings)
        try:
            async with self.runtime.session() as session:
                from sqlalchemy import text

                await session.execute(text("SELECT 1"))
        except Exception as exc:
            await self.runtime.dispose()
            raise unittest.SkipTest(f"disposable PostGIS unavailable: {exc}") from exc

    async def asyncTearDown(self) -> None:
        if getattr(self, "runtime", None) is not None:
            await self.runtime.dispose()

    async def test_alembic_head_is_legacy_20261210_05(self) -> None:
        from sqlalchemy import text

        async with self.runtime.session() as session:
            row = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
        self.assertEqual(row, "legacy_20261210_05")

    async def test_ops_tables_and_columns_exist(self) -> None:
        from sqlalchemy import text

        async with self.runtime.session() as session:
            for table in REQUIRED_TABLES:
                exists = (
                    await session.execute(
                        text(
                            "SELECT EXISTS ("
                            "SELECT 1 FROM information_schema.tables "
                            "WHERE table_schema='public' AND table_name=:t)"
                        ),
                        {"t": table},
                    )
                ).scalar_one()
                self.assertTrue(exists, msg=f"missing table {table}")

            for table, column in REQUIRED_COLUMNS:
                exists = (
                    await session.execute(
                        text(
                            "SELECT EXISTS ("
                            "SELECT 1 FROM information_schema.columns "
                            "WHERE table_schema='public' AND table_name=:t AND column_name=:c)"
                        ),
                        {"t": table, "c": column},
                    )
                ).scalar_one()
                self.assertTrue(exists, msg=f"missing column {table}.{column}")

            seq = (
                await session.execute(
                    text(
                        "SELECT EXISTS ("
                        "SELECT 1 FROM pg_class WHERE relkind='S' "
                        "AND relname='village_boundaries_objectid_seq')"
                    )
                )
            ).scalar_one()
            self.assertTrue(seq, msg="missing village_boundaries_objectid_seq")


if __name__ == "__main__":
    unittest.main()
