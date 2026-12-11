import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import Breadcrumbs from "./Breadcrumbs.jsx";
import {
  IconChevronDown,
  IconLogOut,
  IconMenu,
  IconSettings,
  IconShieldCheck,
} from "./RootAdminIcons.jsx";

export default function Header({ breadcrumbs, user, onToggleSidebar, onSignOut }) {
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef(null);

  useEffect(() => {
    const onDocClick = (event) => {
      if (menuRef.current && !menuRef.current.contains(event.target)) {
        setMenuOpen(false);
      }
    };
    const onKey = (event) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
    };
  }, []);

  const initials = String(user?.username || "RA")
    .slice(0, 2)
    .toUpperCase();

  return (
    <header className="ra-header">
      <div className="ra-header-left">
        <button
          type="button"
          className="ra-icon-btn"
          onClick={onToggleSidebar}
          aria-label="Toggle navigation sidebar"
          title="Toggle sidebar"
        >
          <IconMenu size={16} />
        </button>
        <Breadcrumbs items={breadcrumbs} />
      </div>

      <div className="ra-header-right">
        <div className="ra-account-wrap" ref={menuRef}>
          <button
            type="button"
            className="ra-account-btn"
            onClick={() => setMenuOpen((o) => !o)}
            aria-expanded={menuOpen}
            aria-haspopup="menu"
          >
            <span className="ra-account-avatar" aria-hidden="true">
              {initials}
            </span>
            <span>{user?.username || "root_admin"}</span>
            <IconChevronDown size={14} />
          </button>

          {menuOpen && (
            <div className="ra-account-menu" role="menu">
              <div className="ra-account-menu-header">
                <strong>{user?.username || "root_admin"}</strong>
                <span>Root Admin session</span>
              </div>
              <Link
                to="/root-admin/audit-logs"
                className="ra-menu-item"
                role="menuitem"
                onClick={() => setMenuOpen(false)}
              >
                <IconShieldCheck size={15} />
                <span>Audit Logs</span>
              </Link>
              <Link
                to="/root-admin/settings"
                className="ra-menu-item"
                role="menuitem"
                onClick={() => setMenuOpen(false)}
              >
                <IconSettings size={15} />
                <span>Settings</span>
              </Link>
              <button
                type="button"
                className="ra-menu-item is-danger"
                role="menuitem"
                onClick={() => {
                  setMenuOpen(false);
                  onSignOut();
                }}
              >
                <IconLogOut size={15} />
                <span>Sign out</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
