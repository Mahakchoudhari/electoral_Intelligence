/**
 * Root Admin Service Adapter — backward-compatible barrel.
 *
 * Prefer domain clients under ./api/* for new code:
 *   dashboardApi, usersApi, geographyApi, gisApi, pollingApi,
 *   electionsApi, partiesApi, candidatesApi, resultsApi,
 *   importsApi, dataQualityApi, auditLogsApi, settingsApi
 *
 * Phase 1 live: dashboard, users/RBAC, districts, constituencies,
 * localities (villages), GIS boundaries (read-only).
 * Remaining modules still use mocks until later phases.
 */

export { syncRootAdminActor } from "./api/http.js";

export { fetchDashboardSummary } from "./api/dashboardApi.js";

export {
  listUsers,
  getUsersSummary,
  listRoles,
  getUserDetail,
  createUser,
  updateUser,
  updateUserRoles,
  toggleUserBlock,
  resetUserPassword,
  revokeUserSessions,
  bulkBlockUsers,
} from "./api/usersApi.js";

export {
  listGeographyData,
  listDistricts,
  getDistrict,
  updateDistrict,
  saveDistrict,
  listConstituencies,
  getConstituency,
  saveConstituency,
  listLocalities,
  getLocality,
  saveVillage,
  saveUrbanWard,
} from "./api/geographyApi.js";

export { listBoundaries, getBoundaryById, saveBoundary } from "./api/gisApi.js";

export { listPollingData, savePollingStation, saveElectionBooth } from "./api/pollingApi.js";

export {
  listElectoralData,
  getElectionDetail,
  saveElection,
  saveParty,
  saveCandidateNomination,
  saveBoothResult,
} from "./api/electionsApi.js";

export { commitMockImport } from "./api/importsApi.js";

export { computeDataQualityIssues, resolveQualityIssue } from "./api/dataQualityApi.js";

export { listOperationsData } from "./api/auditLogsApi.js";

export {
  updateConsoleSettings,
  resetAllDemoData,
  getDemoSnapshotForExport,
} from "./api/settingsApi.js";
