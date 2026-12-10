/**
 * Root Admin Service Adapter.
 *
 * User & Access Management talks to the live Analytics Backend Root Admin APIs.
 * All other Root Admin modules continue using local mock repositories until
 * separately integrated.
 */

import { buildAnalyticsApiUrl } from "../../../app/config/env.js";
import { requestJson } from "../../../shared/api/httpClient.js";
import { readRootAdminToken } from "../../../shared/auth/sessionKeys.js";
import {
  exportMockSnapshot,
  getMockState,
  mutateMockState,
  nextNumericId,
  recordAuditEntry,
  resetMockState,
  setActingAdminUsername,
  withSimulatedDelay,
} from "../mocks/mockRepository.js";
import { validateGeoJsonGeometry } from "./geometryValidation.js";

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

function generateDemoTempPassword() {
  const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789";
  let token = "Demo#";
  for (let i = 0; i < 8; i++) {
    token += chars[Math.floor(Math.random() * chars.length)];
  }
  return token;
}

function withRootAdminAuthHeaders(headers = {}) {
  const token = readRootAdminToken();
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...headers,
  };
}

async function rootAdminRequest(path, options = {}) {
  return requestJson(
    buildAnalyticsApiUrl(path),
    {
      ...options,
      headers: withRootAdminAuthHeaders(options.headers),
    },
    {
      authScope: "root_admin",
      networkErrorMessage:
        "Unable to reach Root Admin User Management API. Verify the Analytics Backend is running and CORS allows this origin.",
    }
  );
}

export function syncRootAdminActor(username) {
  setActingAdminUsername(username || "root_admin_demo");
}

/* -------------------------------------------------------------------------- */
/* Dashboard & Quality Computation                                            */
/* -------------------------------------------------------------------------- */

export function computeDataQualityIssues(state = getMockState()) {
  const issues = [];
  const resolvedSet = new Set(state.resolvedQualityIds || []);

  // 1. Unassigned active users (no active portal role)
  state.users.forEach((user) => {
    const activeRoles = state.userRoleAssignments.filter(
      (a) => a.user_pid === user.pid && a.is_active
    );
    if (user.is_active && !user.is_blocked && activeRoles.length === 0) {
      issues.push({
        id: `DQ-USER-${user.pid}`,
        severity: "WARNING",
        category: "Missing Portal Access",
        entity_type: "user",
        entity_id: user.pid,
        entity_label: user.username,
        description: "Active user account has zero active Analytics or Caller portal role assignments.",
        target_route: `/root-admin/users/${user.pid}`,
        resolved: resolvedSet.has(`DQ-USER-${user.pid}`),
      });
    }
  });

  // 2. Unlinked GIS village boundaries
  state.villageBoundaries.forEach((boundary) => {
    if (!boundary.village_id) {
      issues.push({
        id: `DQ-GIS-LINK-${boundary.objectid}`,
        severity: "ERROR",
        category: "Missing Relationship",
        entity_type: "village_boundary",
        entity_id: boundary.objectid,
        entity_label: `${boundary.name} (#${boundary.objectid})`,
        description: "Village boundary polygon is missing a foreign-key link to villages.village_id.",
        target_route: `/root-admin/geography/boundaries/${boundary.objectid}/edit`,
        resolved: resolvedSet.has(`DQ-GIS-LINK-${boundary.objectid}`),
      });
    }
    const geoCheck = validateGeoJsonGeometry(boundary.gis_object);
    if (!geoCheck.valid) {
      issues.push({
        id: `DQ-GIS-GEO-${boundary.objectid}`,
        severity: "ERROR",
        category: "Invalid Geometry",
        entity_type: "village_boundary",
        entity_id: boundary.objectid,
        entity_label: `${boundary.name} (#${boundary.objectid})`,
        description: geoCheck.errors[0] || "Geometry failed GeoJSON validation.",
        target_route: `/root-admin/geography/boundaries/${boundary.objectid}/edit`,
        resolved: resolvedSet.has(`DQ-GIS-GEO-${boundary.objectid}`),
      });
    }
  });

  // 3. Polling stations missing coordinates or station_code
  state.pollingStations.forEach((ps) => {
    if (!ps.location || !ps.station_code) {
      issues.push({
        id: `DQ-PS-${ps.ps_id}`,
        severity: "WARNING",
        category: "Incomplete Station Metadata",
        entity_type: "polling_station",
        entity_id: ps.ps_id,
        entity_label: ps.name,
        description: !ps.location
          ? "Physical polling station has no geographic coordinates (location IS NULL)."
          : "Physical polling station is missing station_code.",
        target_route: "/root-admin/polling/stations",
        resolved: resolvedSet.has(`DQ-PS-${ps.ps_id}`),
      });
    }
  });

  // 4. Election booths with UNKNOWN area_type or missing locality
  state.electionBooths.forEach((booth) => {
    if (
      booth.area_type === "UNKNOWN" ||
      (booth.area_type === "RURAL" && !booth.village_id) ||
      (booth.area_type === "URBAN" && !booth.ward_id)
    ) {
      issues.push({
        id: `DQ-BOOTH-${booth.booth_id}`,
        severity: "WARNING",
        category: "Missing Locality Mapping",
        entity_type: "election_booth",
        entity_id: booth.booth_id,
        entity_label: `Booth #${booth.booth_no} (AC ${booth.ac_no})`,
        description: `Booth #${booth.booth_no} has area_type=${booth.area_type} without a verified village or ward link.`,
        target_route: "/root-admin/polling/booths",
        resolved: resolvedSet.has(`DQ-BOOTH-${booth.booth_id}`),
      });
    }
  });

  // 5. Duplicate booth numbers per (election_id, ac_no)
  const seenBoothKeys = new Map();
  state.electionBooths.forEach((booth) => {
    const key = `${booth.election_id}:${booth.ac_no}:${booth.booth_no}`;
    if (seenBoothKeys.has(key)) {
      issues.push({
        id: `DQ-DUP-BOOTH-${booth.booth_id}`,
        severity: "ERROR",
        category: "Duplicate Booth Number",
        entity_type: "election_booth",
        entity_id: booth.booth_id,
        entity_label: `Booth #${booth.booth_no} (AC ${booth.ac_no})`,
        description: `Collides with existing booth #${booth.booth_no} in election_id=${booth.election_id}, ac_no=${booth.ac_no}.`,
        target_route: "/root-admin/polling/booths",
        resolved: resolvedSet.has(`DQ-DUP-BOOTH-${booth.booth_id}`),
      });
    } else {
      seenBoothKeys.set(key, booth.booth_id);
    }
  });

  // 6. Staging errors from imports
  state.stagingRows.forEach((row) => {
    if (row.validation_error) {
      issues.push({
        id: `DQ-STG-${row.staging_id}`,
        severity: row.match_status === "ERROR" ? "ERROR" : "WARNING",
        category: "Staging Validation Error",
        entity_type: "staging_row",
        entity_id: row.staging_id,
        entity_label: `${row.source_file} · Line ${row.source_line}`,
        description: row.validation_error,
        target_route: "/root-admin/imports",
        resolved: resolvedSet.has(`DQ-STG-${row.staging_id}`),
      });
    }
  });

  // 7. Unverified CSV boundary matches
  state.boundaryCsvMatches.forEach((match) => {
    if (match.review_status !== "VERIFIED") {
      issues.push({
        id: `DQ-MATCH-${match.boundary_objectid}-${match.village_id}`,
        severity: "INFO",
        category: "Boundary Match Review",
        entity_type: "village_boundary",
        entity_id: match.boundary_objectid,
        entity_label: `Boundary #${match.boundary_objectid} ↔ Village #${match.village_id}`,
        description: `Candidate match score ${match.candidate_score} (${match.review_status}) awaiting confirmation.`,
        target_route: `/root-admin/geography/boundaries/${match.boundary_objectid}/edit`,
        resolved: resolvedSet.has(`DQ-MATCH-${match.boundary_objectid}-${match.village_id}`),
      });
    }
  });

  return issues;
}

