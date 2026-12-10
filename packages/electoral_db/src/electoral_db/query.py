"""SQLAlchemy execution helpers for parameterized PostgreSQL SQL.

These helpers use SQLAlchemy's AsyncSession/AsyncConnection lifecycle while
passing asyncpg's native ``$1`` bind syntax through the PostgreSQL dialect.
They are intended for existing PostgreSQL-specific statements, not CRUD.
"""

from __future__ import annotations

from typing import Any, Callable
import re

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import Select
from .database_compatibility import (
    CompatibilityDataError,
    detect_party_vote_mode,
    detect_schema_mode,
    project_application_sql,
    require_verified_party_votes,
    statement_references_legacy_party_votes,
)


async def execute_sql(
    session: AsyncSession, statement: str, *parameters: Any
):
    """Execute PostgreSQL driver SQL on the session's SQLAlchemy connection."""
    connection = await session.connection()
    party_mode = "nf"
    if statement_references_legacy_party_votes(statement):
        party_mode = await detect_party_vote_mode(connection)
        if party_mode == "none":
            raise CompatibilityDataError(
                "Party vote columns were requested but neither verified booth_votes nor "
                "legacy booth_results.votes_* data is available."
            )
        if party_mode == "nf":
            await require_verified_party_votes(connection)
    schema_mode = await detect_schema_mode(connection) if re.search(r'\b(?:districts|village_boundaries)\b', statement, re.I) else 'nf'
    statement, _needs_votes = project_application_sql(statement, party_mode=party_mode, schema_mode=schema_mode)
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


async def fetch_candidate_vote_totals(
    session: AsyncSession,
    *,
    election_id: int | None = None,
    ac_no: int | None = None,
) -> list[Any]:
    """Read verified candidate-wise Better NF votes, without inferring missing votes.

    Party affiliation belongs to the election candidate, not the person. The
    election/AC scope comes from the booth and is checked against the candidate.
    No dependency on duplicated booth_votes context or stored percentages is
    required. Missing rows remain missing, rather than becoming synthetic zeros.
    Callers need the normalized tables; legacy analytics are not routed here
    until their historical candidate mappings and response contracts are ready.
    """
    connection = await session.connection()
    if await detect_party_vote_mode(connection) != 'nf':
        raise CompatibilityDataError('Candidate-level results are unavailable; legacy records contain party aggregates only.')
    return await fetch_all(
        session,
        """
        SELECT eb.election_id, eb.ac_no, ec.election_candidate_id,
               ec.candidate_id, c.name AS candidate_name,
               ec.party_id, p.name AS party_name, p.abbreviation,
               SUM(bv.votes)::bigint AS votes,
               COUNT(*)::bigint AS recorded_booths
        FROM public.booth_votes bv
        JOIN public.election_booths eb ON eb.booth_id = bv.booth_id
        JOIN public.election_candidates ec
          ON ec.election_candidate_id = bv.election_candidate_id
         AND ec.election_id = eb.election_id AND ec.ac_no = eb.ac_no
        JOIN public.candidates c ON c.candidate_id = ec.candidate_id
        LEFT JOIN public.parties p ON p.party_id = ec.party_id
        WHERE ($1::bigint IS NULL OR eb.election_id = $1)
          AND ($2::bigint IS NULL OR eb.ac_no = $2)
        GROUP BY eb.election_id, eb.ac_no, ec.election_candidate_id,
                 ec.candidate_id, c.name, ec.party_id, p.name, p.abbreviation
        ORDER BY eb.election_id, eb.ac_no, ec.election_candidate_id
        """,
        election_id,
        ac_no,
    )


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

    async def available_relations(self, names: list[str]) -> set[str]:
        """Inspect optional analytical relations without querying missing tables."""
        async with self._session_factory() as session:
            from sqlalchemy import text
            async with session.begin():
                await session.execute(text('SET TRANSACTION READ ONLY'))
                connection = await session.connection()
                result = await connection.exec_driver_sql(
                    "SELECT n FROM unnest($1::text[]) AS n WHERE to_regclass('public.' || quote_ident(n)) IS NOT NULL",
                    (names,),
                )
                return set(result.scalars().all())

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
