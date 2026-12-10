import { rootAdminRequest } from "./http.js";

export async function listUsers(params = {}) {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  if (params.portal) search.set("portal", params.portal);
  if (params.role) search.set("role", params.role);
  if (params.status) search.set("status", params.status);
  if (params.credential_status) search.set("credential_status", params.credential_status);
  if (params.sort) search.set("sort", params.sort);
  if (params.sort_dir) search.set("sort_dir", params.sort_dir);
  search.set("page", String(params.page || 1));
  search.set("page_size", String(params.page_size || 200));
  const query = search.toString();
  return rootAdminRequest(`/api/root-admin/users?${query}`);
}

export async function getUsersSummary() {
  return rootAdminRequest("/api/root-admin/users/summary");
}

export async function listRoles() {
  return rootAdminRequest("/api/root-admin/roles");
}

export async function getUserDetail(pid) {
  return rootAdminRequest(`/api/root-admin/users/${encodeURIComponent(pid)}`);
}

function accessPayload(payload) {
  const body = {
    username: payload.username,
    is_active: payload.is_active,
    temporary_password: payload.temporary_password || undefined,
  };
  if (Array.isArray(payload.interfaces)) {
    body.interfaces = payload.interfaces;
  } else if (Array.isArray(payload.portals)) {
    body.portals = payload.portals;
    body.role = payload.role === "admin" ? "admin" : "caller";
  }
  return body;
}

export async function createUser(payload) {
  return rootAdminRequest("/api/root-admin/users", {
    method: "POST",
    body: JSON.stringify({
      ...accessPayload(payload),
      is_active: payload.is_active !== false,
    }),
  });
}

export async function updateUser(pid, payload) {
  return rootAdminRequest(`/api/root-admin/users/${encodeURIComponent(pid)}`, {
    method: "PATCH",
    body: JSON.stringify(accessPayload(payload)),
  });
}

export async function updateUserRoles(pid, payload) {
  const body = Array.isArray(payload.interfaces)
    ? { interfaces: payload.interfaces }
    : {
        role: payload.role === "admin" ? "admin" : "caller",
        portals: Array.isArray(payload.portals) ? payload.portals : [],
      };
  return rootAdminRequest(`/api/root-admin/users/${encodeURIComponent(pid)}/roles`, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

export async function toggleUserBlock(pid, { block, reason = "" }) {
  const path = block
    ? `/api/root-admin/users/${encodeURIComponent(pid)}/block`
    : `/api/root-admin/users/${encodeURIComponent(pid)}/unblock`;
  return rootAdminRequest(path, {
    method: "POST",
    body: JSON.stringify({ reason: reason || undefined }),
  });
}

export async function resetUserPassword(pid, reason = "") {
  return rootAdminRequest(`/api/root-admin/users/${encodeURIComponent(pid)}/reset-password`, {
    method: "POST",
    body: JSON.stringify({ reason: reason || undefined }),
  });
}

export async function revokeUserSessions(pid) {
  return rootAdminRequest(`/api/root-admin/users/${encodeURIComponent(pid)}/revoke-sessions`, {
    method: "POST",
  });
}

export async function bulkBlockUsers(pids, block = true) {
  const results = [];
  for (const pid of pids) {
    results.push(
      await toggleUserBlock(pid, {
        block,
        reason: block ? "Bulk administrative action" : "",
      })
    );
  }
  return results;
}
