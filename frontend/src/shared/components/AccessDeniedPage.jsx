import { useNavigate } from "react-router-dom";
import { ROUTES } from "../../app/router/routes.js";
import { defaultInterfaceRoute } from "../auth/interfaces.js";
import { useAuth } from "../auth/authContextStore.js";

export default function AccessDeniedPage({ requiredPortal, reason }) {
  const navigate = useNavigate();
  const { regularSession, logoutRegular } = useAuth();
  const portals = regularSession?.user?.portals || [];
  const fallbackRoute = defaultInterfaceRoute(regularSession?.user);

  const handleSignOut = async () => {
    await logoutRegular();
    navigate(ROUTES.login, { replace: true });
  };

  return (
    <main
      style={{
        minHeight: "100dvh",
        display: "grid",
        placeItems: "center",
        padding: "24px",
        background: "#f4f7fb",
        color: "#0f2942",
        fontFamily: "Inter, system-ui, sans-serif",
      }}
    >
      <section
        role="alert"
        style={{
          maxWidth: "480px",
          width: "100%",
          padding: "32px",
          borderRadius: "14px",
          background: "#ffffff",
          border: "1px solid #fecaca",
          boxShadow: "0 14px 34px rgba(15, 41, 66, 0.08)",
        }}
      >
        <div
          style={{
            fontSize: "11px",
            fontWeight: 700,
            letterSpacing: "0.14em",
            color: "#b91c1c",
            textTransform: "uppercase",
          }}
        >
          403 · Access Denied
        </div>
        <h1 style={{ margin: "10px 0 8px", fontSize: "24px" }}>
          {requiredPortal ? `${requiredPortal} access is restricted` : "Portal access denied"}
        </h1>
        <p style={{ margin: "0 0 22px", color: "#475569", fontSize: "14px", lineHeight: 1.6 }}>
          {reason ||
            (portals.length === 0
              ? "Your account has no authorized portals assigned. Contact an administrator."
              : `Your account (${regularSession?.user?.username || "user"}) does not have permission to open this portal.`)}
        </p>
        <div style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}>
          {fallbackRoute && (
            <button
              type="button"
              onClick={() => navigate(fallbackRoute, { replace: true })}
              style={{
                padding: "10px 16px",
                borderRadius: "8px",
                border: "none",
                background: "#173b5d",
                color: "#ffffff",
                fontSize: "13px",
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              Go to {fallbackRoute === ROUTES.analytics ? "Analytics Portal" : fallbackRoute === ROUTES.callerAdmin ? "Caller Admin" : "Caller Portal"}
            </button>
          )}
          <button
            type="button"
            onClick={handleSignOut}
            style={{
              padding: "10px 16px",
              borderRadius: "8px",
              border: "1px solid #cbd5e1",
              background: "#ffffff",
              color: "#173b5d",
              fontSize: "13px",
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            Sign out
          </button>
        </div>
      </section>
    </main>
  );
}