export async function fetchDashboardSummary() {
  return withSimulatedDelay(() => {
    const s = getMockState();
    const activeUsers = s.users.filter((u) => u.is_active && !u.is_blocked).length;
    const blockedUsers = s.users.filter((u) => u.is_blocked).length;
    const issues = computeDataQualityIssues(s);
    const openIssues = issues.filter((i) => !i.resolved);

    return clone({
      metrics: {
        totalUsers: s.users.length,
        activeUsers,
        blockedUsers,
        mustChangePassword: s.users.filter((u) => u.must_change_password).length,
        districts: s.districts.length,
        constituencies: s.acs.length,
        villages: s.villages.length,
        urbanWards: s.urbanWards.length,
        boundaries: s.villageBoundaries.length,
        pollingStations: s.pollingStations.length,
        electionBooths: s.electionBooths.length,
        elections: s.elections.length,
        parties: s.parties.length,
        candidates: s.candidates.length,
        boothResults: s.boothResults.length,
        openQualityIssues: openIssues.length,
        errorQualityIssues: openIssues.filter((i) => i.severity === "ERROR").length,
        importBatches: s.importBatches.length,
      },
      recentActivity: s.auditLogs.slice(0, 8),
      recentBatches: s.importBatches.slice(0, 4),
      topIssues: openIssues.slice(0, 5),
    });
  });
}

/* -------------------------------------------------------------------------- */
/* Users & RBAC — LIVE Analytics Backend integration                          */
/* -------------------------------------------------------------------------- */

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
    // Legacy fallback for older callers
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

/* -------------------------------------------------------------------------- */
/* Geography & GIS                                                            */
/* -------------------------------------------------------------------------- */

