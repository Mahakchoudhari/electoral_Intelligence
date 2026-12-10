/**
 * Console settings — browser-local UI preferences + safe capability metadata.
 *
 * Demo latency / mock audit / reset-demo / synthetic snapshot are removed.
 * No credentials or secrets are ever returned or stored here.
 */

import { saveRootAdminToken } from "../../../../shared/auth/sessionKeys.js";
import { rootAdminRequest } from "./http.js";

const PREFS_KEY = "root_admin_console_preferences_v1";

const DEFAULT_PREFERENCES = {
  default_page_size: 50,
  dense_tables: false,
  confirm_destructive: true,
};

function clampPageSize(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return DEFAULT_PREFERENCES.default_page_size;
  return Math.min(100, Math.max(10, Math.round(n)));
}

export function getConsolePreferences() {
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    if (!raw) return { ...DEFAULT_PREFERENCES };
    const parsed = JSON.parse(raw);
    return {
      ...DEFAULT_PREFERENCES,
      ...parsed,
      default_page_size: clampPageSize(parsed.default_page_size),
      dense_tables: Boolean(parsed.dense_tables),
      confirm_destructive: parsed.confirm_destructive !== false,
    };
  } catch {
    return { ...DEFAULT_PREFERENCES };
  }
}

export function saveConsolePreferences(next) {
  const current = getConsolePreferences();
  const merged = {
    ...current,
    ...next,
    default_page_size: clampPageSize(next.default_page_size ?? current.default_page_size),
    dense_tables: Boolean(next.dense_tables ?? current.dense_tables),
    confirm_destructive:
      next.confirm_destructive !== undefined
        ? Boolean(next.confirm_destructive)
        : current.confirm_destructive,
  };
  localStorage.setItem(PREFS_KEY, JSON.stringify(merged));
  return merged;
}

export function resetConsolePreferences() {
  localStorage.removeItem(PREFS_KEY);
  return { ...DEFAULT_PREFERENCES };
}

export async function getSettingsCapabilities() {
  return rootAdminRequest("/api/root-admin/settings/capabilities");
}

export async function getSettingsOverview() {
  return rootAdminRequest("/api/root-admin/settings");
}

/**
 * Rotate the signed-in Root Admin password.
 * Persists the fresh access_token so domain APIs work after must_change_password clears.
 */
export async function changeRootAdminPassword({ current_password, new_password }) {
  const result = await rootAdminRequest("/api/root-admin/change-password", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ current_password, new_password }),
  });
  if (result?.access_token) {
    saveRootAdminToken(result.access_token);
  }
  return result;
}

/** @deprecated Server-persisted settings are disabled. */
export async function updateConsoleSettings() {
  throw new Error(
    "Server-persisted console settings are not enabled. Use browser-local preferences only."
  );
}

/** @deprecated Demo reset removed in Phase 9. */
export async function resetAllDemoData() {
  throw new Error("Demo data reset is not available in production Root Admin.");
}

/** @deprecated Demo snapshot export removed in Phase 9. */
export function getDemoSnapshotForExport() {
  throw new Error("Synthetic demo snapshot export has been removed.");
}
