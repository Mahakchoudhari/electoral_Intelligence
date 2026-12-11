import { useCallback, useEffect, useEffectEvent, useRef, useState } from "react";
import {
  DEFAULT_PAGE_SIZE,
  normalizePageResponse,
} from "../services/api/pagination.js";

/**
 * Server-driven table pagination for Root Admin modules.
 *
 * - Requests only the active page from the API (never hydrates the full table).
 * - Uses server `total` for Pagination / tab badges.
 * - Drops stale responses when filters/page change mid-flight.
 * - Resets to page 1 when `filterKey` changes.
 */
export function useServerPagination({
  fetcher,
  filterKey = "",
  initialPageSize = DEFAULT_PAGE_SIZE,
  mapItems,
  enabled = true,
}) {
  const [page, setPage] = useState(1);
  const [pageSize, setPageSizeState] = useState(initialPageSize);
  const [rows, setRows] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(Boolean(enabled));
  const [error, setError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const [extra, setExtra] = useState(null);
  const requestSeq = useRef(0);

  useEffect(() => {
    setPage(1);
  }, [filterKey]);

  const load = useEffectEvent(async () => {
    if (!enabled) {
      setRows([]);
      setTotal(0);
      setLoading(false);
      setError("");
      return;
    }
    const seq = ++requestSeq.current;
    setLoading(true);
    setError("");
    try {
      const raw = await fetcher({ page, page_size: pageSize });
      if (seq !== requestSeq.current) return;
      const normalized = normalizePageResponse(raw, { page, page_size: pageSize });
      const items = mapItems ? mapItems(normalized.items, normalized.raw) : normalized.items;
      setRows(items);
      setTotal(normalized.total);
      setExtra(normalized.raw);
    } catch (err) {
      if (seq !== requestSeq.current) return;
      setRows([]);
      setTotal(0);
      setExtra(null);
      setError(err?.message || "Failed to load records.");
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  });

  useEffect(() => {
    load();
  }, [enabled, filterKey, page, pageSize, reloadKey]);

  const reload = useCallback(() => setReloadKey((k) => k + 1), []);

  const setPageSize = useCallback((size) => {
    setPageSizeState(size);
    setPage(1);
  }, []);

  const totalPages = Math.max(1, Math.ceil(total / pageSize) || 1);

  return {
    rows,
    total,
    page,
    setPage,
    pageSize,
    setPageSize,
    totalPages,
    loading,
    error,
    reload,
    extra,
  };
}
