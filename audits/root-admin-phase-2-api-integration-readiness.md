# Root Admin Portal — Phase 2 API Integration Readiness Audit

**Verdict:** PHASE 2 API INTEGRATION AUDIT COMPLETE  
**Audit mode:** Read-only (no application source, ORM, migration, or schema mutations)  
**Inspected snapshot:** git `9c7ce0382d63729c3874fe6990bd4ea9d451f6d1` on branch `development` (`9c7ce03 Consolidate application architecture and deployment configuration`)  
**Alembic head (code):** `legacy_20261210_04` (`packages/electoral_db/migrations/versions/legacy_20261210_04_root_admin.py`)  
**Phase 1 coexistence:** Uncommitted / untracked Phase 1 work was present under `backend/app/root_admin/` (dashboard, geography, GIS) and related frontend/db files. This audit inspected that working tree as a snapshot and did not overwrite it.  
**Database observations:** **Unavailable.** No `backend/.env` or `packages/electoral_db/.env` in the workspace; FINAL_PROD / live Supabase were not accessed. Row counts, duplicate rates, and null-coordinate prevalence below are schema/API-inferred only unless marked as code-verified.

**Evidence classes used throughout:**
- **Verified:** grounded in repo files / line references below.
- **Recommendation:** proposed approach; not implemented.
- **Unresolved blocker:** evidence unavailable or business decision required.

---

## 1. Executive summary

All ten Phase 2 Root Admin modules are currently **mock-backed** via `frontend/src/modules/root-admin/services/rootAdminApi.js` and `mocks/*`. Phase 1 already exposes live Root Admin REST for users/RBAC, dashboard counts, districts, constituencies, localities (villages), and read-only GIS boundaries under `/api/root-admin/*`.

The live electoral schema (frozen catalog + `baseline.sql`) **does** contain tables for polling stations, election booths, elections, parties, candidates, election_candidates, booth_results, import_batches, and staging_election_csv. However:

1. The UI assumes columns and tables that are **not** in the active schema (`station_code`, `address`, `ward_id`, `area_type`, `booth_history`, `urban_wards`, `votes_itemised`, surrogate `election_candidate_id`, extended import batch counters).
2. Historical vote storage is primarily **wide** `booth_results.votes_*` columns; NF `booth_votes` is deferred and only used via compatibility rewrite when present.
3. Production database refresh (`scripts/database/refresh_database.py`) must **never** be wired to ordinary frontend import actions.
4. `root_admin_audit_logs` exists and writers are reused for users/geography, but **no paginated audit-list API** exists yet; the Audit Logs page still reads mock data.
5. Settings page is demo-only (latency, mock audit toggle, reset demo data) — not application configuration.
6. Connection pool defaults (`DB_POOL_MAX_SIZE=3`) plus sequential dashboard COUNTs make unbounded Phase 2 list endpoints a pool-exhaustion risk.

**Readiness headline:** Elections and Parties are closest to schema-ready CRUD. Polling Stations / Booths / Results / Candidates need UI field mapping and mutation policy. Bulk Imports can reuse staging tables with a new safe API (not refresh scripts). Data Quality needs server-side SQL metrics. Audit Logs needs a list API only. Settings should stay mostly frontend preferences unless separately approved.

**Do not implement Phase 2 until explicitly approved.**

---

## 2. Ten-module readiness matrix

| # | Module | Schema class | Frontend status | Backend Root Admin API | Safe next step |
|---|--------|--------------|-----------------|------------------------|----------------|
| 1 | Polling Stations | **D** (UI fields missing) / core **A** for `ps_id,ac_no,name,location` | Mock CRUD | None | List/detail/create/edit on real columns; hide unsupported fields |
| 2 | Election Booths | **C/D** (`ward_id`/`area_type`/`booth_history` absent) | Mock CRUD + lineage UI | None | List/edit FK mapping; defer urban/history |
| 3 | Elections | **A** | Mock CRUD + detail | Counts only (dashboard) | Full list/detail; guarded create; restrict delete |
| 4 | Parties | **A** (table) / **C** (historical coverage) | Mock CRUD | Counts only | List/create/edit; do not invent historical parties |
| 5 | Candidates | **A/C** (schema yes; source density unknown; mock uses wrong PK shape) | Mock nominations | Counts only | Map to composite PK; verify row population |
| 6 | Booth Results | **B** (wide columns + compatibility) | Mock edit + candidate votes UI | Analytics GraphQL `poll_results` (read aggregates) | Read via wide/`booth_votes` compat; lock mutations |
| 7 | Bulk Imports | **A** (staging + batches) / ops **E** for workflow | Mock commit/preview | Counts only | Staged validate/commit API; never expose refresh |
| 8 | Data Quality | **B** (SQL checks possible) | Client-side over mocks | Dashboard flags `qualityAvailable: false` | Server metrics; no fabricated scores |
| 9 | Audit Logs | **A** (table + writers) | Mock list/detail/export | Write paths only; dashboard recent activity | Paginated GET; no edit/delete |
| 10 | Settings | **E** / frontend-only | Mock preferences + demo reset | None | Keep demo prefs local; do not persist secrets |

