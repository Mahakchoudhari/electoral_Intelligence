import {
  ANALYTICS_API_URL,
  buildAnalyticsApiUrl,
  getAnalyticsGraphqlUrl,
} from "../../../app/config/env.js";
import { requestJson } from "../../../shared/api/httpClient.js";

export async function graphqlRequest(query, variables = {}) {
  const payload = await requestJson(
    getAnalyticsGraphqlUrl(),
    {
      method: "POST",
      body: JSON.stringify({ query, variables }),
    },
    {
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

export async function loginAnalyticsAdmin(username, password) {
  const endpoint = buildAnalyticsApiUrl("/api/auth/login");
  try {
    return await requestJson(endpoint, {
      method: "POST",
      body: JSON.stringify({ username: username.trim(), password }),
    });
  } catch (err) {
    if (err instanceof TypeError || String(err.message || "").toLowerCase().includes("failed to fetch")) {
      throw new Error(
        `Unable to reach Analytics backend at ${ANALYTICS_API_URL}. Verify the server is running and CORS allows this origin.`,
        { cause: err }
      );
    }
    throw err;
  }
}

export async function fetchAgentStatus() {
  return requestJson(buildAnalyticsApiUrl("/api/agent/status"));
}

export async function fetchAgentSuggestions(params) {
  const queryString = params instanceof URLSearchParams ? params.toString() : String(params || "");
  const path = queryString ? `/api/agent/suggestions?${queryString}` : "/api/agent/suggestions";
  return requestJson(buildAnalyticsApiUrl(path));
}

export async function sendAgentChat(payload) {
  return requestJson(buildAnalyticsApiUrl("/api/agent/chat"), {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
