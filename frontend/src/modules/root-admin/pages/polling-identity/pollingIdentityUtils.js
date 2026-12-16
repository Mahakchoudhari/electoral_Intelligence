export const TABS = [
  { id: "overview", label: "Overview" },
  { id: "jobs", label: "Jobs" },
  { id: "review", label: "Review" },
  { id: "needs_review", label: "Needs review" },
  { id: "history", label: "History" },
];

/** Single product strategy — backend `adaptive_ai` (context-aware batch AI). */
export const CORRECTION_STRATEGY = "adaptive_ai";
export const CORRECTION_STRATEGY_LABEL =
  "AI-first context-aware batch correction";
/** Product intent for adaptive batches; server may cap lower until Codex raises limits. */
export const DEFAULT_BATCH_TARGET = 30;
export const DEFAULT_SPEND_LIMIT_USD = 0.5;

/** Proposal kinds supported for Review / History filters (V2-inclusive). */
export const PROPOSAL_KIND_FILTER_OPTIONS = [
  { value: "normalize_station_name", label: "Rename station" },
  { value: "set_booth_name", label: "Booth name" },
  { value: "link_booth_locality", label: "Link booth" },
  { value: "link_station_locality", label: "Link station" },
  { value: "set_locality_type", label: "Locality type" },
  { value: "investigate_village_conflict", label: "Village conflict" },
  { value: "unresolved_encoding", label: "Unresolved encoding" },
];

/** GET /ac/{ac}/breakdown returns `by_kind` as an array of { kind, count }. */
export function normalizeBreakdownByKind(byKind) {
  if (!byKind) return {};
  if (Array.isArray(byKind)) {
    return byKind.reduce((acc, row) => {
      const kind = row?.kind;
      if (!kind) return acc;
      acc[kind] = Number(row.count) || 0;
      return acc;
    }, {});
  }
  if (typeof byKind === "object") return { ...byKind };
  return {};
}

/** Batch size sent on job create: min(product target, effective server cap from GET /config). */
export function getEffectiveBatchTarget(identityConfig) {
  const advertised = Number(identityConfig?.default_batch_size);
  const hardCap = Number(identityConfig?.correction_defaults?.max_batch_size);
  let serverCap = DEFAULT_BATCH_TARGET;
  if (Number.isFinite(advertised) && Number.isFinite(hardCap)) {
    serverCap = Math.min(advertised, hardCap);
  } else if (Number.isFinite(hardCap)) {
    serverCap = hardCap;
  } else if (Number.isFinite(advertised)) {
    serverCap = advertised;
  }
  return Math.min(DEFAULT_BATCH_TARGET, serverCap);
}

export function defaultModelForProvider(identityConfig, provider) {
  if (provider === "gemini") {
    return identityConfig?.ai?.providers?.gemini?.model || "gemini-3.5-flash-lite";
  }
  if (provider === "openai") {
    return (
      identityConfig?.correction_defaults?.model ||
      identityConfig?.ai?.providers?.openai?.model ||
      "gpt-6-luna"
    );
  }
  return "";
}

export function modelOptionsForProvider(identityConfig, provider) {
  const base =
    provider === "gemini"
      ? [
          "gemini-3.5-flash-lite",
          "gemini-3.5-flash",
          "gemini-3.1-flash-lite",
          "gemini-2.5-pro",
        ]
      : ["gpt-6-luna", "gpt-4o-mini", "gpt-4.1-mini"];
  const configured =
    provider === "gemini"
      ? identityConfig?.ai?.providers?.gemini?.model
      : identityConfig?.correction_defaults?.model ||
        identityConfig?.ai?.providers?.openai?.model;
  return [...new Set([configured, ...base].filter(Boolean))];
}

export function formatUsd(value, { digits = 4 } = {}) {
  if (value == null || Number.isNaN(Number(value))) return "—";
  return `$${Number(value).toFixed(digits)}`;
}

export function formatCount(value) {
  if (value == null || Number.isNaN(Number(value))) return "—";
  return Number(value).toLocaleString();
}

const SCAN_JOB_OPS = new Set(["apply_ac", "retry_ai"]);

export const TERMINAL_JOB_STATUSES = new Set(["completed", "failed", "cancelled"]);

export function isScanCorrectionJob(job) {
  if (!job) return false;
  return !SCAN_JOB_OPS.has(job.payload?.op);
}

