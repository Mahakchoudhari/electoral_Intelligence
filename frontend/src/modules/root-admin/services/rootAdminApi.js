/**
 * Root Admin Service Adapter — backward-compatible barrel.
 *
 * Prefer domain clients under ./api/* for new code:
 *   dashboardApi, usersApi, geographyApi, gisApi, pollingApi,
 *   electionsApi, partiesApi, candidatesApi, resultsApi,
 *   importsApi, dataQualityApi, auditLogsApi, settingsApi
 *
 * Live: dashboard, users/RBAC, districts, constituencies, localities,
 * GIS boundaries (read-only), polling stations, election booths,
 * elections, parties, candidates/nominations, booth results (read-only),
 * audit logs (read-only / immutable), data quality (computed),
 * bulk import staging (upload/validate/abort; commit/refresh blocked),
 * settings (browser-local prefs + safe capabilities; demo controls removed).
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

export {
  listPollingData,
  listPollingStations,
  getPollingStation,
  savePollingStation,
  listElectionBooths,
  getElectionBooth,
  listElectionOptions,
  saveElectionBooth,
} from "./api/pollingApi.js";

export {
  listElectoralData,
  listElections,
  getElection,
  getElectionDetail,
  saveElection,
} from "./api/electionsApi.js";

export { listParties, getParty, saveParty } from "./api/partiesApi.js";

export {
  listCandidates,
  getCandidate,
  saveCandidate,
  listNominations,
  getNomination,
  saveCandidateNomination,
} from "./api/candidatesApi.js";

export {
  listBoothResults,
  getBoothResult,
  listResultFilterOptions,
  exportBoothResults,
  saveBoothResult,
} from "./api/resultsApi.js";

export {
  listImportBatches,
  getImportBatch,
  listImportFilterOptions,
  exportImportBatches,
  listStagingRows,
  exportStagingRows,
  createImportBatch,
  validateImportBatch,
  abortImportBatch,
  commitImportBatch,
  commitMockImport,
} from "./api/importsApi.js";

export {
  getDataQualitySummary,
  listDataQualityIssues,
  listDataQualityFilterOptions,
  exportDataQualityIssues,
  resolveQualityIssue,
} from "./api/dataQualityApi.js";

export {
  listAuditLogs,
  getAuditLog,
  listAuditFilterOptions,
  exportAuditLogs,
  deleteAuditLog,
  listOperationsData,
} from "./api/auditLogsApi.js";

export {
  getConsolePreferences,
  saveConsolePreferences,
  resetConsolePreferences,
  getSettingsCapabilities,
  getSettingsOverview,
  changeRootAdminPassword,
  updateConsoleSettings,
  resetAllDemoData,
  getDemoSnapshotForExport,
} from "./api/settingsApi.js";
