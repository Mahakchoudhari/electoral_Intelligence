# Budhana AC 11 data correction

Applied on 2026-12-14 after explicit user authorization to the configured Neon
`neondb` endpoint `ep-dry-hill-bixv1rls.c-5.ap-southeast-1.aws.neon.tech`.
Only the 91 reviewed AC11 placeholder rows are removed: 74 cross-AC copies and
17 copies of originals already assigned to AC11. Canonical polygons and all
historical relationships/results are preserved.

This is a data operation, not a schema migration. Alembic remains
`legacy_20261211_06`; no ORM metadata or historical migration is rewritten.

Run with **psql from the repository root**, using a credential-protected connection
environment. `\ir` and `\copy` are psql commands, not Neon SQL console commands.

```sh
umask 077
psql -X -v ON_ERROR_STOP=1 -f packages/electoral_db/operations/budhana_ac11/apply.sql
```

The default permitted target is the isolated local database
`budhana_ac11_20261214`. An approved Neon session additionally requires the exact
`gis.budhana_ac11_live_approval` and `gis.verified_host` settings in `guards.sql`.
Connection-host verification is mandatory before supplying these session settings.
No other Neon or production endpoint is permitted by this procedure.

`manifest.sql` pins every original row and canonical source by SHA-256. Apply
refuses drift, unexpected candidate counts, direct/indirect FK dependencies,
boundary triggers or audit-ID references. It writes the original rows to the
ignored, local `audits/budhana-ac11-20261214/placeholder-backup.csv` before deletion.
All other public tables and retained boundaries must hash identically before
the transaction can commit. There is no CASCADE cleanup or sequence adjustment.

Rollback uses `rollback.sql` with the same target checks and requires that exact
CSV backup. It validates the full restored rows against the manifest, refuses
ID collisions, and checks preservation of every protected table and retained
boundary. It does not restore an entire database over newer election data.

Clone apply → rollback → reapply, dependency rejection, drift rejection and
repeat-apply refusal were tested before/alongside authorized Neon execution.
See the local [correction report](../../../../audits/budhana-ac11-20261214/CORRECTION-REPORT.md),
[validation](../../../../audits/budhana-ac11-20261214/VALIDATION.md) and
[rollback procedure](../../../../audits/budhana-ac11-20261214/ROLLBACK.md).
