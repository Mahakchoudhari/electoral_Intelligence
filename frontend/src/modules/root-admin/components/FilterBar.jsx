import { useEffect, useState } from "react";
import { IconSearch, IconX } from "./RootAdminIcons.jsx";

export const MIN_SEARCH_CHARS = 3;

/**
 * Draft search input: submits only on Enter or the search button.
 * Button appears when trimmed draft length >= MIN_SEARCH_CHARS.
 * Empty + Enter clears an active committed query.
 */
export function SearchField({
  value = "",
  onSubmit,
  placeholder = "Search records...",
  "aria-label": ariaLabel,
  className = "",
  style,
}) {
  const [draft, setDraft] = useState(value);

  useEffect(() => {
    setDraft(value);
  }, [value]);

  const trimmed = draft.trim();
  const canSubmitSearch = trimmed.length >= MIN_SEARCH_CHARS;

  const submit = () => {
    if (trimmed.length === 0) {
      if (value) onSubmit("");
      return;
    }
    if (trimmed.length >= MIN_SEARCH_CHARS) {
      onSubmit(trimmed);
    }
  };

  return (
    <div className={`ra-search-wrap${className ? ` ${className}` : ""}`} style={style}>
      <span className="ra-search-icon" aria-hidden="true">
        <IconSearch size={14} />
      </span>
      <input
        type="search"
        className="ra-input"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            submit();
          }
        }}
        placeholder={placeholder}
        aria-label={ariaLabel || placeholder}
      />
      {canSubmitSearch ? (
        <button
          type="button"
          className="ra-search-submit"
          onClick={submit}
          aria-label="Search"
          title="Search"
        >
          <IconSearch size={14} />
        </button>
      ) : null}
    </div>
  );
}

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
          <SearchField
            value={search}
            onSubmit={onSearchChange}
            placeholder={searchPlaceholder}
          />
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
