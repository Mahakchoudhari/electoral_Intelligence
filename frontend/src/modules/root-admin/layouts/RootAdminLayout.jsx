import { Suspense, useEffect, useState } from "react";
import { Link, Outlet, useLocation, useNavigate } from "react-router-dom";
import { ROUTES } from "../../../app/router/routes.js";
import { useAuth } from "../../../shared/auth/authContextStore.js";
import Header from "../components/Header.jsx";
import Sidebar from "../components/Sidebar.jsx";
import ToastStack from "../components/ToastStack.jsx";
import RootAdminToastProvider from "../components/RootAdminToastProvider.jsx";
import { buildBreadcrumbs } from "../routes/navigationConfig.js";
import { syncRootAdminActor } from "../services/rootAdminApi.js";
import "../styles/RootAdmin.css";

function ModuleSuspenseFallback() {
  return (
    <div className="ra-card">
      <div className="ra-card-body" style={{ display: "grid", gap: "10px" }} aria-busy="true">
        <div className="ra-skeleton-row" style={{ width: "38%", height: "22px" }} />
        <div className="ra-skeleton-row" style={{ width: "75%" }} />
        <div className="ra-skeleton-row" style={{ width: "62%" }} />
      </div>
    </div>
  );
}

function RootAdminShell() {
  const location = useLocation();
  const navigate = useNavigate();
  const { rootAdminSession, logoutRootAdmin } = useAuth();
  const user = rootAdminSession?.user;

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    const previousTitle = document.title;
    document.title = "Root Admin Console | Electoral Intelligence";
    return () => {
      document.title = previousTitle;
    };
  }, []);

  useEffect(() => {
    syncRootAdminActor(user?.username);
  }, [user?.username]);

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  const handleToggleSidebar = () => {
    if (window.innerWidth <= 860) {
      setMobileOpen((o) => !o);
    } else {
      setSidebarCollapsed((c) => !c);
    }
  };

  const handleSignOut = async () => {
    await logoutRootAdmin();
    navigate(ROUTES.rootAdminLogin, { replace: true });
  };

  const breadcrumbs = buildBreadcrumbs(location.pathname);

  return (
    <div className="ra-shell">
      <Sidebar
        collapsed={sidebarCollapsed}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
      />

      <div className="ra-main-col">
        <Header
          breadcrumbs={breadcrumbs}
          user={user}
          onToggleSidebar={handleToggleSidebar}
          onSignOut={handleSignOut}
        />

        <main className="ra-content">
          {user?.must_change_password && (
            <div className="ra-alert ra-alert-warning" role="status">
              Password change required before using Root Admin APIs.{" "}
              <Link to="/root-admin/settings">Open Settings</Link> and rotate your password.
            </div>
          )}

          <Suspense fallback={<ModuleSuspenseFallback />}>
            <Outlet />
          </Suspense>
        </main>
      </div>

      <ToastStack />
    </div>
  );
}

export default function RootAdminLayout() {
  return (
    <RootAdminToastProvider>
      <RootAdminShell />
    </RootAdminToastProvider>
  );
}