**Schema class legend (A14):** A = fully supported · B = supported with compatibility · C = missing source data · D = additive migration needed · E = business requirements needed.

---

## 3. Complete frontend functionality inventory

### Shared adapter pattern (verified)

- Live: dashboard, users/RBAC, districts, constituencies, localities, boundaries (read).  
  Evidence: `rootAdminApi.js` header comments L1–L7; `backend/app/root_admin/router.py` routes.
- Mock: `listPollingData`, `savePollingStation`, `saveElectionBooth`, `listElectoralData`, `getElectionDetail`, `saveElection`, `saveParty`, `saveCandidateNomination`, `saveBoothResult`, `listOperationsData`, `commitMockImport`, `resolveQualityIssue`, `updateConsoleSettings`, `resetAllDemoData`.  
  Evidence: `rootAdminApi.js` L534–L1098.

### 3.1 Polling Stations — `pages/polling/PollingStationsPage.jsx`

| UI capability | Classification | Notes |
|---------------|----------------|-------|
| Stats cards | Mock-backed | From mock list aggregates |
| Table: name, address, station_code, AC, coords | Mock-backed; **address/station_code unsupported by DB** | Real columns: `ps_id, ac_no, name, location` |
| Search | Mock (client) | Fields include unsupported columns |
| Pagination | UI-only (client `useTableState`) | |
| Create / Edit drawer | Mock-backed | Writes mock + simulated audit |
| Delete | UI-only / unsupported in mock save path (confirm if present) | No DB delete API |
| Map / lat-lng | Mock-backed | Maps to `location` Point — **schema-supported** |
| Export | UI-only / mock snapshot | |

### 3.2 Election Booths — `pages/polling/ElectionBoothsPage.jsx`

| UI capability | Classification | Notes |
|---------------|----------------|-------|
| Table booth_no, election, AC, station, locality, area_type | Mock-backed | `area_type`, `ward_id` **not in** `election_booths` |
| Filters (election, area_type) | Mock client | |
| Create / Edit | Mock-backed | Requires `ps_id`; village_id schema-ok |
| Cross-election booth_history panel | Mock / **Unsupported by DB** | Deferred table `booth_history` |
| Urban ward linkage | Mock / **Unsupported** | Deferred `urban_wards` |

### 3.3 Elections — `pages/elections/ElectionsPage.jsx` + `ElectionDetailPage.jsx`

| UI capability | Classification | Notes |
|---------------|----------------|-------|
| List year/type/name | Mock-backed | Schema match: `election_id, election_year, election_type, election_name` |
| Detail: booth counts, nominations | Mock-backed | Aggregates computable from live FKs |
| Create / Edit | Mock-backed | Unique `(election_year, election_type)` exists |
| Delete | Risky / UI | Historical booths/results FK dependents |

### 3.4 Parties — `pages/parties/PartiesPage.jsx`

| UI capability | Classification | Notes |
|---------------|----------------|-------|
| List name/abbreviation | Mock-backed | Schema match |
| Create / Edit | Mock-backed | Unique name + abbreviation |
| Delete | Risky | May be referenced by candidates / results semantics |

### 3.5 Candidates — `pages/candidates/CandidatesPage.jsx`

| UI capability | Classification | Notes |
|---------------|----------------|-------|
| Nominations table keyed by `election_candidate_id` | Mock-backed; **ID shape mismatch** | Live PK is `(election_id, ac_no, candidate_id)` |
| Create / Edit nomination | Mock-backed | Mock stores party_id on nomination; live party is on `candidates.party_id` |
| Votes received | Mock-backed | Column exists on `election_candidates` |

