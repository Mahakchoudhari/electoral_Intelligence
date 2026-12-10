import { useState } from "react";
import { NavLink } from "react-router-dom";
import { ROOT_ADMIN_NAV_GROUPS } from "../routes/navigationConfig.js";
import { IconChevronDown, NavIcon } from "./RootAdminIcons.jsx";

export default function Sidebar({
  collapsed,
  mobileOpen,
  onCloseMobile,
}) {
  const [openGroups, setOpenGroups] = useState(() => {
    const initial = {};
    ROOT_ADMIN_NAV_GROUPS.forEach((group) => {
      initial[group.id] = group.defaultOpen !== false;
    });
    return initial;
  });

  const toggleGroup = (groupId) => {
    setOpenGroups((prev) => ({ ...prev, [groupId]: !prev[groupId] }));
  };

  return (
    <>
      <div
        className={`ra-sidebar-backdrop ${mobileOpen ? "is-mobile-open" : ""}`}
        onClick={onCloseMobile}
        aria-hidden="true"
      />
      <aside
        className={`ra-sidebar ${collapsed ? "is-collapsed" : ""} ${mobileOpen ? "is-mobile-open" : ""}`}
        aria-label="Root Admin Navigation"
      >
        <div className="ra-sidebar-brand">
          <NavLink to="/root-admin" className="ra-brand-mark" onClick={onCloseMobile}>
            <div className="ra-brand-badge">RA</div>
            <div className="ra-brand-title">
              <strong>Electoral Intel</strong>
              <span>Root Admin Console</span>
            </div>
          </NavLink>
        </div>

        <nav className="ra-sidebar-nav">
          {ROOT_ADMIN_NAV_GROUPS.map((group) => {
            const isOpen = openGroups[group.id] !== false;
            return (
              <div className="ra-nav-group" key={group.id}>
                <button
                  type="button"
                  className="ra-nav-group-btn"
                  onClick={() => toggleGroup(group.id)}
                  aria-expanded={isOpen}
                >
                  <span className="ra-nav-group-label">{group.label}</span>
                  <span className={`ra-nav-chevron ${isOpen ? "is-open" : ""}`}>
                    <IconChevronDown size={13} />
                  </span>
                </button>
                {(isOpen || collapsed) && (
                  <div className="ra-nav-items">
                    {group.items.map((item) => (
                      <NavLink
                        key={item.to}
                        to={item.to}
                        end={Boolean(item.end)}
                        title={collapsed ? item.label : undefined}
                        onClick={onCloseMobile}
                        className={({ isActive }) =>
                          `ra-nav-link ${isActive ? "is-active" : ""}`
                        }
                      >
                        <span className="ra-nav-icon">
                          <NavIcon name={item.icon} size={16} />
                        </span>
                        <span className="ra-nav-item-text">{item.label}</span>
                      </NavLink>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </nav>

        <div className="ra-sidebar-footer" title="Demonstration mode using synthetic data">
          <span className="ra-demo-dot" />
          <span className="ra-sidebar-footer-text">
            Demo Repository Active
          </span>
        </div>
      </aside>
    </>
  );
}