export async function listGeographyData() {
  return withSimulatedDelay(() => {
    const s = getMockState();
    return clone({
      states: s.states,
      districts: s.districts,
      acs: s.acs,
      villages: s.villages,
      urbanWards: s.urbanWards,
      villageBoundaries: s.villageBoundaries,
      boundaryCsvMatches: s.boundaryCsvMatches,
    });
  });
}

export async function saveDistrict(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const code = Number(payload.district_code);
    const lgd = payload.district_lgd ? Number(payload.district_lgd) : null;
    const name = String(payload.name || "").trim();
    if (!Number.isInteger(code) || code <= 0) throw new Error("district_code must be a positive integer.");
    if (!name) throw new Error("District name is required.");

    const s = getMockState();
    if (!isEdit && s.districts.some((d) => d.district_code === code)) {
      throw new Error(`District code ${code} already exists.`);
    }
    if (
      lgd !== null &&
      s.districts.some((d) => d.district_lgd === lgd && d.district_code !== code)
    ) {
      throw new Error(`district_lgd ${lgd} must be unique.`);
    }

    const existing = s.districts.find((d) => d.district_code === code);
    const record = {
      district_code: code,
      district_lgd: lgd,
      name,
      state_code: Number(payload.state_code || 9),
      gis_boundary: existing?.gis_boundary || null,
      source_properties: existing?.source_properties || { demo: true },
    };

    mutateMockState((draft) => {
      if (isEdit) {
        const idx = draft.districts.findIndex((d) => d.district_code === code);
        if (idx >= 0) draft.districts[idx] = record;
      } else {
        draft.districts.push(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "DISTRICT_UPDATE" : "DISTRICT_CREATE",
      entity_type: "district",
      entity_id: code,
      entity_label: `${name} (${code})`,
      previous_value: existing || null,
      updated_value: { district_code: code, district_lgd: lgd, name, state_code: record.state_code },
      notes: isEdit ? "Updated district record." : "Created synthetic district.",
    });

    return clone(record);
  });
}

export async function saveConstituency(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const acNo = Number(payload.ac_no);
    const districtCode = Number(payload.district_code);
    const name = String(payload.name || "").trim();
    if (!Number.isInteger(acNo) || acNo <= 0) throw new Error("ac_no must be a positive integer.");
    if (!name) throw new Error("Constituency name is required.");
    if (!districtCode) throw new Error("district_code is required.");

    const s = getMockState();
    if (!isEdit && s.acs.some((a) => a.ac_no === acNo)) {
      throw new Error(`AC #${acNo} already exists.`);
    }

    const existing = s.acs.find((a) => a.ac_no === acNo);
    const lng = payload.lng !== undefined && payload.lng !== "" ? Number(payload.lng) : null;
    const lat = payload.lat !== undefined && payload.lat !== "" ? Number(payload.lat) : null;
    const location =
      Number.isFinite(lng) && Number.isFinite(lat)
        ? { type: "Point", coordinates: [lng, lat] }
        : existing?.location || null;

    const record = {
      ac_no: acNo,
      name,
      district_code: districtCode,
      geojson_name: String(payload.geojson_name || name.toUpperCase().replace(/\s+/g, "_")),
      location,
      gis_boundary: existing?.gis_boundary || null,
      geojson_properties: existing?.geojson_properties || { demo: true },
    };

    mutateMockState((draft) => {
      if (isEdit) {
        const idx = draft.acs.findIndex((a) => a.ac_no === acNo);
        if (idx >= 0) draft.acs[idx] = record;
      } else {
        draft.acs.push(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "AC_UPDATE" : "AC_CREATE",
      entity_type: "ac",
      entity_id: acNo,
      entity_label: `AC ${acNo} · ${name}`,
      previous_value: existing ? { name: existing.name, district_code: existing.district_code } : null,
      updated_value: { ac_no: acNo, name, district_code: districtCode },
      notes: isEdit ? "Updated assembly constituency." : "Created assembly constituency.",
    });

    return clone(record);
  });
}

export async function saveVillage(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const acNo = Number(payload.ac_no);
    const name = String(payload.name || "").trim();
    if (!acNo) throw new Error("ac_no is required.");
    if (!name) throw new Error("Village name is required.");

    const s = getMockState();
    const villageId = isEdit ? Number(payload.village_id) : nextNumericId(s.villages, "village_id");
    const villageCode = String(payload.village_code || "").trim() || null;

    if (
      villageCode &&
      s.villages.some((v) => v.village_code === villageCode && v.village_id !== villageId)
    ) {
      throw new Error(`village_code "${villageCode}" must be unique.`);
    }

    const existing = s.villages.find((v) => v.village_id === villageId);
    const record = {
      village_id: villageId,
      ac_no: acNo,
      name,
      village_code: villageCode,
      village_lgd: payload.village_lgd ? Number(payload.village_lgd) : null,
      habitation_status: payload.habitation_status || "INHABITED",
      sentiment: payload.sentiment || "NEUTRAL",
      normalized_name: name.toUpperCase().replace(/\s+/g, " ").trim(),
      identity_disambiguator: String(payload.identity_disambiguator || "").trim(),
      location: existing?.location || null,
      gis_object: existing?.gis_object || null,
    };

    mutateMockState((draft) => {
      if (isEdit) {
        const idx = draft.villages.findIndex((v) => v.village_id === villageId);
        if (idx >= 0) draft.villages[idx] = record;
      } else {
        draft.villages.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "VILLAGE_UPDATE" : "VILLAGE_CREATE",
      entity_type: "village",
      entity_id: villageId,
      entity_label: `${name} (AC ${acNo})`,
      previous_value: existing ? { name: existing.name, village_code: existing.village_code } : null,
      updated_value: { village_id: villageId, name, ac_no: acNo, village_code: villageCode },
      notes: isEdit ? "Updated village record." : "Created village locality.",
    });

    return clone(record);
  });
}