### 3.6 Booth Results — `pages/results/ResultsPage.jsx`

| UI capability | Classification | Notes |
|---------------|----------------|-------|
| Result totals edit (electors, polled, valid, itemised, nota) | Mock-backed | `votes_itemised` **not in** live `booth_results` |
| Candidate-wise vote rows | Mock / **partial schema** | Live storage is party-wide columns or deferred `booth_votes` |
| Analytics reuse | Existing GraphQL (outside Root Admin) | `poll_results`, `election_years` in `backend/app/graphql.py` / `data.py` |

### 3.7 Bulk Imports — `pages/imports/ImportsPage.jsx`

| UI capability | Classification | Notes |
|---------------|----------------|-------|
| Batch history | Mock-backed | Live `import_batches` lacks `source_file`, row counters, `completed_at` |
| CSV preview / validate | Mock client | Staging table columns are TEXT-oriented |
| Commit import | Mock-backed | Must not call `refresh_database.py` |
| Statuses `COMPLETED_WITH_WARNINGS`, `STAGING_REVIEW` | Mock | Live check allows `loading|validated|completed|failed` only |

### 3.8 Data Quality — `pages/data-quality/DataQualityPage.jsx`

| UI capability | Classification | Notes |
|---------------|----------------|-------|
| Issue list / severity / resolve | Mock + client `computeDataQualityIssues` | Several checks reference non-columns (`station_code`, `area_type`, `ward_id`) |
| Scores / open counts | Hardcoded unavailable on live dashboard | `qualityAvailable: false` |

### 3.9 Audit Logs — `pages/audit-logs/AuditLogsPage.jsx`

| UI capability | Classification | Notes |
|---------------|----------------|-------|
| List / filter / search / detail drawer / JSON export | Mock-backed | Live table + writers exist; **no list endpoint** |
| Edit / Delete | Correctly absent | Must remain unsupported |

### 3.10 Settings — `pages/settings/SettingsPage.jsx`

| Setting | Classification |
|---------|----------------|
| Simulated API latency | Frontend-only / mock |
| Auto-record simulated audit | Frontend-only / mock |
| Strict geometry validation | Frontend preference (Phase 1 GIS already validates server-side) |
| Export demo snapshot | Demo-only |
| Reset all demo data | Demo-only — must never hit production |
| DB credentials / JWT / API keys | Not shown (correct) — must not be added |

---

## 4. Existing API inventory

### Root Admin REST (`/api/root-admin`) — verified in `router.py`

| Area | Methods | Status |
|------|---------|--------|
| Roles / Users / block / password / sessions | GET/POST/PATCH/PUT | Live (Phase 1) |
| Dashboard summary | GET `/dashboard/summary` | Live counts + recent audit slice |
| Districts | GET list/detail, PATCH; POST 501 | Live |
| Constituencies | GET/POST/PATCH | Live |
| Localities (villages) | GET/POST/PATCH | Live |
| Boundaries | GET list/detail; POST/PATCH 501 | Read-only |
| Polling / Elections / Parties / Candidates / Results / Imports / DQ / Audit list / Settings | — | **Missing** |

### Analytics GraphQL (reuse candidates)

| Field | Use for Phase 2 |
|-------|-----------------|
| `poll_results` | Read-only booth/party aggregates (not Root Admin CRUD) |
| `election_years` | Election year discovery |

### Audit writers (no list API)

- `services/audit.py`: `record_user_audit`, `record_admin_audit`
- Called from `users.py` and Phase 1 `geography.py` (and GIS as applicable)
- Dashboard embeds last N audit rows only (`activity_limit=8`)

### Import / refresh (ops, not Root Admin HTTP)

- Staging schema: `import_batches`, `staging_election_csv`
- Production refresh: `scripts/database/refresh_database.py` (explicit approvals; disposable/local only for rehearsal)

---

## 5. Missing API inventory (proposed; not implemented)

For every Phase 2 page, prioritize reuse of existing patterns: Root Admin JWT dependency, single `AsyncSession`, bounded `limit/offset`, `record_admin_audit` on mutations.

### Polling Stations

