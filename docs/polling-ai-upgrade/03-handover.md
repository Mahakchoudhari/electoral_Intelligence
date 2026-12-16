# Implementation handover

Implemented locally; not deployed or production-approved. No repository migration
was added. No Neon, Supabase or NEW_PRE_PROD data was changed. An old local dev
copy was cloned to `polling_ai_upgrade_test` on port 55433; missing existing pipeline
columns/tables were prepared there before the later no-schema-change instruction.
The clone and its restricted test role remain available. Temporary browser services
were stopped and the browser harness was removed when browser testing was prohibited.

## Architecture

```mermaid
flowchart LR
  UI[Root Admin] --> API[Existing API and Postgres queue]
  API --> W[Existing leased worker]
  W --> E[Legacy encoding repair and bounded context pages]
  E --> AI[Shared AiProviderFactory and batched versioned interpretation]
  AI --> V[Strict correlation/schema validation and AC village matching]
  V --> P[Idempotent draft proposals]
  P --> R[Human review and approval]
  R --> A[Transactional apply with source locks]
  A --> H[Existing audit snapshots and rollback]
```

New code: `ai_contract.py`, `ai_batch.py`, `ai_proposals.py`. Existing worker,
provider factory, scan runner, API, correction service and Root Admin page were
updated. Exact prompts and JSON schema are in the adjacent files.

## Behaviour and compatibility

* `ai_first` and `deep_ai` are explicit API modes; stored `ai_mode` maps to existing
  `full_ai`, while JSON payload preserves the chosen mode. Existing deterministic,
  hybrid and full_ai semantics remain available. UI recommends AI first.
* Worker injects one provider factory across jobs and retries. SDK adapters reuse
  clients; shutdown closes them. Health/cooldown, concurrency and request pacing
  are process-scoped. Project identity cannot be inferred from API keys: quota
  cooldown conservatively covers the provider/model rather than rotating keys to
  bypass it. Authentication failures may try another credential.
* Batches default to 20 and split by input size. Malformed batches split down to
  individual records. Missing, duplicate or unexpected IDs invalidate responses.
* Page size is bounded at 100 stations. Interpretation checkpoints and usage
  reservations survive restart; proposal writes and resume cursors commit together.
  Successful split results are checkpointed before subsequent provider requests.
* Deep AI verifies uncertain interpretations; disagreements remain review items.
* Cache keys include prompt version, effective provider/model and source context.
  The worker cache is bounded; checkpoints are durable, cross-job cache is in memory.
* Provider unavailability uses the existing queued/next_run_at fields and an explicit
  rate-limited phase/result. Automatic attempts are bounded; manual Resume preserves
  usage and starts a fresh job deadline.
* Raw names, decoded text, field decisions, uncertainty, provenance and rationale
  remain in proposal evidence. Null is distinct from keep/set/remove. Proposed
  removals are investigation items. No AI identifiers determine relationships.
* Exact existing-village matching only; conflicting/ambiguous matches require
  investigation. Multi-booth room ambiguity does not fan out one room to all booths.
* Source checks lock target rows before apply, including originally null room labels.
  No official booth IDs, results, geometry or new geographical entities are modified.

## Focused verification

* Offline contract/provider/retry/parser/worker tests passed during implementation.
* API smoke tests passed using asynchronous ASGI transport. Synchronous TestClient
  stalled in this environment; its thread-portal trace was diagnosed and avoided.
* Clone workflow passed: HTTP 429 injection, fresh worker/provider instance, durable
  checkpoints without re-sending successful records, approval, apply and rollback.
* Frontend build passed. Targeted lint passed with the existing
  `react-hooks/set-state-in-effect` rule disabled; six violations of that rule were
  also confirmed in the original page. No lint configuration was weakened.
* Two unchanged Kruti repair tests fail their existing decode expectations; decoding
  rules were not altered to force those samples to pass.
* Mock transport benchmark: 100 records required 100/10/5/3 calls for configured
  sizes 1/10/20/50. Size 50 was further split by input limits. These are not accuracy
  or real network latency measurements (`mock-benchmark.json`).
* Live Gemini probe: first request returned 429; stopped after one request, with
  fallback disabled (`live-benchmark.json`). No real accuracy comparison is claimed.

## Configuration and restart

Keep the existing worker's DATABASE_URL pointed at an explicitly approved environment.
No migration is needed for this change when the existing pipeline schema is present.

