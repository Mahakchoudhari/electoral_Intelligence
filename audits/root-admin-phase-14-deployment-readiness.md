# Root Admin — Phase 14 Deployment Readiness

**Date:** 2026-12-11  
**Branch under verification:** `mayank` (not merged to `development`; not deployed)  
**Target Railway env (when operator deploys):** development services → `NEW_PRE_PROD`  
**Future production:** `main` → separate Railway prod → `FINAL_PROD`  
**Auto-deploy / auto-migrate:** **Not executed**

## Topology checklist

| Item | Status | Evidence |
|------|--------|----------|
| Three Railway services (Frontend, Analytics Backend, Caller) | READY | `frontend/railway.toml`, `backend/railway.toml`, `caller-service/railway.toml` |
| Root Directory `/` for monorepo COPY | READY | Documented in `RAILWAY_DEPLOYMENT.md`; Dockerfiles `COPY packages/electoral_db` |
| Service-specific Dockerfiles | READY | `frontend/Dockerfile`, `backend/Dockerfile`, `caller-service/Dockerfile` |
| Dynamic `PORT` | READY | Backend/Caller `${PORT:-8000/8001}`; Frontend nginx `PORT` + envsubst |
| Health endpoints | READY | `/health` on all three; Analytics exposes `database_pool` |
| Shared `electoral_db` install | READY | Backend `pip install /app/packages/electoral_db`; Caller via `requirements.txt` |
| No Alembic at startup | READY | Dockerfile comments + `lifespan` only connects/disposes runtime |
| CORS via env | READY | `FRONTEND_ORIGINS` / `CALLER_FRONTEND_ORIGINS` |
| Frontend API URLs at build time | READY | `VITE_API_URL`, `VITE_GRAPHQL_API`, `VITE_CALLER_API_URL` |
| Root Admin JWT distinct secret | READY | `ROOT_ADMIN_JWT_SECRET` in `backend/.env.example` + deploy guide |
| Pool bounds for Neon | READY | `DB_POOL_*` + statement cache `0` documented |
| Secrets not in repo | READY | `.dockerignore` excludes `.env`; guide forbids committing secrets |
| Production frontend build | READY | Phase 13 `npm run build` PASS |

## Startup behavior

Analytics Backend `lifespan`:

1. `DatabaseSettings.from_environment()`
2. `create_runtime` + connect probe
3. Store runtime on `app.state`
4. On shutdown: `dispose()`

No `alembic upgrade`, no `create_all`, no refresh orchestrator invocation.

## Deployment instructions (exact)

Follow `RAILWAY_DEPLOYMENT.md` sections 1–6. Summary:

1. Merge reviewed Root Admin commits from `mayank` → `development` (operator/PR step — **not done in Phase 14**).
2. Ensure `NEW_PRE_PROD` schema revision matches code via guarded Alembic checkout (not container start).
3. Deploy Analytics + Caller → verify `/health`.
4. Configure Frontend `VITE_*` → rebuild Frontend.
5. Sync CORS origins → verify portal + Root Admin sign-in.
6. Run Root Admin hosted verification table (section 5 of deploy guide).

## Hosted verification requirements

Must pass after first NEW_PRE_PROD deploy of this work:

- Unauthenticated Root Admin APIs → `401`
- Authenticated dashboard + 16-module list endpoints → `200`
- GIS writes / import apply-commit-refresh → `501`
- `/health.database_pool.checked_out` returns to `0` after idle
- No secrets visible in Settings UI or API

## Explicit non-actions (Phase 14)

| Action | Done? |
|--------|-------|
| Automatic Railway deploy | **No** |
| Alembic against NEW_PRE_PROD / FINAL_PROD | **No** |
| Push to remote | **No** |
| Merge into `development` | **No** (branch isolation per operator request) |
| Touch FINAL_PROD / live Supabase | **No** |

## Residual risks before merge/deploy

1. Re-run `electoral_db` Alembic/package tests after fixing backend venv `pip`/`alembic` install gap (Phase 13 NOT EXECUTED).
2. Optional browser smoke for Root Admin UI before production cutover.
3. Confirm parties/candidates seed expectations on NEW_PRE_PROD (tables may be empty; APIs must still list).