export function isBudgetPausedJob(job) {
  const phase = job?.phase || "";
  const err = job?.error || "";
  return (
    job?.status === "failed" &&
    (/spending budget limit reached/i.test(phase) ||
      /spending budget limit reached/i.test(err) ||
      /paused — spending budget/i.test(phase))
  );
}

/** @returns {'budget'|'rate_limit'|'timeout'|'provider_unavailable'|null} */
export function getJobPauseKind(job) {
  if (!job || !isScanCorrectionJob(job)) return null;
  if (isBudgetPausedJob(job)) return "budget";
  const phase = (job.phase || "").toLowerCase();
  const pauseReason = String(
    job.result?.pause_reason ?? job.payload?.pause_reason ?? ""
  ).toLowerCase();
  if (
    job.result?.rate_limited === true ||
    pauseReason === "rate_limited" ||
    phase.includes("rate limited")
  ) {
    return "rate_limit";
  }
  if (
    pauseReason.includes("timeout") ||
    phase.includes("timed out") ||
    phase.includes("timeout")
  ) {
    return "timeout";
  }
  if (
    pauseReason === "provider_unavailable" ||
    phase.includes("provider unavailable")
  ) {
    return "provider_unavailable";
  }
  return null;
}

export function isProviderPausedJob(job) {
  const kind = getJobPauseKind(job);
  return kind === "rate_limit" || kind === "timeout" || kind === "provider_unavailable";
}

/** Scan job that should keep live polling (active, budget pause, or provider pause). */
export function shouldMonitorScanJob(job) {
  if (!job || !isScanCorrectionJob(job)) return false;
  if (job.cancel_requested && TERMINAL_JOB_STATUSES.has(job.status)) return false;
  if (job.status === "running") return true;
  if (job.status === "queued" && !job.cancel_requested) {
    return true;
  }
  if (job.status === "failed" && (isBudgetPausedJob(job) || isProviderPausedJob(job))) {
    return true;
  }
  return false;
}

/** Operator-facing job state (distinct from raw DB status). */
export function jobStatusLabel(job) {
  if (!job) return "—";
  if (
    job.cancel_requested &&
    (job.status === "queued" || job.status === "running")
  ) {
    return "Cancel requested";
  }
  const pauseKind = getJobPauseKind(job);
  if (pauseKind === "budget") return "Paused — budget";
  if (pauseKind === "timeout") return "Paused — timeout";
  if (pauseKind === "rate_limit" || pauseKind === "provider_unavailable") {
    return "Paused — provider/rate limit";
  }
  if (job.status === "queued") return "Queued";
  if (job.status === "running") return "Running";
  if (job.status === "completed") return "Completed";
  if (job.status === "failed") return "Failed";
  if (job.status === "cancelled") return "Cancelled";
  return String(job.status || "—");
}

export function jobStatusCssClass(job) {
  const label = jobStatusLabel(job);
  const map = {
    Running: "is-running",
    Queued: "is-queued",
    "Paused — budget": "is-paused is-paused-budget",
    "Paused — provider/rate limit": "is-paused is-paused-provider",
    "Paused — timeout": "is-paused is-paused-timeout",
    Failed: "is-failed",
    Completed: "is-completed",
    Cancelled: "is-cancelled",
    "Cancel requested": "is-cancelling",
  };
  return map[label] || "";
}

function readAiMetrics(job) {
  const raw = job?.result?.ai_metrics || job?.payload?.ai_metrics;
  return raw && typeof raw === "object" ? raw : null;
}

function readNumber(source, keys) {
  if (!source) return null;
  for (const key of keys) {
    if (source[key] == null || source[key] === "") continue;
    const n = Number(source[key]);
    if (!Number.isNaN(n)) return n;
  }
  return null;
}

