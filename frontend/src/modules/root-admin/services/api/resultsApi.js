/**
 * Booth results client — live read + controlled corrections.
 *
 * CREATE / hard DELETE remain forbidden (API 501).
 */

import { geographySearchParams, rootAdminRequest } from "./http.js";

const CORRECTABLE_FIELDS = [
  "electors",
  "votes_polled",
  "valid_votes",
  "votes_other_nota",
  "votes_bjp",
  "votes_rld",
  "votes_samajwadi",
  "votes_bsp",
  "votes_inc",
  "votes_aap",
  "votes_aimim",
  "votes_ind",
  "votes_asp",
  "votes_nota",
];

function resultsSearchParams(params = {}) {
  const search = new URLSearchParams(geographySearchParams(params));
  if (params.election_id != null && params.election_id !== "" && params.election_id !== "ALL") {
    search.set("election_id", String(params.election_id));
  }
  return search.toString();
}

export async function listBoothResults(params = {}) {
  const query = resultsSearchParams(params);
  return rootAdminRequest(`/api/root-admin/booth-results?${query}`);
}

export async function getBoothResult(boothId) {
  return rootAdminRequest(`/api/root-admin/booth-results/${encodeURIComponent(boothId)}`);
}

export async function listResultFilterOptions() {
  return rootAdminRequest("/api/root-admin/booth-results/filter-options");
}

export async function exportBoothResults(params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.election_id != null && params.election_id !== "" && params.election_id !== "ALL") {
    search.set("election_id", String(params.election_id));
  }
  if (params.ac_no != null && params.ac_no !== "" && params.ac_no !== "ALL") {
    search.set("ac_no", String(params.ac_no));
  }
  if (params.max_rows != null) search.set("max_rows", String(params.max_rows));
  return rootAdminRequest(`/api/root-admin/booth-results/export?${search.toString()}`);
}

export async function listBoothResultCorrections(boothId, params = {}) {
  const search = new URLSearchParams();
  if (params.page != null) search.set("page", String(params.page));
  if (params.page_size != null) search.set("page_size", String(params.page_size));
  const query = search.toString();
  const suffix = query ? `?${query}` : "";
  return rootAdminRequest(
    `/api/root-admin/booth-results/${encodeURIComponent(boothId)}/corrections${suffix}`
  );
}

/**
 * Controlled PATCH correction. ``reason`` is mandatory.
 * Optional ``expected`` map enables optimistic concurrency checks.
 */
export async function correctBoothResult(boothId, payload = {}) {
  const reason = String(payload.reason || "").trim();
  if (!reason) throw new Error("reason is required for booth result corrections.");

  const body = { reason };
  let changed = false;
  for (const field of CORRECTABLE_FIELDS) {
    if (payload[field] !== undefined && payload[field] !== "") {
      const n = Number(payload[field]);
      if (!Number.isFinite(n) || n < 0 || !Number.isInteger(n)) {
        throw new Error(`${field} must be a non-negative integer.`);
      }
      body[field] = n;
      changed = true;
    }
  }
  if (!changed) throw new Error("At least one whitelisted vote/elector field must be provided.");
  if (payload.expected && typeof payload.expected === "object") {
    body.expected = payload.expected;
  }

  return rootAdminRequest(`/api/root-admin/booth-results/${encodeURIComponent(boothId)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

/** @deprecated Prefer correctBoothResult for controlled corrections. */
export async function saveBoothResult() {
  throw new Error(
    "Creating booth_results rows is disabled. Use controlled corrections (correctBoothResult) instead."
  );
}

export { CORRECTABLE_FIELDS };
