/**
 * Shared HTTP fetch helper with consistent JSON parsing and FastAPI error extraction.
 */

export async function requestJson(url, options = {}, { networkErrorMessage } = {}) {
  const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
  const isBlob = typeof Blob !== "undefined" && options.body instanceof Blob;

  let response;
  try {
    response = await fetch(url, {
      ...options,
      headers: {
        ...(options.body && !isFormData && !isBlob ? { "Content-Type": "application/json" } : {}),
        ...options.headers,
      },
    });
  } catch (err) {
    if (networkErrorMessage) {
      throw new Error(networkErrorMessage, { cause: err });
    }
    throw err;
  }

  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(payload.detail)
      ? payload.detail.map((item) => item.msg || String(item)).join(" ")
      : payload.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return payload;
}