/** Normalize backend job row for live panels — null means unavailable, never invented zero. */
export function summarizeLiveJobMetrics(job) {
  const ai = readAiMetrics(job);
  const hasAiSnapshot = Boolean(ai);

  const processed = readNumber(job?.result, ["processed_records"]) ??
    readNumber(job?.payload, ["processed_records"]);
  const total = readNumber(job?.result, ["total_records"]) ??
    readNumber(job?.payload, ["total_records"]);
  const remaining = readNumber(job?.result, ["remaining_records"]) ??
    readNumber(job?.payload, ["remaining_records"]) ??
    (total != null && processed != null ? Math.max(0, total - processed) : null);

  const proposalsFromResult = readNumber(job?.result, [
    "proposals_drafted",
    "corrections_drafted",
  ]);
  const proposalsFromPayload = readNumber(job?.payload, ["proposals_drafted"]);
  const phaseMatch = (job?.phase || "").match(/(\d+) draft correction/);
  const proposals =
    proposalsFromResult ??
    proposalsFromPayload ??
    (phaseMatch ? Number(phaseMatch[1]) : null);

  const failedStationCountPublic = readNumber(job, ["failed_station_count"]);
  const failedStations =
    readNumber(job?.result, ["failed_records"]) ??
    (hasAiSnapshot ? readNumber(ai, ["failed_records"]) : null) ??
    failedStationCountPublic;
  const successfulStations = readNumber(job?.result, ["successful_records"]);
  const unresolvedFromResult = readNumber(job?.result, ["unresolved_records"]);

  const promptTokens = hasAiSnapshot ? readNumber(ai, ["prompt_tokens"]) : null;
  const completionTokens = hasAiSnapshot ? readNumber(ai, ["completion_tokens"]) : null;
  const totalTokens =
    (hasAiSnapshot ? readNumber(ai, ["total_tokens", "tokens"]) : null) ??
    (promptTokens != null && completionTokens != null
      ? promptTokens + completionTokens
      : null);

  const usageCost =
    hasAiSnapshot
      ? readNumber(ai, ["usage_cost_usd", "estimated_cost_usd"])
      : null;
  const reservedCost = hasAiSnapshot ? readNumber(ai, ["reserved_cost_usd"]) : null;

  const maxSpend =
    job?.payload?.max_cost_usd != null ? Number(job.payload.max_cost_usd) : null;
  const availableBudget =
    maxSpend != null && usageCost != null && reservedCost != null
      ? Math.max(0, maxSpend - usageCost - reservedCost)
      : null;

  const apiRequests = hasAiSnapshot
    ? readNumber(ai, ["provider_requests", "api_requests"])
    : null;
  const schemaFailures = hasAiSnapshot ? readNumber(ai, ["schema_failures"]) : null;
  const recoveredRecords = hasAiSnapshot ? readNumber(ai, ["recovered_records"]) : null;
  const cacheHits = hasAiSnapshot ? readNumber(ai, ["cache_hits"]) : null;

  const progressPct =
    job?.progress != null
      ? Math.min(100, Math.max(0, Number(job.progress)))
      : total != null && processed != null && total > 0
        ? Math.min(100, Math.round((processed / total) * 100))
        : null;

  return {
    processing: {
      total,
      processed,
      remaining,
      percent: progressPct,
    },
    corrections: {
      proposals,
      failedStations,
      failedStationCountPublic,
      unresolvedStations:
        unresolvedFromResult ??
        (failedStations != null
          ? failedStations
          : successfulStations != null && total != null
            ? Math.max(0, total - successfulStations)
            : failedStationCountPublic),
    },
    ai: {
      provider: job.ai_provider || job.payload?.ai_provider || null,
      model: job.ai_model || job.payload?.ai_model || null,
      apiRequests,
      promptTokens,
      outputTokens: completionTokens,
      totalTokens,
      cacheHits,
    },
    cost: {
      maxSpendLimit: maxSpend,
      reservedUsd: reservedCost,
      usageUsd: usageCost,
      availableUsd: availableBudget,
      hasInFlightReservation:
        reservedCost != null && reservedCost > 0 && (usageCost == null || usageCost === 0),
    },
    reliability: {
      attempt: job.attempt ?? null,
      maxAttempts: job.max_attempts ?? null,
      schemaFailures,
      failedRecords: failedStations,
      recoveredRecords,
      pauseReason: job.result?.pause_reason ?? null,
    },
  };
}

/** Merge polled job rows into list state (by job_id), newest created_at first. */
export function mergeJobLists(existing, updates) {
  if (!updates?.length) return existing;
  const map = new Map((existing || []).map((j) => [j.job_id, j]));
  for (const row of updates) {
    if (!row?.job_id) continue;
    map.set(row.job_id, { ...map.get(row.job_id), ...row });
  }
  return [...map.values()].sort(
    (a, b) => new Date(b.created_at || 0).getTime() - new Date(a.created_at || 0).getTime()
  );
}

export function isWorkerHealthy(worker) {
  if (!worker) return false;
  if (worker.healthy === true) return true;
  if (worker.fresh_online === true) return true;
  return worker.status === "online" && !worker.heartbeat_stale;
}
export const BATCH_MAX = 200;

