# Production database refresh (legacy lineage)

Canonical refresh for the verified legacy Alembic lineage.

## Canonical orchestrator

`scripts/database/refresh_database.py`

Node entrypoint `scripts/refresh-production-db.mjs` forwards to the Python orchestrator.
The previous improved-schema path (`20261210_08` adoption SQL + manual `alembic_version` stamp) is **inaccessible** and removed from the repository.

Restore reuses the verified docker/`pg_restore` approach from `scripts/database/restore_snapshot.py`.
Baseline adoption and upgrades use guarded `electoral_db.baseline` Alembic APIs only.
Upgrade target is Alembic **`head`** (includes future approved `legacy_*` revisions).

## Modes

| Mode | Writes | Purpose |
|------|--------|---------|
| `--preflight` | none | Tools, container, legacy lineage |
| `--verify-archive` | none | Offline dump integrity, SHA-256, TOC/schema, freshness, object inventory |
| `--dry-run` | none | Checksum + filtered TOC |
| `--offline-rehearse` | local disposable only | Full restore → adopt → upgrade → preserve |
| `--report-only` | none (read) | Re-validate an existing refreshed DB |
| `--production-refresh` | authorized remote only | Empty NEW_PRE_PROD or FINAL_PROD with matching explicit approval |

## Commands

```bash
export PYTHONPATH=packages/electoral_db/src

# Preflight
.legacy-venv/bin/python scripts/database/refresh_database.py --preflight
# or
node scripts/refresh-production-db.mjs --preflight

# Verify offline archive (no DB writes)
.legacy-venv/bin/python scripts/database/refresh_database.py --verify-archive \
  --source-dump /home/mayank/db-backups/production-YYYYMMDD.dump \
  --expected-sha256 <sha256-of-this-archive>

# Dry-run (no DB writes)
node scripts/refresh-production-db.mjs --dry-run \
  --source-dump /home/mayank/db-backups/production-YYYYMMDD.dump \
  --expected-sha256 <sha256-of-this-archive>

# Offline rehearsal on a registered disposable database
node scripts/refresh-production-db.mjs --offline-rehearse \
  --database legacy_p5_rehearse_a \
  --source-dump /home/mayank/db-backups/production-YYYYMMDD.dump \
  --expected-sha256 <sha256-of-this-archive>

# Recreate an existing local disposable target (explicit)
node scripts/refresh-production-db.mjs --offline-rehearse \
  --database legacy_p5_rehearse_a \
  --source-dump /home/mayank/db-backups/production-YYYYMMDD.dump \
  --allow-recreate

# Report-only
node scripts/refresh-production-db.mjs --report-only --database legacy_p5_rehearse_a

# Authorized FINAL_PROD remote refresh (human approval required; empty destination only)
.legacy-venv/bin/python scripts/database/refresh_database.py --production-refresh \
  --source-dump /home/mayank/db-backups/production-YYYYMMDD.dump \
  --expected-sha256 <sha256-of-this-archive> \
  --destination-url "$FINAL_PROD_DIRECT_URL" \
  --i-approve-replace-destination \
  --authorize-final-prod 'I_AUTHORIZE_FINAL_PROD_ONLY'
```

Registered disposable destinations (port `127.0.0.1:55434` only): see `DATABASES` in
`packages/electoral_db/src/electoral_db/baseline.py`.

Remote approvals (never interchangeable):

- NEW_PRE_PROD: `--authorize-preprod 'I_AUTHORIZE_NEW_PRE_PROD_ONLY'`
- FINAL_PROD: `--authorize-final-prod 'I_AUTHORIZE_FINAL_PROD_ONLY'`

## Safety refusals

- Identical / remote LIVE_PROD, NEW_NEON, Neon DEV, or wrong-project mutate targets
- Unregistered disposable databases
- Existing staging DB without `--allow-recreate`
- Checksum mismatch when `--expected-sha256` is supplied
- Production-refresh without `--expected-sha256`
- Unexpected Alembic revision / improved-schema lineage
- Automatic Analytics grants or Root Admin provisioning
- Direct `alembic_version` SQL
- Cross-using FINAL_PROD and NEW_PRE_PROD authorization tokens

Reports land in `~/.electoral-db-backups/refresh-legacy-<timestamp>/` and
`reports/legacy-phase-5/` (local) or `reports/legacy-phase-6|7/` (remote).

Application smoke tests after refresh are orchestrated by `scripts/validation/rehearsal/`.
