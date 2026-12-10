import { IconAlertTriangle, IconRefresh } from "./RootAdminIcons.jsx";

export default function DataTable({
  columns = [],
  rows = [],
  getRowId = (row) => row.id,
  loading = false,
  error = "",
  onRetry,
  emptyTitle = "No matching records",
  emptyDescription = "Try clearing active search or filter criteria, or create a new synthetic record.",
  emptyAction,
  sortKey,
  sortDir,
  onSort,
  selectable = false,
  selectedIds,
  onToggleRow,
  onToggleAll,
  bulkActions,
  onClearSelection,
  page = 1,
  totalPages = 1,
  pageSize = 10,
  totalItems = 0,
  onPageChange,
  onPageSizeChange,
}) {
  if (error) {
    return (
      <div className="ra-table-card">
        <div className="ra-state-box" role="alert">
          <IconAlertTriangle size={26} />
          <h3>Unable to load data</h3>
          <p>{error}</p>
          {onRetry && (
            <button type="button" className="ra-btn ra-btn-sm" onClick={onRetry}>
              <IconRefresh size={14} />
              Retry
            </button>
          )}
        </div>
      </div>
    );
  }

  if (loading) {
    return (
      <div className="ra-table-card">
        <div className="ra-card-body" style={{ display: "grid", gap: "12px" }} aria-busy="true">
          {[1, 2, 3, 4, 5].map((i) => (
            <div key={i} className="ra-skeleton-row" style={{ width: `${100 - (i % 3) * 8}%` }} />
          ))}
        </div>
      </div>
    );
  }

  const selectedCount = selectedIds ? selectedIds.size : 0;
  const allVisibleSelected =
    selectable && rows.length > 0 && rows.every((row) => selectedIds?.has(getRowId(row)));

  return (
    <div className="ra-table-card">
      {selectable && selectedCount > 0 && (
        <div className="ra-bulk-bar">
          <div>
            <strong>{selectedCount}</strong> {selectedCount === 1 ? "row" : "rows"} selected
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
            {bulkActions}
            {onClearSelection && (
              <button type="button" className="ra-btn ra-btn-sm" onClick={onClearSelection}>
                Clear selection
              </button>
            )}
          </div>
        </div>
      )}

      {rows.length === 0 ? (
        <div className="ra-state-box">
          <h3>{emptyTitle}</h3>
          <p>{emptyDescription}</p>
          {emptyAction}
        </div>
      ) : (
        <div className="ra-table-scroll">
          <table className="ra-table">
            <thead>
              <tr>
                {selectable && (
                  <th style={{ width: "38px" }}>
                    <input
                      type="checkbox"
                      checked={allVisibleSelected}
                      onChange={onToggleAll}
                      aria-label="Select all visible rows"
                    />
                  </th>
                )}
                {columns.map((col) => {
                  const sortable = Boolean(col.sortable && onSort);
                  const isSorted = sortKey === col.key;
                  return (
                    <th
                      key={col.key}
                      className={sortable ? "is-sortable" : ""}
                      style={col.width ? { width: col.width } : undefined}
                      onClick={sortable ? () => onSort(col.key) : undefined}
                    >
                      <span style={{ display: "inline-flex", alignItems: "center", gap: "4px" }}>
                        {col.label}
                        {sortable && (
                          <span style={{ opacity: isSorted ? 1 : 0.35, fontSize: "10px" }}>
                            {isSorted ? (sortDir === "asc" ? "▲" : "▼") : "⇅"}
                          </span>
                        )}
                      </span>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const rowId = getRowId(row);
                const isSelected = Boolean(selectedIds?.has(rowId));
                return (
                  <tr key={rowId} className={isSelected ? "is-selected" : ""}>
                    {selectable && (
                      <td>
                        <input
                          type="checkbox"
                          checked={isSelected}
                          onChange={() => onToggleRow(rowId)}
                          aria-label={`Select row ${rowId}`}
                        />
                      </td>
                    )}
                    {columns.map((col) => (
                      <td key={col.key}>
                        {col.render ? col.render(row) : row[col.key] ?? "—"}
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {onPageChange && totalItems > 0 && (
        <div className="ra-table-footer">
          <div>
            Showing{" "}
            <strong>
              {(page - 1) * pageSize + 1}–{Math.min(page * pageSize, totalItems)}
            </strong>{" "}
            of <strong>{totalItems}</strong> records
          </div>
          <div className="ra-pagination">
            {onPageSizeChange && (
              <select
                className="ra-select"
                style={{ width: "auto", height: "28px", fontSize: "12px" }}
                value={pageSize}
                onChange={(e) => onPageSizeChange(Number(e.target.value))}
                aria-label="Rows per page"
              >
                {[10, 20, 50].map((size) => (
                  <option key={size} value={size}>
                    {size} / page
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              className="ra-btn ra-btn-sm"
              disabled={page <= 1}
              onClick={() => onPageChange(page - 1)}
            >
              Prev
            </button>
            <span style={{ padding: "0 6px" }}>
              Page <strong>{page}</strong> of {totalPages}
            </span>
            <button
              type="button"
              className="ra-btn ra-btn-sm"
              disabled={page >= totalPages}
              onClick={() => onPageChange(page + 1)}
            >
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
