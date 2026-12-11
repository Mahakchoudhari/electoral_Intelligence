# Electoral Intelligence

## Database quick start

From the repository root, create a virtual environment with Python 3.11 or newer
and install the migration dependencies:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install './packages/electoral_db[migrations]'
make db-help
```

Make reads `DATABASE_URL` from `backend/.env` by default. An explicit
`DATABASE_URL` in your shell or Make invocation takes precedence.
Make uses the active virtual environment, the repository `.venv` if present,
or `python3`. Set `PYTHON=/path/to/venv/bin/python` to override that choice.
Make supports local and remote PostgreSQL URLs. `db-init` and `db-migrate`
show the selected target and require you to type `yes` in an interactive
terminal before connecting. Press Enter to cancel. Neon connections use
verified TLS and honor the URL's channel binding setting.

| Command | When to use it |
|---|---|
| `make db-init` | Initialize a registered empty isolated local database from `legacy_20261210_01` through `head` (`legacy_20261211_06`). |
| `make db-migrate` | Apply pending revisions to a registered initialized local database. A database at head needs no changes. |
| `make db-revision MSG="Add report label"` | Generate a revision from model changes against a registered initialized database at head. Review the generated file before applying it. |
| `make db-status` | See the database name, current revision, head, and pending revisions. |
| `make db-check` | Run Alembic drift detection and SQLAlchemy metadata validation at head. |
| `make db-history` | Show the shared revision history without a database connection. |
| `make db-help` | See command usage. |

`packages/electoral_db/alembic.ini` and `packages/electoral_db/migrations/` hold the canonical Alembic configuration and lineage (`legacy_20261210_01` -> `legacy_20261211_06`).
For a schema change, edit the active SQLAlchemy models, generate a revision, review it,
and validate on an isolated disposable database. Existing unversioned legacy snapshots
use guarded adoption (`electoral_db.baseline.adopt` or
`scripts/database/refresh_database.py`) rather than blind CLI `stamp`.

## Unified Frontend quick start

The Analytics (`/analytics`, `/analytics/gis`) and Caller (`/caller`, `/caller/admin`)
portals are consolidated into a single React + Vite application in `frontend/`:

```sh
cd frontend
npm install
cp .env.example .env.local
npm run dev
```

See [frontend/README.md](frontend/README.md) for required environment variables
(`VITE_API_URL`, `VITE_GRAPHQL_API`, `VITE_CALLER_API_URL`) and CORS origins, and
[RAILWAY_DEPLOYMENT.md](RAILWAY_DEPLOYMENT.md) for three-service Railway deployment.
