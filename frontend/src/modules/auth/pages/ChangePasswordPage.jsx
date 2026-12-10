import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ROUTES } from "../../../app/router/routes.js";
import { changeRegularUserPassword } from "../../analytics/services/analyticsApi.js";
import { useAuth } from "../../../shared/auth/authContextStore.js";
import { defaultInterfaceRoute } from "../../../shared/auth/interfaces.js";
import { saveRegularUserToken } from "../../../shared/auth/sessionKeys.js";

function resolvePostChangeRoute(user) {
  return defaultInterfaceRoute(user) || ROUTES.login;
}

export default function ChangePasswordPage() {
  const navigate = useNavigate();
  const { hydrating, regularSession, applyRegularSession, logoutRegular } = useAuth();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    document.title = "Change Password | Electoral Intelligence";
  }, []);

  useEffect(() => {
    if (hydrating) return;
    if (!regularSession?.user) {
      navigate(ROUTES.login, { replace: true });
      return;
    }
    if (!regularSession.user.must_change_password) {
      navigate(resolvePostChangeRoute(regularSession.user), { replace: true });
    }
  }, [hydrating, regularSession, navigate]);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (!currentPassword || !newPassword) {
      setError("Enter your current password and a new password.");
      return;
    }
    if (newPassword.length < 8) {
      setError("New password must be at least 8 characters.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("New password confirmation does not match.");
      return;
    }
    if (newPassword === currentPassword) {
      setError("New password must differ from the current password.");
      return;
    }

    setSubmitting(true);
    setError("");
    try {
      const payload = await changeRegularUserPassword(currentPassword, newPassword);
      saveRegularUserToken(payload.access_token);
      const sessionObj = {
        token: payload.access_token,
        user: {
          actor_type: "user",
          pid: payload.pid,
          username: payload.username,
          role: payload.role,
          roles: payload.roles || [],
          portals: payload.portals || [],
          portal_roles: payload.portal_roles || {},
          interfaces: payload.interfaces || [],
          default_interface: payload.default_interface || null,
          default_portal: payload.default_portal || null,
          must_change_password: Boolean(payload.must_change_password),
        },
      };
      if (typeof applyRegularSession === "function") {
        applyRegularSession(sessionObj);
      }
      navigate(resolvePostChangeRoute(sessionObj.user), { replace: true });
    } catch (err) {
      setError(err?.message || "Unable to change password.");
    } finally {
      setSubmitting(false);
    }
  };

  if (hydrating) {
    return null;
  }

  return (
    <main
      style={{
        minHeight: "100dvh",
        display: "grid",
        placeItems: "center",
        padding: "24px",
        background: "linear-gradient(155deg, #f3f7fb 0%, #e7eef6 100%)",
        fontFamily: "Inter, system-ui, -apple-system, sans-serif",
        color: "#0f2942",
      }}
    >
      <section
        style={{
          width: "100%",
          maxWidth: "430px",
          padding: "36px 34px",
          borderRadius: "16px",
          background: "#ffffff",
          border: "1px solid #d9e3ee",
          boxShadow: "0 18px 44px rgba(15, 41, 66, 0.1)",
        }}
      >
        <h1 style={{ margin: "0 0 8px", fontSize: "1.45rem" }}>Change password</h1>
        <p style={{ margin: "0 0 22px", color: "#4b6280", lineHeight: 1.5 }}>
          Your account requires a new password before you can continue.
        </p>
        <form onSubmit={handleSubmit} style={{ display: "grid", gap: "14px" }}>
          <label style={{ display: "grid", gap: "6px", fontSize: "0.9rem" }}>
            Current / temporary password
            <input
              type="password"
              autoComplete="current-password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              style={{ padding: "10px 12px", borderRadius: "8px", border: "1px solid #c5d3e3" }}
            />
          </label>
          <label style={{ display: "grid", gap: "6px", fontSize: "0.9rem" }}>
            New password
            <input
              type="password"
              autoComplete="new-password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              style={{ padding: "10px 12px", borderRadius: "8px", border: "1px solid #c5d3e3" }}
            />
          </label>
          <label style={{ display: "grid", gap: "6px", fontSize: "0.9rem" }}>
            Confirm new password
            <input
              type="password"
              autoComplete="new-password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              style={{ padding: "10px 12px", borderRadius: "8px", border: "1px solid #c5d3e3" }}
            />
          </label>
          {error ? (
            <p role="alert" style={{ margin: 0, color: "#b42318", fontSize: "0.9rem" }}>
              {error}
            </p>
          ) : null}
          <button
            type="submit"
            disabled={submitting}
            style={{
              marginTop: "6px",
              padding: "12px 14px",
              borderRadius: "10px",
              border: "none",
              background: "#173b5d",
              color: "#fff",
              fontWeight: 600,
              cursor: submitting ? "wait" : "pointer",
            }}
          >
            {submitting ? "Updating..." : "Update password"}
          </button>
        </form>
        <button
          type="button"
          onClick={() => logoutRegular()}
          style={{
            marginTop: "16px",
            background: "transparent",
            border: "none",
            color: "#4b6280",
            cursor: "pointer",
            textDecoration: "underline",
          }}
        >
          Sign out
        </button>
      </section>
    </main>
  );
}
