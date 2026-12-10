/** Independently assignable regular-user interfaces for Root Admin User Management. */

export const INTERFACE_OPTIONS = Object.freeze([
  {
    key: "analytics",
    label: "Analytics",
    path: "/analytics",
    hint: "Analytics intelligence & GIS workspace. Does not grant Caller Admin or Caller.",
    tone: "info",
  },
  {
    key: "caller_admin",
    label: "Caller Admin",
    path: "/caller/admin",
    hint: "Caller administrative console. Does not grant Analytics or Caller workspace.",
    tone: "warning",
  },
  {
    key: "caller",
    label: "Caller",
    path: "/caller",
    hint: "Caller outreach workspace. Does not grant administrative permissions.",
    tone: "success",
  },
]);

export const INTERFACE_KEYS = INTERFACE_OPTIONS.map((o) => o.key);

export function normalizeInterfaces(raw) {
  const set = new Set(Array.isArray(raw) ? raw : []);
  return INTERFACE_KEYS.filter((key) => set.has(key));
}

/** Prefer server `interfaces`; fall back from legacy portals + role. */
export function effectiveInterfaces(user) {
  if (!user) return [];
  if (Array.isArray(user.interfaces) && user.interfaces.length > 0) {
    return normalizeInterfaces(user.interfaces);
  }
  const portals = user.portals || [];
  const portalRoles = user.portal_roles || {};
  const out = [];
  if ((portalRoles.analytics || []).includes("admin") || portals.includes("analytics")) {
    out.push("analytics");
  }
  if ((portalRoles.caller || []).includes("admin")) {
    out.push("caller_admin");
  }
  if ((portalRoles.caller || []).includes("caller")) {
    out.push("caller");
  } else if (portals.includes("caller") && user.role === "caller") {
    out.push("caller");
  } else if (portals.includes("caller") && user.role === "admin" && !(portalRoles.caller || []).length) {
    // Legacy single-role writer used admin on caller portal as Caller Admin only.
    out.push("caller_admin");
  }
  return normalizeInterfaces(out);
}

export function interfaceLabel(key) {
  return INTERFACE_OPTIONS.find((o) => o.key === key)?.label || key;
}

export function interfaceTone(key) {
  return INTERFACE_OPTIONS.find((o) => o.key === key)?.tone || "neutral";
}

export function interfacesSummary(interfaces) {
  const list = normalizeInterfaces(interfaces);
  if (!list.length) return "No Access";
  return list.map(interfaceLabel).join(" · ");
}