| UI action | Required endpoint | Method | Source | Complexity |
|-----------|-------------------|--------|--------|------------|
| List + search + paginate | `/api/root-admin/polling-stations` | GET | `polling_stations` ⋈ `ac` | M |
| Detail | `/api/root-admin/polling-stations/{ps_id}` | GET | same | S |
| Create | same collection | POST | `ps_id,ac_no,name,location` | M |
| Update | `.../{ps_id}` | PATCH | name/location/ac_no | M |
| Delete | — | — | Block unless orphan check | H / policy |
| Geo update | PATCH location WKT/GeoJSON | PATCH | PostGIS Point 4326 | M |

### Election Booths

| UI action | Required | Notes |
|-----------|----------|-------|
| List filter by election/ac | GET `/election-booths` | Join stations/villages |
| Create/Update | POST/PATCH | Persist `election_id,ac_no,booth_no,ps_id,village_id,source_*` only |
| History lineage | — | Blocked until `booth_history` approved |
| Urban ward | — | Blocked until `urban_wards` approved |

### Elections / Parties / Candidates

| Module | List | Detail | Create | Update | Delete |
|--------|------|--------|--------|--------|--------|
| Elections | GET `/elections` | GET `/{id}` + counts | POST (guarded) | PATCH metadata | Soft-block if booths/results exist |
| Parties | GET `/parties` | GET `/{id}` | POST | PATCH | Block if candidates reference |
| Candidates | GET `/candidates` + GET `/election-candidates` | composite key | POST both layers | PATCH | High risk |

### Booth Results

| Action | Required | Auth/Audit |
|--------|----------|------------|
| List by election/ac/booth | GET `/booth-results` | Root admin; read |
| Party-wide votes display | Return `votes_*` + shares; optional NF expand via compatibility | Read |
| Edit totals / party votes | PATCH only with explicit policy + audit | **Sensitive** |
| Candidate-wise votes | Unsupported without `booth_votes` population | Block or read-only if NF present |

### Bulk Imports

| Action | Required | Hard rule |
|--------|----------|-----------|
| List batches | GET `/import-batches` | Map live statuses only |
| Upload → staging | POST multipart → insert `staging_election_csv` | Transactional |
| Validate dry-run | POST `.../validate` | No production writes beyond staging |
| Commit | POST `.../commit` | Promote staging → electoral tables; audit |
| Rollback | POST `.../abort` or status `failed` | Staging only |
| Production refresh | **Forbidden** in Root Admin | Ops runbook only |

### Data Quality

| Action | Required |
|--------|----------|
| Summary metrics | GET `/data-quality/summary` |
| Issue page | GET `/data-quality/issues?cursor=` |
| Resolve | Prefer fix via entity APIs; optional acknowledge table (**needs approval** if new) |

### Audit Logs

| Action | Required |
|--------|----------|
| List/filter/paginate | GET `/audit-logs` |
| Detail | GET `/audit-logs/{audit_id}` |
| Export | GET with hard row cap |
| Mutate | **Never** |

### Settings

| Action | Required |
|--------|----------|
| Persist console prefs | Optional localStorage / no API |
| System config | Out of scope without approved settings store |

---

## 6. Database table and relationship mapping

```
districts 1──* ac 1──* villages
                 │
                 ├──* polling_stations (uq: ac_no + name)
                 │         ↑
                 │         │ ps_id (nullable)
elections 1──* election_booths *──? villages
                 │
                 └──1 booth_results (PK booth_id)

parties 1──* candidates
elections × ac × candidates → election_candidates
  PK (election_id, ac_no, candidate_id)

import_batches 1──* staging_election_csv
root_admins 1──* root_admin_audit_logs
```

**Deferred / not registered as legacy tables** (verified `test_legacy_baseline.py`): `states`, `urban_wards`, `booth_votes`, `booth_history`.

**Unique / index highlights (verified catalog):**
- `uq_polling_station_ac_name`
- `idx_booths_election_ac`
- `uq_election_booth_source_row` (partial, when source_file/line present)
- Audit indexes on `created_at`, `target_user_pid`
- GIS gist indexes on districts/ac/villages/boundaries — **no gist on `polling_stations.location`** in catalog (`spatial_index=False`)

---

## 7. Mock dependency inventory

