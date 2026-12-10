/**
 * Portal-isolated sessionStorage and localStorage keys.
 * Preserves strict authentication boundaries until centralized RBAC is implemented.
 */

export const ANALYTICS_SESSION_KEYS = Object.freeze({
  token: "gis-admin-token",
  user: "gis-admin-user",
  role: "gis-admin-role",
});

export const ANALYTICS_STORAGE_KEYS = Object.freeze({
  thresholds: "ei_thresholds",
  aiApiKey: "ei_ai_api_key",
  aiProvider: "ei_ai_provider",
});

export const CALLER_SESSION_KEYS = Object.freeze({
  token: "caller-token",
  role: "caller-role",
  portalMode: "caller-portal-mode",
});

export function readAnalyticsAdminSession() {
  try {
    const token = sessionStorage.getItem(ANALYTICS_SESSION_KEYS.token);
    const role = sessionStorage.getItem(ANALYTICS_SESSION_KEYS.role);
    const username = sessionStorage.getItem(ANALYTICS_SESSION_KEYS.user);
    if (token && role === "admin") {
      return { token, role, username: username || "admin" };
    }
    return null;
  } catch {
    return null;
  }
}

export function saveAnalyticsAdminSession({ token, username, role }) {
  sessionStorage.setItem(ANALYTICS_SESSION_KEYS.token, token || "admin-session");
  sessionStorage.setItem(ANALYTICS_SESSION_KEYS.user, username || "");
  sessionStorage.setItem(ANALYTICS_SESSION_KEYS.role, role || "");
}

export function clearAnalyticsAdminSession() {
  try {
    sessionStorage.removeItem(ANALYTICS_SESSION_KEYS.token);
    sessionStorage.removeItem(ANALYTICS_SESSION_KEYS.role);
    sessionStorage.removeItem(ANALYTICS_SESSION_KEYS.user);
  } catch {
    // Ignore storage unavailability
  }
}

export function readCallerSession() {
  try {
    return {
      token: sessionStorage.getItem(CALLER_SESSION_KEYS.token) || "",
      role: sessionStorage.getItem(CALLER_SESSION_KEYS.role) || "",
    };
  } catch {
    return { token: "", role: "" };
  }
}

export function saveCallerSession({ token, role }) {
  sessionStorage.setItem(CALLER_SESSION_KEYS.token, token);
  sessionStorage.setItem(CALLER_SESSION_KEYS.role, role);
  sessionStorage.removeItem(CALLER_SESSION_KEYS.portalMode);
}

export function clearCallerSession() {
  try {
    sessionStorage.removeItem(CALLER_SESSION_KEYS.token);
    sessionStorage.removeItem(CALLER_SESSION_KEYS.role);
    sessionStorage.removeItem(CALLER_SESSION_KEYS.portalMode);
  } catch {
    // Ignore storage unavailability
  }
}