export async function saveUrbanWard(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const acNo = Number(payload.ac_no);
    const wardName = String(payload.ward_name || "").trim();
    if (!acNo) throw new Error("ac_no is required.");
    if (!wardName) throw new Error("ward_name is required.");

    const s = getMockState();
    const wardId = isEdit ? Number(payload.ward_id) : nextNumericId(s.urbanWards, "ward_id");
    const wardCode = String(payload.ward_code || "").trim() || null;

    if (
      wardCode &&
      s.urbanWards.some((w) => w.ward_code === wardCode && w.ward_id !== wardId)
    ) {
      throw new Error(`ward_code "${wardCode}" must be unique.`);
    }

    const existing = s.urbanWards.find((w) => w.ward_id === wardId);
    const record = {
      ward_id: wardId,
      ac_no: acNo,
      ward_no: String(payload.ward_no || "").trim() || null,
      ward_name: wardName,
      ward_code: wardCode,
      ward_lgd: payload.ward_lgd ? Number(payload.ward_lgd) : null,
      municipality: String(payload.municipality || "").trim() || null,
      location: existing?.location || null,
      gis_boundary: existing?.gis_boundary || null,
    };

    mutateMockState((draft) => {
      if (isEdit) {
        const idx = draft.urbanWards.findIndex((w) => w.ward_id === wardId);
        if (idx >= 0) draft.urbanWards[idx] = record;
      } else {
        draft.urbanWards.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "WARD_UPDATE" : "WARD_CREATE",
      entity_type: "urban_ward",
      entity_id: wardId,
      entity_label: `${wardName} (AC ${acNo})`,
      previous_value: existing ? { ward_name: existing.ward_name, ward_code: existing.ward_code } : null,
      updated_value: { ward_id: wardId, ward_name: wardName, ac_no: acNo, ward_code: wardCode },
      notes: isEdit ? "Updated urban ward record." : "Created urban ward locality.",
    });

    return clone(record);
  });
}

export async function getBoundaryById(objectid) {
  return withSimulatedDelay(() => {
    const s = getMockState();
    const id = Number(objectid);
    const boundary = s.villageBoundaries.find((b) => b.objectid === id);
    if (!boundary) throw new Error(`Boundary objectid=${objectid} not found.`);
    return clone({
      boundary,
      allBoundaries: s.villageBoundaries,
      strictGeometryValidation: s.settings.strict_geometry_validation,
      villages: s.villages,
      acs: s.acs,
    });
  });
}

