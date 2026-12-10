# Caller Service

Standalone FastAPI microservice for the Caller portal in the unified React
app. It connects to the existing PostgreSQL database and writes each call to
`public."call"`, which the existing Electoral Intelligence dashboard reads.

## Run locally

```bash
cd caller-service
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
set -a && source .env && set +a
uvicorn app.main:app --reload --port 8001
```

The requirements file installs the sibling `packages/electoral_db` package,
so keep the full repository checkout available. The service starts its own SQLAlchemy async engine/session factory. ORM/Core
queries use the request-scoped session, and PostgreSQL report SQL executes on
that same SQLAlchemy-managed connection. asyncpg remains the engine driver. The local
schema audit found the three standalone SQL scripts structurally applied to
`electoral_intelligence`; do not rerun them against that database as part of
this package installation.

## Production Deployment (Railway)

See [RAILWAY_DEPLOYMENT.md](../RAILWAY_DEPLOYMENT.md) and `caller-service/railway.toml` / `caller-service/Dockerfile`.

- **Repository Root Directory**: `/` (so `packages/electoral_db` is in build context)
- **Config File Path**: `caller-service/railway.toml`
- **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8001}`
- **Environment Variables**:
  - `DATABASE_URL`: PostgreSQL connection string (`NEW_PRE_PROD` for development branch)
  - `AUTH_JWT_SECRET`: Shared JWT secret matching Analytics Backend
  - `CALLER_FRONTEND_ORIGINS`: Comma-separated frontend origins (e.g. `https://your-frontend.up.railway.app`)
  - `DB_POOL_MIN_SIZE=2`, `DB_POOL_MAX_SIZE=8`, `DB_STATEMENT_CACHE_SIZE=0`, `DB_CONNECT_TIMEOUT=30`, `DB_POOL_TIMEOUT=10`, `DB_POOL_RECYCLE=280`

Callers sign in with centralized JWTs validated against `call_centre_user` and
`user_role_assignments` (`auth_roles`). Accounts are provisioned and managed via
Root Admin or database migrations; passwords use PBKDF2-HMAC-SHA256 with
per-user salts. Configure `CALLER_FRONTEND_ORIGINS` for the deployed React app.
The service exposes `/api/caller/signup`, `/login`, `/districts`,
`/assemblies`, `/villages`, `/sampark-sutras`, `/calls`, and the admin-only
`/admin/activity` endpoint under the `/api/caller` prefix.

Admins can also upload the caller software's daily CSV from **Verify Caller CSV**.
The report must include `Date Time`, `CallerID`, `Call Type`, and `CallStatus`.
The verifier checks database calls marked `NOT RECEIVE` or `CALL BACK`, matching
the normalized last ten phone digits and nearest timestamp within 30 minutes.
`NOT RECEIVE` is consistent with `Not Connected`; `CALL BACK` is consistent
with `Answered`. The page lists only conflicting outcomes and calls with no
matching dialer attempt, with a button to download the complete exception CSV.
Verification is read-only; it does not modify call records. Admins can click a
Sampark Sutra name to open the full contact profile and call history.

## Database

Set `DATABASE_URL` to the same database used by the existing dashboard. The
database must have the current `public."call"` columns used by its existing
webhook integration (`provider`, `provider_call_id`, and the area/report
columns). The migration adds `call_centre_user.role` and
`public."call".caller_pid`, with an index for daily activity queries. New calls
store the authenticated caller's `pid`; pre-existing rows remain unassigned.
The service uses the current `districts`, `ac`, `villages`, and
`sampark_sutra` tables and validates that the selected contact belongs to the
submitted village and assembly before saving.

## Admin access

Sign up for a normal caller account in the app, then promote the designated
account using a database administrator connection:

```sql
UPDATE public.call_centre_user
SET role = 'admin'
WHERE username = 'your-admin-username';
```

Sign out and use **Admin sign in**. The admin console groups logged calls by
caller and India-local day, shows call and issue totals, filters by date range
or caller, and refreshes automatically every 30 seconds. Admin requests
re-check the account's current database role.

## Seed Sampark Sutra rosters

From the repository root, preview then import roster files (.csv, .xlsx) from `sampark_sutra/`:

```bash
python seed_sampark_sutra.py --dry-run
python seed_sampark_sutra.py
```

The script reads `DATABASE_URL` from the process environment, `backend/.env`, or
`caller-service/.env`. By default, it scans `sampark_sutra/` for all roster files.
Entries without a usable phone number or without a village name are dropped.
Locality names are matched within their AC; unmatched village/ward labels are
created in `villages` so callers can select them. Use `--input-dir PATH
--recursive` for rosters stored under another folder, `--files FILE.csv` to
select specific files, and `--ac-map map.json` to map unrecognized assembly
labels to database `ac_no` values.

