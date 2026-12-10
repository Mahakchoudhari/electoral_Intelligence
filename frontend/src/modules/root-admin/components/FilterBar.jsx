import { IconSearch, IconX } from "./RootAdminIcons.jsx";

export default function FilterBar({
  search = "",
  onSearchChange,
  searchPlaceholder = "Search records...",
  filters = [],
  onReset,
  actions,
}) {
  const hasActiveFilter =
    Boolean(search) || filters.some((f) => f.value !== undefined && f.value !== "" && f.value !== "ALL");

  return (
    <div className="ra-filter-bar">
      <div className="ra-filter-controls">
        {onSearchChange && (
          <div className="ra-search-wrap">
            <span className="ra-search-icon">
              <IconSearch size={14} />
            </span>
            <input
              type="search"
              className="ra-input"
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder={searchPlaceholder}
              aria-label={searchPlaceholder}
            />
          </div>
        )}

        {filters.map((filter) => (
          <select
            key={filter.key}
            className="ra-select ra-select-inline"
            value={filter.value ?? "ALL"}
            onChange={(e) => filter.onChange(e.target.value)}
            aria-label={filter.label}
          >
            {filter.options.map((opt) => (
              <option key={String(opt.value)} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        ))}

        {hasActiveFilter && onReset && (
          <button
            type="button"
            className="ra-btn ra-btn-sm ra-btn-ghost"
            onClick={onReset}
          >
            <IconX size={13} />
            Reset
          </button>
        )}
      </div>

      {actions && <div className="ra-page-actions">{actions}</div>}
    </div>
  );
}
