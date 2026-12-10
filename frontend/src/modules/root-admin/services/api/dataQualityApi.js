/**
 * Data quality client — live computed checks against Root Admin APIs.
 *
 * Findings are not persistently resolvable (API returns 501).
 * Correct underlying entities through their management modules.
 */

import { rootAdminRequest } from "./http.js";

function dqSearchParams(params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.severity && params.severity !== "ALL") {
    search.set("severity", String(params.severity));
  }
  if (params.check_id && params.check_id !== "ALL") {
    search.set("check_id", String(params.check_id));
  }
  if (params.entity_type && params.entity_type !== "ALL") {
    search.set("entity_type", String(params.entity_type));
  }
  search.set("page", String(params.page || 1));
  search.set("page_size", String(params.page_size || 50));
  return search.toString();
}

export async function getDataQualitySummary() {
  return rootAdminRequest("/api/root-admin/data-quality/summary");
}

export async function listDataQualityIssues(params = {}) {
  const query = dqSearchParams(params);
  return rootAdminRequest(`/api/root-admin/data-quality/issues?${query}`);
}

export async function listDataQualityFilterOptions() {
  return rootAdminRequest("/api/root-admin/data-quality/filter-options");
}

export async function exportDataQualityIssues(params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.severity && params.severity !== "ALL") {
    search.set("severity", String(params.severity));
  }
  if (params.check_id && params.check_id !== "ALL") {
    search.set("check_id", String(params.check_id));
  }
  if (params.entity_type && params.entity_type !== "ALL") {
    search.set("entity_type", String(params.entity_type));
  }
  if (params.max_rows != null) search.set("max_rows", String(params.max_rows));
  return rootAdminRequest(`/api/root-admin/data-quality/export?${search.toString()}`);
}

/** @deprecated Persistent resolve is disabled; kept for transitional callers. */
export async function resolveQualityIssue() {
  throw new Error(
    "Data quality findings are computed from live database state and cannot be marked resolved persistently. Correct the underlying entity instead."
  );
}
