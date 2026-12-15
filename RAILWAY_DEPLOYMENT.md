# Railway Deployment Guide (Development Branch -> NEW_PRE_PROD)

This repository deploys **three independent Railway services** from a single monorepo on the `development` branch, with both backend services connecting to `NEW_PRE_PROD`.

> **Important:** Do **not** store real `DATABASE_URL`, JWT secrets, webhook secrets, or LLM API keys in repository files. Configure them solely in Railway Service Variables.

---

## 1. Service Topology & Railway Settings

Set **Root Directory = `/`** (repository root) for **all three services** so Docker builds can access `packages/electoral_db` and tracked GeoJSON files (`INDIA/INDIA_STATES.geojson`). Set each service's **Config File Path** and **Branch** (`development`) as follows:

| Service | Branch | Root Directory | Config File Path | Dockerfile | Healthcheck |
|---|---|---|---|---|---|
| **Frontend** | `development` | `/` | `frontend/railway.toml` | `frontend/Dockerfile` | `/health` |
| **Analytics Backend** | `development` | `/` | `backend/railway.toml` | `backend/Dockerfile` | `/health` |
| **Caller Service** | `development` | `/` | `caller-service/railway.toml` | `caller-service/Dockerfile` | `/health` |
| **GIS Worker Service** | `development` | `/` | `workers/gis_worker/railway.toml` | `workers/gis_worker/Dockerfile` | Private (`python -m gis_worker.main --healthcheck`) |

---

## 2. Build & Start Commands

- **Frontend (`frontend/Dockerfile`)**
  - Build: `npm ci` + `npm run build` (embeds `VITE_API_URL`, `VITE_GRAPHQL_API`, `VITE_CALLER_API_URL` at build time)
  - Start: `nginx -g "daemon off;"` using `frontend/nginx.conf.template` listening on dynamic `${PORT:-8080}`, with SPA fallback (`/* -> /index.html`) and `/health` returning `200 ok`.
- **Analytics Backend (`backend/Dockerfile`)**
  - Build: installs `packages/electoral_db` and FastAPI/Strawberry/Uvicorn dependencies (`GIS_EMBEDDED_WORKER=false`).
  - Start: `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}`
  - Health: `GET /health`
