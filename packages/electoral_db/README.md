# Shared database package

`electoral-db` is the single database package for the independently deployed
Analytics Backend and Caller Service. It contains the SQLAlchemy 2.x models,
GeoAlchemy2 mappings and one Alembic migration history. Each service owns its
own engine and connection pools; models are not duplicated in either service.

## Service installation

- Analytics Backend: `cd backend && uv sync`. Its local package dependency is
  declared in `backend/pyproject.toml` and locked in `backend/uv.lock`.
- Caller Service from a repository-root build:
  `cd caller-service && python -m pip install --no-cache-dir -r requirements.txt`.

Both installations require the full repository checkout so the sibling package
is available. Neither application dependency manifest installs Alembic.

## Runtime connection contract

`DatabaseSettings.from_environment()` reads `DATABASE_URL`, `DB_POOL_MIN_SIZE`,
`DB_POOL_MAX_SIZE`, `DB_STATEMENT_CACHE_SIZE` and `DB_CONNECT_TIMEOUT`. It
returns `None` when `DATABASE_URL` is absent. The default pool range remains
1–3 connections per process and legacy asyncpg statement caching remains off.

`create_runtime(settings)` creates one lazy `AsyncEngine` and
`async_sessionmaker[AsyncSession]` per process. Use one session per request or
task, `runtime.transaction()` for an explicit write unit, and
`runtime.read_only_session()` for read-only transactions. `runtime.session()`
does not commit implicitly and rolls back on exceptions. Dispose the engine at
shutdown. Never share an `AsyncSession` across concurrent tasks. The backend's
legacy asyncpg access can coexist during transition; account for its pool in
connection limits.

PostgreSQL URLs are parsed before either pool is created. SQLAlchemy URLs with
`+asyncpg` are normalized for the legacy asyncpg driver, and libpq `sslmode` is
mapped for the SQLAlchemy asyncpg engine. Pooled providers such as PgBouncer,
Supabase and Neon must validate prepared-statement behavior and pool mode before
deployment.

## ORM metadata and migration history

`electoral_db.models.Base.metadata` contains 24 managed application tables,
excluding the legacy `public.locality_schema_migrations` ledger and all
PostGIS/system-owned objects. Geometry columns disable GeoAlchemy2's automatic
spatial index creation; the audited spatial indexes are explicit to avoid
duplicate indexes. Metadata is based on the Phase 1 catalog snapshot and must
remain aligned with the database through reviewed, forward-only migrations.
The managed tables use PostgreSQL's default schema convention; configure each
database role so `current_schema()` resolves to `public`. The local target was
verified to meet this condition. Update `MANAGED_TABLE_NAMES` with every new
application table and keep the migration filters aligned.

Install migration tooling from the repository root:

```sh
python -m pip install './packages/electoral_db[migrations]'
```

The only migration history is `packages/electoral_db/migrations/versions/`.
`DATABASE_URL` supplies the connection; `alembic.ini` contains no URL or
credentials. Revision `20261208_01` is the existing-schema adoption root;
`20261208_02` is its bootstrap child. Fresh databases run the full schema
snapshot, while an already provisioned schema must pass metadata parity and the
child then records the revision without application DDL. Both paths share one
linear history and one head.

For local development, install the isolated migration extra, set
`DATABASE_URL` to a disposable PostgreSQL/PostGIS database, then run:

```sh
python -m pip install './packages/electoral_db[migrations]'
alembic -c packages/electoral_db/alembic.ini heads
electoral-db-check-schema  # existing schema preflight; read-only
alembic -c packages/electoral_db/alembic.ini upgrade head
electoral-db-check-schema
alembic -c packages/electoral_db/alembic.ini check
```

Create revisions only in the shared history. Review generated SQL and spatial
objects, test on an empty PostGIS database and a schema-only adoption clone, and
keep both service releases compatible through expand, migrate and contract.
`alembic stamp` is not an adoption shortcut. A controlled adoption uses a
verified backup, a direct migration connection, schema preflight, then
`alembic upgrade head` so both revisions are registered and the bootstrap child
verifies parity without recreating existing objects. See
`docs/database/PHASE_08_GOVERNANCE.md` for permissions, CI, provider limits and
the exact adoption procedure.

Only the centralized `.github/workflows/electoral-db-migrate.yml` pipeline
applies hosted revisions. Pull requests validate the history against a fresh
disposable PostGIS service. Neither application executes migrations or schema
DDL at startup. The legacy `public.locality_schema_migrations` ledger and
PostGIS extension objects remain provider-managed.

## Render deployment boundary

Both services use repository-root native Python builds with service-specific
commands and filters that include `packages/electoral_db/**`. The application
services remain independently deployable. The migration workflow is separate
and manual; it is not part of either app build or startup.