export async function saveBoundary(payload, isEdit = true) {
  return withSimulatedDelay(() => {
    const s = getMockState();
    const objectid = isEdit
      ? Number(payload.objectid)
      : nextNumericId(s.villageBoundaries, "objectid");

    const geoCheck = validateGeoJsonGeometry(payload.gis_object);
    if (s.settings.strict_geometry_validation && !geoCheck.valid) {
      throw new Error(geoCheck.errors[0] || "Geometry validation failed.");
    }

    const existing = s.villageBoundaries.find((b) => b.objectid === objectid);
    const record = {
      objectid,
      village_id: payload.village_id ? Number(payload.village_id) : null,
      ac_no: payload.ac_no ? Number(payload.ac_no) : null,
      v_lgd: payload.v_lgd ? Number(payload.v_lgd) : null,
      name: String(payload.name || "").trim() || `Boundary #${objectid}`,
      alternate_name: String(payload.alternate_name || "").trim() || null,
      gis_object: clone(payload.gis_object),
      source_properties: {
        ...(existing?.source_properties || { srid: 4326, source: "Root Admin GIS Editor" }),
        validated: geoCheck.valid,
        last_edited_at: new Date().toISOString(),
      },
    };

    mutateMockState((draft) => {
      if (isEdit && existing) {
        const idx = draft.villageBoundaries.findIndex((b) => b.objectid === objectid);
        draft.villageBoundaries[idx] = record;
      } else {
        draft.villageBoundaries.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "GIS_BOUNDARY_UPDATE" : "GIS_BOUNDARY_CREATE",
      entity_type: "village_boundary",
      entity_id: objectid,
      entity_label: `${record.name} (#${objectid})`,
      previous_value: existing
        ? {
            name: existing.name,
            village_id: existing.village_id,
            ac_no: existing.ac_no,
            type: existing.gis_object?.type,
          }
        : null,
      updated_value: {
        name: record.name,
        village_id: record.village_id,
        ac_no: record.ac_no,
        type: record.gis_object?.type,
        vertex_count: geoCheck.vertexCount,
      },
      notes: "Saved GeoJSON boundary edits in mock GIS repository.",
    });

    return clone(record);
  });
}

/* -------------------------------------------------------------------------- */
/* Polling Infrastructure                                                     */
/* -------------------------------------------------------------------------- */

export async function listPollingData() {
  return withSimulatedDelay(() => {
    const s = getMockState();
    return clone({
      pollingStations: s.pollingStations,
      electionBooths: s.electionBooths,
      boothHistory: s.boothHistory,
      acs: s.acs,
      elections: s.elections,
      villages: s.villages,
      urbanWards: s.urbanWards,
    });
  });
}

export async function savePollingStation(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const acNo = Number(payload.ac_no);
    const name = String(payload.name || "").trim();
    if (!acNo) throw new Error("ac_no is required.");
    if (!name) throw new Error("Station name is required.");

    const s = getMockState();
    const psId = isEdit ? Number(payload.ps_id) : nextNumericId(s.pollingStations, "ps_id");
    const stationCode = String(payload.station_code || "").trim() || null;

    if (
      stationCode &&
      s.pollingStations.some((p) => p.station_code === stationCode && p.ps_id !== psId)
    ) {
      throw new Error(`station_code "${stationCode}" must be unique.`);
    }

    const lat = payload.lat !== undefined && payload.lat !== "" ? Number(payload.lat) : null;
    const lng = payload.lng !== undefined && payload.lng !== "" ? Number(payload.lng) : null;
    const location =
      Number.isFinite(lat) && Number.isFinite(lng)
        ? { type: "Point", coordinates: [lng, lat] }
        : null;

    const existing = s.pollingStations.find((p) => p.ps_id === psId);
    const record = {
      ps_id: psId,
      ac_no: acNo,
      name,
      normalized_name: name.toUpperCase().replace(/\s+/g, " ").trim(),
      address: String(payload.address || "").trim() || null,
      station_code: stationCode,
      location,
      identity_disambiguator: String(payload.identity_disambiguator || "").trim(),
      created_at: existing?.created_at || new Date().toISOString(),
    };

    mutateMockState((draft) => {
      if (isEdit && existing) {
        const idx = draft.pollingStations.findIndex((p) => p.ps_id === psId);
        draft.pollingStations[idx] = record;
      } else {
        draft.pollingStations.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "POLLING_STATION_UPDATE" : "POLLING_STATION_CREATE",
      entity_type: "polling_station",
      entity_id: psId,
      entity_label: `${name} (${stationCode || `PS-${psId}`})`,
      previous_value: existing ? { name: existing.name, station_code: existing.station_code } : null,
      updated_value: { ps_id: psId, name, ac_no: acNo, station_code: stationCode },
      notes: isEdit ? "Updated physical polling station." : "Created physical polling station.",
    });

    return clone(record);
  });
}

export async function saveElectionBooth(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const electionId = Number(payload.election_id);
    const acNo = Number(payload.ac_no);
    const psId = Number(payload.ps_id);
    const boothNo = Number(payload.booth_no);
    const areaType = payload.area_type || "UNKNOWN";

    if (!electionId) throw new Error("election_id is required.");
    if (!acNo) throw new Error("ac_no is required.");
    if (!psId) throw new Error("Physical polling station (ps_id) is required.");
    if (!Number.isInteger(boothNo) || boothNo <= 0) {
      throw new Error("booth_no must be an integer greater than 0.");
    }

    let villageId = payload.village_id ? Number(payload.village_id) : null;
    let wardId = payload.ward_id ? Number(payload.ward_id) : null;

    if (areaType === "RURAL") wardId = null;
    if (areaType === "URBAN") villageId = null;
    if (villageId && wardId) {
      throw new Error("Booth cannot reference both a village and an urban ward simultaneously.");
    }

    const s = getMockState();
    const boothId = isEdit ? Number(payload.booth_id) : nextNumericId(s.electionBooths, "booth_id");
    if (
      s.electionBooths.some(
        (b) =>
          b.election_id === electionId &&
          b.ac_no === acNo &&
          b.booth_no === boothNo &&
          b.booth_id !== boothId
      )
    ) {
      throw new Error(`Booth #${boothNo} already exists for AC ${acNo} in this election.`);
    }

    const existing = s.electionBooths.find((b) => b.booth_id === boothId);
    const record = {
      booth_id: boothId,
      election_id: electionId,
      ac_no: acNo,
      ps_id: psId,
      village_id: villageId,
      ward_id: wardId,
      booth_no: boothNo,
      area_type: areaType,
      station_name_override: String(payload.station_name_override || "").trim() || null,
      source_file: existing?.source_file || "root_admin_manual_entry",
      source_line: existing?.source_line || null,
    };

    mutateMockState((draft) => {
      if (isEdit && existing) {
        const idx = draft.electionBooths.findIndex((b) => b.booth_id === boothId);
        draft.electionBooths[idx] = record;
      } else {
        draft.electionBooths.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "ELECTION_BOOTH_UPDATE" : "ELECTION_BOOTH_CREATE",
      entity_type: "election_booth",
      entity_id: boothId,
      entity_label: `Booth #${boothNo} (AC ${acNo})`,
      previous_value: existing ? { booth_no: existing.booth_no, ps_id: existing.ps_id } : null,
      updated_value: { booth_id: boothId, election_id: electionId, ac_no: acNo, ps_id: psId, booth_no: boothNo, area_type: areaType },
      notes: isEdit ? "Updated election booth mapping." : "Created election booth mapping.",
    });

    return clone(record);
  });
}

