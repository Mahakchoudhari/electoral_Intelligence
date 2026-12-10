/**
 * Console settings — demo preferences only until Phase 9 cleanup.
 */

import {
  exportMockSnapshot,
  getMockState,
  mutateMockState,
  recordAuditEntry,
  resetMockState,
  withSimulatedDelay,
} from "../../mocks/mockRepository.js";

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

export async function updateConsoleSettings(nextSettings) {
  return withSimulatedDelay(() => {
    const prev = clone(getMockState().settings);
    mutateMockState((draft) => {
      draft.settings = {
        ...draft.settings,
        ...nextSettings,
      };
    });
    const updated = clone(getMockState().settings);
    recordAuditEntry({
      action: "SETTINGS_UPDATE",
      entity_type: "console_settings",
      entity_id: "root-admin-demo",
      entity_label: "Root Admin Demo Preferences",
      previous_value: prev,
      updated_value: updated,
      notes: "Updated demonstration console preferences.",
    });
    return updated;
  });
}

export async function resetAllDemoData() {
  return withSimulatedDelay(() => resetMockState());
}

export function getDemoSnapshotForExport() {
  return exportMockSnapshot();
}
