/**
 * Audit logs + combined operations snapshot — mock-backed until Phase 6 live APIs.
 */

import { getMockState, withSimulatedDelay } from "../../mocks/mockRepository.js";
import { computeDataQualityIssues } from "./dataQualityApi.js";

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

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
