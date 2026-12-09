"""SQLAlchemy execution helpers for parameterized PostgreSQL SQL.

These helpers use SQLAlchemy's AsyncSession/AsyncConnection lifecycle while
passing asyncpg's native ``$1`` bind syntax through the PostgreSQL dialect.
They are intended for existing PostgreSQL-specific statements, not CRUD.
"""

from __future__ import annotations

from typing import Any, Callable

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import Select


async def execute_sql(
    session: AsyncSession, statement: str, *parameters: Any
):
    """Execute PostgreSQL driver SQL on the session's SQLAlchemy connection."""
    connection = await session.connection()
    return await connection.exec_driver_sql(statement, tuple(parameters))


async def fetch_all(
    session: AsyncSession, statement: str, *parameters: Any
) -> list[Any]:
    result = await execute_sql(session, statement, *parameters)
    return list(result.mappings().all())


async def fetch_one(
    session: AsyncSession, statement: str, *parameters: Any
) -> Any | None:
    result = await execute_sql(session, statement, *parameters)
    return result.mappings().first()


async def fetch_value(
    session: AsyncSession, statement: str, *parameters: Any
) -> Any:
    result = await execute_sql(session, statement, *parameters)
    row = result.first()
    return row[0] if row is not None else None


class SQLAlchemyExecutor:
    """Short-lived, SQLAlchemy-managed execution for existing SQL-first tools.

    A fresh session is opened for each statement, so agent tool loops never
    hold a transaction open while calling an external model provider.
    """

    def __init__(self, session_factory: Callable[[], Any]):
        self._session_factory = session_factory

    async def fetch(self, statement: str, *parameters: Any) -> list[Any]:
        async with self._session_factory() as session:
            return await fetch_all(session, statement, *parameters)

    async def fetchrow(self, statement: str, *parameters: Any) -> Any | None:
        async with self._session_factory() as session:
            return await fetch_one(session, statement, *parameters)

    async def fetchval(self, statement: str, *parameters: Any) -> Any:
        async with self._session_factory() as session:
            return await fetch_value(session, statement, *parameters)

    async def fetch_read_only(self, statement: str) -> list[Any]:
        async with self._session_factory() as session:
            async with session.begin():
                from sqlalchemy import text

                await session.execute(text("SET TRANSACTION READ ONLY"))
                await session.execute(text("SET LOCAL statement_timeout = '5s'"))
                result = await session.connection()
                raw = await result.exec_driver_sql(statement)
                return list(raw.mappings().all())

    async def scalar(self, statement: Select[Any]) -> Any:
        async with self._session_factory() as session:
            return await session.scalar(statement)

    async def mappings(self, statement: Select[Any]) -> list[Any]:
        async with self._session_factory() as session:
            return list((await session.execute(statement)).mappings().all())
