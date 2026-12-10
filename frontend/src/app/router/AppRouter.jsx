import { Suspense, lazy } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import RouteFallback from "../../shared/components/RouteFallback.jsx";
import { ROUTES } from "./routes.js";

const AnalyticsRoutes = lazy(() => import("../../modules/analytics/routes/AnalyticsRoutes.jsx"));
const CallerRoutes = lazy(() => import("../../modules/caller/routes/CallerRoutes.jsx"));
const RootAdminReservedPage = lazy(() => import("../../modules/root-admin/Placeholder.jsx"));

function LegacyRootRedirect() {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  const target = params.get("view") === "gis" ? ROUTES.analyticsGis : ROUTES.analytics;
  return <Navigate to={`${target}${location.search}`} replace />;
}

function LegacyGisRedirect() {
  const location = useLocation();
  return <Navigate to={`${ROUTES.analyticsGis}${location.search}`} replace />;
}

function LegacyAdminRedirect() {
  const location = useLocation();
  return <Navigate to={`${ROUTES.callerAdmin}${location.search}`} replace />;
}

function NotFoundPage() {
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
          maxWidth: "460px",
          width: "100%",
          padding: "30px",
          borderRadius: "14px",
          background: "#ffffff",
          border: "1px solid #dbe4ee",
          boxShadow: "0 12px 30px rgba(23, 59, 93, 0.08)",
        }}
      >
        <div style={{ fontSize: "11px", fontWeight: 700, letterSpacing: "0.14em", color: "#64748b" }}>
          404 · ROUTE NOT FOUND
        </div>
        <h1 style={{ margin: "10px 0 8px", fontSize: "24px" }}>Page not found</h1>
        <p style={{ margin: "0 0 20px", color: "#52697b", fontSize: "14px", lineHeight: 1.55 }}>
          The requested path does not match an active Electoral Intelligence portal.
        </p>
        <div style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}>
          <Link
            to={ROUTES.analytics}
            style={{
              padding: "9px 14px",
              borderRadius: "8px",
              background: "#173b5d",
              color: "#ffffff",
              textDecoration: "none",
              fontSize: "13px",
              fontWeight: 600,
            }}
          >
            Analytics Portal
          </Link>
          <Link
            to={ROUTES.caller}
            style={{
              padding: "9px 14px",
              borderRadius: "8px",
              background: "#ffffff",
              color: "#173b5d",
              border: "1px solid #cbd5e1",
              textDecoration: "none",
              fontSize: "13px",
              fontWeight: 600,
            }}
          >
            Caller Portal
          </Link>
        </div>
      </section>
    </main>
  );
}

export default function AppRouter() {
  return (
    <Suspense fallback={<RouteFallback />}>
      <Routes>
        <Route path="/" element={<LegacyRootRedirect />} />
        <Route path="/gis/*" element={<LegacyGisRedirect />} />
        <Route path="/admin/*" element={<LegacyAdminRedirect />} />

        <Route path="/analytics/*" element={<AnalyticsRoutes />} />
        <Route path="/caller/*" element={<CallerRoutes />} />
        <Route path="/root-admin/*" element={<RootAdminReservedPage />} />

        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Suspense>
  );
}
