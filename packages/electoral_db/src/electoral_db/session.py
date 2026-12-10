"""SQLAlchemy connection settings and lifecycle shared by both services."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import AsyncIterator, Mapping

from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


@dataclass(frozen=True)
class DatabaseSettings:
    """One connection contract for both services, without logging credentials."""

    database_url: str = field(repr=False)
    pool_min_size: int = 1
    pool_max_size: int = 3
    statement_cache_size: int = 0
    timeout_seconds: float = 10.0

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
        return cls(
            database_url=database_url,
            pool_min_size=pool_min_size,
            pool_max_size=pool_max_size,
            statement_cache_size=statement_cache_size,
            timeout_seconds=max(0.1, float(values.get("DB_CONNECT_TIMEOUT", "10"))),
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

    async def dispose(self) -> None:
        await self.engine.dispose()


def create_runtime(settings: DatabaseSettings) -> DatabaseRuntime:
    """Create a lazy engine with the same per-process connection ceiling."""

    engine = create_async_engine(
        sqlalchemy_async_url(settings.database_url),
        hide_parameters=True,
        pool_size=settings.pool_min_size,
        max_overflow=settings.pool_max_size - settings.pool_min_size,
        pool_pre_ping=True,
        pool_timeout=settings.timeout_seconds,
        connect_args={
            "prepared_statement_cache_size": settings.statement_cache_size,
            "timeout": settings.timeout_seconds,
            "server_settings": {"search_path": "public,extensions"},
        },
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    return DatabaseRuntime(engine=engine, sessions=sessions)
