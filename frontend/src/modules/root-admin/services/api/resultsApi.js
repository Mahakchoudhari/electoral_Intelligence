/**
 * Booth results client — live read-only Root Admin APIs.
 *
 * Historical mutations remain approval-gated (API returns 501).
 */

import { geographySearchParams, rootAdminRequest } from "./http.js";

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

/** @deprecated Mutations are disabled; kept for transitional callers. */
export async function saveBoothResult() {
  throw new Error(
    "Historical booth result mutation is disabled. Results console is read-only until approved."
  );
}