export function shortJobId(jobId) {
  if (!jobId) return "—";
  return jobId.length > 8 ? `${jobId.slice(0, 8)}…` : jobId;
}

export function jobDisplayTitle(job) {
  if (!job) return "Polling identity job";
  const op = job.payload?.op;
  if (op === "apply_ac") {
    const mode = job.payload?.mode === "apply_approved" ? "Apply approved" : "Approve and apply";
    return `Polling Identity — ${mode}`;
  }
  if (op === "retry_ai") {
    return "Polling Identity — AI retry (1 correction)";
  }
  const mode = job.payload?.processing_mode || job.ai_mode || CORRECTION_STRATEGY;
  if (mode === CORRECTION_STRATEGY || mode === "full_ai") {
    return `Polling Identity — ${CORRECTION_STRATEGY_LABEL}`;
  }
  const labels = {
    ai_first: "AI-first scan",
    deep_ai: "Deep AI verification",
    deterministic: "Deterministic scan",
    hybrid: "Hybrid scan",
    full_ai: "Full AI investigation",
  };
  return `Polling Identity — ${labels[mode] || mode}`;
}

export function jobStatusTone(status, cancelRequested, job = null) {
  if (job && getJobPauseKind(job)) return "warning";
  if (cancelRequested) return "warning";
  if (status === "completed") return "success";
  if (status === "failed") return "danger";
  if (status === "cancelled") return "neutral";
  if (status === "running" || status === "queued") return "info";
  return "neutral";
}

export function kindLabel(kind) {
  const map = {
    normalize_station_name: "Rename station",
    set_booth_name: "Booth name",
    set_locality_type: "Locality type",
    link_station_locality: "Link station",
    link_booth_locality: "Link booth",
    investigate_village_conflict: "Village conflict",
    unresolved_encoding: "Unresolved encoding",
    merge_duplicate_station: "Merge duplicate",
  };
  return map[kind] || kind;
}

export function previewCell(row) {
  const p = row.preview || {};
  if (row.kind === "normalize_station_name") {
    return `${p.before_station_name || "—"} → ${p.after_station_name || "—"}`;
  }
  if (row.kind === "set_booth_name") {
    return `${p.before_booth_name || "(none)"} → ${p.after_booth_name || "—"}`;
  }
  if (row.kind === "set_locality_type") {
    return `${p.before_locality_type || "—"} → ${p.after_locality_type || "—"}`;
  }
  if (row.kind === "link_station_locality") {
    const vn = p.village_name ? ` (${p.village_name})` : "";
    return `village → ${p.after_village_id || "—"}${vn}`;
  }
  if (row.kind === "link_booth_locality") {
    return `booth ${p.booth_no || "?"} → vil ${p.after_village_id || "—"}`;
  }
  if (row.kind === "investigate_village_conflict") {
    return `conflict: ${p.original_value || "—"} vs ${p.proposed_value || "?"}`;
  }
  if (row.kind === "unresolved_encoding") {
    return `unresolved: ${p.original_value || "—"}`;
  }
  if (p.decoded_unicode) {
    return `${p.before_station_name || "—"} → ${p.decoded_unicode}`;
  }
  return JSON.stringify(p).slice(0, 160);
}

export function encodingLabel(row) {
  const sr = row.evidence?.script_repair;
  if (!sr) return "—";
  return sr.encoding_type || "—";
}

export function formatWhen(iso) {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  } catch {
    return iso;
  }
}

export function isStep4BulkAction(action) {
  return (
    action === "approve_scoped" ||
    action === "apply_scoped" ||
    (typeof action === "string" && action.startsWith("batch_"))
  );
}

