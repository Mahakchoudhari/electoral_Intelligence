import { useEffect } from "react";
import { Link } from "react-router-dom";
import { ROUTES } from "../../app/router/routes.js";

/**
 * Reserved Root Admin route placeholder.
 * Functional Root Admin authentication and management are deferred to a future phase.
 */
export default function RootAdminReservedPage() {
  useEffect(() => {
    document.title = "Root Admin | Electoral Intelligence";
  }, []);

  return (
    <main
      style={{
        minHeight: "100dvh",
        display: "grid",
        placeItems: "center",
        padding: "24px",
        background: "#f4f7fb",
        color: "#18334b",
        fontFamily: "Inter, system-ui, sans-serif",
      }}
    >
      <section
        style={{
          maxWidth: "520px",
          width: "100%",
          padding: "32px",
          borderRadius: "16px",
          background: "#ffffff",
          border: "1px solid #dbe4ee",
          boxShadow: "0 16px 36px rgba(23, 59, 93, 0.08)",
        }}
      >
        <div
          style={{
            display: "inline-block",
            padding: "4px 10px",
            borderRadius: "999px",
            background: "#eef4f8",
            color: "#173b5d",
            fontSize: "10px",
            fontWeight: 700,
            letterSpacing: "0.12em",
            marginBottom: "14px",
          }}
        >
          RESERVED PORTAL
        </div>
        <h1 style={{ margin: "0 0 10px", fontSize: "26px", letterSpacing: "-0.02em" }}>
          Root Admin Portal
        </h1>
        <p style={{ margin: "0 0 22px", color: "#52697b", lineHeight: 1.6, fontSize: "14px" }}>
          This route namespace is reserved for the future Root Admin portal and centralized RBAC phase. No administrative actions are active here yet.
        </p>
        <div style={{ display: "flex", gap: "12px", flexWrap: "wrap" }}>
          <Link
            to={ROUTES.analytics}
            style={{
              padding: "10px 16px",
              borderRadius: "8px",
              background: "#173b5d",
              color: "#ffffff",
              textDecoration: "none",
              fontSize: "13px",
              fontWeight: 600,
            }}
          >
            Go to Analytics Portal
          </Link>
          <Link
            to={ROUTES.caller}
            style={{
              padding: "10px 16px",
              borderRadius: "8px",
              background: "#ffffff",
              color: "#173b5d",
              border: "1px solid #cbd5e1",
              textDecoration: "none",
              fontSize: "13px",
              fontWeight: 600,
            }}
          >
            Go to Caller Portal
          </Link>
        </div>
      </section>
    </main>
  );
}
