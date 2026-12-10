import { CALLER_API_URL, buildCallerApiUrl } from "../../../app/config/env.js";
import { requestJson } from "../../../shared/api/httpClient.js";

export async function callerRequest(path, token, options = {}) {
  const url = buildCallerApiUrl(path);
  const networkErrorMessage =
    `Unable to connect to Caller backend at ${CALLER_API_URL}. Verify the Caller Service is running and CORS allows this origin.`;

  return requestJson(
    url,
    {
      ...options,
      headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...options.headers,
      },
    },
    { networkErrorMessage, authScope: "user" }
  );
}
