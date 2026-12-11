import { useCallback, useMemo, useState } from "react";

/**
 * CLIENT-SIDE table helpers only.
 *
 * Do NOT use this for Root Admin API list pages. Passing a single API page
 * (e.g. page_size=100) into this hook and reading `sortedRows.length` as the
 * total recreates the systemic "Showing 1–25 of 100" defect.
 *
 * For live Root Admin modules use `useServerPagination` + server `total`.
 */
export function useTableState(
  rows = [],
  {
    initialSortKey = null,
    initialSortDir = "asc",
    initialPageSize = 25,
    searchFields = [],
    getRowId = (row) => row.id,
    filterPredicate = null,
  } = {}
) {
  const [search, setSearch] = useState("");
  const [filters, setFilters] = useState({});
  const [{ key: sortKey, direction: sortDir }, setSort] = useState({
    key: initialSortKey, direction: initialSortDir,
  });
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(initialPageSize);
  const [selectedIds, setSelectedIds] = useState(() => new Set());

  const setFilter = useCallback((key, value) => {
    setFilters((prev) => ({ ...prev, [key]: value }));
    setPage(1);
  }, []);

  const resetFilters = useCallback(() => {
    setSearch("");
    setFilters({});
    setPage(1);
  }, []);

  const updateSearch = useCallback((value) => {
    setSearch(value);
    setPage(1);
  }, []);

  const toggleSort = useCallback((key) => {
    setSort((previous) => ({
      key,
      direction: previous.key === key && previous.direction === "asc" ? "desc" : "asc",
    }));
  }, []);

  const filteredRows = useMemo(() => {
    const q = search.trim().toLowerCase();
    return rows.filter((row) => {
      if (q && searchFields.length > 0) {
        const matched = searchFields.some((field) => {
          const val = typeof field === "function" ? field(row) : row[field];
          return String(val ?? "").toLowerCase().includes(q);
        });
        if (!matched) return false;
      }
      if (filterPredicate && !filterPredicate(row, filters)) {
        return false;
      }
      return true;
    });
  }, [rows, search, searchFields, filterPredicate, filters]);

  const sortedRows = useMemo(() => {
    if (!sortKey) return filteredRows;
    const copy = [...filteredRows];
    copy.sort((a, b) => {
      const av = a[sortKey];
      const bv = b[sortKey];
      if (av === bv) return 0;
      if (av === null || av === undefined) return 1;
      if (bv === null || bv === undefined) return -1;
      if (typeof av === "number" && typeof bv === "number") {
        return sortDir === "asc" ? av - bv : bv - av;
      }
      const cmp = String(av).localeCompare(String(bv), undefined, { numeric: true });
      return sortDir === "asc" ? cmp : -cmp;
    });
    return copy;
  }, [filteredRows, sortKey, sortDir]);

  const totalPages = Math.max(1, Math.ceil(sortedRows.length / pageSize));
  const safePage = Math.min(page, totalPages);

  const pagedRows = useMemo(() => {
    const start = (safePage - 1) * pageSize;
    return sortedRows.slice(start, start + pageSize);
  }, [sortedRows, safePage, pageSize]);

  const toggleRow = useCallback((id) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const toggleAllVisible = useCallback(() => {
    const visibleIds = pagedRows.map(getRowId);
    setSelectedIds((prev) => {
      const allSelected = visibleIds.length > 0 && visibleIds.every((id) => prev.has(id));
      const next = new Set(prev);
      if (allSelected) {
        visibleIds.forEach((id) => next.delete(id));
      } else {
        visibleIds.forEach((id) => next.add(id));
      }
      return next;
    });
  }, [pagedRows, getRowId]);

  const clearSelection = useCallback(() => {
    setSelectedIds(new Set());
  }, []);

  return {
    search,
    setSearch: updateSearch,
    filters,
    setFilter,
    resetFilters,
    sortKey,
    sortDir,
    toggleSort,
    page: safePage,
    setPage,
    pageSize,
    setPageSize: (size) => {
      setPageSize(size);
      setPage(1);
    },
    totalPages,
    filteredRows,
    sortedRows,
    pagedRows,
    selectedIds,
    toggleRow,
    toggleAllVisible,
    clearSelection,
  };
}
