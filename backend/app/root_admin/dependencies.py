"""Shared Root Admin FastAPI dependencies."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from electoral_db.auth import (
    AccountBlockedError,
    AuthConfigurationError,
    PasswordChangeRequiredError,
    TokenValidationError,
    assert_password_change_not_required,
    extract_bearer_token,
    verify_root_admin_token,
)


async def get_database_session(request: Request) -> AsyncIterator[AsyncSession]:
    runtime = getattr(request.app.state, "database_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")
    async with runtime.session() as session:
        yield session


async def require_root_admin(
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Authenticate with a short-lived session that closes before the route runs.

    Handlers open their own ``get_database_session`` checkout for domain work so
    auth does not hold a pool connection for the full request lifetime (same
    pattern as GraphQL ``require_analytics_user``).
    """
    runtime = getattr(request.app.state, "database_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")
    try:
        token = extract_bearer_token(authorization)
        async with runtime.session() as session:
            identity = await verify_root_admin_token(session, token)
            assert_password_change_not_required(identity)
            return identity
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Authentication service misconfigured") from exc
    except PasswordChangeRequiredError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (TokenValidationError, AccountBlockedError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
