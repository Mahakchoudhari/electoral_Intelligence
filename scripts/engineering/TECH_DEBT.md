# Engineering tech debt — job infra / SSE (non-blocking for development Redis ship)

Items called out in verification gates that do **not** block Railway **development** deploy with `GIS_CHANGE_AWARE_REUSE=0`.

| Area | Item | Notes |
|------|------|--------|
| Change-aware reuse | Village insert/delete, rule/parser version bumps, incomplete audit, proposal resurrection | `VERIFICATION_GATE_REPORT.md` Gate 2 **PENDING**; reuse disabled by default |
| SSE UX | Continuous job-list poll budget with healthy SSE (G1-4) | Post-fix SSE **200**; GIS `audits/{id}` polling under load not re-counted |
| SSE UX | Terminal event bodies in DevTools export | Jobs complete in UI; event payloads not captured in MCP log |
| SSE UX | Reconnection / subscription cleanup (G1-6) | **PENDING** post-fix re-run |
| Recovery | Stale-lease maintenance requeue phase visibility | Fast reclaim path observed; deadline cap implemented in `reconciliation.py` |
| Metrics | `JOB_INFRA_METRICS` not aggregated across worker subprocesses | Local benchmark only |
| Redis ops | `redis-cli` `INFO` sampling bug in prior gate | `verification_gate_results.json` |
| UI | GIS worker heartbeat display stale vs live redis worker | DevTools session note |
| Migrations | `validate_migrations.py` `EXPECTED_HEAD` still `legacy_20261215_01` | Repo head is `legacy_20261215_05`; align script in follow-up |
| Poll budget | Identity initial `jobs` fetch on AC select | Documented in browser network results |

**Tracking:** Re-enable `GIS_CHANGE_AWARE_REUSE=1` only after closing Gate 2 PENDING list and a post-ship SSE poll audit.