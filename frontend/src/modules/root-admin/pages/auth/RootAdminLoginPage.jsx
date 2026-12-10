import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ROUTES } from "../../../../app/router/routes.js";
import { useAuth } from "../../../../shared/auth/authContextStore.js";
import { sanitizeNextPath } from "../../../../shared/auth/sessionKeys.js";

export default function RootAdminLoginPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const { hydrating, rootAdminSession, loginRootAdmin } = useAuth();

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const rawNext = new URLSearchParams(location.search).get("next");
  const safeNext = sanitizeNextPath(rawNext, { allowRootAdmin: true }) || ROUTES.rootAdmin;

  useEffect(() => {
    document.title = "Root Admin Sign In | Electoral Intelligence";
  }, []);

  useEffect(() => {
    if (!hydrating && rootAdminSession?.user?.actor_type === "root_admin") {
      navigate(safeNext, { replace: true });
    }
  }, [hydrating, rootAdminSession, safeNext, navigate]);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (!username.trim() || !password) {
      setError("Please enter Root Admin username and password.");
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      await loginRootAdmin(username.trim(), password);
      navigate(safeNext, { replace: true });
    } catch (err) {
      setError(err?.message || "Incorrect username or password");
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
        background: "linear-gradient(155deg, #0b1623 0%, #15283d 100%)",
        fontFamily: "Inter, system-ui, -apple-system, sans-serif",
        color: "#f8fafc",
      }}
    >
      <section
        style={{
          width: "100%",
          maxWidth: "430px",
          padding: "36px 34px",
          borderRadius: "16px",
          background: "#0f1e30",
          border: "1px solid #263f5b",
          boxShadow: "0 20px 50px rgba(0, 0, 0, 0.35)",
        }}
      >
        <div
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "6px",
            padding: "4px 10px",
            borderRadius: "999px",
            background: "rgba(239, 68, 68, 0.14)",
            border: "1px solid rgba(248, 113, 113, 0.35)",
            color: "#fca5a5",
            fontSize: "11px",
            fontWeight: 700,
            letterSpacing: "0.1em",
            textTransform: "uppercase",
          }}
        >
          Restricted Console
        </div>
        <h1 style={{ margin: "14px 0 6px", fontSize: "24px", fontWeight: 700, color: "#ffffff" }}>
          Root Admin Sign In
        </h1>
        <p style={{ margin: "0 0 22px", fontSize: "13px", color: "#94a3b8", lineHeight: 1.55 }}>
          Isolated administrative gateway. Regular user credentials are rejected here.
        </p>

        <form onSubmit={handleSubmit} style={{ display: "grid", gap: "15px" }}>
          <label style={{ display: "grid", gap: "6px", fontSize: "13px", fontWeight: 600, color: "#e2e8f0" }}>
            <span>Root Admin Username</span>
            <input
              type="text"
              name="username"
              autoComplete="username"
              placeholder="Enter root username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              disabled={submitting}
              autoFocus
              required
              style={{
                padding: "10px 12px",
                borderRadius: "8px",
                border: "1px solid #334e6e",
                fontSize: "14px",
                color: "#ffffff",
                background: "#09131f",
              }}
            />
          </label>

          <label style={{ display: "grid", gap: "6px", fontSize: "13px", fontWeight: 600, color: "#e2e8f0" }}>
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
                border: "1px solid #334e6e",
                fontSize: "14px",
                color: "#ffffff",
                background: "#09131f",
              }}
            />
          </label>

          {error && (
            <div
              role="alert"
              style={{
                padding: "10px 12px",
                borderRadius: "8px",
                background: "rgba(185, 28, 28, 0.25)",
                border: "1px solid rgba(248, 113, 113, 0.45)",
                color: "#fecaca",
                fontSize: "13px",
              }}
            >
              {error}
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
              background: "#dc2626",
              color: "#ffffff",
              fontSize: "14px",
              fontWeight: 600,
              cursor: submitting ? "not-allowed" : "pointer",
              opacity: submitting ? 0.72 : 1,
            }}
          >
            {submitting ? "Verifying..." : "Authenticate Root Admin"}
          </button>
        </form>

        <div
          style={{
            marginTop: "22px",
            paddingTop: "16px",
            borderTop: "1px solid #1e3550",
            fontSize: "12px",
          }}
        >
          <Link to={ROUTES.login} style={{ color: "#93c5fd", textDecoration: "none", fontWeight: 600 }}>
            ← Standard User Sign In
          </Link>
        </div>
      </section>
    </main>
  );
}
