from __future__ import annotations

import logging
import time

import strawberry
from fastapi import Request
from strawberry.fastapi import GraphQLRouter
from strawberry.scalars import JSON

from . import data

logger = logging.getLogger(__name__)


async def _with_session(info: strawberry.Info, operation, *args):
    """Give each concurrent resolver its own short-lived session.

    Uses ``runtime.session()`` so cancellations and failures always roll back
    and return the connection to the bounded pool.
    """
    runtime = info.context.get("database_runtime")
    if runtime is None:
        return await operation(None, *args)
    started = time.perf_counter()
    async with runtime.session() as session:
        try:
            return await operation(session, *args)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000.0
            if duration_ms >= 1000.0:
                logger.warning(
                    "graphql_resolver_slow operation=%s duration_ms=%.1f",
                    getattr(operation, "__name__", "unknown"),
                    duration_ms,
                )


@strawberry.type
class Query:
    @strawberry.field
    async def states(self, info: strawberry.Info, election_year: int | None = None) -> JSON:
        return await _with_session(info, data.states, election_year)

    @strawberry.field
    async def districts(
        self,
        info: strawberry.Info,
        state: str | None = None,
        election_year: int | None = None,
    ) -> JSON:
        return await _with_session(info, data.districts, state, election_year)

    @strawberry.field
    async def assemblies(
        self,
        info: strawberry.Info,
        district: str | None = None,
        district_code: str | None = None,
        election_year: int | None = None,
    ) -> JSON:
        return await _with_session(info, data.assemblies, district, district_code, election_year)

    @strawberry.field
    async def villages(
        self,
        info: strawberry.Info,
        ac_no: str,
        election_year: int | None = None,
    ) -> JSON:
        return await _with_session(info, data.villages, ac_no, election_year)

    @strawberry.field
    async def call_reports(
        self,
        info: strawberry.Info,
        state: str | None = None,
        district_code: str | None = None,
        ac_no: str | None = None,
        village_ids: list[int] | None = None,
        level: str = "state",
        limit: int = 100,
        only_issues: bool = False,
    ) -> JSON:
        return await _with_session(
            info, data.call_reports, state, district_code, ac_no, village_ids, level, limit, only_issues
        )

    @strawberry.field
    async def assembly_dashboard(
        self,
        info: strawberry.Info,
        ac_no: str,
        election_year: int | None = None,
    ) -> JSON | None:
        return await _with_session(info, data.assembly_dashboard, ac_no, election_year)

    @strawberry.field
    async def poll_results(
        self,
        info: strawberry.Info,
        state: str | None = None,
        district_code: str | None = None,
        ac_no: str | None = None,
        village_id: int | None = None,
        level: str = "state",
        election_year: int | None = None,
        village_ids: list[int] | None = None,
        summary_only: bool = False,
    ) -> JSON:
        return await _with_session(
            info,
            data.poll_results,
            state,
            district_code,
            ac_no,
            village_id,
            level,
            election_year,
            village_ids,
            summary_only,
        )

    @strawberry.field
    async def election_years(
        self,
        info: strawberry.Info,
        state: str | None = None,
        district_code: str | None = None,
        ac_no: str | None = None,
        village_id: int | None = None,
        level: str = "state",
        village_ids: list[int] | None = None,
    ) -> JSON:
        return await _with_session(
            info, data.election_years, state, district_code, ac_no, village_id, level, village_ids
        )

    @strawberry.field
    async def constituencies(
        self,
        info: strawberry.Info,
        district_code: str | None = None,
    ) -> JSON:
        return await _with_session(info, data.constituencies, district_code)


    @strawberry.field
    async def calling_stats(
        self,
        info: strawberry.Info,
        ac_no: str | None = None,
        village_id: int | None = None,
        district_code: str | None = None,
        include_feeds: bool = True,
    ) -> JSON:
        return await _with_session(
            info, data.calling_stats, ac_no, village_id, district_code, include_feeds
        )


schema = strawberry.Schema(query=Query)


async def get_context(request: Request):
    runtime = getattr(request.app.state, "database_runtime", None)
    # Pass the runtime, not one AsyncSession: Strawberry may run resolvers
    # concurrently, and AsyncSession is not safe to share between tasks.
    return {
        "database_runtime": runtime,
        # Backward-compatible alias for any callers still reading session_factory.
        "session_factory": runtime.sessions if runtime is not None else None,
    }


graphql_router = GraphQLRouter(schema, context_getter=get_context)
