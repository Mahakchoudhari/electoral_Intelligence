#!/usr/bin/env node
/**
 * Production database refresh entrypoint.
 *
 * The improved-schema adoption path (20261210_08 SQL + manual alembic_version
 * stamp) is intentionally inaccessible. All mutate modes delegate to the
 * canonical Python orchestrator:
 *
 *   scripts/database/refresh_database.py
 *
 * which restores via the verified docker/pg_restore approach, adopts
 * legacy_20261210_01 through guarded Alembic APIs, and upgrades to the current
 * legacy head (never a hardcoded improved-schema revision).
 *
 * Modes:
 *   --preflight
 *   --dry-run [--source-dump PATH]
 *   --offline-rehearse --database NAME --source-dump PATH [--allow-recreate]
 *   --report-only --database NAME
 *   --rehearse ...   (alias of --offline-rehearse for compatibility)
 *   --production-refresh --source-dump PATH --i-approve-replace-destination
 *       --authorize-preprod I_AUTHORIZE_NEW_PRE_PROD_ONLY
 *       [--destination-url URL matching NEW_PRE_PROD]
 *
 * Remote mutate is limited to empty NEW_PRE_PROD after explicit authorization.
 * NEW_NEON / LIVE_PROD / Neon DEV remain refused. This wrapper never writes
 * alembic_version directly and never applies 20261210_08 adoption SQL.
 */

import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, "..");
const PYTHON = resolve(REPO_ROOT, ".legacy-venv/bin/python");
const ORCHESTRATOR = resolve(REPO_ROOT, "scripts/database/refresh_database.py");

const FORBIDDEN = [
  "--apply-adoption-sql",
  "--stamp-alembic",
  "--improved-schema",
  "--alembic-head",
];

function usage(code = 1) {
  console.error(`Usage:
  node scripts/refresh-production-db.mjs --preflight
  node scripts/refresh-production-db.mjs --dry-run --source-dump PATH
  node scripts/refresh-production-db.mjs --offline-rehearse --database NAME --source-dump PATH [--allow-recreate] [--expected-sha256 HEX]
  node scripts/refresh-production-db.mjs --rehearse --database NAME --source-dump PATH [--allow-recreate]
  node scripts/refresh-production-db.mjs --report-only --database NAME
  node scripts/refresh-production-db.mjs --production-refresh --source-dump PATH \\
      --i-approve-replace-destination --authorize-preprod I_AUTHORIZE_NEW_PRE_PROD_ONLY \\
      [--destination-url URL]

Canonical mutate/verify logic: scripts/database/refresh_database.py
Improved-schema path (20261210_08 / manual stamp): INACCESSIBLE
Remote target: empty NEW_PRE_PROD only (never NEW_NEON / LIVE_PROD)
`);
  process.exit(code);
}

const argv = process.argv.slice(2);
if (argv.length === 0 || argv.includes("--help") || argv.includes("-h")) usage(0);

for (const flag of FORBIDDEN) {
  if (argv.includes(flag)) {
    console.error(`FAILED: forbidden flag ${flag}. Improved-schema refresh path is inaccessible.`);
    process.exit(2);
  }
}

// Map legacy --rehearse alias to --offline-rehearse; strip Node-only local-pg36.
const forwarded = [];
for (let i = 0; i < argv.length; i++) {
  const a = argv[i];
  if (a === "--rehearse") {
    forwarded.push("--offline-rehearse");
    continue;
  }
  if (a === "--local-pg36") {
    console.error(
      "FAILED: --local-pg36 targets the previous PG36 helper. Use registered disposable DBs on port 55434 via --database."
    );
    process.exit(2);
  }
  if (a === "--staging-url" || a === "--destination-url-env" || a === "--staging-name") {
    console.error(
      `FAILED: ${a} is not accepted by the legacy-lineage refresher. Use --database <registered disposable>.`
    );
    process.exit(2);
  }
  forwarded.push(a);
}

if (!existsSync(PYTHON)) {
  console.error("FAILED: missing .legacy-venv/bin/python");
  process.exit(1);
}
if (!existsSync(ORCHESTRATOR)) {
  console.error("FAILED: missing scripts/database/refresh_database.py");
  process.exit(1);
}

const result = spawnSync(PYTHON, [ORCHESTRATOR, ...forwarded], {
  cwd: REPO_ROOT,
  stdio: "inherit",
  env: {
    ...process.env,
    PYTHONPATH: resolve(REPO_ROOT, "packages/electoral_db/src"),
  },
});

process.exit(result.status ?? 1);
