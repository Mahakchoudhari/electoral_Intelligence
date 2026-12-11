import { PAGE_SIZE_OPTIONS } from "../services/api/pagination.js";

const PAGE_SIZES = PAGE_SIZE_OPTIONS;

function buildPageList(page, totalPages) {
  if (totalPages <= 7) {
    return Array.from({ length: totalPages }, (_, i) => i + 1);
  }
  const pages = new Set([1, totalPages, page, page - 1, page + 1, page - 2, page + 2]);
  const sorted = [...pages].filter((p) => p >= 1 && p <= totalPages).sort((a, b) => a - b);
  const result = [];
  for (let i = 0; i < sorted.length; i += 1) {
    if (i > 0 && sorted[i] - sorted[i - 1] > 1) result.push("…");
    result.push(sorted[i]);
  }
  return result;
}

/**
 * Reusable Root Admin pagination.
 * Supports total-count page numbers; omit totalItems for range-only UI.
 */
export default function Pagination({
  page = 1,
  pageSize = 25,
  totalItems,
  totalPages,
  onPageChange,
  onPageSizeChange,
  pageSizes = PAGE_SIZES,
  disabled = false,
}) {
  if (!onPageChange) return null;

  const hasTotal = typeof totalItems === "number" && totalItems >= 0;
  const computedTotalPages =
    typeof totalPages === "number" && totalPages > 0
      ? totalPages
      : hasTotal
        ? Math.max(1, Math.ceil(totalItems / pageSize) || 1)
        : null;

  const safePage = computedTotalPages ? Math.min(Math.max(1, page), computedTotalPages) : Math.max(1, page);
  const start = hasTotal && totalItems === 0 ? 0 : (safePage - 1) * pageSize + 1;
  const end = hasTotal ? Math.min(safePage * pageSize, totalItems) : safePage * pageSize;

  const canPrev = safePage > 1 && !disabled;
  const canNext = computedTotalPages ? safePage < computedTotalPages && !disabled : !disabled;
  const pageList = computedTotalPages ? buildPageList(safePage, computedTotalPages) : null;

  return (
    <div className="ra-table-footer">
      <div className="ra-pagination-meta">
        {hasTotal ? (
          <>
            Showing{" "}
            <strong>
              {start}–{end}
            </strong>{" "}
            of <strong>{totalItems}</strong> records
          </>
        ) : (
          <>
            Page <strong>{safePage}</strong>
            {computedTotalPages ? (
              <>
                {" "}
                of <strong>{computedTotalPages}</strong>
              </>
            ) : null}
          </>
        )}
      </div>

      <div className="ra-pagination" role="navigation" aria-label="Pagination">
        {onPageSizeChange && (
          <select
            className="ra-select"
            style={{ width: "auto", height: "28px", fontSize: "12px" }}
            value={pageSize}
            disabled={disabled}
            onChange={(e) => onPageSizeChange(Number(e.target.value))}
            aria-label="Rows per page"
          >
            {pageSizes.map((size) => (
              <option key={size} value={size}>
                {size} / page
              </option>
            ))}
          </select>
        )}

        {computedTotalPages && (
          <button
            type="button"
            className="ra-page-btn"
            disabled={!canPrev}
            onClick={() => onPageChange(1)}
            aria-label="First page"
          >
            «
          </button>
        )}

        <button
          type="button"
          className="ra-page-btn"
          disabled={!canPrev}
          onClick={() => onPageChange(safePage - 1)}
          aria-label="Previous page"
        >
          ‹
        </button>

        {pageList ? (
          <div className="ra-pagination-pages">
            {pageList.map((item, idx) =>
              item === "…" ? (
                <span key={`ellipsis-${idx}`} aria-hidden="true">
                  …
                </span>
              ) : (
                <button
                  key={item}
                  type="button"
                  className={`ra-page-btn ${item === safePage ? "is-active" : ""}`}
                  disabled={disabled}
                  aria-current={item === safePage ? "page" : undefined}
                  aria-label={`Page ${item}`}
                  onClick={() => onPageChange(item)}
                >
                  {item}
                </button>
              )
            )}
          </div>
        ) : (
          <span style={{ padding: "0 6px" }}>
            Page <strong>{safePage}</strong>
          </span>
        )}

        <button
          type="button"
          className="ra-page-btn"
          disabled={!canNext || (computedTotalPages != null && safePage >= computedTotalPages)}
          onClick={() => onPageChange(safePage + 1)}
          aria-label="Next page"
        >
          ›
        </button>

        {computedTotalPages && (
          <button
            type="button"
            className="ra-page-btn"
            disabled={disabled || safePage >= computedTotalPages}
            onClick={() => onPageChange(computedTotalPages)}
            aria-label="Last page"
          >
            »
          </button>
        )}
      </div>
    </div>
  );
}

export { PAGE_SIZES };
