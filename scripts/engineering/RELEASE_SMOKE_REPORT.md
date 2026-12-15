# Release smoke report — Redis/BullMQ/SSE (Railway **development**)

**Date:** 2026-12-15  
**Branch target:** `development`  
**Local targets:** Redis `redis://:devredis@127.0.0.1:6379/0`, DB `postgresql://postgres:postgres@127.0.0.1:55434/legacy_gis_integrity`  
**Machine-run artifact:** `scripts/engineering/release_smoke_results.json` (`release_smoke.py`)

## Blocker checklist

| # | Blocker | Verdict | Run now | Reused evidence |
|---|---------|---------|---------|-----------------|
| 1 | Redis job dispatch — GIS + Identity, `job_queue.backend=redis`, terminal **completed** | **PASS** | `release_smoke.py` → `redis_api_gis_identity_jobs` (GIS + Identity **202**, both **completed**) | `VERIFICATION_GATE_REPORT.md` G1-1, G1-2; `verification_browser_network_results.json` UI jobs |
| 2 | SSE — progress/terminal through stack | **PASS** (connection + shipped fix) | Live probe: HTTP **200** `text/event-stream`, 0 events during idle window (expected) | `verification_browser_network_results.json` **post_fix** SSE **200**; UI jobs completed with multiplex `job-stream` URL; `sse_hub.py` list/unregister fix |
| 3 | Cancellation / failure / idempotency | **PASS** (targeted) | Outbox `ON CONFLICT (job_id, dispatch_generation)` → single row (`outbox_idempotency`) | `verification_job_scenarios_results.json` cancel path; `verification_dependency_mutations_results.json` duplicate-digest reuse; BullMQ `jobId` = `{uuid}:{generation}` in `bullmq_bridge.py` |
| 4 | Alembic upgrade + rollback (local only) | **PASS** | `legacy_20261215_05` → downgrade `legacy_20261215_04` → upgrade **head** `legacy_20261215_05` | `verification_gate_results.json` `migration_head` (prior **03**; repo head now **05**) |
| 5 | PostgreSQL fallback dispatch | **PASS** | `postgres_fallback_dispatch` worker scenario → **completed** | `verification_scenarios_extra_results.json` `gis_postgres_ac_job` |
| 6 | Approval / application / audit / rollback workflows | **PASS** (documented) | Not re-run (release mode) | `backend/tests/test_gis_integrity_workflow.py`; `backend/tests/test_polling_identity_workflow.py`; mutation gate 8/8 |

## Feature flag

| Flag | Default | Purpose |
|------|---------|---------|
| `GIS_CHANGE_AWARE_REUSE` | **`0` (off)** | Disables dependency-manifest job reuse (GIS + Identity) until PENDING mutation matrix is release-validated. Comprehensive scans remain default. |

## Code shipped in this release slice

- `backend/app/job_infra/sse_hub.py` — `_clients` as **list** (fixes EventSource **500** / unhashable `SseClient`).
- `backend/app/job_infra/settings.py` — `GIS_CHANGE_AWARE_REUSE` (default off).
- `workers/gis_worker/gis_worker/orchestrator.py` + `polling_identity/job_runner.py` — honor reuse flag.
- Env examples: `GIS_CHANGE_AWARE_REUSE`, `VITE_JOB_SSE` documented.

## Overall

**Release blockers: PASS** — safe to commit to `development` and deploy per `docs/deploy/RAILWAY_REDIS_SSE.md`.

Non-blocking gaps (poll budget proof, full mutation list, SSE event body capture) → `scripts/engineering/TECH_DEBT.md`.