- **Dedicated GIS Worker Service (`workers/gis_worker/Dockerfile`)**
  - Build: installs `packages/electoral_db`, shared `backend/app/root_admin/services/gis_integrity`, and `workers/gis_worker` (2 vCPU / 2 GB RAM initial recommendation; no public endpoint).
  - Start: `python -m gis_worker.main`
  - Health: DB heartbeats (`public.gis_worker_heartbeats`), checked via `python -m gis_worker.main --healthcheck`. See [RAILWAY_GIS_WORKER_RUNBOOK.md](file:///home/mayank/Projects/electoral-intelligence-final/RAILWAY_GIS_WORKER_RUNBOOK.md).
- **Caller Service (`caller-service/Dockerfile`)**
  - Build: installs `caller-service/requirements.txt` (including sibling `../packages/electoral_db`).
  - Start: `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8001}`
  - Health: `GET /health` and `HEAD /health`

Neither backend runs Alembic or schema DDL during startup. Schema migrations are executed separately from a full repository checkout via guarded Alembic tooling (`packages/electoral_db/alembic.ini`, `packages/electoral_db/migrations/`).

---

## 3. Environment Variables per Service

### A. Analytics Backend (`backend`)

| Variable | Required | Value / Notes |
|---|---|---|
| `DATABASE_URL` | Yes | `NEW_PRE_PROD` PostgreSQL URL with `sslmode=require`. Prefer Neon **pooled** (`-pooler`) host for app traffic; keep direct URL for migrations only |
| `AUTH_JWT_SECRET` | Yes | Random secret >= 32 chars (**must match** Caller Service `AUTH_JWT_SECRET`) |
| `ROOT_ADMIN_JWT_SECRET` | Yes | Distinct random secret >= 32 chars (**must differ** from `AUTH_JWT_SECRET`) |
| `CALL_WEBHOOK_SECRET` | Yes | Random bearer secret for `POST /webhooks/calls` |
| `FRONTEND_ORIGINS` | Yes | Comma-separated Railway Frontend URL (e.g., `https://<frontend-service>.up.railway.app`) |
| `DB_POOL_MIN_SIZE` | Recommended | `2` |
| `DB_POOL_MAX_SIZE` | Recommended | `8` (bounded ceiling; do **not** set unlimited overflow) |
| `DB_STATEMENT_CACHE_SIZE` | Recommended | `0` (required for PgBouncer / Neon pooler compatibility) |
| `DB_CONNECT_TIMEOUT` | Recommended | `30` (Neon cold starts; asyncpg connect timeout only) |
| `DB_POOL_TIMEOUT` | Recommended | `10` (fail fast on pool exhaustion instead of masking it) |
| `DB_POOL_RECYCLE` | Recommended | `280` (refresh connections before typical Neon idle cutoffs) |
| `GIS_STATES_FILE` | Default set | `/app/INDIA/INDIA_STATES.geojson` (set in `backend/Dockerfile`) |
| `GEMINI_API_KEY` / `OPENAI_API_KEY` | Optional | Optional external LLM key for AI agent conversational mode |
| `GIS_QUEUE_BACKEND` | Default `postgres` | Set `redis` after `legacy_20261215_03` + Redis is live (private `REDIS_URL`) |
| `REDIS_URL` | When `GIS_QUEUE_BACKEND=redis` | Redis 6.2+ with auth; use Railway private networking |
| `JOB_REDIS_KEY_PREFIX` | Recommended | Per-environment prefix e.g. `ei:preprod` |
| `BULLMQ_GIS_QUEUE` / `BULLMQ_IDENTITY_QUEUE` | Optional | Defaults `electoral-gis-integrity` / `electoral-polling-identity` |
| `JOB_OUTBOX_RELAY_OWNER` | Default `worker` | `worker` on GIS worker only; `api` if embedded worker; avoid `both` in prod |
| `JOB_INFRA_METRICS` | Local benchmark only | Set `1` to expose `/api/root-admin/job-stream/metrics` |
| `JOB_POSTGRES_CLAIM_IDLE_MAX_SECONDS` | Default `30` | Caps adaptive idle claim backoff (postgres backend) |

**Connection budget (Analytics + Caller on one Neon database):**  
`2 services × DB_POOL_MAX_SIZE(8) = 16` peak client connections per replica. Stay well under the Neon plan limit; raise max only after measuring `/health.database_pool` under load.

### B. Caller Service (`caller-service`)

| Variable | Required | Value / Notes |
|---|---|---|
| `DATABASE_URL` | Yes | Same `NEW_PRE_PROD` database as Analytics Backend (`sslmode=require`; prefer pooled host) |
| `AUTH_JWT_SECRET` | Yes | **Must match** Analytics Backend `AUTH_JWT_SECRET` |
| `CALLER_FRONTEND_ORIGINS` | Yes | Comma-separated Railway Frontend URL (e.g., `https://<frontend-service>.up.railway.app`) |
| `DB_POOL_MIN_SIZE` | Recommended | `2` |
| `DB_POOL_MAX_SIZE` | Recommended | `8` |
| `DB_STATEMENT_CACHE_SIZE` | Recommended | `0` |
| `DB_CONNECT_TIMEOUT` | Recommended | `30` |
| `DB_POOL_TIMEOUT` | Recommended | `10` |
| `DB_POOL_RECYCLE` | Recommended | `280` |

### C. Frontend (`frontend` — Build-Time Variables)

| Variable | Required | Value / Notes |
|---|---|---|
| `VITE_API_URL` | Yes | Public Railway URL of Analytics Backend (e.g., `https://<analytics-service>.up.railway.app`) |
| `VITE_GRAPHQL_API` | Optional | Defaults to `${VITE_API_URL}/graphql` |
| `VITE_CALLER_API_URL` | Yes | Public Railway URL of Caller Service (e.g., `https://<caller-service>.up.railway.app`) |

> Because Vite embeds `VITE_*` variables at build time, trigger a Frontend rebuild whenever backend service URLs change.

---

## 4. Deployment Order

1. Merge approved Root Admin work into `development` only after review (work may land first on feature branches such as `mayank`). Do **not** point Railway at unreviewed personal branches for NEW_PRE_PROD.
2. Confirm `NEW_PRE_PROD` Alembic head matches code (`legacy_20261215_05` on current `development`; Redis/SSE: see [docs/deploy/RAILWAY_REDIS_SSE.md](docs/deploy/RAILWAY_REDIS_SSE.md)). Run guarded Alembic from a full checkout — **never** from service startup; **request explicit approval before any `upgrade` on NEW_PRE_PROD**.
3. Deploy **Analytics Backend** and **Caller Service** from the `development` branch pointing to `NEW_PRE_PROD`.
4. Verify `/health` returns `200` on both backend services and inspect `database_pool` keys (`pool_size`, `checked_out`, etc.).
5. Set `VITE_API_URL`, `VITE_GRAPHQL_API`, and `VITE_CALLER_API_URL` on **Frontend** using the generated Railway backend URLs, then build/deploy **Frontend**.
6. Update `FRONTEND_ORIGINS` (Analytics Backend) and `CALLER_FRONTEND_ORIGINS` (Caller Service) with the deployed **Frontend** origin URL (no trailing slash).
7. Verify `/health` on Frontend and sign-in across portals (Admin, Caller, Root Admin).

## 5. Root Admin Hosted Verification (post-deploy)

Do **not** auto-deploy from this document. After a deliberate Railway deploy to NEW_PRE_PROD:

| Step | Expectation |
|------|-------------|
| `GET /health` (Analytics) | `200`; `database_pool.checked_out` returns to `0` after idle |
| Root Admin login | Uses `ROOT_ADMIN_JWT_SECRET`; distinct from portal JWT |
| `/api/root-admin/dashboard/summary` | Authenticated `200`; unauthenticated `401` |
| Geography / polling / elections lists | Paginated live data from NEW_PRE_PROD |
| GIS boundary write | `501` (read-only) |
| Import commit / apply / refresh / geojson-import | `501` — never exposes `scripts/database/refresh_database.py` |
| Settings | Capabilities only; no secrets or demo latency prefs |
| Audit log | Mutations that succeed write `root_admin_audit_logs` |

## 6. Analytics Overview troubleshooting (development)

| Symptom | Likely cause | Fix |
|---------|----------------|-----|
| KPI cards stuck on `…`, chip shows `0 Constituencies` | Combined GraphQL query waiting on slow resolvers (`callingStats` feeds, `districts` enrichment), not missing `VITE_*` | Redeploy **Analytics Backend** + **Frontend** from `development` after the landing-dashboard split; confirm browser Network shows `InitialLandingSummary` returning 200 |
| Config error screen on load | `VITE_API_URL` / `VITE_CALLER_API_URL` absent at **Docker build** | Set Railway Frontend variables, then **rebuild** (not just restart) |
| GraphQL `401` / redirect to login | Expired portal JWT | Sign in again at `/login` |
| GraphQL `403` | User lacks `analytics` + `admin` portal role | Fix user portals in Root Admin |
| CORS blocked in browser console | `FRONTEND_ORIGINS` missing deployed frontend origin | Set `FRONTEND_ORIGINS=https://<your-frontend>.up.railway.app` on Analytics Backend (no trailing slash), redeploy backend |

Verified public endpoints (replace hostnames with your Railway URLs):

```bash
curl -fsS "https://<frontend>/health"
curl -fsS "https://<analytics-backend>/health"
curl -sS -o /dev/null -w "%{http_code}\n" -X POST "https://<analytics-backend>/graphql" \
  -H "Origin: https://<frontend>" -H "Content-Type: application/json" \
  --data '{"query":"{ __typename }"}'   # expect 401 without Bearer token
```

## 7. Polling Identity proposal deduplication (`legacy_20261215_06`)

Run **before** deploying backend/frontend that include idempotent proposal generation (December 2026 dedup release).

1. From a full repo checkout with `NEW_PRE_PROD` access, use the guarded baseline API (`packages/electoral_db/src/electoral_db/baseline.py`) to upgrade to head **`legacy_20261215_06`** on the target database only after explicit authorization (not from app containers).
2. Migration adds `correction_identity`, `superseded_by`, status `superseded`, backfills legacy identities, supersede-verified duplicate active rows, then creates partial unique index on active proposals.
3. Deploy **Analytics Backend**, **GIS Worker** (polling identity apply jobs), and **Frontend** from `development`.
4. In Root Admin → Polling Identity: confirm **Job** filter defaults to latest scan, **eligible** counts match scoped drafts (not raw table total), **Approve scoped** vs **Apply scoped** stay separate, and encoding filter narrows scope summary when not `all`.
5. Keep `GIS_CHANGE_AWARE_REUSE=0`. No Redis/BullMQ changes required for this release.

Rollback: downgrade `legacy_20261215_06` only on authorized disposable clones; downgrade maps `superseded` rows to `rejected` and drops identity columns (production rollback needs an explicit ops window).

## 8. Explicit Non-Actions

- No automatic Alembic / schema DDL on container start.
- No deploy to FINAL_PROD from this guide.
- No `git push --force` / no unapproved schema changes.
- Do not store real `DATABASE_URL` or JWT secrets in the repository.
