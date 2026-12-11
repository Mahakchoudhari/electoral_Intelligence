/**
 * Server-side pagination helpers for Root Admin list APIs.
 *
 * Contract (normalized):
 *   { items, total, page, page_size, total_pages }
 *
 * Never treat `items.length` as the dataset total.
 */

export const PAGE_SIZE_OPTIONS = [25, 50, 100];
export const MAX_PAGE_SIZE = 100;
export const DEFAULT_PAGE_SIZE = 25;

/** Normalize heterogeneous list payloads into a stable pagination shape. */
export function normalizePageResponse(data, { page = 1, page_size = DEFAULT_PAGE_SIZE } = {}) {
  const items = Array.isArray(data?.items)
    ? data.items
    : Array.isArray(data?.users)
      ? data.users
      : Array.isArray(data?.rows)
        ? data.rows
        : [];

  let total = data?.total;
  if (total == null && data?.pagination && typeof data.pagination === "object") {
    total = data.pagination.total;
  }
  total = Number(total);
  if (!Number.isFinite(total) || total < 0) {
    // Refuse to fall back to page length — that recreates the "of 100" bug.
    total = 0;
  }

  const safePage = Math.max(1, Number(data?.page ?? page) || 1);
  const safeSize = Math.min(
    MAX_PAGE_SIZE,
    Math.max(1, Number(data?.page_size ?? page_size) || DEFAULT_PAGE_SIZE)
  );
  const totalPages = Math.max(1, Math.ceil(total / safeSize) || 1);

  return {
    items,
    total,
    page: safePage,
    page_size: safeSize,
    total_pages: totalPages,
    available: data?.available,
    raw: data,
  };
}

/**
 * Page through a small catalog (filter dropdowns / form selects).
 * Safe for districts/ACs/elections — NOT for villages/boundaries/booths.
 */
export async function fetchCatalogPages(
  listFn,
  params = {},
  { pageSize = MAX_PAGE_SIZE, maxPages = 20, maxItems = 2000 } = {}
) {
  const items = [];
  let page = 1;
  let total = Infinity;
  let available;

  while (page <= maxPages && items.length < total && items.length < maxItems) {
    const raw = await listFn({
      ...params,
      page,
      page_size: Math.min(MAX_PAGE_SIZE, pageSize),
    });
    const normalized = normalizePageResponse(raw, { page, page_size: pageSize });
    if (available === undefined && normalized.available !== undefined) {
      available = normalized.available;
    }
    total = normalized.total;
    if (!normalized.items.length) break;
    items.push(...normalized.items);
    if (items.length >= total) break;
    page += 1;
  }

  return {
    items,
    total: Number.isFinite(total) ? total : items.length,
    available,
    truncated: items.length < total,
  };
}
