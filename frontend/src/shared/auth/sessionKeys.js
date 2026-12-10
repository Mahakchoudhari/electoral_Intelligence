/**
 * Session storage isolation for centralized regular-user vs Root Admin auth.
 * Legacy portal-specific keys are purged to prevent token or state collisions.
 */

export const USER_AUTH_STORAGE_KEY = "ei_auth_user_token";
export const ROOT_ADMIN_AUTH_STORAGE_KEY = "ei_auth_root_admin_token";

const LEGACY_PORTAL_KEYS = Object.freeze([
  "gis-admin-token",
  "gis-admin-user",
  "gis-admin-role",
  "caller-token",
  "caller-role",
  "caller-portal-mode",
]);

export const ANALYTICS_STORAGE_KEYS = Object.freeze({
  thresholds: "ei_thresholds",
  aiApiKey: "ei_ai_api_key",
  aiProvider: "ei_ai_provider",
});

export function purgeLegacySessionKeys() {
  try {
    for (const key of LEGACY_PORTAL_KEYS) {
      sessionStorage.removeItem(key);
    }
  } catch {
    // Ignore storage unavailability
  }
}

export function readRegularUserToken() {
  try {
    return sessionStorage.getItem(USER_AUTH_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

export function saveRegularUserToken(token) {
  purgeLegacySessionKeys();
  if (!token) {
    sessionStorage.removeItem(USER_AUTH_STORAGE_KEY);
    return;
  }
  sessionStorage.setItem(USER_AUTH_STORAGE_KEY, token);
}

export function clearRegularUserToken() {
  try {
    sessionStorage.removeItem(USER_AUTH_STORAGE_KEY);
    purgeLegacySessionKeys();
  } catch {
    // Ignore storage unavailability
  }
}

export function readRootAdminToken() {
  try {
    return sessionStorage.getItem(ROOT_ADMIN_AUTH_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

export function saveRootAdminToken(token) {
  if (!token) {
    sessionStorage.removeItem(ROOT_ADMIN_AUTH_STORAGE_KEY);
    return;
  }
  sessionStorage.setItem(ROOT_ADMIN_AUTH_STORAGE_KEY, token);
}

export function clearRootAdminToken() {
  try {
    sessionStorage.removeItem(ROOT_ADMIN_AUTH_STORAGE_KEY);
  } catch {
    // Ignore storage unavailability
  }
}

/**
 * Prevent open redirects by allowing only safe internal paths.
 */
export function sanitizeNextPath(rawPath, { allowRootAdmin = false } = {}) {
  if (!rawPath || typeof rawPath !== "string") return null;
  const trimmed = rawPath.trim();
  if (!trimmed.startsWith("/")) return null;
  if (trimmed.startsWith("//") || trimmed.startsWith("/\\")) return null;
  if (/^\/https?:/i.test(trimmed) || trimmed.includes("\r") || trimmed.includes("\n")) return null;

  const lower = trimmed.toLowerCase();
  if (lower === "/login" || lower.startsWith("/login?") || lower === "/root-admin/login" || lower.startsWith("/root-admin/login?")) {
    return null;
  }
  if (!allowRootAdmin && (lower === "/root-admin" || lower.startsWith("/root-admin/"))) {
    return null;
  }
  if (allowRootAdmin && !lower.startsWith("/root-admin")) {
    return null;
  }
  return trimmed;
}
