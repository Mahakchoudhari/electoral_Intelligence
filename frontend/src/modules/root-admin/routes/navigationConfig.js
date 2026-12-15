/**
 * Grouped Root Admin navigation tree and breadcrumb metadata.
 */

export const ROOT_ADMIN_NAV_GROUPS = [
  {
    id: "overview",
    label: "Overview",
    defaultOpen: true,
    items: [
      { to: "/root-admin", label: "Dashboard", icon: "dashboard", end: true },
    ],
  },
  {
    id: "access",
    label: "Access Control",
    defaultOpen: true,
    items: [
      { to: "/root-admin/users", label: "Users & Roles", icon: "users" },
    ],
  },
  {
    id: "geography",
    label: "Geographic Management",
    defaultOpen: true,
    items: [
      { to: "/root-admin/geography/districts", label: "Districts", icon: "building" },
      { to: "/root-admin/geography/constituencies", label: "Assembly Constituencies", icon: "assembly" },
      { to: "/root-admin/geography/villages", label: "Localities", icon: "village" },
      { to: "/root-admin/geography/boundaries", label: "GIS Boundaries", icon: "map" },
      { to: "/root-admin/gis-integrity", label: "GIS Integrity", icon: "shield" },
    ],
  },
  {
    id: "polling",
    label: "Polling Infrastructure",
    defaultOpen: true,
    items: [
      { to: "/root-admin/polling/stations", label: "Polling Stations", icon: "pin" },
      { to: "/root-admin/polling/booths", label: "Election Booths", icon: "booths" },
      { to: "/root-admin/polling/identity", label: "Polling Identity", icon: "shield" },
    ],
  },
  {
    id: "electoral",
    label: "Election Data",
    defaultOpen: true,
    items: [
      { to: "/root-admin/elections", label: "Elections", icon: "calendar" },
      { to: "/root-admin/parties", label: "Parties", icon: "flag" },
      { to: "/root-admin/candidates", label: "Candidates", icon: "user" },
      { to: "/root-admin/results", label: "Booth Results", icon: "chart" },
    ],
  },
  {
    id: "operations",
    label: "Operations & Governance",
    defaultOpen: true,
    items: [
      { to: "/root-admin/imports", label: "Bulk Imports", icon: "upload" },
      { to: "/root-admin/data-quality", label: "Data Quality", icon: "alert" },
      { to: "/root-admin/audit-logs", label: "Audit Logs", icon: "shield" },
      { to: "/root-admin/settings", label: "Settings", icon: "settings" },
    ],
  },
];

const NAV_ITEMS = ROOT_ADMIN_NAV_GROUPS.flatMap((group) => group.items);
const DETAIL_ROUTES = [
  { path: /^\/root-admin\/users\/([^/]+)$/i, parent: "/root-admin/users", label: (id) => `User #${id}` },
  { path: /^\/root-admin\/elections\/([^/]+)$/i, parent: "/root-admin/elections", label: (id) => `Election #${id}` },
  {
    path: /^\/root-admin\/geography\/boundaries\/([^/]+)\/edit$/i,
    parent: "/root-admin/geography/boundaries",
    label: (id) => `Boundary #${id} Editor`,
  },
];

export function buildBreadcrumbs(pathname) {
  const path = pathname.replace(/\/+$/, "");
  const root = { label: "Root Admin", to: "/root-admin" };
  const item = NAV_ITEMS.find(({ to }) => to === path.toLowerCase());
  if (item) {
    return [
      { ...root, to: item.end ? null : root.to },
      { label: item.label },
    ];
  }

  for (const detail of DETAIL_ROUTES) {
    const match = path.match(detail.path);
    if (match) {
      const parent = NAV_ITEMS.find(({ to }) => to === detail.parent);
      return [root, parent, { label: detail.label(match[1]) }];
    }
  }
  return [root, { label: "Not Found" }];
}
