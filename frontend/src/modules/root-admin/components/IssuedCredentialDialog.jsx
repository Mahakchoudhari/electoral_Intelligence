import { useState } from "react";
import ConfirmDialog from "./ConfirmDialog.jsx";

/**
 * One-time temporary credential reveal after create/reset.
 * Password is shown once; never persisted in plaintext after dismiss.
 */
export default function IssuedCredentialDialog({
  credential,
  onClose,
}) {
  const [copied, setCopied] = useState(false);

  if (!credential) return null;

  const loginBlocked = Boolean(credential.is_blocked);
  const loginInactive = !loginBlocked && credential.is_active === false;
  const canLogin = !loginBlocked && credential.is_active !== false;

  const handleCopy = async () => {
    const text = [
      `Username: ${credential.username}`,
      `Temporary Password: ${credential.temporary_password}`,
    ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  const modeLabel = credential.mode === "created" ? "created" : "password reset";

  return (
    <ConfirmDialog
      open
      title="Temporary Credential Issued"
      message={`One-time temporary password for "${credential.username}" (${modeLabel}). Copy it now — it is not stored in plain text and will not be shown again.`}
      confirmLabel="Done"
      cancelLabel="Close"
      onCancel={onClose}
      onConfirm={onClose}
    >
      <div className="ra-alert ra-alert-info" style={{ fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace", fontSize: "13px" }}>
        <div>Username: <strong>{credential.username}</strong></div>
        <div>
          Temporary Password:{" "}
          <strong data-testid="issued-temp-password">{credential.temporary_password || "—"}</strong>
        </div>
        <div>must_change_password: <strong>true</strong></div>
      </div>

      <div style={{ display: "flex", gap: "8px", marginTop: "10px", flexWrap: "wrap" }}>
        <button type="button" className="ra-btn ra-btn-primary" onClick={handleCopy}>
          {copied ? "Copied" : "Copy credentials"}
        </button>
      </div>

      {canLogin ? (
        <p className="ra-form-hint" style={{ marginTop: "12px" }}>
          User signs in at <span className="ra-code">/login</span> with this temporary password, then must set a new password before portal access.
        </p>
      ) : null}

      {loginBlocked ? (
        <div className="ra-alert ra-alert-error" style={{ marginTop: "12px" }} role="alert">
          Account is <strong>blocked</strong>. Unblock the user before they can sign in with this password.
        </div>
      ) : null}

      {loginInactive ? (
        <div className="ra-alert ra-alert-warning" style={{ marginTop: "12px" }} role="alert">
          Account is <strong>inactive</strong>. Activate the user (Edit → Active) before they can sign in with this password.
        </div>
      ) : null}
    </ConfirmDialog>
  );
}
