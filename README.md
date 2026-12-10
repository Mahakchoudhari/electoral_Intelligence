# Electoral Intelligence

## Database quick start

From the repository root, install the migration dependencies in your active
Python 3.11+ environment:

```sh
python -m pip install './packages/electoral_db[migrations]'
make db-help
```

Supply your local PostgreSQL URL through the `DATABASE_URL` environment variable.
Use `PYTHON=/path/to/venv/bin/python` with Make if needed. Database commands
require a loopback connection on port `55432` and reject the reference
replicas. The analytics backend and caller service keep their own configuration.

| Command | When to use it |
|---|---|
| `make db-init` | Set up a new, empty database created from `template0`. This provisions Better NF through the verified initializer and applies any later revisions. |
| `make db-migrate` | Apply pending revisions to an initialized database. A database at head needs no changes. |
| `make db-revision MSG="Add report label"` | Generate a revision from model changes against an initialized development database at head. Review the generated file before applying it. |
| `make db-status` | See the database name, current revision, head, and pending revisions. |
| `make db-check` | Run Alembic drift detection and SQLAlchemy metadata validation at head. |
| `make db-history` | Show the shared revision history without a database connection. |
| `make db-help` | See command usage. |

For a schema change, edit the SQLAlchemy models, generate a revision, review it,
then run `make db-migrate` and `make db-check` on a disposable database. For an
existing unversioned schema, use the
[verified adoption procedure](docs/database/ALEMBIC_LIFECYCLE.md).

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
(`VITE_API_URL`, `VITE_GRAPHQL_API`, `VITE_CALLER_API_URL`), CORS origins, and
single-frontend SPA deployment instructions.
