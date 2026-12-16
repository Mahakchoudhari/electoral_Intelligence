/**
 * Polling Identity — station/booth_name/locality proposals (not GIS geometry).
 */
import { rootAdminRequest } from "./http.js";

const base = "/api/root-admin/polling-identity";
const post = (path, body) =>
  rootAdminRequest(`${base}${path}`, { method: "POST", body: JSON.stringify(body) });
const query = (params = {}) =>
  new URLSearchParams(
    Object.entries(params).filter(([, v]) => v !== undefined && v !== "" && v !== null)
  ).toString();

export const getPollingIdentityConfig = () => rootAdminRequest(`${base}/config`);
export const scanPollingIdentityAc = (acNo) =>
  rootAdminRequest(`${base}/scan/${encodeURIComponent(acNo)}`);
export const getIdentityStationCount = (acNo) =>
  rootAdminRequest(`${base}/ac/${encodeURIComponent(acNo)}/station-count`);

export const submitIdentityJob = (body) => post("/jobs", body);
export const listIdentityJobs = (params) => rootAdminRequest(`${base}/jobs?${query(params)}`);
export const getIdentityJob = (id) => rootAdminRequest(`${base}/jobs/${encodeURIComponent(id)}`);
export const resumeIdentityJob = (id, body = {}) => post(`/jobs/${encodeURIComponent(id)}/resume`, body);
export const editIdentityProposal = (id, body) => rootAdminRequest(`${base}/proposals/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(body) });
export const cancelIdentityJob = (id) => post(`/jobs/${encodeURIComponent(id)}/cancel`, {});

export const listIdentityProposals = (params) =>
  rootAdminRequest(`${base}/proposals?${query(params)}`);
export const getIdentityProposal = (id) =>
  rootAdminRequest(`${base}/proposals/${encodeURIComponent(id)}`);
export const retryIdentityProposalAi = (id, body = {}) =>
  post(`/proposals/${encodeURIComponent(id)}/retry-ai`, body);
export const approveIdentityProposals = (body) => post("/proposals/approve", body);
export const rejectIdentityProposals = (body) => post("/proposals/reject", body);
export const acknowledgeProposalCollisions = (body) =>
  post("/proposals/acknowledge-collision", body);
export const applyIdentityProposals = (body) => post("/proposals/apply", body);
/** One worker job — approve (optional) + apply every matching proposal for an AC (no client pagination). */
export const triggerApplyAc = (body) => post("/proposals/apply-ac", body);
export const approveScopedAc = (body) => post("/proposals/approve-scoped", body);
export const rollbackIdentityProposals = (body) => post("/proposals/rollback", body);

export const getProposalBreakdown = (acNo) =>
  rootAdminRequest(`${base}/ac/${encodeURIComponent(acNo)}/proposal-breakdown`);

export const getProposalScopeSummary = (params) =>
  rootAdminRequest(`${base}/proposals/scope-summary?${query(params)}`);
