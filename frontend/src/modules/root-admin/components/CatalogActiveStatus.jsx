import StatusBadge from "./StatusBadge.jsx";

export const CATALOG_ACTIVE_FILTER_OPTIONS = [
  { value: "ALL", label: "All statuses" },
  { value: "true", label: "Active only" },
  { value: "false", label: "Inactive only" },
];

export function CatalogActiveStatus({ isActive }) {
  const active = isActive !== false;
  return (
    <StatusBadge tone={active ? "success" : "neutral"}>
      {active ? "Active" : "Inactive"}
    </StatusBadge>
  );
}

export function CatalogActiveField({ id, checked, onChange, disabled = false }) {
  return (
    <div className="ra-form-field">
      <label className="ra-checkbox-label" htmlFor={id}>
        <input
          id={id}
          type="checkbox"
          checked={checked !== false}
          disabled={disabled}
          onChange={(e) => onChange(e.target.checked)}
        />
        Active catalog entry
      </label>
      <p style={{ margin: "6px 0 0", fontSize: "12px", color: "var(--ra-text-muted)" }}>
        Inactive rows stay in the database for history and FK integrity but are hidden from default dropdowns.
      </p>
    </div>
  );
}