| Mock file | Seeds | Consumed by |
|-----------|-------|-------------|
| `mocks/polling.js` | stations, booths, boothHistory, urbanWards | Polling pages, DQ |
| `mocks/elections.js` | elections, parties, candidates, election_candidates, booth_results, booth_votes | Elections/parties/candidates/results |
| `mocks/operations.js` | import_batches, staging_rows, audit_logs, console settings | Imports/DQ/audit/settings |
| `mocks/geography.js` / `users.js` | Phase 1 largely superseded by live API | Residual mock fallbacks if any |
| `mocks/mockRepository.js` | In-memory mutate + simulated audit + latency | All mock adapters |

**UI fields present in mocks but absent from live schema:**  
`station_code`, `address`, `normalized_name`, `identity_disambiguator`, `created_at` (stations); `ward_id`, `area_type`, `station_name_override` (booths); `booth_history`; `election_candidate_id` surrogate; `votes_itemised`; import `source_file`/`total_rows`/`imported_rows`/`failed_rows`/`completed_at`; statuses outside check constraint; settings object.

---

## 8. CRUD feasibility matrix

| Entity | List | Create | Update | Delete | Notes |
|--------|------|--------|--------|--------|-------|
| polling_stations | Yes | Yes | Yes (name/location/ac) | Conditional | Enforce `uq_polling_station_ac_name`; location nullable |
| election_booths | Yes | Yes | Yes (ps/village/booth_no) | Conditional | booth_no is TEXT; UI uses number |
| elections | Yes | Yes | Yes (name/type/year) | Dangerous | FK from booths/batches |
| parties | Yes | Yes | Yes | Dangerous | Unique name/abbrev |
| candidates | Yes | Yes | Yes (name/party_id) | Dangerous | |
| election_candidates | Yes | Yes | Yes (votes_received) | Dangerous | Composite PK |
| booth_results | Yes | Rare | Policy-gated | Forbidden default | Historical integrity |
| import_batches | Yes | Via import flow | Status transitions | No | Check constraint statuses |
| staging_election_csv | Yes (by batch) | Via upload | Fix-up optional | On abort | |
| root_admin_audit_logs | Yes | System only | **No** | **No** | |
| urban_wards / booth_history / booth_votes | No | No | No | No | Deferred |

---

## 9. Schema limitations

1. **Polling station metadata gap:** UI needs `station_code` / `address`; DB has only `name` + optional Point.  
2. **Booth locality model:** Rural `village_id` OK; urban `ward_id` / `area_type` unsupported.  
3. **No booth_history:** Cross-election lineage UI cannot be DB-backed.  
4. **booth_results wide schema:** Party columns fixed set (BJP, RLD, Samajwadi, BSP, INC, AAP, AIMIM, IND, ASP, NOTA, other_nota). Not arbitrary parties.  
5. **booth_votes deferred:** Candidate-wise booth votes require NF data load + approval; compatibility layer prefers NF when present (`database_compatibility.py`).  
6. **election_candidates PK:** No `election_candidate_id`; party not stored on nomination row.  
7. **import_batches lean:** No file name or row counters; status enum narrower than mock.  
8. **polling_stations.location** lacks GiST index in frozen catalog — spatial admin filters may be slow at scale.  
9. **Dashboard already documents** `urbanWardsAvailable: false`, `qualityAvailable: false`.

---

## 10. Missing source-data inventory

*(Cannot verify row contents without DB access — unresolved.)*

| Question | Why it matters | How to verify (read-only) |
|----------|----------------|---------------------------|
| Are `parties` / `candidates` / `election_candidates` populated? | Parties/Candidates modules may show empty | `SELECT count(*)` on each |
| Share of booths with `ps_id IS NULL` | Station mapping DQ | Count null FK |
| Share of stations with `location IS NULL` | Geo completeness | Count null geometry |
| Is `booth_votes` present and non-empty? | Candidate-level results | `to_regclass` + exists (compat already does this) |
| Duplicate booth_no per (election_id, ac_no) | DQ + unique policy | Group-by having count>1 |
| import_batches historical rows | Imports history UI | Count + status distribution |

**Rule:** Do not fabricate party/candidate identities to fill gaps.

---

## 11. Security and performance findings

### Security (verified + recommendations)

