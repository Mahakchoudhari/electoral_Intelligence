import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";
import IssuedCredentialDialog from "../../components/IssuedCredentialDialog.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import {
  getUserDetail,
  resetUserPassword,
  revokeUserSessions,
  toggleUserBlock,
  updateUser,
} from "../../services/rootAdminApi.js";
import {
  INTERFACE_OPTIONS,
  effectiveInterfaces,
  interfaceLabel,
  interfaceTone,
  normalizeInterfaces,
} from "./interfaceAccess.js";

function accountTone(user) {
  if (user.is_blocked || user.account_status === "blocked") return "danger";
  if (!user.is_active || user.account_status === "inactive") return "neutral";
  return "success";
}

function accountLabel(user) {
  if (user.is_blocked || user.account_status === "blocked") return "Blocked";
  if (!user.is_active || user.account_status === "inactive") return "Inactive";
  return "Active";
}

export default function UserDetailPage() {
  const { id } = useParams();
  const { data, loading, error, reload } = useRootAdminResource(
    () => getUserDetail(id),
    id,
    { subscribeMock: false }
  );
  const { pushToast } = useRootAdminToast();
  const [issuedCredential, setIssuedCredential] = useState(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const [busy, setBusy] = useState(false);

  if (loading && !data) {
    return (
      <div className="ra-card">
        <div className="ra-card-body" style={{ display: "grid", gap: "10px" }}>
          <div className="ra-skeleton-row" style={{ width: "40%" }} />
          <div className="ra-skeleton-row" style={{ width: "70%" }} />
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="ra-card">
        <div className="ra-state-box" role="alert">
          <h3>User not found</h3>
          <p>{error}</p>
          <Link to="/root-admin/users" className="ra-btn ra-btn-primary">
            Back to Users
          </Link>
        </div>
      </div>
    );
  }

  const { user, activity = [] } = data;

  const handleToggleInterface = async (key) => {
    const current = effectiveInterfaces(user);
    const next = current.includes(key)
      ? current.filter((k) => k !== key)
      : normalizeInterfaces([...current, key]);
    if (!next.length) {
      pushToast("At least one interface must remain assigned.", { type: "error" });
      return;
    }
    setBusy(true);
    try {
      await updateUser(user.pid, {
        username: user.username,
        is_active: user.is_active,
        interfaces: next,
      });
      pushToast(`Updated ${interfaceLabel(key)} access for ${user.username}.`);
      reload();
    } catch (err) {
      pushToast(err?.message || "Update failed", { type: "error" });
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmResetPw = async () => {
    setBusy(true);
    try {
      const res = await resetUserPassword(user.pid);
      const temporary_password = res?.temporary_password;
      if (!temporary_password) {
        throw new Error("Server did not return a temporary password. Retry the reset.");
      }
      const nextUser = res.user || user;
      setConfirmReset(false);
      setIssuedCredential({
        username: nextUser.username || user.username,
        temporary_password,
        mode: "reset",
        is_active: nextUser.is_active ?? user.is_active,
        is_blocked: nextUser.is_blocked ?? user.is_blocked,
      });
      pushToast("Temporary password issued. Copy it now.");
      reload();
    } catch (err) {
      pushToast(err?.message || "Failed", { type: "error" });
    } finally {
      setBusy(false);
    }
  };

  const handleRevokeSessions = async () => {
    setBusy(true);
    try {
      await revokeUserSessions(user.pid);
      pushToast(`Sessions revoked for ${user.username}.`);
      reload();
    } catch (err) {
      pushToast(err?.message || "Failed to revoke sessions", { type: "error" });
    } finally {
      setBusy(false);
    }
  };

  const handleToggleBlock = async () => {
    setBusy(true);
    try {
      await toggleUserBlock(user.pid, {
        block: !user.is_blocked,
        reason: !user.is_blocked ? "Blocked from User Detail view" : "",
      });
      pushToast(user.is_blocked ? "User unblocked." : "User blocked.");
      reload();
    } catch (err) {
      pushToast(err?.message || "Failed", { type: "error" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>{user.username}</h1>
          <p>
            User PID <span className="ra-code">#{user.pid}</span> · Centralized RBAC (no AC-level assignments)
          </p>
        </div>
        <div className="ra-page-actions">
          <Link to="/root-admin/users" className="ra-btn">
            ← All Users
          </Link>
          <button
            type="button"
            className="ra-btn"
            onClick={() => setConfirmReset(true)}
            disabled={busy}
          >
            Reset Password
          </button>
          <button type="button" className="ra-btn" onClick={handleRevokeSessions} disabled={busy}>
            Revoke Sessions
          </button>
          <button
            type="button"
            className={`ra-btn ${user.is_blocked ? "ra-btn-primary" : "ra-btn-danger"}`}
            onClick={handleToggleBlock}
            disabled={busy}
          >
            {user.is_blocked ? "Unblock Account" : "Block Account"}
          </button>
        </div>
      </div>

      <div className="ra-grid-2">
        <section className="ra-card">
          <div className="ra-card-header">
            <h2>Account Metadata (<span className="ra-code">call_centre_user</span>)</h2>
            <StatusBadge tone={accountTone(user)}>{accountLabel(user)}</StatusBadge>
          </div>
          <div className="ra-card-body" style={{ display: "grid", gap: "10px" }}>
            <div><strong>PID:</strong> <span className="ra-code">{user.pid}</span></div>
            <div>
              <strong>Effective Access:</strong>{" "}
              <span style={{ display: "inline-flex", gap: "4px", flexWrap: "wrap", marginLeft: "4px" }}>
                {effectiveInterfaces(user).length ? (
                  effectiveInterfaces(user).map((key) => (
                    <StatusBadge key={key} tone={interfaceTone(key)}>
                      {interfaceLabel(key)}
                    </StatusBadge>
                  ))
                ) : (
                  <StatusBadge tone="warning">No Access</StatusBadge>
                )}
              </span>
            </div>
            <div><strong>Display Role:</strong> <StatusBadge tone="neutral">{user.role}</StatusBadge></div>
            <div><strong>Token Version:</strong> {user.token_version}</div>
            <div>
              <strong>Must Change Password:</strong>{" "}
              <StatusBadge tone={user.must_change_password ? "warning" : "neutral"}>
                {user.must_change_password ? "Yes" : "No"}
              </StatusBadge>
            </div>
            <div>
              <strong>Credential Status:</strong>{" "}
              <StatusBadge
                tone={
                  user.credential_status === "reset_required"
                    ? "danger"
                    : user.credential_status === "temporary_password_issued"
                      ? "warning"
                      : "neutral"
                }
              >
                {user.credential_status === "reset_required"
                  ? "Reset Required"
                  : user.credential_status === "temporary_password_issued"
                    ? "Temporary Password Issued"
                    : "Configured"}
              </StatusBadge>
            </div>
            <div><strong>Created At:</strong> {user.created_at ? new Date(user.created_at).toLocaleString() : "—"}</div>
            <div><strong>Last Login:</strong> {user.last_login_at ? new Date(user.last_login_at).toLocaleString() : "Never"}</div>
            {user.blocked_reason && (
              <div className="ra-alert ra-alert-error">
                <strong>Blocked Reason:</strong> {user.blocked_reason}
              </div>
            )}
          </div>
        </section>

        <section className="ra-card">
          <div className="ra-card-header">
            <h2>Interface Access</h2>
            <StatusBadge tone="neutral">Independent · Non-Root</StatusBadge>
          </div>
          <div className="ra-card-body" style={{ display: "grid", gap: "12px" }}>
            <p style={{ margin: 0, color: "var(--ra-text-secondary)" }}>
              Toggle interfaces independently. Caller Admin does not grant Caller workspace. Root Admin privileges stay in{" "}
              <span className="ra-code">root_admins</span> and cannot be assigned here.
            </p>
            {INTERFACE_OPTIONS.map((opt) => (
              <label key={opt.key} className="ra-checkbox-card">
                <input
                  type="checkbox"
                  checked={effectiveInterfaces(user).includes(opt.key)}
                  onChange={() => handleToggleInterface(opt.key)}
                  disabled={busy}
                />
                <div>
                  <strong>
                    {opt.label} ({opt.path})
                  </strong>
                  <div className="ra-form-hint">{opt.hint}</div>
                </div>
              </label>
            ))}
          </div>
        </section>
      </div>

      <section className="ra-card">
        <div className="ra-card-header">
          <h2>User Activity & Administrative History</h2>
          <span className="ra-badge ra-badge-neutral">{activity.length} events</span>
        </div>
        {activity.length === 0 ? (
          <div className="ra-state-box">
            <h3>No recorded events yet</h3>
            <p>Perform a role update, password reset, or block toggle to generate audit entries.</p>
          </div>
        ) : (
          <div className="ra-table-scroll">
            <table className="ra-table">
              <thead>
                <tr>
                  <th>Timestamp</th>
                  <th>Action</th>
                  <th>Acting Admin</th>
                  <th>Notes</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {activity.map((item) => (
                  <tr key={item.audit_id}>
                    <td>{item.created_at ? new Date(item.created_at).toLocaleString() : "—"}</td>
                    <td><strong>{item.action}</strong></td>
                    <td><span className="ra-code">{item.acting_username}</span></td>
                    <td>{item.reason || "—"}</td>
                    <td>
                      <StatusBadge tone={item.outcome === "SUCCESS" ? "success" : "danger"}>
                        {item.outcome || "SUCCESS"}
                      </StatusBadge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <ConfirmDialog
        open={confirmReset}
        title={`Reset password for "${user.username}"?`}
        message={
          user.is_blocked
            ? "Issues a one-time temporary password and invalidates sessions. This account is blocked — unblock before the user can sign in."
            : !user.is_active
              ? "Issues a one-time temporary password and invalidates sessions. This account is inactive — activate before the user can sign in."
              : "Issues a one-time temporary password, sets must_change_password = true, and invalidates existing sessions. The user must change this password on next login."
        }
        confirmLabel="Issue Temporary Password"
        busy={busy}
        onCancel={() => setConfirmReset(false)}
        onConfirm={handleConfirmResetPw}
      />

      <IssuedCredentialDialog
        credential={issuedCredential}
        onClose={() => setIssuedCredential(null)}
      />
    </div>
  );
}