/* -------------------------------------------------------------------------- */
/* Elections, Parties, Candidates & Results                                   */
/* -------------------------------------------------------------------------- */

export async function listElectoralData() {
  return withSimulatedDelay(() => {
    const s = getMockState();
    return clone({
      elections: s.elections,
      parties: s.parties,
      candidates: s.candidates,
      electionCandidates: s.electionCandidates,
      boothResults: s.boothResults,
      boothVotes: s.boothVotes,
      electionBooths: s.electionBooths,
      pollingStations: s.pollingStations,
      acs: s.acs,
      importBatches: s.importBatches,
    });
  });
}

export async function getElectionDetail(electionId) {
  return withSimulatedDelay(() => {
    const s = getMockState();
    const id = Number(electionId);
    const election = s.elections.find((e) => e.election_id === id);
    if (!election) throw new Error(`Election id=${electionId} not found.`);

    const booths = s.electionBooths.filter((b) => b.election_id === id);
    const boothIds = new Set(booths.map((b) => b.booth_id));
    const results = s.boothResults.filter((r) => boothIds.has(r.booth_id));
    const nominations = s.electionCandidates.filter((ec) => ec.election_id === id);
    const batches = s.importBatches.filter((b) => b.election_id === id);

    return clone({
      election,
      booths,
      results,
      nominations,
      batches,
      parties: s.parties,
      candidates: s.candidates,
      acs: s.acs,
      pollingStations: s.pollingStations,
    });
  });
}

export async function saveElection(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const year = Number(payload.election_year);
    const type = String(payload.election_type || "").trim();
    const name = String(payload.election_name || "").trim();
    if (!Number.isInteger(year) || year < 1950 || year > 2100) {
      throw new Error("election_year must be a valid 4-digit year.");
    }
    if (!type) throw new Error("election_type is required.");
    if (!name) throw new Error("election_name is required.");

    const s = getMockState();
    const electionId = isEdit ? Number(payload.election_id) : nextNumericId(s.elections, "election_id");
    if (
      s.elections.some(
        (e) =>
          e.election_year === year &&
          e.election_type === type &&
          e.election_name === name &&
          e.election_id !== electionId
      )
    ) {
      throw new Error("An election with this year, type, and name already exists.");
    }

    const existing = s.elections.find((e) => e.election_id === electionId);
    const record = {
      election_id: electionId,
      election_year: year,
      election_type: type,
      election_name: name,
    };

    mutateMockState((draft) => {
      if (isEdit && existing) {
        const idx = draft.elections.findIndex((e) => e.election_id === electionId);
        draft.elections[idx] = record;
      } else {
        draft.elections.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "ELECTION_UPDATE" : "ELECTION_CREATE",
      entity_type: "election",
      entity_id: electionId,
      entity_label: `${name} (${year})`,
      previous_value: existing || null,
      updated_value: record,
      notes: isEdit ? "Updated election dataset." : "Created synthetic election dataset.",
    });

    return clone(record);
  });
}

export async function saveParty(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const name = String(payload.name || "").trim();
    const abbreviation = String(payload.abbreviation || "").trim().toUpperCase();
    if (!name) throw new Error("Party name is required.");
    if (!abbreviation) throw new Error("Party abbreviation is required.");

    const s = getMockState();
    const partyId = isEdit ? Number(payload.party_id) : nextNumericId(s.parties, "party_id");
    if (s.parties.some((p) => p.abbreviation.toUpperCase() === abbreviation && p.party_id !== partyId)) {
      throw new Error(`Abbreviation "${abbreviation}" must be unique.`);
    }

    const existing = s.parties.find((p) => p.party_id === partyId);
    const record = { party_id: partyId, name, abbreviation };

    mutateMockState((draft) => {
      if (isEdit && existing) {
        const idx = draft.parties.findIndex((p) => p.party_id === partyId);
        draft.parties[idx] = record;
      } else {
        draft.parties.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "PARTY_UPDATE" : "PARTY_CREATE",
      entity_type: "party",
      entity_id: partyId,
      entity_label: `${name} [${abbreviation}]`,
      previous_value: existing || null,
      updated_value: record,
      notes: isEdit ? "Updated political party." : "Created political party.",
    });

    return clone(record);
  });
}

