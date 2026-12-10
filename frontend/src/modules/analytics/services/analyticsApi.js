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

export async function graphqlRequest(query, variables = {}) {
  const payload = await requestJson(
    getAnalyticsGraphqlUrl(),
    {
      method: "POST",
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
