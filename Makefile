PYTHON ?= python3
.DEFAULT_GOAL := db-help

# Pass literal values to Python without interpolating them into shell recipes.
override export DATABASE_URL := $(value DATABASE_URL)
override export MSG := $(value MSG)

.PHONY: db-init db-migrate db-revision db-status db-check db-history db-help

db-init db-migrate db-revision db-status db-check db-history:
	@command -v "$(PYTHON)" >/dev/null 2>&1 || { printf '%s\n' 'Python 3.11+ is required. Set PYTHON to your migration environment interpreter.' >&2; exit 1; }
	@"$(PYTHON)" -c 'import sys, alembic, asyncpg, geoalchemy2, sqlalchemy, sqlparse, greenlet; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1 || { printf '%s\n' "With Python 3.11+, install './packages/electoral_db[migrations]' into the selected environment." >&2; exit 1; }
	@PYTHONPATH="packages/electoral_db/src$${PYTHONPATH:+:$$PYTHONPATH}" "$(PYTHON)" -m electoral_db.db_commands $(@:db-%=%)

db-help:
	@printf '%s\n' \
	  'Set DATABASE_URL explicitly for a local PostgreSQL database on port 55432.' \
	  'Use PYTHON=/path/to/python to select your migration environment.' \
	  'make db-init                     Initialize an existing empty database and apply pending revisions' \
	  'make db-migrate                  Apply pending revisions to an initialized database' \
	  'make db-revision MSG="message"   Generate a revision from model changes for review' \
	  'make db-status                   Show the database, current revision, head and pending revisions' \
	  'make db-check                    Check Alembic drift and SQLAlchemy metadata parity' \
	  'make db-history                  Show the centralized migration history (no database needed)' \
	  'make db-help                     Show these commands'
