/**
 * Shared domain-independent formatting and date helpers.
 */

export function formatIndianNumber(value, fallback = "—") {
  if (value === null || value === undefined || value === "") return fallback;
  const num = Number(value);
  return Number.isNaN(num) ? fallback : num.toLocaleString("en-IN");
}

export function formatPercentValue(value, { decimals = null, fallback = "—" } = {}) {
  if (value === null || value === undefined || value === "") return fallback;
  const num = Number(value);
  if (Number.isNaN(num)) return fallback;
  return decimals === null ? `${value}%` : `${num.toFixed(decimals)}%`;
}

export function getLocalIsoDate(offsetDays = 0) {
  const value = new Date();
  value.setDate(value.getDate() + offsetDays);
  const local = new Date(value.getTime() - value.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
}
