import { BrowserRouter } from "react-router-dom";
import { AuthProvider } from "../../shared/auth/AuthContext.jsx";
import ErrorBoundary from "../../shared/components/ErrorBoundary.jsx";
import { getEnvValidationErrors } from "../config/env.js";

function ConfigurationErrorView({ errors }) {
  return (
    <main
      style={{
        minHeight: "100dvh",
        display: "grid",
        placeItems: "center",
        padding: "24px",
        background: "#f8fafc",
        color: "#0f172a",
        fontFamily: "Inter, system-ui, sans-serif",
      }}
    >
      <section
        role="alert"
        style={{
          maxWidth: "560px",
          width: "100%",
          padding: "28px",
          borderRadius: "14px",
          background: "#ffffff",
          border: "1px solid #fecaca",
          boxShadow: "0 12px 30px rgba(15, 23, 42, 0.08)",
        }}
      >
        <div style={{ fontSize: "11px", fontWeight: 700, letterSpacing: "0.12em", color: "#dc2626" }}>
          CONFIGURATION ERROR
        </div>
        <h1 style={{ margin: "10px 0 8px", fontSize: "22px" }}>
          Backend API URLs are not configured
        </h1>
        <p style={{ margin: "0 0 14px", color: "#475569", lineHeight: 1.55, fontSize: "14px" }}>
          Configure the required frontend environment variables before starting or building the application:
        </p>
        <ul style={{ margin: "0 0 16px", paddingLeft: "20px", color: "#991b1b", fontSize: "13px", lineHeight: 1.6 }}>
          {errors.map((err) => (
            <li key={err}>{err}</li>
          ))}
        </ul>
        <p style={{ margin: 0, color: "#64748b", fontSize: "12px" }}>
          See <code>frontend/.env.example</code> for required <code>VITE_API_URL</code>,{" "}
          <code>VITE_GRAPHQL_API</code>, and <code>VITE_CALLER_API_URL</code> values.
        </p>
      </section>
    </main>
  );
}

export default function AppProviders({ children }) {
  const envErrors = getEnvValidationErrors();
  if (envErrors.length > 0) {
    return <ConfigurationErrorView errors={envErrors} />;
  }

  return (
    <ErrorBoundary>
      <BrowserRouter>
        <AuthProvider>{children}</AuthProvider>
      </BrowserRouter>
    </ErrorBoundary>
  );
}
