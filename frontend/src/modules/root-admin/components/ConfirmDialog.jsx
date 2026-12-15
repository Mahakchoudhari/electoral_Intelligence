export default function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  tone = "primary",
  busy = false,
  confirmDisabled = false,
  children,
  onConfirm,
  onCancel,
}) {
  if (!open) return null;

  return (
    <div className="ra-overlay ra-overlay-center" role="dialog" aria-modal="true" aria-labelledby="ra-confirm-title">
      <div className="ra-modal">
        <div className="ra-modal-body">
          <h2 id="ra-confirm-title" style={{ margin: "0 0 8px", fontSize: "16px" }}>
            {title}
          </h2>
          {message && (
            <p style={{ margin: "0 0 12px", color: "var(--ra-text-secondary)", fontSize: "13px", lineHeight: 1.55 }}>
              {message}
            </p>
          )}
          {children}
        </div>
        <div className="ra-modal-footer">
          <button type="button" className="ra-btn" onClick={onCancel} disabled={busy}>
            {cancelLabel}
          </button>
          <button
            type="button"
            className={`ra-btn ${tone === "danger" ? "ra-btn-danger" : "ra-btn-primary"}`}
            onClick={onConfirm}
            disabled={busy || confirmDisabled}
          >
            {busy ? "Processing..." : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
