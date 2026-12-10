import { IconX } from "./RootAdminIcons.jsx";

export default function FormDrawer({
  open,
  title,
  subtitle,
  size = "md",
  onClose,
  onSubmit,
  submitLabel = "Save",
  submitting = false,
  error = "",
  footerExtra,
  children,
}) {
  if (!open) return null;

  const content = (
    <>
      <div className="ra-drawer-header">
        <div>
          <h2>{title}</h2>
          {subtitle && <p>{subtitle}</p>}
        </div>
        <button
          type="button"
          className="ra-icon-btn"
          onClick={onClose}
          aria-label="Close drawer"
        >
          <IconX size={16} />
        </button>
      </div>

      <div className="ra-drawer-body">
        {error && (
          <div className="ra-alert ra-alert-error" role="alert">
            {error}
          </div>
        )}
        {children}
      </div>

      <div className="ra-drawer-footer">
        {footerExtra}
        <button type="button" className="ra-btn" onClick={onClose} disabled={submitting}>
          Cancel
        </button>
        {onSubmit && (
          <button type="submit" className="ra-btn ra-btn-primary" disabled={submitting}>
            {submitting ? "Saving..." : submitLabel}
          </button>
        )}
      </div>
    </>
  );

  return (
    <div className="ra-overlay" role="dialog" aria-modal="true" aria-label={title}>
      {onSubmit ? (
        <form
          className={`ra-drawer ${size === "lg" ? "ra-drawer-lg" : ""}`}
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit(e);
          }}
        >
          {content}
        </form>
      ) : (
        <div className={`ra-drawer ${size === "lg" ? "ra-drawer-lg" : ""}`}>
          {content}
        </div>
      )}
    </div>
  );
}