```dotenv
GIS_AI_ENABLED=true
GIS_AI_PROVIDER=gemini
GEMINI_API_KEYS=<comma-or-newline-separated keys>
GEMINI_MODEL=gemini-3.1-flash-lite
GIS_AI_MAX_CONCURRENCY=3
GIS_AI_MAX_PROMPT_CHARS=18000
GEMINI_RPM=10
GEMINI_TPM=100000
GIS_AI_FALLBACK_ENABLED=false
```

Use actual project limits for RPM/TPM. Optional OpenAI fallback requires explicit
`GIS_AI_FALLBACK_ENABLED=true`, `OPENAI_API_KEYS`, `OPENAI_MODEL`, and suitable
`OPENAI_RPM`/`OPENAI_TPM`. Requests reserve estimated token/cost budgets including
retries and fallback; unknown model prices fail closed. Prices remain estimates,
not a guarantee about the provider invoice. Gemini 3.1 Flash-Lite estimates use
$0.25/M text input and $1.50/M output, checked against
https://aistudio.google.com/docs/pricing#gemini-3.1-flash-lite . Project-level limits:
https://aistudio.google.com/docs/rate-limits .

Restart the backend API and GIS worker, then rebuild/restart the frontend. No
service was deployed during implementation. Use one AI worker process for now;
multiple replicas require shared quota coordination before rollout.

## Manual verification

1. Open Root Admin → Polling Infrastructure → Polling Identity
   (`/root-admin/polling/identity`). Select a district and AC in an isolated environment.
2. Choose AI first, Gemini/model, batch size 20 and a small USD limit. Start scan.
3. On Jobs, inspect stage, request/token/cache metrics and progress. No station name
   should change before approval and application. On quota exhaustion, expect a
   rate-limited waiting phase instead of repeated calls through all keys.
4. Cancel an active scan. Resume it from Jobs; saved successful interpretations
   should not be requested again. Restart the worker during a scan and verify
   lease recovery and preserved proposals.
5. Review side-by-side current/proposed values, original source, decoded text,
   rationale and evidence. Edit a draft station/room name or supply AI retry notes.
   Save edits for subsequent approval; neither action automatically applies changes.
6. Select an eligible proposal, enter `APPLY AC <number>`, approve and apply it.
   Check that only its intended name/association changes. Review items must remain
   blocked from bulk application.
7. Open History and rollback using `ROLLBACK AC <number>`. Verify restoration.

Relevant authenticated endpoints (prefix `/api/root-admin/polling-identity`):

* GET `/config`: modes, defaults and safe provider configuration.
* POST `/jobs`: 202 queued job. Example body:
  `{"scope_type":"ac","ac_no":11,"ai_mode":"ai_first","batch_size":20,"max_cost_usd":1}`.
* GET `/jobs/{id}`: progress, phase, safe metrics; internal record checkpoints hidden.
* POST `/jobs/{id}/cancel`, POST `/jobs/{id}/resume`: cancellation/checkpoint resume.
* GET `/proposals?ac_no=11`: paginated drafts.
* PATCH `/proposals/{id}`: `{"value":"PRIMARY SCHOOL RAMPUR","reason":"Manually checked against source"}`.
* POST `/proposals/{id}/retry-ai`: optional provider/model/notes, 202 worker job.
* Existing `/proposals/approve`, `/apply`, `/rollback`: approval/apply/history flow.

Monitor ai_metrics provider_requests/tokens/reserved_cost_usd/schema_failures/
failed_records, provider diagnostics http_429/retry_count/cooldown, lease heartbeat
and existing pool warnings. Source/collision failures must leave authoritative data
unchanged.

## Remaining limitations / rollout gates

* Gemini quota currently blocks real multilingual accuracy, latency and per-AC cost
  comparison. An expert-labelled representative AC benchmark remains pending.
* Token construction/reservations use conservative character estimates rather than
  a model tokenizer. Cost and token accounting for malformed/retried SDK responses
  can differ from supplier billing; reservations are intentionally conservative.
* Distributed quota coordination and strict cross-job fair scheduling are not
  implemented. Existing Redis dispatch is preserved; it is not a quota coordinator.
* Some deterministic paths still perform per-station village/spatial queries.
  AI-first shares the village catalog within each page. Detailed per-stage query,
  memory and manual-correction-rate instrumentation remains incomplete.
* Informational geography/encoding cases still require explicit investigation;
  manual edit supports actionable station/room proposals, not arbitrary relationships.
* Live UI verification remains for the user. Do not call this production-ready until
  quota recovery, labelled comparisons, manual UI verification and rollout approval.

Rollback deployment: drain jobs, restore the prior API/worker/frontend versions,
keep database history/checkpoints, and use the existing proposal rollback workflow
for applied data changes. No schema rollback is required for this upgrade.
