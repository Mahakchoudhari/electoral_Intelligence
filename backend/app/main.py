import asyncio
import contextlib
import os
import hmac
import hashlib
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from electoral_db import DatabaseSettings, create_runtime
import logging

from electoral_db.auth import (
    AccountBlockedError,
    AuthConfigurationError,
    AuthenticationFailedError,
    LoginRateLimiter,
    NoPortalAccessError,
    PasswordChangeRequiredError,
    RateLimitExceededError,
    TokenValidationError,
    assert_password_change_not_required,
    authenticate_regular_user,
    authenticate_root_admin,
    change_regular_user_password,
    change_root_admin_password,
    extract_bearer_token,
    log_security_event,
    revoke_root_admin_sessions,
    revoke_user_sessions,
    verify_regular_user_token,
    verify_root_admin_token,
)
from electoral_db.models import Ac, Call, CallCentreUser, SamparkSutra, Villages
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .graphql import graphql_router
from .agent_router import agent_router
from .root_admin.router import router as root_admin_router
from .root_admin.services.gis_integrity.worker import IntegrityWorker
from .job_infra.bullmq_bridge import close_bullmq_queues
from .job_infra.dispatch_relay import outbox_relay_daemon
from .job_infra.redis_client import close_redis, redis_ping
from .job_infra.settings import get_job_infra_settings
from .job_infra.sse_hub import get_job_event_hub

logger = logging.getLogger("electoral_intelligence.api")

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
        # Production and Docker default to external dedicated worker; opt in explicitly for local dev.
        embedded = os.getenv("GIS_EMBEDDED_WORKER", "false").strip().lower() in ("1", "true", "yes")
        application.state.gis_embedded_worker = embedded
        if embedded:
            application.state.gis_integrity_worker = IntegrityWorker(runtime)
            application.state.gis_integrity_worker.start()
        else:
            application.state.gis_integrity_worker = None
        application.state.job_relay_stop = asyncio.Event()
        application.state.job_relay_task = None
        settings = get_job_infra_settings()
        if settings.redis_enabled:
            hub = get_job_event_hub()
            await hub.start()
            if settings.api_runs_outbox_relay(embedded_worker=embedded):
                application.state.job_relay_task = asyncio.create_task(
                    outbox_relay_daemon(runtime, stop_event=application.state.job_relay_stop),
                    name="api-outbox-relay",
                )
    else:
        application.state.database_runtime = None
        application.state.gis_integrity_worker = None
        application.state.gis_embedded_worker = False
        application.state.job_relay_stop = None
        application.state.job_relay_task = None
    try:
        yield
    finally:
        if getattr(application.state, "job_relay_stop", None) is not None:
            application.state.job_relay_stop.set()
        relay_task = getattr(application.state, "job_relay_task", None)
        if relay_task is not None:
            relay_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await relay_task
        with contextlib.suppress(Exception):
            await get_job_event_hub().stop()
        await close_bullmq_queues()
        await close_redis()
        if application.state.database_runtime is not None:
            if application.state.gis_integrity_worker is not None:
                await application.state.gis_integrity_worker.stop()
            await application.state.database_runtime.dispose()


app = FastAPI(
    title="Electoral Intelligence API",
    version="0.2.0",
    description="GraphQL API for the Electoral Intelligence dashboard",
    lifespan=lifespan,
)

