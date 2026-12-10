import asyncio
import unittest

from electoral_db import (
    DatabaseSettings,
    create_runtime,
    sqlalchemy_async_url,
)


class DatabaseConnectionContractTests(unittest.TestCase):
    def test_settings_preserve_existing_pool_defaults_and_bounds(self) -> None:
        settings = DatabaseSettings.from_environment(
            {"DATABASE_URL": "postgresql://user:example@localhost/db"}
        )
        assert settings is not None
        self.assertEqual((settings.pool_min_size, settings.pool_max_size), (1, 3))
        self.assertEqual(settings.statement_cache_size, 0)
        self.assertEqual(settings.timeout_seconds, 10.0)
        self.assertEqual(settings.connect_timeout_seconds, 10.0)
        self.assertEqual(settings.pool_timeout_seconds, 10.0)
        self.assertEqual(settings.pool_recycle_seconds, 280)

        bounded = DatabaseSettings.from_environment(
            {
                "DATABASE_URL": "postgresql://user:example@localhost/db",
                "DB_POOL_MIN_SIZE": "4",
                "DB_POOL_MAX_SIZE": "2",
                "DB_CONNECT_TIMEOUT": "4.5",
                "DB_POOL_TIMEOUT": "2.5",
                "DB_POOL_RECYCLE": "120",
                "DB_STATEMENT_CACHE_SIZE": "7",
            }
        )
        assert bounded is not None
        self.assertEqual((bounded.pool_min_size, bounded.pool_max_size), (4, 4))
        self.assertEqual(bounded.timeout_seconds, 4.5)
        self.assertEqual(bounded.pool_timeout_seconds, 2.5)
        self.assertEqual(bounded.pool_recycle_seconds, 120)
        self.assertEqual(bounded.statement_cache_size, 7)
        self.assertIsNone(DatabaseSettings.from_environment({}))

    def test_url_conversion_preserves_credentials_without_exposing_them(self) -> None:
        settings = DatabaseSettings(
            "postgresql://user:p%40ss@localhost:55432/electoral_intelligence"
        )
        url = sqlalchemy_async_url(settings.database_url)
        self.assertEqual(url.drivername, "postgresql+asyncpg")
        self.assertEqual(url.password, "p@ss")
        self.assertNotIn("p@ss", repr(settings))
        self.assertNotIn("p@ss", str(url))

    def test_url_conversion_maps_libpq_sslmode_to_asyncpg_ssl(self) -> None:
        url = sqlalchemy_async_url(
            "postgresql://user:pass@db.example/elections?sslmode=require"
        )
        self.assertEqual(url.query["ssl"], "require")
        self.assertNotIn("sslmode", url.query)

    def test_non_postgresql_url_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "PostgreSQL"):
            sqlalchemy_async_url("sqlite:///tmp/example.db")

    def test_runtime_is_lazy_and_keeps_connection_ceiling(self) -> None:
        runtime = create_runtime(
            DatabaseSettings("postgresql://user:example@localhost/db", 2, 5)
        )
        self.assertEqual(runtime.engine.dialect.driver, "asyncpg")
        self.assertEqual(runtime.engine.pool.size(), 2)
        self.assertEqual(runtime.engine.pool._max_overflow, 3)
        status = runtime.pool_status()
        self.assertEqual(status["pool_size"], 2)
        self.assertEqual(status["max_overflow"], 3)
        self.assertEqual(status["connection_ceiling"], 5)
        self.assertEqual(status["checked_out"], 0)
        asyncio.run(runtime.dispose())


if __name__ == "__main__":
    unittest.main()
