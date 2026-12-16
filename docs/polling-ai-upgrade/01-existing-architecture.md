# Existing architecture audit (before implementation)

Inspected 2026-12-16; repository code only. No remote database or deployment accessed.

## Execution path

Root Admin PollingIdentityPage → polling_identity routes → PostgresIdentityQueue
→ dedicated GisWorkerOrchestrator → execute_claimed_job → scan_ac → script_repair
→ deterministic parser + village resolver → conditional single-record AI
→ draft_proposals_for_finding → human approval → corrections.apply → snapshot/rollback.

The queue already has durable Postgres jobs, lease/fencing tokens, heartbeat,
cancellation, attempts, next_run_at and optional Redis/BullMQ dispatch. Redis is
already supported, but the checked-in Railway worker file does not specify replica
count. Actual replica topology is unverified. No new queue is justified by this audit.

## Findings

* Orchestrator owns ai_factory, but does not inject it into identity jobs.
  ai.parse_with_ai_outcome constructs a factory per record, losing key health state.
* Factory shuffles keys and marks exhausted keys permanently within its lifetime;
  no reset/cooldown distinction, project grouping or shared request pacing exists.
* Gemini/OpenAI generate_structured create and close SDK clients every call.
* Hybrid only calls AI for ambiguous/confidence < .75; full_ai only sees findings
  already selected by deterministic rules. Clean-looking misspellings are excluded.
* scan_ac loads an entire AC and resolves villages per station; district execution
  retains findings for every AC. Drafting and progress persistence are per record.
* Claimed-job recovery deletes the job's drafts and recomputes all findings.
* Change-aware reuse is not keyed by prompt/model/mode and copies proposal rows;
  active correction uniqueness makes blind copying unsafe.
* Separate script-decode, Hindi-split and AI paths can propose competing names.
* Existing AI prompt is a short extraction prompt, not a multilingual correction
  contract. No batch correlation validation or field-level uncertainty exists.
* Linked village is passed as context; deterministic suffix stripping may trust it.
* Existing JSONB payload/result/evidence/preview can carry new versioned data without
  a migration. ai_mode CHECK only accepts deterministic/hybrid/full_ai; new explicit
  modes must map to stored modes and retain their real name in payload.
* Proposal kinds include legacy locality wording. Current relationships use villages;
  no geographical tables should be recreated. Informational unresolved_encoding and
  investigate_village_conflict proposals cannot be applied.
* Approval/apply already checks status, source drift, conflicts, TTL and name collisions,
  and retains snapshots for rollback. Preserve those checks and immutable ECI IDs.
* UI and APIs already expose scan/retry/approval/apply/history with pagination.
  Manual proposal field-edit support needs verification; AI retry is not equivalent.

## Validation boundary

No empirical accuracy/cost baseline exists yet. Mock results are not a manually
verified AC benchmark. Deployment readiness requires isolated database integration,
human-labelled multilingual samples and real browser verification.