export async function saveCandidateNomination(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const candidateName = String(payload.candidate_name || "").trim();
    const electionId = Number(payload.election_id);
    const acNo = Number(payload.ac_no);
    const partyId = payload.party_id ? Number(payload.party_id) : null;
    const votesReceived =
      payload.votes_received !== "" && payload.votes_received !== null && payload.votes_received !== undefined
        ? Number(payload.votes_received)
        : null;

    if (!candidateName) throw new Error("Candidate name is required.");
    if (!electionId) throw new Error("election_id is required.");
    if (!acNo) throw new Error("ac_no is required.");
    if (votesReceived !== null && (Number.isNaN(votesReceived) || votesReceived < 0)) {
      throw new Error("votes_received must be >= 0.");
    }

    const s = getMockState();
    let candidateId = payload.candidate_id ? Number(payload.candidate_id) : null;
    if (!candidateId) {
      const existingCandidate = s.candidates.find(
        (c) => c.name.toLowerCase() === candidateName.toLowerCase()
      );
      candidateId = existingCandidate
        ? existingCandidate.candidate_id
        : nextNumericId(s.candidates, "candidate_id");
    }

    const ecId = isEdit
      ? Number(payload.election_candidate_id)
      : nextNumericId(s.electionCandidates, "election_candidate_id");
    const party = s.parties.find((p) => p.party_id === partyId);
    const sourceLabel =
      String(payload.source_candidate_label || "").trim() ||
      `${candidateName.toUpperCase()} [${party?.abbreviation || "IND"}]`;

    const existingEc = s.electionCandidates.find((ec) => ec.election_candidate_id === ecId);
    const record = {
      election_candidate_id: ecId,
      election_id: electionId,
      ac_no: acNo,
      candidate_id: candidateId,
      party_id: partyId,
      source_candidate_label: sourceLabel,
      votes_received: votesReceived,
    };

    mutateMockState((draft) => {
      const candIdx = draft.candidates.findIndex((c) => c.candidate_id === candidateId);
      if (candIdx >= 0) {
        draft.candidates[candIdx].name = candidateName;
      } else {
        draft.candidates.push({ candidate_id: candidateId, name: candidateName });
      }
      if (isEdit && existingEc) {
        const idx = draft.electionCandidates.findIndex((ec) => ec.election_candidate_id === ecId);
        draft.electionCandidates[idx] = record;
      } else {
        draft.electionCandidates.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "CANDIDATE_UPDATE" : "CANDIDATE_CREATE",
      entity_type: "election_candidate",
      entity_id: ecId,
      entity_label: `${candidateName} (AC ${acNo})`,
      previous_value: existingEc || null,
      updated_value: record,
      notes: isEdit ? "Updated candidate nomination." : "Created candidate nomination.",
    });

    return clone(record);
  });
}

export async function saveBoothResult(payload) {
  return withSimulatedDelay(() => {
    const boothId = Number(payload.booth_id);
    const electors = Number(payload.electors);
    const votesPolled = Number(payload.votes_polled);
    const validVotes = Number(payload.valid_votes);
    const votesItemised = Number(payload.votes_itemised);
    const votesOtherNota = Number(payload.votes_other_nota);
    const votesNota = Number(payload.votes_nota);

    if (!boothId) throw new Error("booth_id is required.");
    if ([electors, votesPolled, validVotes, votesItemised, votesOtherNota, votesNota].some((n) => !Number.isSafeInteger(n) || n < 0)) {
      throw new Error("All ballot counts must be non-negative integers.");
    }
    if (votesPolled > electors) {
      throw new Error("votes_polled cannot exceed electors (booth_results_check).");
    }
    if (validVotes > votesPolled) {
      throw new Error("valid_votes cannot exceed votes_polled (booth_results_check1).");
    }

    const shareNota = votesPolled > 0 ? Number((votesNota / votesPolled).toFixed(4)) : 0;
    const s = getMockState();
    const existing = s.boothResults.find((r) => r.booth_id === boothId);
    const record = {
      booth_id: boothId,
      electors,
      votes_polled: votesPolled,
      valid_votes: validVotes,
      votes_itemised: votesItemised,
      votes_other_nota: votesOtherNota,
      votes_nota: votesNota,
      share_nota: shareNota,
    };

    mutateMockState((draft) => {
      const idx = draft.boothResults.findIndex((r) => r.booth_id === boothId);
      if (idx >= 0) {
        draft.boothResults[idx] = record;
      } else {
        draft.boothResults.unshift(record);
      }
    });

    recordAuditEntry({
      action: existing ? "BOOTH_RESULT_UPDATE" : "BOOTH_RESULT_CREATE",
      entity_type: "booth_result",
      entity_id: boothId,
      entity_label: `Booth Result #${boothId}`,
      previous_value: existing || null,
      updated_value: record,
      notes: "Saved booth ballot totals with SQL check constraint validation.",
    });

    return clone(record);
  });
}

