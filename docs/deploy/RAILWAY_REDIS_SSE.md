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

**Required head (commit `8e8d528` / `development`):** `legacy_20261215_05` (includes job outbox, catalog `is_active`, job infra revisions). Minimum for Redis mode: `legacy_20261215_03`+ (outbox tables).

### NEW_PRE_PROD (Neon, development Railway only)

- **Not** local `assert_verification_db_local` databases (`127.0.0.1:55434/*`) and **not** FINAL_PROD.
- Authorized NEW_PRE_PROD direct endpoint (migrations / `alembic current`): `ep-dry-hill-bixv1rls.c-5.ap-southeast-1.aws.neon.tech`, database `neondb` (`sslmode=require`). Use the **direct** host for Alembic; use Neon **pooler** host in Railway `DATABASE_URL` for app services.
- Remote writes (including `upgrade head`) require explicit operator approval phrase `I_AUTHORIZE_NEW_PRE_PROD_ONLY` via `electoral_db` guarded commands — see `packages/electoral_db/src/electoral_db/baseline.py`.

**Read-only revision check (no upgrade):**

```bash
export DATABASE_URL='postgresql://…@ep-dry-hill-bixv1rls…/neondb?sslmode=require'  # direct URL from Neon/Railway secrets
alembic -c packages/electoral_db/alembic.ini current
alembic -c packages/electoral_db/alembic.ini heads   # expect: legacy_20261215_05 (head)
```

**Migration sequence to target head** (apply only after explicit approval; order matters):

| Revision | Summary |
|----------|---------|
| `legacy_20261211_06` → `legacy_20261214_07` | AC-scoped Root Admin GIS integrity |
| `legacy_20261214_07` … `legacy_20261214_12` | GIS job orchestration, polling/village linkage, P2–P7 integrity |
| `legacy_20261214_12` → `legacy_20261215_01` | Polling Identity jobs/proposals |
| `legacy_20261215_01` → `legacy_20261215_02` | Polling Identity script repair kinds |
| `legacy_20261215_02` → `legacy_20261215_03` | Job dispatch outbox (**required before Redis**) |
| `legacy_20261215_03` → `legacy_20261215_04` | Geography catalog `is_active` |
| `legacy_20261215_04` → `legacy_20261215_05` | Polling/election catalog `is_active` |

> **Stop:** Request explicit human approval before running `alembic upgrade` on NEW_PRE_PROD. This release prep is read-only + documentation unless approval was given in the same change window.

## 3. Service variables

### Analytics backend

| Variable | Value |
|----------|--------|
| `DATABASE_URL` | NEW_PRE_PROD PostgreSQL (`sslmode=require`, pooled host for app) |
| `AUTH_JWT_SECRET` / `ROOT_ADMIN_JWT_SECRET` | ≥32 chars, distinct; set in Railway (or reference shared variables) — never commit |
| `FRONTEND_ORIGINS` | Railway frontend URL |
| `GIS_EMBEDDED_WORKER` | `false` |
| `JOB_INFRA_METRICS` | `0` (development; leave metrics route disabled) |
| `GIS_QUEUE_BACKEND` | `redis` (after migration + Redis live) |
| `REDIS_URL` | Private Redis URL |
| `JOB_REDIS_KEY_PREFIX` | e.g. `ei:preprod` |
| `JOB_OUTBOX_RELAY_OWNER` | `worker` |
| `GIS_CHANGE_AWARE_REUSE` | `0` (default until reuse fully validated) |
| `BULLMQ_GIS_QUEUE` / `BULLMQ_IDENTITY_QUEUE` | Optional; defaults `electoral-gis-integrity` / `electoral-polling-identity` |

Health check: `GET /health` → `job_queue.backend` = `redis`, `enabled` = `true`.

### GIS worker

Same `DATABASE_URL`, `GIS_QUEUE_BACKEND=redis`, `REDIS_URL`, `JOB_REDIS_KEY_PREFIX`, `JOB_OUTBOX_RELAY_OWNER=worker`, `GIS_CHANGE_AWARE_REUSE=0`.  
Service root: `workers/gis_worker` (`railway.toml` → `workers/gis_worker/Dockerfile`). Runtime: `PYTHONPATH=/app/backend:/app/workers/gis_worker`, start **`python -m gis_worker.main`** (no migrations at startup).  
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

1. Set `GIS_QUEUE_BACKEND=postgres` on **Analytics backend** and **GIS worker**; restart both (leave `REDIS_URL` unset or unused).
2. Keep `GIS_EMBEDDED_WORKER=false` on Railway (do not fold worker into API for rollback).
3. Keep `JOB_OUTBOX_RELAY_OWNER=worker` (Postgres mode ignores Redis relay; safe with worker process).
4. Set `VITE_JOB_SSE=0` and redeploy **frontend** (SSE endpoints unused in postgres mode).
5. Postgres `gis_jobs` / `polling_identity_jobs` remain source of truth; no Redis data loss affects durability.
6. Redis service can stay provisioned but unused; or remove after queues drain.

## 7. Release evidence

- `scripts/engineering/RELEASE_SMOKE_REPORT.md`
- `scripts/engineering/VERIFICATION_GATE_REPORT.md`
- `scripts/engineering/release_smoke.py` (targeted re-run locally)

## 8. Post-deploy verification (development)

After Railway deploy is authorized and live, complete [DEPLOY_DEV_VERIFY.md](./DEPLOY_DEV_VERIFY.md) and record job IDs there.