/** Turn worker/API errors into operator-facing copy (keep raw string in technical details). */
export function humanizeJobError(raw, job = null) {
  if (!raw || typeof raw !== "string") return { title: "Job failed", detail: "Unknown error.", action: null };
  const text = raw;
  const low = text.toLowerCase();
  const op = job?.payload?.op;
  if (
    low.includes("quota exhausted") ||
    low.includes("resource_exhausted") ||
    low.includes("exceeded your current quota") ||
    low.includes("insufficient_quota") ||
    low.includes("free_tier_requests")
  ) {
    return {
      title: "AI provider quota exhausted",
      detail: `${text} You can switch AI provider/model, wait for the quota window to reset, or edit/approve the correction manually.`,
      action: null,
    };
  }
  if (low.includes("rate-limited") || low.includes("rate limit") || /\b429\b/.test(low)) {
    return {
      title: "AI provider rate-limited",
      detail: text,
      action: null,
    };
  }
  if (low.includes("spending budget limit reached") || low.includes("budget exceeded")) {
    return {
      title: "Maximum spending limit reached",
      detail:
        "The job stopped with saved progress. Raise the maximum spending limit and resume from Jobs.",
      action: null,
    };
  }
  if (low.includes("timed out") || low.includes("timeout")) {
    return {
      title: "AI provider timeout",
      detail: text,
      action: null,
    };
  }
  if (low.includes("authentication") || low.includes("api key") || low.includes("unauthorized")) {
    return {
      title: "AI provider authentication failed",
      detail: text,
      action: null,
    };
  }
  if (low.includes("ambiguous village") || low.includes("village conflict")) {
    return {
      title: "Ambiguous village linkage",
      detail: text,
      action: "review_conflicts",
    };
  }
  if (low.includes("missing village") || low.includes("no village")) {
    return {
      title: "Missing village in catalogue",
      detail: text,
      action: "review_conflicts",
    };
  }
  if (low.includes("disabled on the worker") || low.includes("not configured")) {
    return {
      title: "AI unavailable on worker",
      detail: text,
      action: null,
    };
  }
  if (text.includes("approval expired")) {
    return {
      title: "Approval window expired",
      detail:
        "Some corrections were approved too long ago before the worker ran. Re-approve remaining items or queue a new apply job (approval timestamps refresh on enqueue).",
      action: "review_reapply",
    };
  }
  if (text.includes("already exists on AC") || text.includes("Station name")) {
    return {
      title: "Duplicate station name",
      detail:
        "Another polling station already uses this name. The worker skips or rejects that correction and continues with the rest when the latest worker is deployed.",
      action: "review_conflicts",
    };
  }
  if (text.includes("No proposals to apply") || text.includes("No approved proposals")) {
    return {
      title: "Nothing left to apply",
      detail: "All matching corrections are already applied or were skipped. Check History — you do not need to re-run for applied rows.",
      action: "history",
    };
  }
  if (text.includes("partial progress before failure")) {
    return {
      title: "Job stopped partway",
      detail:
        "Some corrections were applied before this error. Already-applied rows are not retried — queue a new apply job for the remaining approved count.",
      action: "review_reapply",
    };
  }
  if (text.includes("retries exhausted") || text.includes("Failed (retries exhausted)")) {
    return {
      title: "Retries exhausted",
      detail: "The worker retried the job several times. Check the message below, fix the cause, then queue a new apply — not a retry of already-applied rows.",
      action: "review_reapply",
    };
  }
  const fallbackTitle =
    op === "retry_ai" ? "AI retry failed" : op === "apply_ac" ? "Apply job failed" : "Job failed";
  return {
    title: fallbackTitle,
    detail: text.replace(/^HTTPException:\s*409:\s*/, "").replace(/^HTTPException:\s*/, ""),
    action: null,
  };
}

export function summarizeApplyJobResult(result) {
  if (!result || typeof result !== "object") return null;
  if (result.op !== "apply_ac") return null;
  const applied = Number(result.applied) || 0;
  const skipped = Number(result.skipped) || 0;
  const targeted = Number(result.targeted) || 0;
  return { applied, skipped, targeted };
}

/** Scan jobs: stations flagged vs draft correction rows (several per station is normal). */
const POLLING_IDENTITY_SCAN_OPS = new Set(["apply_ac", "retry_ai"]);

export function summarizeScanJobResult(job) {
  if (!job || POLLING_IDENTITY_SCAN_OPS.has(job.payload?.op)) return null;
  const r = job.result;
  if (!r || typeof r !== "object") return null;
  const stations = Number(r.stations_with_issues ?? r.findings ?? 0);
  const corrections = Number(r.corrections_drafted ?? r.proposals_drafted ?? 0);
  if (!stations && !corrections) return null;
  const perStation =
    r.corrections_per_station != null
      ? Number(r.corrections_per_station)
      : stations > 0
        ? corrections / stations
        : 0;
  return { stations, corrections, perStation };
}

