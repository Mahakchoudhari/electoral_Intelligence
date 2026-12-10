# Root Admin — Phase 0 Baseline Inventory

**Date:** 2026-12-11  
**Branch:** `development`  
**Commit at inspection start:** `9c7ce0382d63729c3874fe6990bd4ea9d451f6d1`  
**Alembic head (code + disposable DB):** `legacy_20261210_04`

## Isolated database identity

| Check | Result |
|-------|--------|
| Container | `electoral-legacy-baseline-20261210` |
| Host/port | `127.0.0.1:55434` → container 5432 |
| Disposable DB used | `legacy_p2_api` |
| `current_database()` | `legacy_p2_api` |
| `alembic_version` | `legacy_20261210_04` |
| FINAL_PROD / live Supabase | Not used |

## Disposable DB row counts (`legacy_p2_api`)

| Table | Count |
|-------|------:|
| districts | 75 |
| ac | 403 |
| villages | 36,790 |
| polling_stations | 59,191 |
| election_booths | 68,532 |
| booth_results | 68,532 |
| elections | 2 |
| parties | **0** |
| candidates | **0** |
| election_candidates | **0** |
| import_batches | 2 |
| root_admin_audit_logs | 0 |

Deferred tables absent: `booth_votes`, `booth_history`, `urban_wards`, `states`.

## 16-module baseline matrix

| # | Module | Backend | Frontend | Notes |
|---|--------|---------|----------|-------|
| 1 | Dashboard | Live `/dashboard/summary` | Live | Counts + recent audit; DQ/urban unavailable |
| 2 | Users & Roles | Live | Live | Three roles / four portals |
| 3 | Districts | Live list/detail/PATCH; POST 501 | Live | gis_boundary NOT NULL |
| 4 | Constituencies | Live CRUD-ish | Live | |
| 5 | Villages & Wards | Villages live; wards unavailable | Live | No `urban_wards` |
| 6 | GIS Boundaries | Read-only; writes 501 | Live | |
| 7 | Polling Stations | None | Mock | Schema: ps_id,ac_no,name,location |
| 8 | Election Booths | None | Mock | No area_type/ward_id/history |
| 9 | Elections | Count only | Mock | 2 rows present |
| 10 | Parties | Count only | Mock | **0 rows** |
| 11 | Candidates | Count only | Mock | **0 rows** |
| 12 | Booth Results | Analytics GraphQL only | Mock | Wide votes_*; no booth_votes |
| 13 | Bulk Imports | Count only | Mock | Staging tables exist |
| 14 | Data Quality | Flagged unavailable | Mock client | |
| 15 | Audit Logs | Writers + dashboard slice | Mock list | No list API |
| 16 | Settings | None | Demo prefs | Must strip for production |

## Pre-existing uncommitted work (validated)

Phase 1 implementation + pool/session lifecycle fixes were present as dirty/untracked files.

Validation run (2026-12-11):

- `backend`: `tests.test_root_admin_phase1`, `tests.test_auth_rbac`, `tests.test_graphql_session_lifecycle` → **24 OK**
- `packages/electoral_db`: `tests.test_connection`, `tests.test_legacy_phase_2` → **11 OK**

## Constraints carried forward

- No schema/Alembic changes without approval.
- No mock fallback for production pages once wired.
- No production refresh via Root Admin.
- Parties/candidates empty → genuine empty states required.
- Pool: prefer sequential single-session work; bounded pagination.
