import { useEffect, useId, useRef } from "react";
import { IconX } from "./RootAdminIcons.jsx";

function getFocusable(container) {
  if (!container) return [];
  return [
    ...container.querySelectorAll(
      'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
    ),
  ];
}

export default function FormDrawer({
  open,
  title,
  subtitle,
  size = "md",
  onClose,
  onSubmit,
  submitLabel = "Save",
  submitting = false,
  dirty = false,
  error = "",
  footerExtra,
  children,
}) {
  const titleId = useId();
  const panelRef = useRef(null);
  const previouslyFocused = useRef(null);

  useEffect(() => {
    if (!open) return undefined;

    previouslyFocused.current = document.activeElement;
    const panel = panelRef.current;
    const focusables = getFocusable(panel);
    (focusables[0] || panel)?.focus?.();

    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    return () => {
      document.body.style.overflow = previousOverflow;
      previouslyFocused.current?.focus?.();
    };
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const panel = panelRef.current;

    const onKeyDown = (event) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        if (dirty) {
          const confirmed = window.confirm("You have unsaved changes. Discard them?");
          if (!confirmed) return;
        }
        onClose?.();
        return;
      }

      if (event.key !== "Tab" || !panel) return;
      const nodes = getFocusable(panel);
      if (nodes.length === 0) return;
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onClose, submitting, dirty]);

  if (!open) return null;

  const handleClose = () => {
    if (dirty) {
      const confirmed = window.confirm("You have unsaved changes. Discard them?");
      if (!confirmed) return;
    }
    onClose?.();
  };

  const content = (
    <>
      <div className="ra-drawer-header">
        <div>
          <h2 id={titleId}>{title}</h2>
          {subtitle && <p>{subtitle}</p>}
        </div>
        <button
          type="button"
          className="ra-icon-btn"
          onClick={handleClose}
          aria-label="Close drawer"
          disabled={submitting}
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
        <button type="button" className="ra-btn" onClick={handleClose} disabled={submitting}>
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
    <div
      className="ra-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) handleClose();
      }}
    >
      {onSubmit ? (
        <form
          ref={panelRef}
          tabIndex={-1}
          className={`ra-drawer ${size === "lg" ? "ra-drawer-lg" : ""}`}
          onSubmit={(e) => {
            e.preventDefault();
            if (!submitting) onSubmit(e);
          }}
        >
          {content}
        </form>
      ) : (
        <div
          ref={panelRef}
          tabIndex={-1}
          className={`ra-drawer ${size === "lg" ? "ra-drawer-lg" : ""}`}
        >
          {content}
        </div>
      )}
    </div>
  );
}
