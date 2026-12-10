import { useLocation, useNavigate } from "react-router-dom";
import {
  authorizedInterfaces,
  interfaceLabel,
  interfacePath,
} from "../auth/interfaces.js";
import { useAuth } from "../auth/authContextStore.js";

export default function PortalSwitcher({ compact = false }) {
  const location = useLocation();
  const navigate = useNavigate();
  const { regularSession } = useAuth();
  const interfaces = authorizedInterfaces(regularSession?.user);

  if (interfaces.length < 2) {
    return null;
  }

  const activeKey = (() => {
    if (location.pathname.startsWith("/caller/admin")) return "caller_admin";
    if (location.pathname.startsWith("/caller")) return "caller";
    if (location.pathname.startsWith("/analytics")) return "analytics";
    return null;
  })();

  const baseButtonStyle = {
    padding: compact ? "5px 10px" : "6px 11px",
    borderRadius: "7px",
    fontSize: "12px",
    fontWeight: 600,
    cursor: "pointer",
    border: "1px solid #cbd5e1",
    transition: "all 0.15s ease",
  };

  return (
    <nav
      aria-label="Portal switcher"
      data-testid="portal-switcher"
      style={{ display: "inline-flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}
    >
      {interfaces.map((key) => {
        const active = activeKey === key;
        return (
          <button
            key={key}
            type="button"
            onClick={() => navigate(interfacePath(key))}
            disabled={active}
            style={{
              ...baseButtonStyle,
              background: active ? "#173b5d" : "#ffffff",
              color: active ? "#ffffff" : "#173b5d",
              borderColor: active ? "#173b5d" : "#cbd5e1",
            }}
          >
            {interfaceLabel(key)}
          </button>
        );
      })}
    </nav>
  );
}
