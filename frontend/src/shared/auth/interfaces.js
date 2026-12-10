import { ROUTES } from "../../app/router/routes.js";

/** Independently assignable regular-user interfaces. */
export const INTERFACES = Object.freeze({
  analytics: "analytics",
  callerAdmin: "caller_admin",
  caller: "caller",
});

const INTERFACE_META = Object.freeze({
  analytics: { label: "Analytics", path: ROUTES.analytics },
  caller_admin: { label: "Caller Admin", path: ROUTES.callerAdmin },
  caller: { label: "Caller", path: ROUTES.caller },
});

/**
 * Derive authorized interfaces from a session user.
 * Prefer server-provided `interfaces`; fall back to portal_roles pairs.
 * Caller Admin does NOT imply Caller workspace.
 */
export function authorizedInterfaces(user) {
  if (Array.isArray(user?.interfaces) && user.interfaces.length > 0) {
    return user.interfaces.filter((key) => INTERFACE_META[key]);
  }
  const portalRoles = user?.portal_roles || {};
  const out = [];
  if ((portalRoles.analytics || []).includes("admin")) out.push(INTERFACES.analytics);
  if ((portalRoles.caller || []).includes("admin")) out.push(INTERFACES.callerAdmin);
  if ((portalRoles.caller || []).includes("caller")) out.push(INTERFACES.caller);
  return out;
}

export function hasInterface(user, interfaceKey) {
  return authorizedInterfaces(user).includes(interfaceKey);
}

export function defaultInterfaceRoute(user) {
  if (user?.must_change_password) return ROUTES.changePassword;
  const interfaces = authorizedInterfaces(user);
  if (user?.default_interface && interfaces.includes(user.default_interface)) {
    return INTERFACE_META[user.default_interface]?.path || null;
  }
  for (const key of ["analytics", "caller_admin", "caller"]) {
    if (interfaces.includes(key)) return INTERFACE_META[key].path;
  }
  return null;
}

export function interfaceLabel(interfaceKey) {
  return INTERFACE_META[interfaceKey]?.label || interfaceKey;
}

export function interfacePath(interfaceKey) {
  return INTERFACE_META[interfaceKey]?.path || null;
}

export function interfaceOptions() {
  return [
    { key: INTERFACES.analytics, label: "Analytics", path: ROUTES.analytics },
    { key: INTERFACES.callerAdmin, label: "Caller Admin", path: ROUTES.callerAdmin },
    { key: INTERFACES.caller, label: "Caller", path: ROUTES.caller },
  ];
}
