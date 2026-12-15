# Railway deployment — Redis, BullMQ, and SSE (development → NEW_PRE_PROD)

Monorepo on branch **`development`**. Three public services plus **GIS worker** and **Redis** (see also [RAILWAY_DEPLOYMENT.md](../../RAILWAY_DEPLOYMENT.md) for base topology).

## 1. Add Redis (Railway)

1. In the same Railway project as Analytics + GIS worker: **New → Database → Redis** (or Redis template).
2. **Memory:** 256–512 MB sufficient for development queues/pub-sub; persistence optional for dev (queue state is authoritative in Postgres).
3. Copy the **private** `REDIS_URL` (with password). Do not expose Redis publicly.
4. Set `JOB_REDIS_KEY_PREFIX` per environment (e.g. `ei:preprod`) on **both** Analytics backend and GIS worker.

## 2. Migrations (before `GIS_QUEUE_BACKEND=redis`)

Run from a trusted checkout (not app startup):

```bash
# Direct Neon/pre-prod only after explicit approval — for development use NEW_PRE_PROD with your process.
# Local smoke reference: guarded electoral_db.baseline on 127.0.0.1:55434/legacy_gis_integrity

alembic -c packages/electoral_db/alembic.ini upgrade head
```

**Required head (current repo):** `legacy_20261215_05` (includes job outbox, catalog `is_active`, job infra revisions). Minimum for Redis mode: `legacy_20261215_03`+ (outbox tables).

## 3. Service variables

### Analytics backend

| Variable | Value |
|----------|--------|
| `DATABASE_URL` | NEW_PRE_PROD PostgreSQL (`sslmode=require`, pooled host for app) |
| `AUTH_JWT_SECRET` / `ROOT_ADMIN_JWT_SECRET` | ≥32 chars, distinct |
| `FRONTEND_ORIGINS` | Railway frontend URL |
| `GIS_EMBEDDED_WORKER` | `false` |
| `GIS_QUEUE_BACKEND` | `redis` (after migration + Redis live) |
| `REDIS_URL` | Private Redis URL |
| `JOB_REDIS_KEY_PREFIX` | e.g. `ei:preprod` |
| `JOB_OUTBOX_RELAY_OWNER` | `worker` |
| `GIS_CHANGE_AWARE_REUSE` | `0` (default until reuse fully validated) |
| `BULLMQ_GIS_QUEUE` / `BULLMQ_IDENTITY_QUEUE` | Optional; defaults `electoral-gis-integrity` / `electoral-polling-identity` |

Health check: `GET /health` → `job_queue.backend` = `redis`, `enabled` = `true`.

### GIS worker

Same `DATABASE_URL`, `GIS_QUEUE_BACKEND=redis`, `REDIS_URL`, `JOB_REDIS_KEY_PREFIX`, `JOB_OUTBOX_RELAY_OWNER=worker`, `GIS_CHANGE_AWARE_REUSE=0`.  
No public port. Health: `python -m gis_worker.main --healthcheck` (heartbeats table).

### Frontend (build-time)

| Variable | Value |
|----------|--------|
| `VITE_API_URL` | Public Analytics URL |
| `VITE_JOB_SSE` | `1` |
| `VITE_CALLER_API_URL` | Public Caller URL |

Rebuild frontend when backend URL or SSE flag changes.

## 4. Private networking

- Analytics ↔ Redis ↔ GIS worker on Railway private network only.
- Frontend talks to Analytics via public HTTPS (SSE: `GET /api/root-admin/job-stream`).

## 5. Deployment order

1. Apply Alembic **head** on NEW_PRE_PROD (approved process).
2. Deploy **Redis**; verify internal connectivity.
3. Deploy **GIS worker** with `GIS_QUEUE_BACKEND=redis`.
4. Deploy **Analytics backend** with matching Redis settings; confirm `/health`.
5. Rebuild/deploy **Frontend** with `VITE_JOB_SSE=1` and `VITE_API_URL`.
6. Smoke: submit AC GIS audit + Identity job in Root Admin; confirm completion and open SSE (browser Network → `job-stream` **200**).

## 6. Rollback

1. Set `GIS_QUEUE_BACKEND=postgres` on Analytics + worker; restart both (leave `REDIS_URL` unset or unused).
2. Set `VITE_JOB_SSE=0` and redeploy frontend.
3. Postgres `gis_jobs` / `polling_identity_jobs` remain source of truth; no Redis data loss affects durability.

## 7. Release evidence

- `scripts/engineering/RELEASE_SMOKE_REPORT.md`
- `scripts/engineering/VERIFICATION_GATE_REPORT.md`
- `scripts/engineering/release_smoke.py` (targeted re-run locally)