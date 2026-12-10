"""SQLAlchemy connection settings and lifecycle shared by both services."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Mapping

from sqlalchemy import event, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DatabaseSettings:
    """One connection contract for both services, without logging credentials."""

    database_url: str = field(repr=False)
    pool_min_size: int = 1
    pool_max_size: int = 3
    statement_cache_size: int = 0
    connect_timeout_seconds: float = 10.0
    pool_timeout_seconds: float = 10.0
    pool_recycle_seconds: int = 280

    @property
    def timeout_seconds(self) -> float:
        """Backward-compatible alias used by older callers and tests."""
        return self.connect_timeout_seconds

    @classmethod
    def from_environment(
        cls, env: Mapping[str, str] | None = None
    ) -> DatabaseSettings | None:
        values = os.environ if env is None else env
        database_url = values.get("DATABASE_URL")
        if not database_url:
            return None
        pool_min_size = max(1, int(values.get("DB_POOL_MIN_SIZE", "1")))
        pool_max_size = max(pool_min_size, int(values.get("DB_POOL_MAX_SIZE", "3")))
        statement_cache_size = max(0, int(values.get("DB_STATEMENT_CACHE_SIZE", "0")))
        connect_timeout = max(0.1, float(values.get("DB_CONNECT_TIMEOUT", "10")))
        # Pool checkout waits should stay short so exhaustion surfaces quickly.
        # Fall back to connect timeout only when DB_POOL_TIMEOUT is unset.
        pool_timeout_raw = values.get("DB_POOL_TIMEOUT")
        pool_timeout = (
            max(0.1, float(pool_timeout_raw))
            if pool_timeout_raw is not None
            else connect_timeout
        )
        pool_recycle = max(30, int(values.get("DB_POOL_RECYCLE", "280")))
        return cls(
            database_url=database_url,
            pool_min_size=pool_min_size,
            pool_max_size=pool_max_size,
            statement_cache_size=statement_cache_size,
            connect_timeout_seconds=connect_timeout,
            pool_timeout_seconds=pool_timeout,
            pool_recycle_seconds=pool_recycle,
        )


def sqlalchemy_async_url(database_url: str) -> URL:
    """Normalize PostgreSQL URLs for SQLAlchemy's asyncpg dialect.

    libpq URLs commonly use ``sslmode`` while asyncpg expects ``ssl``. Preserve
    the configured TLS policy under asyncpg's parameter name.
    """

    url = make_url(database_url)
    if url.drivername not in {"postgres", "postgresql", "postgresql+asyncpg"}:
        raise ValueError("A PostgreSQL URL is required for the asyncpg engine")
    query = dict(url.query)
    sslmode = query.pop("sslmode", None)
    if sslmode is not None:
        if "ssl" in query and query["ssl"] != sslmode:
            raise ValueError("Conflicting PostgreSQL ssl and sslmode URL options")
        query["ssl"] = sslmode
    return url.set(drivername="postgresql+asyncpg", query=query)


@dataclass
class DatabaseRuntime:
    """Per-process SQLAlchemy resources for one independently deployed service."""

    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    settings: DatabaseSettings | None = None

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.sessions() as session:
            try:
                yield session
            except BaseException:
                await session.rollback()
                raise

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        async with self.sessions.begin() as session:
            yield session

    @asynccontextmanager
    async def read_only_session(self) -> AsyncIterator[AsyncSession]:
        """Yield a transaction-scoped read-only session; callers must not end its transaction."""
        async with self.sessions() as session:
            async with session.begin():
                await session.execute(text("SET TRANSACTION READ ONLY"))
                yield session

    def pool_status(self) -> dict[str, Any]:
        """Return non-sensitive QueuePool utilization for health/diagnostics."""
        pool = self.engine.sync_engine.pool
        checked_out = pool.checkedout()
        overflow = pool.overflow()
        size = pool.size()
        max_overflow = pool._max_overflow
        ceiling = size + max_overflow
        return {
            "pool_size": size,
            "max_overflow": max_overflow,
            "connection_ceiling": ceiling,
            "checked_in": pool.checkedin(),
            "checked_out": checked_out,
            "overflow": overflow,
            "utilization": round(checked_out / ceiling, 3) if ceiling else 0.0,
        }

    async def dispose(self) -> None:
        await self.engine.dispose()


def _attach_pool_checkout_metrics(engine: AsyncEngine) -> None:
    """Warn when the bounded pool is nearly exhausted (no credentials/SQL logged)."""

    @event.listens_for(engine.sync_engine, "checkout")
    def _on_checkout(dbapi_connection, connection_record, connection_proxy):  # noqa: ARG001
        pool = engine.sync_engine.pool
        ceiling = pool.size() + pool._max_overflow
        checked_out = pool.checkedout()
        if ceiling and checked_out >= max(1, ceiling - 1):
            logger.warning(
                "sqlalchemy_pool_near_capacity checked_out=%s ceiling=%s",
                checked_out,
                ceiling,
            )


def create_runtime(settings: DatabaseSettings) -> DatabaseRuntime:
    """Create a lazy engine with the same per-process connection ceiling."""

    engine = create_async_engine(
        sqlalchemy_async_url(settings.database_url),
        hide_parameters=True,
        pool_size=settings.pool_min_size,
        max_overflow=settings.pool_max_size - settings.pool_min_size,
        pool_pre_ping=True,
        pool_timeout=settings.pool_timeout_seconds,
        pool_recycle=settings.pool_recycle_seconds,
        pool_reset_on_return="rollback",
        connect_args={
            "prepared_statement_cache_size": settings.statement_cache_size,
            "timeout": settings.connect_timeout_seconds,
            "server_settings": {"search_path": "public,extensions"},
        },
    )
    _attach_pool_checkout_metrics(engine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    return DatabaseRuntime(engine=engine, sessions=sessions, settings=settings)
