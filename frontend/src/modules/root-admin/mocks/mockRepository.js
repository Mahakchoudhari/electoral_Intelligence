/**
 * Centralized mock repository holding all synthetic Root Admin state.
 * Persists demo edits in sessionStorage during the browser session and
 * supports deterministic reset to the initial synthetic dataset.
 */

import {
  INITIAL_AUTH_ROLES,
  INITIAL_USER_ROLE_ASSIGNMENTS,
  INITIAL_USERS,
} from "./users.js";
import {
  INITIAL_ACS,
  INITIAL_BOUNDARY_CSV_MATCHES,
  INITIAL_DISTRICTS,
  INITIAL_STATES,
  INITIAL_URBAN_WARDS,
  INITIAL_VILLAGE_BOUNDARIES,
  INITIAL_VILLAGES,
} from "./geography.js";
import {
  INITIAL_BOOTH_HISTORY,
  INITIAL_ELECTION_BOOTHS,
  INITIAL_POLLING_STATIONS,
} from "./polling.js";
import {
  INITIAL_BOOTH_RESULTS,
  INITIAL_BOOTH_VOTES,
  INITIAL_CANDIDATES,
  INITIAL_ELECTION_CANDIDATES,
  INITIAL_ELECTIONS,
  INITIAL_PARTIES,
} from "./elections.js";
import {
  INITIAL_AUDIT_LOGS,
  INITIAL_CONSOLE_SETTINGS,
  INITIAL_IMPORT_BATCHES,
  INITIAL_STAGING_ROWS,
} from "./operations.js";

const DEMO_STORAGE_KEY = "ei_root_admin_demo_store_v1";

function deepClone(value) {
  return JSON.parse(JSON.stringify(value));
}

function createSeedState() {
  return deepClone({
    authRoles: INITIAL_AUTH_ROLES,
    users: INITIAL_USERS,
    userRoleAssignments: INITIAL_USER_ROLE_ASSIGNMENTS,
    states: INITIAL_STATES,
    districts: INITIAL_DISTRICTS,
    acs: INITIAL_ACS,
    villages: INITIAL_VILLAGES,
    urbanWards: INITIAL_URBAN_WARDS,
    villageBoundaries: INITIAL_VILLAGE_BOUNDARIES,
    boundaryCsvMatches: INITIAL_BOUNDARY_CSV_MATCHES,
    pollingStations: INITIAL_POLLING_STATIONS,
    electionBooths: INITIAL_ELECTION_BOOTHS,
    boothHistory: INITIAL_BOOTH_HISTORY,
    elections: INITIAL_ELECTIONS,
    parties: INITIAL_PARTIES,
    candidates: INITIAL_CANDIDATES,
    electionCandidates: INITIAL_ELECTION_CANDIDATES,
    boothResults: INITIAL_BOOTH_RESULTS,
    boothVotes: INITIAL_BOOTH_VOTES,
    importBatches: INITIAL_IMPORT_BATCHES,
    stagingRows: INITIAL_STAGING_ROWS,
    auditLogs: INITIAL_AUDIT_LOGS,
    settings: INITIAL_CONSOLE_SETTINGS,
    resolvedQualityIds: [],
  });
}

function loadInitialState() {
  try {
    const raw = sessionStorage.getItem(DEMO_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && Array.isArray(parsed.users) && Array.isArray(parsed.districts)) {
        return parsed;
      }
    }
  } catch {
    // Fallback to clean seed state
  }
  return createSeedState();
}

let store = loadInitialState();
let actingAdmin = "root_admin_demo";
const listeners = new Set();

function persist() {
  try {
    sessionStorage.setItem(DEMO_STORAGE_KEY, JSON.stringify(store));
  } catch {
    // Ignore quota or storage unavailability
  }
}

function notify() {
  persist();
  listeners.forEach((listener) => {
    try {
      listener(store);
    } catch {
      // Ignore subscriber errors
    }
  });
}

export function subscribeMockRepository(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function setActingAdminUsername(username) {
  if (username && typeof username === "string") {
    actingAdmin = username.trim();
  }
}

export function getActingAdminUsername() {
  return actingAdmin;
}

export function getMockState() {
  return store;
}

export function mutateMockState(mutator) {
  mutator(store);
  notify();
  return store;
}

export function recordAuditEntry({
  action,
  entity_type,
  entity_id,
  entity_label,
  previous_value = null,
  updated_value = null,
  status = "SUCCESS",
  notes = "",
}) {
  if (!store.settings.auto_audit_enabled) return null;
  const nextNumber = store.auditLogs.length + 1;
  const entry = {
    audit_id: `AUD-2026-${String(nextNumber).padStart(3, "0")}`,
    timestamp: new Date().toISOString(),
    acting_admin: actingAdmin,
    action,
    entity_type,
    entity_id: String(entity_id ?? ""),
    entity_label: entity_label || String(entity_id ?? ""),
    previous_value: previous_value === undefined ? null : deepClone(previous_value),
    updated_value: updated_value === undefined ? null : deepClone(updated_value),
    status,
    notes,
  };
  store.auditLogs.unshift(entry);
  notify();
  return deepClone(entry);
}

export function resetMockState() {
  const prevCount = store.auditLogs.length;
  store = createSeedState();
  recordAuditEntry({
    action: "DEMO_DATA_RESET",
    entity_type: "system",
    entity_id: "demo-seed",
    entity_label: "Synthetic Demo Repository",
    previous_value: { audit_entries: prevCount },
    updated_value: { audit_entries: store.auditLogs.length, restored: true },
    status: "SUCCESS",
    notes: "Restored all demonstration entities to initial synthetic baseline.",
  });
  notify();
  return deepClone(store);
}

export function exportMockSnapshot() {
  return deepClone(store);
}

export function nextNumericId(items, field) {
  if (!Array.isArray(items) || items.length === 0) return 1;
  return Math.max(...items.map((item) => Number(item[field]) || 0)) + 1;
}

export async function withSimulatedDelay(fn) {
  const delayMs = Number(store.settings?.simulated_latency_ms || 0);
  if (delayMs > 0) {
    await new Promise((resolve) => setTimeout(resolve, delayMs));
  }
  return fn();
}
