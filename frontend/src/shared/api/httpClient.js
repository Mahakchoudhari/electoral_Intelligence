/**
 * Shared HTTP fetch helper with consistent JSON parsing, FastAPI error extraction,
 * and centralized session invalidation notification on 401 responses.
 */

export async function requestJson(url, options = {}, { networkErrorMessage, authScope } = {}) {
  const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
  const isBlob = typeof Blob !== "undefined" && options.body instanceof Blob;
  const isPlainObjectBody =
    options.body != null &&
    !isFormData &&
    !isBlob &&
    typeof options.body === "object" &&
    !(options.body instanceof ArrayBuffer) &&
    !(typeof URLSearchParams !== "undefined" && options.body instanceof URLSearchParams) &&
    typeof options.body !== "string";
  const headers = {
    ...(options.body && !isFormData && !isBlob ? { "Content-Type": "application/json" } : {}),
    ...options.headers,
  };
  const body = isPlainObjectBody ? JSON.stringify(options.body) : options.body;

  let response;
  try {
    response = await fetch(url, {
      ...options,
      headers,
      body,
    });
  } catch (err) {
    if (err?.name === "AbortError") throw err;
    if (networkErrorMessage) {
      throw new Error(networkErrorMessage, { cause: err });
    }
    throw err;
  }

  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const hasAuthHeader = Boolean(headers.Authorization || headers.authorization);
    if (response.status === 401 && hasAuthHeader && typeof window !== "undefined") {
      const eventName =
        authScope === "root_admin" ? "ei:root-admin-unauthorized" : "ei:auth-unauthorized";
      window.dispatchEvent(new CustomEvent(eventName));
    }
    const detail = Array.isArray(payload.detail)
      ? payload.detail.map((item) => item.msg || String(item)).join(" ")
      : payload.detail;
    const err = new Error(detail || `Request failed (${response.status})`);
    err.status = response.status;
    throw err;
  }
  return payload;
}