| Finding | Class | Detail |
|---------|-------|--------|
| Root Admin routes already JWT-gated | Verified pattern | Reuse `dependencies.py` for Phase 2 |
| Audit writers omit secrets | Verified | Continue redacting passwords in snapshots (`users._snapshot_for_audit`) |
| Results mutations are sensitive | Recommendation | Require reason + audit; prefer read-only initially |
| Import commit is privileged | Recommendation | Root-admin only; dry-run default; no refresh script exposure |
| Settings must not expose credentials | Verified UI / recommendation | Keep out of API |
| Audit immutable | Recommendation | No PATCH/DELETE endpoints |

### Performance / pool

| Finding | Class | Detail |
|---------|-------|--------|
| Default pool ceiling 3 | Verified | `session.py` / README `DB_POOL_MAX_SIZE=3` |
| Dashboard uses one session + sequential COUNTs | Verified | `dashboard.py` — good pattern to copy |
| Unbounded mock “list all” | Verified frontend | Live APIs must paginate |
| Heavy joins (booths ⋈ results ⋈ stations) | Recommendation | Covering indexes; avoid N+1; no full GeoJSON dumps |
| Missing station location GiST | Verified catalog | Additive index would be class D if required |
| GraphQL analytics already joins booth_results | Verified | Prefer reuse for read aggregates rather than duplicating heavy SQL |

---

## 12. Proposed API contracts (summary)

Common:
- Auth: `Authorization: Bearer <root_admin_jwt>`
- Pagination: `limit` (default 25, max 100), `offset` or cursor
- Errors: 401/403/404/409 (unique), 422 validation
- Mutations: write `root_admin_audit_logs` via `record_admin_audit` with `entity_type`/`entity_id` in JSON

**Example — Polling station list item (schema-accurate):**
```json
{
  "ps_id": 4001,
  "ac_no": 50,
  "ac_name": "…",
  "name": "Govt. Primary School …",
  "location": { "type": "Point", "coordinates": [77.19, 29.04] },
  "booth_count": 2
}
```
Omit `station_code`/`address` until migration approved.

**Example — Booth result read (wide):**
```json
{
  "booth_id": 8001,
  "election_id": 2,
  "ac_no": 50,
  "booth_no": "14",
  "electors": 1120,
  "votes_polled": 784,
  "valid_votes": 778,
  "votes_bjp": 300,
  "votes_rld": 250,
  "votes_nota": 6,
  "votes_other_nota": 6
}
```

**Example — Import batch (live-shaped):**
```json
{
  "batch_id": 101,
  "election_id": 2,
  "started_at": "…",
  "status": "completed"
}
```
Row counters / source_file require schema extension or derivation from staging.

---

## 13. Required schema changes (if any) — approval gated

| Change | Class | Justification | Impact | Preservation risk |
|--------|-------|---------------|--------|-------------------|
| Add nullable `station_code`, `address` to `polling_stations` | D | UI operational metadata | Additive columns + optional unique on station_code | Low if nullable |
| Add GiST on `polling_stations.location` | D | Spatial admin queries | Index only | Low |
| Introduce `urban_wards` + booth `ward_id`/`area_type` | D + E | Urban locality UI | New table + FK | Medium; needs source data |
| Introduce `booth_history` | D + E | Cross-election lineage | New table | Medium |
| Load/populate `booth_votes` | C/ops | Candidate-wise results | Data load, not necessarily DDL | High if dual-written with wide columns |
| Extend `import_batches` with file name / counters / completed_at | D | Import UX parity | Additive | Low |
| Widen import status check | D | Match review workflow | Constraint change | Low–medium |
| Settings table | E | Not justified by current page | Avoid | — |

**No schema changes were executed in this audit.**

---

## 14. Prioritized Phase 2 implementation roadmap

### Wave 0 — Dependencies on Phase 1 (do not race)

- Stable Root Admin auth + session lifecycle.
- `record_admin_audit` API frozen.
- Dashboard count keys already include Phase 2 entities — keep compatible.
- Avoid conflicting edits to `rootAdminApi.js` while Phase 1 geography lands; feature-flag or branch-isolate Phase 2 adapters.

### Wave 1 — Read-only APIs (parallelizable)

1. **Audit Logs list/detail** (A) — backend only + thin frontend swap.  
2. **Elections list/detail** with booth/result counts (A).  
3. **Parties list** (A).  
4. **Polling stations list/detail** (A core columns).  
5. **Election booths list** (A/C).  
6. **Booth results list** wide-column read (B); optionally proxy/wrap analytics queries.

### Wave 2 — Low-risk mutations

