/**
 * Centralized environment configuration for direct backend communication.
 * All API requests target their respective backend origins directly without proxy routing.
 */

function trimTrailingSlashes(value) {
  return String(value || "").trim().replace(/\/+$/, "");
}

function isValidHttpUrl(value) {
  if (!value) return false;
  try {
    const parsed = new URL(value);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export const ANALYTICS_API_URL = trimTrailingSlashes(import.meta.env.VITE_API_URL);

export const ANALYTICS_GRAPHQL_URL =
  trimTrailingSlashes(import.meta.env.VITE_GRAPHQL_API) ||
  (ANALYTICS_API_URL ? `${ANALYTICS_API_URL}/graphql` : "");

export const CALLER_API_URL = trimTrailingSlashes(import.meta.env.VITE_CALLER_API_URL);

export function getEnvValidationErrors() {
  const errors = [];

  if (!ANALYTICS_API_URL) {
    errors.push("Missing required environment variable: VITE_API_URL (Analytics Backend base URL).");
  } else if (!isValidHttpUrl(ANALYTICS_API_URL)) {
    errors.push(`Invalid VITE_API_URL "${ANALYTICS_API_URL}". Expected an absolute http:// or https:// URL.`);
  }

  const rawGraphql = trimTrailingSlashes(import.meta.env.VITE_GRAPHQL_API);
  if (rawGraphql && !isValidHttpUrl(rawGraphql)) {
    errors.push(`Invalid VITE_GRAPHQL_API "${rawGraphql}". Expected an absolute http:// or https:// URL.`);
  } else if (!ANALYTICS_GRAPHQL_URL) {
    errors.push("Missing Analytics GraphQL endpoint: set VITE_API_URL or VITE_GRAPHQL_API.");
  }

  if (!CALLER_API_URL) {
    errors.push("Missing required environment variable: VITE_CALLER_API_URL (Caller Service base URL).");
  } else if (!isValidHttpUrl(CALLER_API_URL)) {
    errors.push(`Invalid VITE_CALLER_API_URL "${CALLER_API_URL}". Expected an absolute http:// or https:// URL.`);
  }

  return errors;
}

export function getAnalyticsGraphqlUrl() {
  if (!ANALYTICS_GRAPHQL_URL || !isValidHttpUrl(ANALYTICS_GRAPHQL_URL)) {
    throw new Error(
      "Analytics GraphQL URL is not configured. Set VITE_API_URL (or VITE_GRAPHQL_API) to a valid http(s):// backend URL."
    );
  }
  return ANALYTICS_GRAPHQL_URL;
}

export function buildAnalyticsApiUrl(path) {
  if (!ANALYTICS_API_URL || !isValidHttpUrl(ANALYTICS_API_URL)) {
    throw new Error(
      "Analytics Backend URL is not configured. Set VITE_API_URL to a valid http(s):// backend URL."
    );
  }
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${ANALYTICS_API_URL}${normalizedPath}`;
}

export function buildCallerApiUrl(path) {
  if (!CALLER_API_URL || !isValidHttpUrl(CALLER_API_URL)) {
    throw new Error(
      "Caller Service URL is not configured. Set VITE_CALLER_API_URL to a valid http(s):// backend URL."
    );
  }
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${CALLER_API_URL}${normalizedPath}`;
}
