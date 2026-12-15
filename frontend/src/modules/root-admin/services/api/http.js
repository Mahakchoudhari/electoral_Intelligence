/**
 * Shared authenticated HTTP client for Root Admin live APIs.
 */

import { buildAnalyticsApiUrl } from "../../../../app/config/env.js";
import { requestJson } from "../../../../shared/api/httpClient.js";
import { readRootAdminToken } from "../../../../shared/auth/sessionKeys.js";

function withRootAdminAuthHeaders(headers = {}) {
  const token = readRootAdminToken();
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...headers,
  };
}

/** Deduplicate identical in-flight GET requests (common on dashboard / geography mounts). */
const inflightRootAdminGets = new Map();

function rootAdminGetKey(path, options = {}) {
  if (options.signal) return null;
  const method = String(options.method || "GET").toUpperCase();
  if (method !== "GET") return null;
  return `${method}:${path}`;
}

export async function rootAdminRequest(path, options = {}) {
  const key = rootAdminGetKey(path, options);
  if (key) {
    const existing = inflightRootAdminGets.get(key);
    if (existing) {
      return existing;
    }
  }

  const pending = requestJson(
    buildAnalyticsApiUrl(path),
    {
      ...options,
      headers: withRootAdminAuthHeaders(options.headers),
    },
    {
      authScope: "root_admin",
      networkErrorMessage:
        "Unable to reach Root Admin User Management API. Verify the Analytics Backend is running and CORS allows this origin.",
    }
  );

  if (key) {
    inflightRootAdminGets.set(key, pending);
    try {
      return await pending;
    } finally {
      inflightRootAdminGets.delete(key);
    }
  }

  return pending;
}

/**
 * Retained for layout callers. Actor identity now comes solely from the JWT
 * session — no client-side mock actor store remains.
 */
export function syncRootAdminActor() {
  return undefined;
}

export function geographySearchParams(params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.state_code && params.state_code !== "ALL") search.set("state_code", params.state_code);
  if (params.district_code != null && params.district_code !== "" && params.district_code !== "ALL") {
    search.set("district_code", String(params.district_code));
  }
  if (params.ac_no != null && params.ac_no !== "" && params.ac_no !== "ALL") {
    search.set("ac_no", String(params.ac_no));
  }
  if (params.include_inactive) search.set("include_inactive", "true");
  if (params.linked === true) search.set("linked", "true");
  if (params.linked === false) search.set("linked", "false");
  if (params.is_active && params.is_active !== "ALL") {
    search.set("is_active", String(params.is_active));
  }
  search.set("page", String(params.page || 1));
  // Default 25 — never silently request the 100-row max; callers must opt in.
  search.set("page_size", String(params.page_size || 25));
  return search.toString();
}
