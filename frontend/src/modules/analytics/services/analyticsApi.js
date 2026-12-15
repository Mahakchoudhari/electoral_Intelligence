import {
  ANALYTICS_API_URL,
  buildAnalyticsApiUrl,
  getAnalyticsGraphqlUrl,
} from "../../../app/config/env.js";
import { requestJson } from "../../../shared/api/httpClient.js";
import { readRegularUserToken } from "../../../shared/auth/sessionKeys.js";

function withAnalyticsAuthHeaders(headers = {}) {
  const token = readRegularUserToken();
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...headers,
  };
}

/** Deduplicate identical in-flight GraphQL requests (common on GIS mount). */
const inflightGraphql = new Map();
const recentMapReads = new Map();
let requestActor = null;
const MAP_CACHE_TTL_MS = 15000;
const MAP_CACHE_MAX_ENTRIES = 8;

function graphqlRequestKey(query, variables) {
  return JSON.stringify({ query: String(query).replace(/\s+/g, " ").trim(), variables });
}

export async function graphqlRequest(query, variables = {}, { signal } = {}) {
  const actor = readRegularUserToken();
  if (actor !== requestActor) {
    requestActor = actor;
    inflightGraphql.clear();
    recentMapReads.clear();
  }
  const mapRead = /^\s*query\b/.test(query) && /\{\s*(states|districts|assemblies|villages|electionYears)\s*\(/.test(query);
  const key = graphqlRequestKey(query, variables);
  const cached = mapRead ? recentMapReads.get(key) : null;
  if (cached && cached.expires > Date.now()) return cached.data;
  if (cached) recentMapReads.delete(key);
  const existing = signal ? null : inflightGraphql.get(key);
  if (existing) {
    return existing;
  }

  const pending = (async () => {
    const payload = await requestJson(
      getAnalyticsGraphqlUrl(),
      {
        method: "POST",
        signal,
        headers: withAnalyticsAuthHeaders(),
        body: JSON.stringify({ query, variables }),
      },
      {
        authScope: "user",
        networkErrorMessage: `Unable to reach Analytics GraphQL API at ${getAnalyticsGraphqlUrl()}. Verify the Analytics Backend is running and CORS allows this origin.`,
      }
    );

    if (payload.errors?.length) {
      throw new Error(
        payload.errors.map((error) => error.message).join("; ") || "GraphQL request failed"
      );
    }
    return payload.data;
  })();

  if (!signal) inflightGraphql.set(key, pending);
  try {
    const data = await pending;
    if (mapRead && actor === requestActor) {
      const bytes = JSON.stringify(data).length * 2;
      // Keep detailed maps from becoming an unbounded second copy in memory.
      if (bytes <= 2 * 1024 * 1024) {
        recentMapReads.set(key, { data, bytes, expires: Date.now() + MAP_CACHE_TTL_MS });
        let totalBytes = [...recentMapReads.values()].reduce((sum, entry) => sum + entry.bytes, 0);
        while (recentMapReads.size > MAP_CACHE_MAX_ENTRIES || totalBytes > 6 * 1024 * 1024) {
          const oldestKey = recentMapReads.keys().next().value;
          totalBytes -= recentMapReads.get(oldestKey).bytes;
          recentMapReads.delete(oldestKey);
        }
      }
    }
    return data;
  } finally {
    if (inflightGraphql.get(key) === pending) inflightGraphql.delete(key);
  }
}

export async function loginRegularUser(username, password) {
  const endpoint = buildAnalyticsApiUrl("/api/auth/login");
  try {
    return await requestJson(endpoint, {
      method: "POST",
      body: JSON.stringify({ username: username.trim(), password }),
    });
  } catch (err) {
    if (err instanceof TypeError || String(err.message || "").toLowerCase().includes("failed to fetch")) {
      throw new Error(
        `Unable to reach Authentication API at ${ANALYTICS_API_URL}. Verify the backend is running and CORS allows this origin.`,
        { cause: err }
      );
    }
    throw err;
  }
}

export async function fetchRegularUserMe(token) {
  return requestJson(
    buildAnalyticsApiUrl("/api/auth/me"),
    { headers: { Authorization: `Bearer ${token}` } },
    { authScope: "user" }
  );
}

export async function logoutRegularUser(token) {
  return requestJson(buildAnalyticsApiUrl("/api/auth/logout"), {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
}

export async function changeRegularUserPassword(currentPassword, newPassword) {
  return requestJson(
    buildAnalyticsApiUrl("/api/auth/change-password"),
    {
      method: "POST",
      headers: withAnalyticsAuthHeaders(),
      body: JSON.stringify({
        current_password: currentPassword,
        new_password: newPassword,
      }),
    },
    { authScope: "user" }
  );
}

export async function loginRootAdmin(username, password) {
  const endpoint = buildAnalyticsApiUrl("/api/root-admin/login");
  try {
    return await requestJson(endpoint, {
      method: "POST",
      body: JSON.stringify({ username: username.trim(), password }),
    });
  } catch (err) {
    if (err instanceof TypeError || String(err.message || "").toLowerCase().includes("failed to fetch")) {
      throw new Error(
        `Unable to reach Root Admin Authentication API at ${ANALYTICS_API_URL}. Verify the backend is running and CORS allows this origin.`,
        { cause: err }
      );
    }
    throw err;
  }
}

export async function fetchRootAdminMe(token) {
  return requestJson(
    buildAnalyticsApiUrl("/api/root-admin/me"),
    { headers: { Authorization: `Bearer ${token}` } },
    { authScope: "root_admin" }
  );
}

export async function logoutRootAdmin(token) {
  return requestJson(buildAnalyticsApiUrl("/api/root-admin/logout"), {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
}

export async function fetchAgentStatus() {
  return requestJson(
    buildAnalyticsApiUrl("/api/agent/status"),
    { headers: withAnalyticsAuthHeaders() },
    { authScope: "user" }
  );
}

export async function fetchAgentSuggestions(params) {
  const queryString = params instanceof URLSearchParams ? params.toString() : String(params || "");
  const path = queryString ? `/api/agent/suggestions?${queryString}` : "/api/agent/suggestions";
  return requestJson(
    buildAnalyticsApiUrl(path),
    { headers: withAnalyticsAuthHeaders() },
    { authScope: "user" }
  );
}

export async function sendAgentChat(payload) {
  return requestJson(
    buildAnalyticsApiUrl("/api/agent/chat"),
    {
      method: "POST",
      headers: withAnalyticsAuthHeaders(),
      body: JSON.stringify(payload),
    },
    { authScope: "user" }
  );
}
