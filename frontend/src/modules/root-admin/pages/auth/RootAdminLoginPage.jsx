import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ROUTES } from "../../../../app/router/routes.js";
import { useAuth } from "../../../../shared/auth/authContextStore.js";
import { sanitizeNextPath } from "../../../../shared/auth/sessionKeys.js";
import "../../styles/RootAdmin.css";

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
    <main className="ra-login">
      <section className="ra-login-card" aria-labelledby="ra-login-title">
        <div className="ra-login-badge">Restricted Console</div>
        <h1 id="ra-login-title">Root Admin Sign In</h1>
        <p className="ra-login-lead">
          Isolated administrative gateway for Electoral Intelligence. Regular user credentials are rejected here.
        </p>

        <form onSubmit={handleSubmit} className="ra-login-form">
          <label className="ra-form-field">
            <span className="ra-form-label">Root Admin Username</span>
            <input
              className="ra-input"
              type="text"
              name="username"
              autoComplete="username"
              placeholder="Enter root username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              disabled={submitting}
              autoFocus
              required
            />
          </label>

          <label className="ra-form-field">
            <span className="ra-form-label">Password</span>
            <input
              className="ra-input"
              type="password"
              name="password"
              autoComplete="current-password"
              placeholder="Enter password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              disabled={submitting}
              required
            />
          </label>

          {error ? (
            <div className="ra-alert ra-alert-error" role="alert">
              {error}
            </div>
          ) : null}

          <button type="submit" className="ra-btn ra-btn-primary ra-login-submit" disabled={submitting}>
            {submitting ? "Verifying…" : "Authenticate Root Admin"}
          </button>
        </form>

        <div className="ra-login-footer">
          <Link to={ROUTES.login}>← Standard User Sign In</Link>
        </div>
      </section>
    </main>
  );
}
