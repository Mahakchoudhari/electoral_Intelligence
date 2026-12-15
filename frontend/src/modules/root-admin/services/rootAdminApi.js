/**
 * Root Admin Service Adapter — backward-compatible barrel.
 *
 * Prefer domain clients under ./api/* for new code:
 *   dashboardApi, usersApi, geographyApi, gisApi, pollingApi,
 *   electionsApi, partiesApi, candidatesApi, resultsApi,
 *   importsApi, dataQualityApi, auditLogsApi, settingsApi
 *
 * All supported Root Admin pages use live `/api/root-admin` endpoints.
 * Obsolete mock adapters are retired (throwing stubs only where needed
 * for transitional barrel exports).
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
  listDistrictOptions,
  getDistrict,
  createDistrict,
  updateDistrict,
  saveDistrict,
  listConstituencies,
  listConstituencyOptions,
  getConstituency,
  updateConstituency,
  saveConstituency,
  listVillages,
  getVillage,
  saveVillage,
  deleteVillage,
  bulkDeleteVillages,
} from "./api/geographyApi.js";

export {
  listBoundaries,
  deleteBoundary,
  bulkDeleteBoundaries,
  getBoundaryById,
  saveBoundary,
  validateBoundaryGeometry,
  listBoundaryVersions,
  getBoundaryVersion,
  rollbackBoundary,
  exportBoundaryGeoJson,
  importBoundariesGeoJson,
  snapBoundary,
  splitBoundary,
  mergeBoundaries,
} from "./api/gisApi.js";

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
  listBoothResultCorrections,
  correctBoothResult,
  saveBoothResult,
  CORRECTABLE_FIELDS,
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
  listDataQualityResolutions,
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
