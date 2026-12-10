/**
 * Shared authenticated HTTP client for Root Admin live APIs.
 */

import { buildAnalyticsApiUrl } from "../../../../app/config/env.js";
import { requestJson } from "../../../../shared/api/httpClient.js";
import { readRootAdminToken } from "../../../../shared/auth/sessionKeys.js";
import { setActingAdminUsername } from "../../mocks/mockRepository.js";

function withRootAdminAuthHeaders(headers = {}) {
  const token = readRootAdminToken();
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...headers,
  };
}

export async function rootAdminRequest(path, options = {}) {
  return requestJson(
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
}

export function syncRootAdminActor(username) {
  setActingAdminUsername(username || "root_admin_demo");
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
  if (params.type) search.set("type", params.type);
  search.set("page", String(params.page || 1));
  search.set("page_size", String(params.page_size || 100));
  return search.toString();
}
