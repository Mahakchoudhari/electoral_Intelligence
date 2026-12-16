import { rootAdminRequest } from "./http.js";

const base = "/api/root-admin/gis-integrity";
const post = (path, body) => rootAdminRequest(`${base}${path}`, { method: "POST", body: JSON.stringify(body) });
const query = (params = {}) =>
  new URLSearchParams(
    Object.entries(params).filter(([, v]) => v !== undefined && v !== "" && v !== null)
  ).toString();

/** Legacy route — enqueues a durable GIS worker job (same queue as submitGisJob). */
export const startIntegrityAudit = (ac_no) => post("/audits", { ac_no: Number(ac_no) });
export const getIntegrityAudit = (id) => rootAdminRequest(`${base}/audits/${id}`);
export const getIntegrityHistory = (params) => rootAdminRequest(`${base}/audits?${query(params)}`);
export const getIntegrityIssues = (id, params) => rootAdminRequest(`${base}/audits/${id}/issues?${query(params)}`);
export const getIntegrityIssue = (audit, issue) => rootAdminRequest(`${base}/audits/${audit}/issues/${issue}`);
export const reviewIntegrityIssue = (audit, issue, body) => post(`/audits/${audit}/issues/${issue}/review`, body);

export const previewIntegrityPlan = (body) => post("/plans/preview", body);
export const getIntegrityPlans = (params) => rootAdminRequest(`${base}/plans?${query(params)}`);
export const getIntegrityPlan = (id) => rootAdminRequest(`${base}/plans/${id}`);
export const getIntegrityPlanEvidence = (id) => rootAdminRequest(`${base}/plans/${id}/evidence`);
export const getIntegritySnapshot = (id) => rootAdminRequest(`${base}/plans/${id}/snapshot`);
export const approveIntegrityPlan = (id, body) => post(`/plans/${id}/approve`, body);
export const applyIntegrityPlan = (id, body) => post(`/plans/${id}/apply`, body);
export const validateIntegrityPlan = (id, ac_no) => post(`/plans/${id}/validate`, { ac_no: Number(ac_no) });
export const rejectIntegrityPlan = (id, body) => post(`/plans/${id}/reject`, body);
export const rollbackIntegrityPlan = (id, body) => post(`/plans/${id}/rollback`, body);
export const getIntegrityPlanHistory = (id) => rootAdminRequest(`${base}/plans/${id}/history`);
export const getRepairHistory = (params) => rootAdminRequest(`${base}/repair-history?${query(params)}`);

export const getAiConfig = () => rootAdminRequest(`${base}/ai/config`);
export const testAiConnection = (body) => post("/ai/test", body);
export const getAuditAiRuns = (auditId) => rootAdminRequest(`${base}/audits/${auditId}/ai-runs`);
export const getIssueEvidence = (auditId, issueId) => rootAdminRequest(`${base}/audits/${auditId}/issues/${issueId}/evidence`);

/**
 * GIS worker heartbeat and active job snapshots.
 * When `ac_no` is set, `active_polling_identity_jobs` is scoped to that AC.
 */
export const getWorkersStatus = (params, options = {}) =>
  rootAdminRequest(`${base}/workers/status${params ? `?${query(params)}` : ""}`, options);
export const submitGisJob = (body) => post("/jobs", body);
export const listGisJobs = (params) => rootAdminRequest(`${base}/jobs?${query(params)}`);
export const getGisJob = (id) => rootAdminRequest(`${base}/jobs/${id}`);
export const cancelGisJob = (id) => post(`/jobs/${id}/cancel`, {});
export const retryGisJob = (id) => post(`/jobs/${id}/retry`, {});

export const listVerifiedExceptions = (params) => rootAdminRequest(`${base}/exceptions?${query(params)}`);
export const createVerifiedException = (body) => post("/exceptions", body);
export const revokeVerifiedException = (id, body) => post(`/exceptions/${id}/revoke`, body);

export const getAcBoundaryAudit = (ac_no, includeGeojson = false) =>
  rootAdminRequest(`/api/root-admin/data-quality/ac/${Number(ac_no)}/boundary-audit?${query({ include_geojson: includeGeojson })}`);

// ---- P2–P7: Clusters, Investigations, Proposals, Boundary Versions & Compare ----

export const listIntegrityClusters = (params) => rootAdminRequest(`${base}/clusters?${query(params)}`);
export const getIntegrityCluster = (clusterId, params = {}) =>
  rootAdminRequest(`${base}/clusters/${encodeURIComponent(clusterId)}?${query(params)}`);

export const startIntegrityInvestigation = (body) => post("/investigations", body);
export const listIntegrityInvestigations = (params) => rootAdminRequest(`${base}/investigations?${query(params)}`);
export const getIntegrityInvestigation = (investigationId) =>
  rootAdminRequest(`${base}/investigations/${encodeURIComponent(investigationId)}`);
export const generateProposalFromInvestigation = (investigationId, body = {}) =>
  post(`/investigations/${encodeURIComponent(investigationId)}/proposal`, body);

export const listVillageBoundaryVersions = (params) =>
  rootAdminRequest(`${base}/boundary-versions?${query(params)}`);
export const listAcBoundaryVersions = (params) =>
  rootAdminRequest(`${base}/ac-boundary-versions?${query(params)}`);
export const compareBoundaryVersions = (params) =>
  rootAdminRequest(`${base}/boundary-versions/compare?${query(params)}`);
