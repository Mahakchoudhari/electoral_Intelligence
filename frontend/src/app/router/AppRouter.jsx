import { Suspense, lazy } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "../../shared/auth/authContextStore.js";
import {
  defaultInterfaceRoute,
  hasInterface,
} from "../../shared/auth/interfaces.js";
import AccessDeniedPage from "../../shared/components/AccessDeniedPage.jsx";
import RouteFallback from "../../shared/components/RouteFallback.jsx";
import { ROUTES } from "./routes.js";

const LandingPage = lazy(() => import("../../modules/auth/pages/LandingPage.jsx"));
const CommonLoginPage = lazy(() => import("../../modules/auth/pages/CommonLoginPage.jsx"));
const ChangePasswordPage = lazy(() => import("../../modules/auth/pages/ChangePasswordPage.jsx"));
const AnalyticsRoutes = lazy(() => import("../../modules/analytics/routes/AnalyticsRoutes.jsx"));
const CallerRoutes = lazy(() => import("../../modules/caller/routes/CallerRoutes.jsx"));
const RootAdminLoginPage = lazy(() => import("../../modules/root-admin/pages/auth/RootAdminLoginPage.jsx"));
const RootAdminRoutes = lazy(() => import("../../modules/root-admin/routes/RootAdminRoutes.jsx"));

function encodeNext(location) {
  return encodeURIComponent(`${location.pathname}${location.search}${location.hash}`);
}

function LegacyRootRedirect() {
  const location = useLocation();
  const { hydrating, regularSession } = useAuth();
  const params = new URLSearchParams(location.search);
  const requestedGis = params.get("view") === "gis";

  if (hydrating) {
    return <RouteFallback label="Verifying session..." />;
  }

  if (!regularSession?.user) {
    if (requestedGis) {
      return <Navigate to={`${ROUTES.login}?next=${encodeURIComponent(`${ROUTES.analyticsGis}${location.search}`)}`} replace />;
    }
    return <LandingPage />;
  }

  if (requestedGis && hasInterface(regularSession.user, "analytics")) {
    return <Navigate to={`${ROUTES.analyticsGis}${location.search}`} replace />;
  }

  const target = defaultInterfaceRoute(regularSession.user);
  if (target) {
    if (target === ROUTES.analytics && location.search) {
      return <Navigate to={`${ROUTES.analytics}${location.search}`} replace />;
    }
    return <Navigate to={target} replace />;
  }
  return <AccessDeniedPage />;
}

function LegacyGisRedirect() {
  const location = useLocation();
  return <Navigate to={`${ROUTES.analyticsGis}${location.search}`} replace />;
}

function LegacyAdminRedirect() {
  const location = useLocation();
  return <Navigate to={`${ROUTES.callerAdmin}${location.search}`} replace />;
}

function InterfaceGuard({ requiredInterface, label, children }) {
  const location = useLocation();
  const { hydrating, regularSession } = useAuth();

  if (hydrating) {
    return <RouteFallback label="Verifying session..." />;
  }
  if (!regularSession?.user) {
    return <Navigate to={`${ROUTES.login}?next=${encodeNext(location)}`} replace />;
  }
  if (regularSession.user.must_change_password) {
    return <Navigate to={ROUTES.changePassword} replace />;
  }
  if (!hasInterface(regularSession.user, requiredInterface)) {
    return <AccessDeniedPage requiredPortal={label} />;
  }
  return children;
}

function RootAdminGuard({ children }) {
  const location = useLocation();
  const { hydrating, rootAdminSession } = useAuth();

  if (hydrating) {
    return <RouteFallback label="Verifying Root Admin session..." />;
  }
  if (!rootAdminSession?.user || rootAdminSession.user.actor_type !== "root_admin") {
    return <Navigate to={`${ROUTES.rootAdminLogin}?next=${encodeNext(location)}`} replace />;
  }
  return children;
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
          The requested path does not match an active Electoral Intelligence route.
        </p>
        <div style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}>
          <Link
            to={ROUTES.login}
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
            Sign In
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
        <Route path="/login" element={<CommonLoginPage />} />
        <Route path={ROUTES.changePassword} element={<ChangePasswordPage />} />
        <Route path={ROUTES.rootAdminLogin} element={<RootAdminLoginPage />} />
        <Route path="/gis/*" element={<LegacyGisRedirect />} />
        <Route path="/admin/*" element={<LegacyAdminRedirect />} />

        <Route
          path="/analytics/*"
          element={
            <InterfaceGuard requiredInterface="analytics" label="Analytics Portal">
              <AnalyticsRoutes />
            </InterfaceGuard>
          }
        />
        <Route
          path="/caller/admin/*"
          element={
            <InterfaceGuard requiredInterface="caller_admin" label="Caller Admin">
              <CallerRoutes adminOnly />
            </InterfaceGuard>
          }
        />
        <Route
          path="/caller/*"
          element={
            <InterfaceGuard requiredInterface="caller" label="Caller Workspace">
              <CallerRoutes />
            </InterfaceGuard>
          }
        />
        <Route
          path={`${ROUTES.rootAdmin}/*`}
          element={
            <RootAdminGuard>
              <RootAdminRoutes />
            </RootAdminGuard>
          }
        />

        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Suspense>
  );
}
