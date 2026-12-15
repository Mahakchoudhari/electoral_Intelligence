/**
 * Polling stations & election booths — live Root Admin APIs.
 *
 * Schema-aligned fields only: no station_code, address,
 * or booth_history. Server-side pagination is required (59k+ stations).
 */

import { geographySearchParams, rootAdminRequest } from "./http.js";

function pollingSearchParams(params = {}) {
  const search = new URLSearchParams(geographySearchParams(params));
  if (params.has_coords && params.has_coords !== "ALL") {
    search.set("has_coords", params.has_coords);
  }
  if (params.election_id != null && params.election_id !== "" && params.election_id !== "ALL") {
    search.set("election_id", String(params.election_id));
  }
  if (params.ps_id != null && params.ps_id !== "" && params.ps_id !== "ALL") {
    search.set("ps_id", String(params.ps_id));
  }
  if (params.village_id != null && params.village_id !== "" && params.village_id !== "ALL") {
    search.set("village_id", String(params.village_id));
  }
  return search.toString();
}

export async function listPollingStations(params = {}) {
  const query = pollingSearchParams(params);
  return rootAdminRequest(`/api/root-admin/polling-stations?${query}`);
}

export async function getPollingStation(psId) {
  return rootAdminRequest(`/api/root-admin/polling-stations/${encodeURIComponent(psId)}`);
}

export async function savePollingStation(payload, isEdit = false) {
  const acNo = Number(payload.ac_no);
  const name = String(payload.name || "").trim();
  if (!isEdit && !acNo) throw new Error("ac_no is required.");
  if (!name) throw new Error("Station name is required.");

  const latRaw = payload.lat;
  const lngRaw = payload.lng;
  const lat = latRaw !== undefined && latRaw !== "" ? Number(latRaw) : null;
  const lng = lngRaw !== undefined && lngRaw !== "" ? Number(lngRaw) : null;
  const body = { name };

  if (Number.isFinite(lat) && Number.isFinite(lng)) {
    body.lat = lat;
    body.lng = lng;
  } else if (payload.clear_location === true) {
    body.clear_location = true;
  } else if (
    isEdit &&
    latRaw === "" &&
    lngRaw === "" &&
    payload.had_coords === true
  ) {
    // Explicitly cleared both fields for a previously mapped station.
    body.clear_location = true;
  }

  const villageId =
    payload.village_id !== undefined && payload.village_id !== ""
      ? Number(payload.village_id)
      : null;
  if (payload.clear_village_id || (isEdit && villageId === null && payload.village_id === "")) {
    body.clear_village_id = true;
  } else   if (Number.isFinite(villageId) && villageId > 0) {
    body.village_id = villageId;
  }
  if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
    body.is_active = payload.is_active !== false;
  }

  if (isEdit) {
    const psId = Number(payload.ps_id);
    if (!psId) throw new Error("ps_id is required for edit.");
    return rootAdminRequest(`/api/root-admin/polling-stations/${encodeURIComponent(psId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  }

  return rootAdminRequest("/api/root-admin/polling-stations", {
    method: "POST",
    body: JSON.stringify({
      ...body,
      ac_no: acNo,
    }),
  });
}

export async function listElectionBooths(params = {}) {
  const query = pollingSearchParams(params);
  return rootAdminRequest(`/api/root-admin/election-booths?${query}`);
}

export async function getElectionBooth(boothId) {
  return rootAdminRequest(`/api/root-admin/election-booths/${encodeURIComponent(boothId)}`);
}

export async function listElectionOptions() {
  return rootAdminRequest("/api/root-admin/election-options");
}

export async function saveElectionBooth(payload, isEdit = false) {
  const electionId = Number(payload.election_id);
  const acNo = Number(payload.ac_no);
  const boothNo = String(payload.booth_no || "").trim();
  const boothName =
    payload.booth_name !== undefined && payload.booth_name !== null
      ? String(payload.booth_name).trim()
      : "";
  const psId =
    payload.ps_id !== undefined && payload.ps_id !== "" ? Number(payload.ps_id) : null;
  const villageId =
    payload.village_id !== undefined && payload.village_id !== ""
      ? Number(payload.village_id)
      : null;

  if (isEdit) {
    const boothId = Number(payload.booth_id);
    if (!boothId) throw new Error("booth_id is required for edit.");
    const body = {};
    if (payload.clear_ps_id || psId === null) {
      body.clear_ps_id = true;
    } else if (Number.isFinite(psId) && psId > 0) {
      body.ps_id = psId;
    }
    if (payload.clear_village_id || villageId === null) {
      body.clear_village_id = true;
    } else if (Number.isFinite(villageId) && villageId > 0) {
      body.village_id = villageId;
    }
    if (payload.clear_booth_name || boothName === "") {
      body.clear_booth_name = true;
    } else {
      body.booth_name = boothName;
    }
    if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
      body.is_active = Boolean(payload.is_active);
    }
    return rootAdminRequest(`/api/root-admin/election-booths/${encodeURIComponent(boothId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  }

  if (!electionId) throw new Error("election_id is required.");
  if (!acNo) throw new Error("ac_no is required.");
  if (!boothNo) throw new Error("booth_no is required.");

  const body = {
    election_id: electionId,
    ac_no: acNo,
    booth_no: boothNo,
  };
  if (boothName) body.booth_name = boothName;
  if (Number.isFinite(psId) && psId > 0) body.ps_id = psId;
  if (Number.isFinite(villageId) && villageId > 0) body.village_id = villageId;
  if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
    body.is_active = payload.is_active !== false;
  }

  return rootAdminRequest("/api/root-admin/election-booths", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/**
 * Compatibility helper for pages that load stations + booths together.
 * Returns server-paginated slices plus filter option lists.
 */
export async function listPollingData(params = {}) {
  const page = params.page || 1;
  const pageSize = params.page_size || 25;
  const [stations, booths, elections] = await Promise.all([
    listPollingStations({
      q: params.q,
      ac_no: params.ac_no,
      has_coords: params.has_coords,
      page,
      page_size: pageSize,
    }),
    listElectionBooths({
      q: params.booth_q || params.q,
      election_id: params.election_id,
      ac_no: params.booth_ac_no || params.ac_no,
      ps_id: params.ps_id,
      village_id: params.village_id,
      page: params.booth_page || page,
      page_size: params.booth_page_size || pageSize,
    }),
    listElectionOptions(),
  ]);
  return {
    pollingStations: stations.items || [],
    electionBooths: booths.items || [],
    stationsMeta: stations,
    boothsMeta: booths,
    elections: elections.items || [],
    boothHistory: [],
    boothHistoryAvailable: false,
    boothHistoryReason: booths.schema_notes?.booth_history_unavailable_reason,
  };
}
