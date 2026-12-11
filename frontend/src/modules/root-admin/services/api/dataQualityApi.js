/**
 * Data quality client — live computed checks + persistent resolutions.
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
  if (params.include_resolved) search.set("include_resolved", "true");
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

export async function listDataQualityResolutions(params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.status && params.status !== "ALL") {
    search.set("status", String(params.status));
  }
  if (params.issue_type && params.issue_type !== "ALL") {
    search.set("issue_type", String(params.issue_type));
  }
  if (params.entity_type && params.entity_type !== "ALL") {
    search.set("entity_type", String(params.entity_type));
  }
  search.set("page", String(params.page || 1));
  search.set("page_size", String(params.page_size || 50));
  return rootAdminRequest(`/api/root-admin/data-quality/resolutions?${search.toString()}`);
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
  if (params.include_resolved) search.set("include_resolved", "true");
  if (params.max_rows != null) search.set("max_rows", String(params.max_rows));
  return rootAdminRequest(`/api/root-admin/data-quality/export?${search.toString()}`);
}

/**
 * Persist a resolution for a computed finding.
 * @param {string} issueId issue_key (check_id:entity_type:entity_id)
 * @param {{ status?: string, reason: string, confirm: boolean, resolution_note?: string }} body
 */
export async function resolveQualityIssue(issueId, body = {}) {
  if (!issueId) throw new Error("issueId is required.");
  if (!body.confirm) throw new Error("confirm=true is required to resolve.");
  if (!body.reason || String(body.reason).trim().length < 3) {
    throw new Error("reason must be at least 3 characters.");
  }
  return rootAdminRequest(
    `/api/root-admin/data-quality/issues/${encodeURIComponent(issueId)}/resolve`,
    {
      method: "POST",
      body: {
        status: body.status || "resolved",
        reason: body.reason,
        confirm: true,
        resolution_note: body.resolution_note || null,
        issue_key: body.issue_key || issueId,
        issue_type: body.issue_type || null,
        entity_type: body.entity_type || null,
        entity_id: body.entity_id != null ? String(body.entity_id) : null,
      },
    }
  );
}