7. Elections create/update (no delete).  
8. Parties create/update (no delete).  
9. Polling station create/update (name/location).  
10. Booth FK repair (ps_id/village_id) with audit.

### Wave 3 — Sensitive / staged

11. Safe import: upload → staging → validate → commit (A tables; E workflow).  
12. Server-side Data Quality metrics (B).  
13. Candidates / election_candidates after source-data verification (C).  
14. Booth result edits only if product mandates (policy + audit).

### Wave 4 — Explicit approvals

15. Schema additives for station_code/address, import counters, urban wards, booth_history, booth_votes population.  
16. Settings: keep demo-local unless product requires persisted non-secret prefs.

### Per-task template (apply to each)

- Backend: router + service + schemas + tests + audit on write  
- Frontend: replace mock adapter; hide unsupported fields; pagination  
- DB: none unless Wave 4  
- Security: root-admin dependency; pagination caps; redaction  
- Validation: FK existence; unique constraints; geometry SRID 4326  
- Acceptance: live data on page; mock path removed for that module; audit row for mutations  
- Phase 1 dep: auth + audit helper + no router conflicts  

---

## 15. Parallel implementation recommendations

| Lane | Modules | Independent if |
|------|---------|----------------|
| Lane A | Audit Logs | Yes (table + writers exist) |
| Lane B | Elections + Parties | Yes (after Wave 0) |
| Lane C | Polling Stations + Election Booths | Yes; share AC/station joins |
| Lane D | Booth Results (read-only) | Yes; coordinate with analytics SQL reuse |
| Lane E | Bulk Imports + Data Quality | Coupled to each other; after C read APIs |
| Lane F | Candidates | After Parties + source-data check |
| Lane G | Settings | Trivial; no backend or localStorage only |

**Do not parallelize** schema migrations with Lane E/F until approvals land.

---

## 16. Evidence index

| Topic | Path |
|-------|------|
| Snapshot commit | `git rev-parse` → `9c7ce038…` / branch `development` |
| Alembic head | `packages/electoral_db/migrations/versions/legacy_20261210_04_root_admin.py` |
| Frozen schema | `packages/electoral_db/src/electoral_db/legacy_catalog.py` L32–257 |
| Baseline SQL | `packages/electoral_db/migrations/baseline.sql` (tables cited above) |
| Deferred tables | `packages/electoral_db/tests/test_legacy_baseline.py` L68–74 |
| Compatibility / booth_votes | `packages/electoral_db/src/electoral_db/database_compatibility.py` |
| Pool defaults | `packages/electoral_db/src/electoral_db/session.py`; `packages/electoral_db/README.md` |
| Root Admin router | `backend/app/root_admin/router.py` |
| Dashboard live counts | `backend/app/root_admin/services/dashboard.py` L57–143 |
| Audit service | `backend/app/root_admin/services/audit.py` |
| Audit table | `packages/electoral_db/src/electoral_db/auth_catalog.py` L68–90 |
| Frontend adapter split | `frontend/src/modules/root-admin/services/rootAdminApi.js` |
| Mocks | `frontend/src/modules/root-admin/mocks/{polling,elections,operations}.js` |
| Phase 2 pages | `frontend/src/modules/root-admin/pages/{polling,elections,parties,candidates,results,imports,data-quality,audit-logs,settings}/` |
| GraphQL reuse | `backend/app/graphql.py` (`poll_results`, `election_years`); `backend/app/data.py` |
| Refresh safety | `scripts/database/README.md`, `scripts/database/refresh_database.py` |
| No local DB env | Missing `backend/.env`, `packages/electoral_db/.env` |

### Unresolved blockers

1. **No read-only DB session** in this workspace → cannot confirm row populations, null rates, or duplicate booth statistics.  
2. **Phase 1 in-flight dirty tree** → contracts above must be re-diffed against Phase 1 merge before coding Phase 2.  
3. **Business policy** for booth_results mutation, election/party deletion, and import commit promotion not specified.  
4. **Schema additives** (station_code, urban wards, booth_history, import counters) require explicit approval.  
5. **NF booth_votes / candidate coverage** unknown without data inspection.

---

## Final verdict

**PHASE 2 API INTEGRATION AUDIT COMPLETE**

Phase 2 should not be implemented until this report is approved, Phase 1 merges/stabilizes, and unresolved DB/source-data blockers above are cleared or explicitly accepted.
