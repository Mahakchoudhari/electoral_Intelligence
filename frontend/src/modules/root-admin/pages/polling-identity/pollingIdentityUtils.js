export const TABS = [
  { id: "overview", label: "Overview" },
  { id: "jobs", label: "Jobs" },
  { id: "review", label: "Review" },
  { id: "history", label: "History" },
];

export const TERMINAL_JOB_STATUSES = new Set(["completed", "failed", "cancelled"]);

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
  const mode = job.ai_mode || "hybrid";
  const labels = {
    deterministic: "Deterministic scan",
    hybrid: "Hybrid scan",
    full_ai: "Full AI investigation",
  };
  return `Polling Identity — ${labels[mode] || mode}`;
}

export function jobStatusTone(status, cancelRequested) {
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
export function humanizeJobError(raw) {
  if (!raw || typeof raw !== "string") return { title: "Job failed", detail: "Unknown error.", action: null };
  const text = raw;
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
  return {
    title: "Apply job failed",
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