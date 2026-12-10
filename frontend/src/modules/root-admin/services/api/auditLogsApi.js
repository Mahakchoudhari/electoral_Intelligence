/**
 * Audit logs client — live read-only Root Admin APIs.
 *
 * Audit records are immutable (API returns 501 for mutations).
 * listOperationsData remains mock-backed for Imports / Data Quality / Settings
 * until those phases wire their own live clients.
 */

import { getMockState, withSimulatedDelay } from "../../mocks/mockRepository.js";
import { computeDataQualityIssues } from "./dataQualityApi.js";
import { rootAdminRequest } from "./http.js";

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

function auditSearchParams(params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.acting_username && params.acting_username !== "ALL") {
    search.set("acting_username", String(params.acting_username));
  }
  if (params.action && params.action !== "ALL") {
    search.set("action", String(params.action));
  }
  if (params.outcome && params.outcome !== "ALL") {
    search.set("outcome", String(params.outcome));
  }
  if (params.entity_type && params.entity_type !== "ALL") {
    search.set("entity_type", String(params.entity_type));
  }
  if (params.target_user_pid != null && params.target_user_pid !== "") {
    search.set("target_user_pid", String(params.target_user_pid));
  }
  if (params.created_from) search.set("created_from", String(params.created_from));
  if (params.created_to) search.set("created_to", String(params.created_to));
  search.set("page", String(params.page || 1));
  search.set("page_size", String(params.page_size || 50));
  return search.toString();
}

export async function listAuditLogs(params = {}) {
  const query = auditSearchParams(params);
  return rootAdminRequest(`/api/root-admin/audit-logs?${query}`);
}

export async function getAuditLog(auditId) {
  return rootAdminRequest(`/api/root-admin/audit-logs/${encodeURIComponent(auditId)}`);
}

export async function listAuditFilterOptions() {
  return rootAdminRequest("/api/root-admin/audit-logs/filter-options");
}

export async function exportAuditLogs(params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.acting_username && params.acting_username !== "ALL") {
    search.set("acting_username", String(params.acting_username));
  }
  if (params.action && params.action !== "ALL") {
    search.set("action", String(params.action));
  }
  if (params.outcome && params.outcome !== "ALL") {
    search.set("outcome", String(params.outcome));
  }
  if (params.entity_type && params.entity_type !== "ALL") {
    search.set("entity_type", String(params.entity_type));
  }
  if (params.target_user_pid != null && params.target_user_pid !== "") {
    search.set("target_user_pid", String(params.target_user_pid));
  }
  if (params.created_from) search.set("created_from", String(params.created_from));
  if (params.created_to) search.set("created_to", String(params.created_to));
  if (params.max_rows != null) search.set("max_rows", String(params.max_rows));
  return rootAdminRequest(`/api/root-admin/audit-logs/export?${search.toString()}`);
}

/** @deprecated Mutations are disabled; kept for transitional callers. */
export async function deleteAuditLog() {
  throw new Error(
    "Audit log records are immutable through ordinary Root Admin APIs."
  );
}

/**
 * Combined operations snapshot for remaining mock-backed modules
 * (Imports, Data Quality, Settings). Audit Logs no longer use this.
 */
export async function listOperationsData() {
  return withSimulatedDelay(() => {
    const s = getMockState();
    return clone({
      importBatches: s.importBatches,
      stagingRows: s.stagingRows,
      elections: s.elections,
      acs: s.acs,
      qualityIssues: computeDataQualityIssues(s),
      auditLogs: s.auditLogs,
      settings: s.settings,
    });
  });
}