export function parseScanJobPhase(phase) {
  if (!phase || typeof phase !== "string") return null;
  let m = phase.match(/(\d+)\/(\d+) stations processed · (\d+) draft correction/);
  if (m) {
    return {
      stationsDone: Number(m[1]),
      stationsTotal: Number(m[2]),
      corrections: Number(m[3]),
    };
  }
  m = phase.match(/drafted (\d+)\/(\d+) findings/);
  if (m) {
    return {
      corrections: Number(m[1]),
      stationsTotal: Number(m[2]),
      stationsDone: null,
      legacyMislabeled: true,
    };
  }
  m = phase.match(/Scan complete: (\d+) stations with issues · (\d+) corrections drafted/);
  if (m) {
    return {
      stationsTotal: Number(m[1]),
      stationsDone: Number(m[1]),
      corrections: Number(m[2]),
    };
  }
  return null;
}

export function formatStationsCorrectionsLine({
  stations,
  corrections,
  perStation,
  inProgress,
  stationsDone,
  stationsTotal,
}) {
  const fmt = (n) => (Number.isFinite(n) ? Number(n).toLocaleString() : "—");
  const corr = corrections ?? 0;
  const total = stationsTotal ?? stations ?? 0;
  const done = stationsDone ?? stations ?? 0;
  const per =
    perStation != null && Number.isFinite(perStation)
      ? perStation
      : done > 0
        ? corr / done
        : total > 0
          ? corr / total
          : 0;
  const perRounded = Math.round(per * 10) / 10;
  if (inProgress && total > 0) {
    if (stationsDone == null || stationsDone === undefined) {
      return `${fmt(corr)} corrections drafted while scanning ${fmt(total)} stations with issues`;
    }
    const runAvg = done > 0 ? Math.round((corr / done) * 10) / 10 : perRounded;
    return `${fmt(corr)} corrections from ${fmt(done)} of ${fmt(total)} stations (so far ~${runAvg} per station)`;
  }
  return `${fmt(corr)} corrections from ${fmt(total)} stations (~${perRounded} per station on average)`;
}

/** Human stage line for scan jobs (not raw worker phase). */
export function formatScanJobStage(job) {
  if (!job || POLLING_IDENTITY_SCAN_OPS.has(job.payload?.op)) return job?.phase || "—";
  const fromResult = summarizeScanJobResult(job);
  if (fromResult && (job.status === "completed" || job.status === "failed" || job.status === "cancelled")) {
    return formatStationsCorrectionsLine({ ...fromResult, inProgress: false });
  }
  const parsed = parseScanJobPhase(job.phase);
  if (parsed) {
    const inProgress = job.status === "running" || job.status === "queued";
    return formatStationsCorrectionsLine({
      stations: parsed.stationsTotal,
      corrections: parsed.corrections,
      stationsDone: parsed.stationsDone ?? parsed.stationsTotal,
      stationsTotal: parsed.stationsTotal,
      inProgress,
    });
  }
  return job.phase || "—";
}

export const SCAN_STATIONS_CORRECTIONS_HINT =
  "One station can produce several corrections (e.g. rename + encoding + booth label) — that is expected, not a bug.";

/** Structured before/after lines for review panel (multiple proposals per PS are normal). */
export function proposalReviewFields(row) {
  const p = row?.preview || {};
  const ev = row?.evidence || {};
  return {
    stationBefore: p.before_station_name ?? p.original_value ?? null,
    stationAfter: p.after_station_name ?? p.decoded_unicode ?? null,
    boothBefore: p.before_booth_name ?? null,
    boothAfter: p.after_booth_name ?? null,
    villageBefore: p.before_village_name ?? p.village_name ?? ev.village_name ?? null,
    villageAfter: p.after_village_id != null
      ? `${p.after_village_id}${p.village_name ? ` (${p.village_name})` : ""}`
      : p.proposed_value ?? null,
    duplicateWarning: Boolean(row?.has_conflict || ev.collision),
    investigationRequired: Boolean(row?.has_conflict || ev.needs_review || row?.needs_review),
  };
}

/** Compact list subtitle: station/booth/village before→after; falls back to kind-specific preview. */
export function formatProposalReviewSummary(row) {
  const f = proposalReviewFields(row);
  const parts = [];
  if (f.stationBefore != null || f.stationAfter != null) {
    parts.push(`Station: ${f.stationBefore ?? "—"} → ${f.stationAfter ?? "—"}`);
  }
  if (f.boothBefore != null || f.boothAfter != null) {
    parts.push(`Booth: ${f.boothBefore ?? "—"} → ${f.boothAfter ?? "—"}`);
  }
  if (f.villageBefore != null || f.villageAfter != null) {
    parts.push(`Village: ${f.villageBefore ?? "—"} → ${f.villageAfter ?? "—"}`);
  }
  if (!parts.length) return previewCell(row);
  return parts.join(" · ");
}
