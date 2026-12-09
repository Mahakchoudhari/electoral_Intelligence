import os
import hmac
import hashlib
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from electoral_db import DatabaseSettings, create_runtime
from electoral_db.models import Ac, Call, CallCentreUser, SamparkSutra, Villages
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .graphql import graphql_router
from .agent_router import agent_router

@asynccontextmanager
async def lifespan(application: FastAPI):
    database_settings = DatabaseSettings.from_environment()
    if database_settings is not None:
        runtime = create_runtime(database_settings)
        try:
            async with runtime.engine.connect():
                pass
        except BaseException:
            await runtime.dispose()
            raise
        application.state.database_runtime = runtime
    else:
        application.state.database_runtime = None
    try:
        yield
    finally:
        if application.state.database_runtime is not None:
            await application.state.database_runtime.dispose()


app = FastAPI(
    title="Electoral Intelligence API",
    version="0.2.0",
    description="GraphQL API for the Electoral Intelligence dashboard",
    lifespan=lifespan,
)

raw_origins = os.getenv("FRONTEND_ORIGINS", "").strip()
frontend_origins = [
    origin.strip()
    for origin in raw_origins.split(",")
    if origin.strip() and origin.strip() != "*"
] if raw_origins else ["http://127.0.0.1:5173", "http://localhost:5173"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=frontend_origins,
    allow_origin_regex=r"^https?://.*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(graphql_router, prefix="/graphql")
app.include_router(agent_router, prefix="/api/agent", tags=["AI Agent"])


async def get_database_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Provide one request-scoped shared session; callers own write transactions."""
    runtime = getattr(request.app.state, "database_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")
    async with runtime.session() as session:
        yield session


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


_PBKDF2_ITERATIONS = 310_000
_sessions: dict[str, dict[str, Any]] = {}
_SESSION_TTL = 60 * 60 * 24  # 24 hours


def hash_password(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS,
    ).hex()


@app.post("/api/auth/login", tags=["Auth"])
@app.post("/api/caller/login", tags=["Auth"])
async def auth_login(
    payload: LoginIn,
    request: Request,
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    row = (
        await session.execute(
            select(CallCentreUser).where(
                func.lower(CallCentreUser.username) == payload.username.strip().lower()
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=401, detail="Incorrect username or password")

    try:
        salt = bytes.fromhex(row.salt)
        expected_hash = row.hashed_password
        provided_hash = hash_password(payload.password, salt)
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Incorrect username or password")

    if not hmac.compare_digest(provided_hash, expected_hash or ""):
        raise HTTPException(status_code=401, detail="Incorrect username or password")

    token = secrets.token_urlsafe(32)
    session_data = {
        "pid": row.pid,
        "username": row.username,
        "role": row.role,
        "expires_at": time.time() + _SESSION_TTL,
    }
    _sessions[token] = session_data
    return {
        "access_token": token,
        "token_type": "bearer",
        "role": row.role,
        "username": row.username,
        "expires_in": _SESSION_TTL,
    }


@app.get("/api/auth/me", tags=["Auth"])
async def auth_me(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Sign in to continue")
    token = authorization[7:]
    sess = _sessions.get(token)
    if not sess or sess["expires_at"] < time.time():
        _sessions.pop(token, None)
        raise HTTPException(status_code=401, detail="Session expired")
    return {
        "username": sess["username"],
        "role": sess["role"],
        "pid": sess["pid"],
    }


class CallReportIn(BaseModel):
    """Normalized caller-tool event mapped to the production call schema."""

    provider: str = Field(min_length=1, max_length=80)
    call_id: str = Field(min_length=1, max_length=200)
    occurred_at: datetime
    has_problem: bool
    summary: str | None = Field(default=None, max_length=10000)
    category: str | None = Field(default=None, max_length=200)
    sid: int | None = None
    ac_no: int | None = None
    village_id: int | None = None
    feedback: str | None = Field(default=None, max_length=10000)

    @model_validator(mode="after")
    def require_area_and_problem_text(self):
        if self.ac_no is None and self.village_id is None and self.sid is None:
            raise ValueError("Provide sid, village_id, or ac_no for area attribution")
        if self.has_problem and not (self.summary and self.summary.strip()):
            raise ValueError("summary is required when has_problem is true")
        return self


@app.post("/webhooks/calls", tags=["Call reports"])
async def receive_call_report(
    report: CallReportIn,
    request: Request,
    authorization: str | None = Header(default=None),
    dry_run: bool = Query(default=False),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Validate or accept a normalized event; dry runs never write to the database."""
    secret = os.getenv("CALL_WEBHOOK_SECRET", "")
    if not secret:
        raise HTTPException(status_code=503, detail="Call webhook is not configured")
    expected = f"Bearer {secret}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="Invalid webhook credentials")

    try:
        async with session.begin():
            occurred_at = report.occurred_at
            if occurred_at.tzinfo is None:
                occurred_at = occurred_at.replace(tzinfo=timezone.utc)
            ac_no = report.ac_no
            village_id = report.village_id
            if report.sid is not None:
                sampark = (
                    await session.execute(
                        select(SamparkSutra.ac_no, SamparkSutra.village_id).where(
                            SamparkSutra.sid == report.sid
                        )
                    )
                ).one_or_none()
                if sampark is None:
                    raise HTTPException(status_code=422, detail="Unknown sampark_sutra sid")
                if ac_no is not None and sampark.ac_no is not None and sampark.ac_no != ac_no:
                    raise HTTPException(status_code=422, detail="sid does not belong to the supplied assembly")
                if village_id is not None and sampark.village_id not in (None, village_id):
                    raise HTTPException(status_code=422, detail="sid does not belong to the supplied village")
                ac_no = sampark.ac_no or ac_no
                village_id = village_id or sampark.village_id
            if village_id is not None:
                village_ac_no = await session.scalar(
                    select(Villages.ac_no).where(Villages.village_id == village_id)
                )
                if village_ac_no is None:
                    raise HTTPException(status_code=422, detail="Unknown village_id")
                if ac_no is not None and village_ac_no != ac_no:
                    raise HTTPException(status_code=422, detail="Village does not belong to the supplied assembly")
                ac_no = village_ac_no
            if ac_no is None:
                raise HTTPException(status_code=422, detail="The supplied caller or area has no assembly assignment")
            assembly_exists = await session.scalar(
                select(exists().where(Ac.ac_no == ac_no))
            )
            if not assembly_exists:
                raise HTTPException(status_code=422, detail="Unknown ac_no")
            if dry_run:
                return {
                    "status": "validated",
                    "dry_run": True,
                    "would_write": {
                        "provider": report.provider.strip(),
                        "call_id": report.call_id.strip(),
                        "has_problem": report.has_problem,
                        "ac_no": ac_no,
                        "village_id": village_id,
                    },
                }
            # Better NF currently has no provider/call-ID uniqueness contract.
            # A read-then-insert replacement would race and lose idempotency.
            if not any(
                index.unique and [column.name for column in index.columns]
                == ["provider", "provider_call_id"]
                for index in Call.__table__.indexes
            ):
                raise HTTPException(
                    status_code=503,
                    detail="Better NF lacks the unique provider/provider_call_id index required "
                           "for idempotent webhook persistence. No event was saved; "
                           "the team must provide an approved idempotency mapping.",
                )
            insert_stmt = pg_insert(Call).values(
                provider=report.provider.strip(),
                provider_call_id=report.call_id.strip(),
                created_at=occurred_at,
                summary=report.summary.strip() if report.summary else None,
                category=report.category or "",
                sid=report.sid,
                ac_no=ac_no,
                village_id=village_id,
                flag="true" if report.has_problem else "false",
                feedback=report.feedback or "",
            )
            upsert_stmt = insert_stmt.on_conflict_do_update(
                index_elements=[Call.provider, Call.provider_call_id],
                index_where=Call.provider_call_id.is_not(None),
                set_={
                    "created_at": insert_stmt.excluded.created_at,
                    "summary": insert_stmt.excluded.summary,
                    "category": insert_stmt.excluded.category,
                    "sid": insert_stmt.excluded.sid,
                    "ac_no": insert_stmt.excluded.ac_no,
                    "village_id": insert_stmt.excluded.village_id,
                    "flag": insert_stmt.excluded.flag,
                    "feedback": insert_stmt.excluded.feedback,
                },
            ).returning(Call.cid)
            report_id = (await session.execute(upsert_stmt)).scalar_one()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23503":
            raise HTTPException(status_code=422, detail="Unknown assembly or village area") from exc
        raise
    return {"status": "accepted", "report_id": report_id}


@app.get("/", tags=["Root"])
async def root():
    return {"name": "Electoral Intelligence API", "version": app.version, "graphql": "/graphql", "health": "/health"}


@app.get("/health", tags=["Health"])
async def health_check():
    return {"status": "ok"}