raw_origins = os.getenv("FRONTEND_ORIGINS", "").strip()
frontend_origins = [
    origin.strip().rstrip("/")
    for origin in raw_origins.split(",")
    if origin.strip() and origin.strip() != "*"
] if raw_origins else ["http://127.0.0.1:5173", "http://localhost:5173"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=frontend_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

async def get_database_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Provide one request-scoped shared session; callers own write transactions."""
    runtime = getattr(request.app.state, "database_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")
    async with runtime.session() as session:
        yield session


_login_rate_limiter = LoginRateLimiter()


def _trust_proxy_headers() -> bool:
    """Only honor X-Forwarded-For when explicitly enabled behind a trusted proxy."""
    return os.getenv("TRUST_PROXY", "").strip().lower() in {"1", "true", "yes", "on"}


def _client_ip(request: Request) -> str:
    if _trust_proxy_headers():
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    """Sanitize unexpected 500s — log server-side, never echo exception text.

    HTTPException / RequestValidationError keep FastAPI's more-specific handlers.
    """
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


async def require_analytics_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Authenticate with a short-lived session that closes before the route runs.

    GraphQL and agent handlers must not hold an auth checkout for the full
    request lifetime; resolvers / tools open their own bounded sessions.
    """
    runtime = getattr(request.app.state, "database_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")
    try:
        token = extract_bearer_token(authorization)
        async with runtime.session() as session:
            user = await verify_regular_user_token(session, token)
            assert_password_change_not_required(user)
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except (
        TokenValidationError,
        AccountBlockedError,
        NoPortalAccessError,
        PasswordChangeRequiredError,
    ) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    analytics_roles = user.get("portal_roles", {}).get("analytics", [])
    if "analytics" not in user.get("portals", []) or "admin" not in analytics_roles:
        raise HTTPException(status_code=403, detail="Analytics portal access denied")
    return user


async def require_root_admin_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    runtime = getattr(request.app.state, "database_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")
    try:
        token = extract_bearer_token(authorization)
        async with runtime.session() as session:
            return await verify_root_admin_token(session, token)
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except (TokenValidationError, AccountBlockedError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


app.include_router(graphql_router, prefix="/graphql", dependencies=[Depends(require_analytics_user)])
app.include_router(
    agent_router,
    prefix="/api/agent",
    tags=["AI Agent"],
    dependencies=[Depends(require_analytics_user)],
)
app.include_router(root_admin_router)


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


@app.post("/api/auth/login", tags=["Auth"])
async def auth_login(
    payload: LoginIn,
    request: Request,
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    ip = _client_ip(request)
    try:
        _login_rate_limiter.check_allowed("regular", ip, payload.username)
        result = await authenticate_regular_user(session, payload.username, payload.password)
    except RateLimitExceededError as exc:
        log_security_event("login", actor_type="user", username=payload.username, outcome="rate_limited", client_ip=ip, reason="rate_limit")
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except AuthenticationFailedError as exc:
        _login_rate_limiter.record_failure("regular", ip, payload.username)
        log_security_event("login", actor_type="user", username=payload.username, outcome="failed", client_ip=ip, reason="invalid_credentials")
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (AccountBlockedError, NoPortalAccessError) as exc:
        log_security_event("login", actor_type="user", username=payload.username, outcome="denied", client_ip=ip, reason=type(exc).__name__)
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    _login_rate_limiter.reset_user("regular", ip, payload.username)
    log_security_event("login", actor_type="user", username=result["username"], outcome="success", client_ip=ip)
    return result


@app.get("/api/auth/me", tags=["Auth"])
async def auth_me(
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        token = extract_bearer_token(authorization)
        return await verify_regular_user_token(session, token)
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except (TokenValidationError, AccountBlockedError, NoPortalAccessError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@app.post("/api/auth/logout", tags=["Auth"])
async def auth_logout(
    request: Request,
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, str]:
    try:
        token = extract_bearer_token(authorization)
        user = await verify_regular_user_token(session, token)
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except (TokenValidationError, AccountBlockedError, NoPortalAccessError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await revoke_user_sessions(session, user["pid"])
    log_security_event("logout", actor_type="user", username=user["username"], outcome="success", client_ip=_client_ip(request))
    return {"status": "logged_out"}


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)

    @model_validator(mode="after")
    def passwords_must_differ(self):
        if self.current_password == self.new_password:
            raise ValueError("New password must differ from the current password")
        return self


@app.post("/api/auth/change-password", tags=["Auth"])
async def auth_change_password(
    payload: PasswordChangeIn,
    request: Request,
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    ip = _client_ip(request)
    try:
        token = extract_bearer_token(authorization)
        user = await verify_regular_user_token(session, token)
        result = await change_regular_user_password(
            session,
            user_pid=user["pid"],
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except AuthenticationFailedError as exc:
        log_security_event(
            "password_change",
            actor_type="user",
            username=None,
            outcome="failed",
            client_ip=ip,
            reason="invalid_credentials",
        )
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (TokenValidationError, AccountBlockedError, NoPortalAccessError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    log_security_event(
        "password_change",
        actor_type="user",
        username=result["username"],
        outcome="success",
        client_ip=ip,
    )
    return result


@app.post("/api/root-admin/login", tags=["Root Admin Auth"])
async def root_admin_login(
    payload: LoginIn,
    request: Request,
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    ip = _client_ip(request)
    try:
        _login_rate_limiter.check_allowed("root_admin", ip, payload.username)
        result = await authenticate_root_admin(session, payload.username, payload.password)
    except RateLimitExceededError as exc:
        log_security_event("login", actor_type="root_admin", username=payload.username, outcome="rate_limited", client_ip=ip, reason="rate_limit")
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except AuthenticationFailedError as exc:
        _login_rate_limiter.record_failure("root_admin", ip, payload.username)
        log_security_event("login", actor_type="root_admin", username=payload.username, outcome="failed", client_ip=ip, reason="invalid_credentials")
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except AccountBlockedError as exc:
        log_security_event("login", actor_type="root_admin", username=payload.username, outcome="denied", client_ip=ip, reason="account_blocked")
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    _login_rate_limiter.reset_user("root_admin", ip, payload.username)
    log_security_event("login", actor_type="root_admin", username=result["username"], outcome="success", client_ip=ip)
    return result


@app.get("/api/root-admin/me", tags=["Root Admin Auth"])
async def root_admin_me(
    root_admin: dict[str, Any] = Depends(require_root_admin_user),
) -> dict[str, Any]:
    return root_admin


@app.post("/api/root-admin/logout", tags=["Root Admin Auth"])
async def root_admin_logout(
    request: Request,
    root_admin: dict[str, Any] = Depends(require_root_admin_user),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, str]:
    await revoke_root_admin_sessions(session, root_admin["root_admin_id"])
    log_security_event("logout", actor_type="root_admin", username=root_admin["username"], outcome="success", client_ip=_client_ip(request))
    return {"status": "logged_out"}


@app.post("/api/root-admin/change-password", tags=["Root Admin Auth"])
async def root_admin_change_password(
    payload: PasswordChangeIn,
    request: Request,
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Allow password rotation even when must_change_password is set.

    Domain APIs under /api/root-admin/* block until this succeeds.
    """
    ip = _client_ip(request)
    try:
        token = extract_bearer_token(authorization)
        root_admin = await verify_root_admin_token(session, token)
        result = await change_root_admin_password(
            session,
            root_admin_id=root_admin["root_admin_id"],
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except AuthenticationFailedError as exc:
        log_security_event(
            "password_change",
            actor_type="root_admin",
            username=None,
            outcome="failed",
            client_ip=ip,
            reason="invalid_credentials",
        )
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (TokenValidationError, AccountBlockedError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    log_security_event(
        "password_change",
        actor_type="root_admin",
        username=result["username"],
        outcome="success",
        client_ip=ip,
    )
    return result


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
            # Require the partial unique (provider, provider_call_id) index from
            # the canonical legacy baseline (call_provider_call_id_key).
            if not any(
                index.unique and [column.name for column in index.columns]
                == ["provider", "provider_call_id"]
                for index in Call.__table__.indexes
            ):
                raise HTTPException(
                    status_code=503,
                    detail="Missing unique provider/provider_call_id index required "
                           "for idempotent webhook persistence. Apply the canonical "
                           "electoral_db baseline migration before accepting webhooks.",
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
async def health_check(request: Request):
    payload: dict[str, Any] = {
        "status": "ok",
        "gis_worker_mode": "embedded" if getattr(request.app.state, "gis_embedded_worker", False) else "external",
    }
    runtime = getattr(request.app.state, "database_runtime", None)
    if runtime is not None:
        payload["database_pool"] = runtime.pool_status()
    payload["job_queue"] = await redis_ping()
    return payload
