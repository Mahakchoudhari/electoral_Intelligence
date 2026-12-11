# Shared database package

`electoral-db` contains the canonical legacy-baseline SQLAlchemy application models,
shared async engine/session lifecycle, centralized auth/RBAC helpers, and one
consolidated Alembic migration history for independently deployed Analytics
Backend and Caller Service.

## Installation and configuration

- Analytics Backend: `cd backend && uv sync --locked --reinstall-package electoral-db`.
- Caller Service: install `caller-service/requirements.txt` from the repository
  checkout with the sibling `packages/electoral_db` package available.
- Both services require their own `DATABASE_URL` environment variable; locally
  load the corresponding service `.env` explicitly (for example
  `uvicorn app.main:app --env-file .env`). There is no package-level `.env`.
  Secrets are never stored in `packages/electoral_db/alembic.ini`.

`DatabaseSettings.from_environment()` preserves bounded per-service pools,
asyncpg, and prepared statement cache settings. Tunables:

| Variable | Default | Role |
|---|---|---|
| `DB_POOL_MIN_SIZE` | `1` | SQLAlchemy `pool_size` |
| `DB_POOL_MAX_SIZE` | `3` | `pool_size + max_overflow` ceiling (never unlimited) |
| `DB_POOL_TIMEOUT` | falls back to connect timeout | Queue wait before `TimeoutError` |
| `DB_CONNECT_TIMEOUT` | `10` | asyncpg connect timeout |
| `DB_POOL_RECYCLE` | `280` | Recycle connections before idle disconnects |
| `DB_STATEMENT_CACHE_SIZE` | `0` | Required for Neon/PgBouncer pooled URLs |

`session.py` owns the runtime; `connection.py` preserves the previous public
imports. Neither service runs schema DDL or migrations at startup.

## Active models

`application_models.py` (re-exported via `models/__init__.py`) owns the active
26-table `Base` registry:

- **19 legacy baseline tables** (`legacy_catalog.py` / `legacy_models.py`):
  `ac`, `districts`, `villages`, `polling_stations`, `elections`, `election_booths`,
  `booth_results`, `call`, `sampark_sutra`, `sampark_sutra_audit_log`,
  `call_centre_user`, `parties`, `candidates`, `election_candidates`,
  `import_batches`, `staging_election_csv`, `village_boundaries`,
  `village_boundary_village_links`, `village_boundary_csv_match_review`.
- **4 centralized auth/RBAC/Root Admin tables** (`auth_catalog.py`):
  `auth_roles`, `user_role_assignments`, `root_admins`, `root_admin_audit_logs`,
  plus the 10 additive lifecycle columns on `call_centre_user`.

- **3 operational tables** (`admin_ops_catalog.py`): `village_boundary_versions`,
  `booth_result_corrections`, `data_quality_resolutions`.

Village is the sole geographic entity below AC; `village_id` is canonical.
Revision `legacy_20261211_06` removes only the empty `urban_wards` table with
transactional locking, dependency guards and a reversible downgrade. Historical
migrations remain unchanged.

All domain modules under `models/` (`auth`, `caller`, `elections`, `geography`,
`imports`, `polling`) re-export from `application_models.py` on one shared `Base`.

## Consolidated migration architecture

Install migration tools with `python -m pip install './packages/electoral_db[migrations]'`.

- **Single Alembic config**: `packages/electoral_db/alembic.ini`
- **Single script directory**: `packages/electoral_db/migrations`
- **Baseline revision**: `legacy_20261210_01` (reconstructs from frozen `migrations/baseline.sql`)
- **Current head**: `legacy_20261211_06`
- **Lineage**: `legacy_20261210_01 -> legacy_20261210_02 -> legacy_20261210_03 -> legacy_20261210_04 -> legacy_20261210_05 -> legacy_20261211_06`

`migrations/env.py` requires an explicit guarded connection and operation via
`electoral_db.baseline` (or `scripts/database/refresh_database.py`).
Blind CLI `upgrade` / `stamp` without guarded target validation is rejected.
`migrations/manifest.json` pins SHA-256 digests for `migrations/baseline.sql`,
`migrations/versions/legacy_20261210_01.py`, and
`src/electoral_db/schema_signature.json`.

Run migrations and production refreshes from a full repository checkout so
`packages/electoral_db/alembic.ini` and `packages/electoral_db/migrations/` are
available.
