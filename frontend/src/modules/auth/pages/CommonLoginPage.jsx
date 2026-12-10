import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { ROUTES } from "../../../app/router/routes.js";
import { useAuth } from "../../../shared/auth/authContextStore.js";
import {
  defaultInterfaceRoute,
  hasInterface,
} from "../../../shared/auth/interfaces.js";
import { sanitizeNextPath } from "../../../shared/auth/sessionKeys.js";

function resolvePostLoginRoute(user, safeNext) {
  if (user?.must_change_password) {
    return ROUTES.changePassword;
  }

  if (safeNext) {
    if (safeNext.startsWith("/analytics") && hasInterface(user, "analytics")) {
      return safeNext;
    }
    if (safeNext.startsWith("/caller/admin") && hasInterface(user, "caller_admin")) {
      return safeNext;
    }
    if (
      safeNext.startsWith("/caller") &&
      !safeNext.startsWith("/caller/admin") &&
      hasInterface(user, "caller")
    ) {
      return safeNext;
    }
  }

  return defaultInterfaceRoute(user);
}

export default function CommonLoginPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const { hydrating, regularSession, loginRegular } = useAuth();

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const rawNext = new URLSearchParams(location.search).get("next");
  const safeNext = sanitizeNextPath(rawNext);

  useEffect(() => {
    document.title = "Sign In | Electoral Intelligence";
  }, []);

  useEffect(() => {
    if (hydrating || !regularSession?.user) return;
    const target = resolvePostLoginRoute(regularSession.user, safeNext);
    if (target) {
      navigate(target, { replace: true });
    }
  }, [hydrating, regularSession, safeNext, navigate]);

  const noPortalError =
    !hydrating && regularSession?.user && !resolvePostLoginRoute(regularSession.user, safeNext)
      ? "No authorized portals are assigned to this account."
      : "";
  const displayError = error || noPortalError;

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (!username.trim() || !password) {
      setError("Please enter both username and password.");
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      const sessionObj = await loginRegular(username.trim(), password);
      const target = resolvePostLoginRoute(sessionObj.user, safeNext);
      if (!target) {
        setError("Access denied: no authorized portals are assigned to this account.");
        return;
      }
      navigate(target, { replace: true });
    } catch (err) {
      setError(err?.message || "Invalid username or password");
    } finally {
      setSubmitting(false);
    }
  };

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
        <div
          style={{
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
            width: "40px",
            height: "40px",
            borderRadius: "10px",
            background: "#173b5d",
            color: "#ffffff",
            fontWeight: 800,
            fontSize: "15px",
            letterSpacing: "0.04em",
            marginBottom: "16px",
          }}
        >
          EI
        </div>
        <div style={{ fontSize: "11px", fontWeight: 700, letterSpacing: "0.14em", color: "#52697b" }}>
          ELECTORAL INTELLIGENCE
        </div>
        <h1 style={{ margin: "8px 0 6px", fontSize: "24px", fontWeight: 700 }}>
          Sign in to your workspace
        </h1>
        <p style={{ margin: "0 0 22px", fontSize: "13px", color: "#52697b", lineHeight: 1.55 }}>
          Enter your credentials to access your authorized Analytics or Caller portal.
        </p>

        <form onSubmit={handleSubmit} style={{ display: "grid", gap: "15px" }}>
          <label style={{ display: "grid", gap: "6px", fontSize: "13px", fontWeight: 600 }}>
            <span>Username</span>
            <input
              type="text"
              name="username"
              autoComplete="username"
              placeholder="Enter username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              disabled={submitting}
              autoFocus
              required
              style={{
                padding: "10px 12px",
                borderRadius: "8px",
                border: "1px solid #cbd5e1",
                fontSize: "14px",
                color: "#0f2942",
                background: "#f8fafc",
              }}
            />
          </label>

          <label style={{ display: "grid", gap: "6px", fontSize: "13px", fontWeight: 600 }}>
            <span>Password</span>
            <input
              type="password"
              name="password"
              autoComplete="current-password"
              placeholder="Enter password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              disabled={submitting}
              required
              style={{
                padding: "10px 12px",
                borderRadius: "8px",
                border: "1px solid #cbd5e1",
                fontSize: "14px",
                color: "#0f2942",
                background: "#f8fafc",
              }}
            />
          </label>

          {displayError && (
            <div
              role="alert"
              style={{
                padding: "10px 12px",
                borderRadius: "8px",
                background: "#fef2f2",
                border: "1px solid #fecaca",
                color: "#991b1b",
                fontSize: "13px",
              }}
            >
              {displayError}
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            style={{
              marginTop: "4px",
              padding: "11px 16px",
              borderRadius: "9px",
              border: "none",
              background: "#173b5d",
              color: "#ffffff",
              fontSize: "14px",
              fontWeight: 600,
              cursor: submitting ? "not-allowed" : "pointer",
              opacity: submitting ? 0.72 : 1,
            }}
          >
            {submitting ? "Signing in..." : "Sign in"}
          </button>
        </form>
      </section>
    </main>
  );
}
