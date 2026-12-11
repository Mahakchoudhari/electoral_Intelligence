/**
 * Bulk import staging + commit client.
 *
 * GeoJSON import and production refresh stay disabled (501 — Workstream A / ops).
 */

import { rootAdminRequest } from "./http.js";

function batchSearchParams(params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.election_id != null && params.election_id !== "" && params.election_id !== "ALL") {
    search.set("election_id", String(params.election_id));
  }
  if (params.status && params.status !== "ALL") {
    search.set("status", String(params.status));
  }
  search.set("page", String(params.page || 1));
  search.set("page_size", String(params.page_size || 50));
  return search.toString();
}

export async function listImportBatches(params = {}) {
  const query = batchSearchParams(params);
  return rootAdminRequest(`/api/root-admin/import-batches?${query}`);
}

export async function getImportBatch(batchId) {
  return rootAdminRequest(`/api/root-admin/import-batches/${batchId}`);
}

export async function listImportFilterOptions() {
  return rootAdminRequest("/api/root-admin/import-batches/filter-options");
}

export async function exportImportBatches(params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.election_id != null && params.election_id !== "" && params.election_id !== "ALL") {
    search.set("election_id", String(params.election_id));
  }
  if (params.status && params.status !== "ALL") {
    search.set("status", String(params.status));
  }
  if (params.max_rows != null) search.set("max_rows", String(params.max_rows));
  return rootAdminRequest(`/api/root-admin/import-batches/export?${search.toString()}`);
}

export async function listStagingRows(batchId, params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.ac_no && params.ac_no !== "ALL") search.set("ac_no", String(params.ac_no));
  search.set("page", String(params.page || 1));
  search.set("page_size", String(params.page_size || 50));
  return rootAdminRequest(
    `/api/root-admin/import-batches/${batchId}/staging?${search.toString()}`
  );
}

export async function exportStagingRows(batchId, params = {}) {
  const search = new URLSearchParams();
  if (params.max_rows != null) search.set("max_rows", String(params.max_rows));
  return rootAdminRequest(
    `/api/root-admin/import-batches/${batchId}/staging/export?${search.toString()}`
  );
}

export async function createImportBatch({ election_id, source_file, rows }) {
  return rootAdminRequest("/api/root-admin/import-batches", {
    method: "POST",
    body: {
      election_id: election_id == null || election_id === "" ? null : Number(election_id),
      source_file,
      rows,
    },
  });
}

export async function validateImportBatch(batchId) {
  return rootAdminRequest(`/api/root-admin/import-batches/${batchId}/validate`, {
    method: "POST",
  });
}

export async function abortImportBatch(batchId, { delete_staging = false } = {}) {
  const search = new URLSearchParams();
  if (delete_staging) search.set("delete_staging", "true");
  const qs = search.toString();
  return rootAdminRequest(
    `/api/root-admin/import-batches/${batchId}/abort${qs ? `?${qs}` : ""}`,
    { method: "POST" }
  );
}

/**
 * Promote a validated staging batch into election_booths / booth_results.
 * @param {number|string} batchId
 * @param {{ reason: string, confirm: boolean, notes?: string }} body
 */
export async function commitImportBatch(batchId, body = {}) {
  if (batchId == null || batchId === "") throw new Error("batchId is required.");
  if (!body.confirm) throw new Error("confirm=true is required to commit.");
  if (!body.reason || String(body.reason).trim().length < 3) {
    throw new Error("reason must be at least 3 characters.");
  }
  return rootAdminRequest(`/api/root-admin/import-batches/${batchId}/commit`, {
    method: "POST",
    body: {
      reason: body.reason,
      confirm: true,
      notes: body.notes || null,
    },
  });
}

/** @deprecated Mock import commit is retired. */
export async function commitMockImport() {
  throw new Error(
    "Mock import commit is retired. Use createImportBatch, validateImportBatch, then commitImportBatch."
  );
}
