# Root Admin GIS Integrity

Integrated route: `/root-admin/gis-integrity`. Backend: `/api/root-admin/gis-integrity`.
Uses the existing Root Admin JWT, SQLAlchemy runtime, PostGIS, GIS Editor and
60/30/10 design system. There is no mock API, new microservice or Rust tooling.

## Workflow

1. Select a district/AC and request an audit. `POST /audits` returns 202 and an ID.
   A database-backed worker reads a repeatable-read **read-only source snapshot**.
   Progress, findings and history are written only to operational workflow tables
   and the existing Root Admin audit log. A source audit never changes geography,
   village links, booths, stations or election results.
2. Inspect paginated findings and original/canonical/AC geometry evidence. Overlap
   screens spatial agreement; it never proves identity or authorizes reassignment.
3. Preview individually selected or all independently verified redundant copies.
   A preview persists a complete recoverable EWKB/source-metadata snapshot, row
   fingerprints, boundary versions, dependency evidence and historical baselines.
   Generated labels alone or equal geometry alone are insufficient for deletion.
4. Explicitly approve the immutable plan digest with `APPLY AC <number>`. Approval
   expires after 15 minutes. Apply is a separate action and transaction.
5. Apply rechecks AC scope, row/version/digest staleness, canonical sources, all
   incoming FKs, known audit references and boundary-key JSON references. AC
   advisory locks, ordered row locks and plan NOWAIT locks protect concurrent
   operations. New dependencies or failed preservation checks abort the entire
   transaction. Repeated successful apply/rollback requests are idempotent.
6. Validate the committed state and election counts/checksums. Rollback requires
   `ROLLBACK AC <number>`, exact unchanged post-state and no object-ID collision.
   It restores only this plan's original rows/relationships, never an entire DB.

Manual workflows record evidence or plan an explicit link between existing
same-AC villages and boundaries/unassigned booths. They never create villages,
polling stations, coordinates or inferred identities, overwrite existing booth
assignments, move villages between ACs, or clip geometry. Ambiguous geometry
stays available for manual review or the existing GIS Editor.

## Persistence and deployment

Migration `legacy_20261214_07` adds `gis_integrity_audits`, `gis_integrity_issues`
and `gis_integrity_plans`, with FK/check constraints, indexes and RLS. It also
repairs the already expected `idx_stations_ac` index if an adopted source lacks
it. The frozen baseline and revisions 01–06 remain unchanged.

The migration was tested on both a fresh database and a restored Budhana fixture,
with zero ORM differences. Empty-history upgrade/downgrade/re-upgrade succeeds.
Downgrade refuses to discard populated audit/snapshot history; application-level
rollback remains available instead. There is no startup migration or manual stamp.
If the new schema is absent, module endpoints return an explicit 503 explaining
the required migration while the existing application remains available.

The worker is part of the existing FastAPI lifespan. It claims jobs with
`FOR UPDATE SKIP LOCKED`, refreshes a lease, recovers abandoned jobs after 90
seconds, and limits source statements to 60 seconds and whole audits to 10
minutes. Use the normal runtime pool default of three connections; source reads
and progress writes use separate short transactions. Only one active audit per
AC is accepted. No all-AC audit is automatically started.

**No new migration, audit fixture or correction from this module was applied to
live Neon or production.** Deployment still requires the reviewed schema
migration through the existing guarded lifecycle. The earlier authorized Budhana
cleanup remains unchanged on Neon.

## Verification

- Ten real isolated-DB workflow tests: known 74/17 duplicate cases, read-only source
  behavior, preview, approval, AC enforcement, new-FK refusal, stale plans,
  concurrent apply, failed post-validation transaction rollback, manual existing
  links, stale rollback, worker-lease recovery and exact source restoration.
- 32 related backend/model/migration tests passed.
- Real Chromium: Root Admin login → audit/progress → issue/spatial drawer → preview
  → snapshot download → approve → apply → validate → rollback, plus manual mapping
  preview. All requests use the real API and restored Budhana data.
- Frontend build, scoped lint and migration/ORM checks passed.
- Historical invariants: 2017 = 350 booths / 350 results / 240,598 votes polled;
  2022 = 404 / 404 / 253,080. Full source-table checksums verify other fields and
  other-AC records are preserved by apply/rollback.

Run the existing migration/model tests normally. To run the real workflow suite:

```sh
GIS_INTEGRITY_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55434/legacy_gis_integrity \
PYTHONPATH=backend backend/.venv/bin/python -m unittest backend.tests.test_gis_integrity_workflow
```

The test refuses any target except that registered disposable loopback DB and
uses only the original Budhana pre-correction fixture. Migration/test dependencies
come from the existing `electoral-db[migrations]` extra.

Local evidence is under `audits/gis-integrity-module/`: workflow test logs,
`migration-and-orm.json`, `browser-validation.json`, exported snapshot and six
workflow screenshots. Prior Budhana audit/backup evidence remains preserved.