/* -------------------------------------------------------------------------- */
/* Bulk Imports, Data Quality, Audit Logs & Settings                          */
/* -------------------------------------------------------------------------- */

export async function listOperationsData() {
  return withSimulatedDelay(() => {
    const s = getMockState();
    return clone({
      importBatches: s.importBatches,
      stagingRows: s.stagingRows,
      elections: s.elections,
      acs: s.acs,
      qualityIssues: computeDataQualityIssues(s),
      auditLogs: s.auditLogs,
      settings: s.settings,
    });
  });
}

export async function commitMockImport({ election_id, source_file, kind, previewRows, summary }) {
  return withSimulatedDelay(() => {
    const s = getMockState();
    const batchId = nextNumericId(s.importBatches, "batch_id");
    const now = new Date().toISOString();

    const batch = {
      batch_id: batchId,
      election_id: Number(election_id || s.elections[0]?.election_id || 1),
      source_file: source_file || "demo_upload.csv",
      started_at: now,
      completed_at: now,
      status: summary.failed > 0 ? "COMPLETED_WITH_WARNINGS" : "COMPLETED",
      total_rows: summary.total,
      imported_rows: summary.valid,
      failed_rows: summary.failed,
    };

    mutateMockState((draft) => {
      draft.importBatches.unshift(batch);
      if (Array.isArray(previewRows)) {
        const firstStagingId = nextNumericId(draft.stagingRows, "staging_id");
        previewRows.forEach((row, index) => {
          draft.stagingRows.unshift({
            staging_id: firstStagingId + index,
            batch_id: batchId,
            source_file: batch.source_file,
            ac_no: String(row.ac_no ?? ""),
            ac_name: String(row.ac_name ?? ""),
            booth_no: String(row.booth_no ?? ""),
            village_code: row.village_code ? String(row.village_code) : null,
            village: row.village ? String(row.village) : null,
            ward_name: row.ward_name ? String(row.ward_name) : null,
            area_type: String(row.area_type || "UNKNOWN"),
            station_name_raw: String(row.station_name || row.name || ""),
            station_name_norm: String(row.station_name || row.name || "").toUpperCase(),
            village_confidence: row.errors?.length ? "0.40" : "0.95",
            electors: row.electors == null ? null : String(row.electors),
            votes_polled: row.votes_polled == null ? null : String(row.votes_polled),
            valid_votes: row.valid_votes == null ? null : String(row.valid_votes),
            votes_itemised: null,
            votes_other_nota: null,
            matched_ps_id: null,
            match_status: row.errors?.length ? "ERROR" : "MATCHED",
            match_confidence: row.errors?.length ? 0.4 : 0.95,
            validation_error: row.errors?.length ? row.errors.join("; ") : null,
            source_line: row.source_line ?? index + 1,
          });
        });
      }
    });

    recordAuditEntry({
      action: "IMPORT_BATCH_COMMIT",
      entity_type: "import_batch",
      entity_id: batchId,
      entity_label: batch.source_file,
      previous_value: null,
      updated_value: { kind, ...summary, status: batch.status },
      status: summary.failed > 0 ? "WARNING" : "SUCCESS",
      notes: `Simulated ${kind.toUpperCase()} import confirmation (no backend upload performed).`,
    });

    return clone(batch);
  });
}

export async function resolveQualityIssue(issueId) {
  return withSimulatedDelay(() => {
    mutateMockState((draft) => {
      if (!draft.resolvedQualityIds.includes(issueId)) {
        draft.resolvedQualityIds.push(issueId);
      }
    });
    recordAuditEntry({
      action: "DATA_QUALITY_RESOLVE",
      entity_type: "data_quality",
      entity_id: issueId,
      entity_label: issueId,
      previous_value: { resolved: false },
      updated_value: { resolved: true },
      notes: "Marked data quality finding as reviewed/resolved in demo console.",
    });
    return true;
  });
}

export async function updateConsoleSettings(nextSettings) {
  return withSimulatedDelay(() => {
    const prev = clone(getMockState().settings);
    mutateMockState((draft) => {
      draft.settings = {
        ...draft.settings,
        ...nextSettings,
      };
    });
    const updated = clone(getMockState().settings);
    recordAuditEntry({
      action: "SETTINGS_UPDATE",
      entity_type: "console_settings",
      entity_id: "root-admin-demo",
      entity_label: "Root Admin Demo Preferences",
      previous_value: prev,
      updated_value: updated,
      notes: "Updated demonstration console preferences.",
    });
    return updated;
  });
}

export async function resetAllDemoData() {
  return withSimulatedDelay(() => resetMockState());
}

export function getDemoSnapshotForExport() {
  return exportMockSnapshot();
}
