export const TABS = [
  { id: "overview", label: "Overview" },
  { id: "jobs", label: "Jobs" },
  { id: "review", label: "Review" },
  { id: "history", label: "History" },
];

export const TERMINAL_JOB_STATUSES = new Set(["completed", "failed", "cancelled"]);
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