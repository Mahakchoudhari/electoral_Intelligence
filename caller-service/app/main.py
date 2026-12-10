import os
from contextlib import asynccontextmanager

from electoral_db import DatabaseSettings, create_runtime
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes import get_database_session, router as caller_router


@asynccontextmanager
async def lifespan(application: FastAPI):
    database_settings = DatabaseSettings.from_environment()
    if database_settings is None:
        raise RuntimeError("DATABASE_URL must be set for the caller service")
    runtime = create_runtime(database_settings)
    try:
        async with runtime.engine.connect():
            pass
    except BaseException:
        await runtime.dispose()
        raise
    application.state.database_runtime = runtime
    try:
        yield
    finally:
        await application.state.database_runtime.dispose()


app = FastAPI(
    title="Electoral Intelligence Caller Service",
    version="1.0.0",
    description="REST API for caller sign-in, call capture, and admin activity reports.",
    lifespan=lifespan,
)

raw_origins = os.getenv("CALLER_FRONTEND_ORIGINS", "").strip()
if raw_origins == "*":
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
else:
    origins = [
        origin.strip().rstrip("/")
        for origin in raw_origins.split(",")
        if origin.strip() and origin.strip() != "*"
    ] if raw_origins else ["http://127.0.0.1:5173", "http://localhost:5173"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
app.include_router(caller_router, dependencies=[Depends(get_database_session)])


@app.get("/", tags=["Health"])
@app.head("/", tags=["Health"])
@app.get("/health", tags=["Health"])
@app.head("/health", tags=["Health"])
async def health():
    return {"status": "ok", "service": "caller-service"}
