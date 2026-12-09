# Shared database package

`electoral-db` contains the frozen Better NF application models, SQLAlchemy
session infrastructure and one Alembic history for independently deployed
Analytics Backend and Caller Service. Better NF is the structural authority;
normalization proposals are deferred and do not drive schema changes.

## Installation and configuration

Analytics: `cd backend && uv sync --locked --reinstall-package electoral-db`.
Caller Service: install `caller-service/requirements.txt` from the repository
checkout with the sibling shared package available. Both services require their
own `DATABASE_URL` environment variable; locally load the corresponding service
`.env` explicitly (for example `uvicorn app.main:app --env-file .env`). There is
no package-level `.env`. Secrets are never stored in Alembic configuration.

`DatabaseSettings.from_environment()` preserves bounded per-service pools,
asyncpg and prepared statement cache settings. `session.py` owns the runtime;
`connection.py` preserves the previous public imports. The connection search
path is `public,extensions` to resolve Better NF's PostGIS functions. One session
per request/task, explicit write transactions, rollback on errors and engine
disposal are required. GraphQL resolvers receive separate sessions; never share
an AsyncSession between concurrent tasks. Neither app runs schema DDL at startup.

## Authoritative models

`models/base.py` owns one DeclarativeBase/metadata registry and the 22 managed
public base tables. `models/__init__.py` imports every domain before exposing
metadata. Existing supported model/table names remain available there.

| Module | Ownership |
|---|---|
| geography | states, districts, ac, villages, urban_wards, village_boundaries, village_boundary_csv_matches, village_boundary_village_links |
| elections | elections, parties, candidates, election_candidates, booth_results, booth_votes |
| polling | polling_stations, election_booths, booth_history |
| caller | call_centre_user, sampark_sutra, call |
| imports | import_batches, staging_election_csv |

The legacy `localities` namespace is retained without registered tables because
Better NF has no such tables. Audit/review/locality models absent from Better NF
are not declared as phantom writable tables. Missing audit storage is an explicit
Caller feature blocker; audit-required writes roll back instead of skipping it.

Models retain the actual target's keys, composite foreign keys, stored share
columns, computed names, defaults, identity modes, expression indexes and generic
geometry types. No redundant columns or relationships were redesigned. Automatic
spatial indexes are off; only reference indexes are declared. Provider and
extension-managed objects are excluded from application metadata.

`query.py` retains ORM/Core/PostgreSQL driver SQL execution. Query-only CTE
projections in `compatibility.py` preserve existing state/boundary and party-vote
response fields without creating database views or columns. Candidate votes are
read from booth_votes and election_candidates; no party totals are transformed
into candidate rows. Incomplete verified mappings raise an explicit error rather
than synthetic party zeros. The completeness guard is conservative across the
loaded dataset. Arbitrary AI SQL retains its separate read-only restrictions.

## Migration lifecycle

Install migration tools with `python -m pip install './packages/electoral_db[migrations]'`.
The only configured history is `migrations/versions/`; the head is the immutable
Better NF checkpoint `20261209_03`. Existing `_01`/`_02` revisions and their SQL
bootstrap are preserved, and historical metadata validation is pinned separately
from mutable current models.

- New empty local database: `electoral-db-lifecycle init`, then normal Alembic
  `upgrade head` for subsequent revisions and `check` for drift.
- Existing Better NF: read-only `electoral-db-lifecycle preflight`; only after
  backup, maintenance and explicit approval, `electoral-db-lifecycle adopt --apply`.
- Existing legacy: the forward checkpoint refuses incompatible schemas without
  data conversion or destructive rebuild. Team-provided conversion is required.
- Future changes: update domain models, autogenerate/review a new revision, test
  on isolated databases, apply with `upgrade head`, and run `check`.

The lifecycle commands are local-only; references and canonical initialization
are protected. The approved local adoption of electoral_intelligence_dev at
20261209_03 and the tested workflow are documented in
`docs/database/ALEMBIC_LIFECYCLE.md` and `migrations/README`.

The source checkout supplies the configured history/snapshots; installing the
runtime wheel alone does not bundle an independent migration history. Neither
application starts migrations automatically. Service credentials remain separate
from migration configuration.
