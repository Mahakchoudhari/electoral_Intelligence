import { geographySearchParams, rootAdminRequest } from "./http.js";

export async function listDistricts(params = {}) {
  const query = geographySearchParams(params);
  return rootAdminRequest(`/api/root-admin/districts?${query}`);
}

/** Lean district dropdown — district_code / district_lgd / name only. */
export async function listDistrictOptions() {
  return rootAdminRequest("/api/root-admin/districts/options");
}

export async function getDistrict(districtCode, params = {}) {
  const search = new URLSearchParams();
  if (params.include_geojson) search.set("include_geojson", params.include_geojson);
  const qs = search.toString();
  return rootAdminRequest(
    `/api/root-admin/districts/${encodeURIComponent(districtCode)}${qs ? `?${qs}` : ""}`
  );
}

function parseOptionalGisBoundary(value) {
  if (value == null || value === "") return undefined;
  if (typeof value === "string") {
    const raw = value.trim();
    if (!raw) return undefined;
    try {
      return JSON.parse(raw);
    } catch {
      throw new Error("gis_boundary must be valid GeoJSON JSON.");
    }
  }
  if (typeof value !== "object") {
    throw new Error("gis_boundary must be a GeoJSON object.");
  }
  return value;
}

export async function createDistrict(payload) {
  const districtCode = Number(payload.district_code);
  const name = String(payload.name || "").trim();
  if (!Number.isInteger(districtCode) || districtCode <= 0) {
    throw new Error("district_code must be a positive integer.");
  }
  if (!name) throw new Error("District name is required.");

  let gisBoundary = payload.gis_boundary;
  if (typeof gisBoundary === "string") {
    const raw = gisBoundary.trim();
    if (!raw) throw new Error("gis_boundary GeoJSON is required.");
    try {
      gisBoundary = JSON.parse(raw);
    } catch {
      throw new Error("gis_boundary must be valid GeoJSON JSON.");
    }
  }
  if (!gisBoundary || typeof gisBoundary !== "object") {
    throw new Error("gis_boundary MultiPolygon GeoJSON is required.");
  }

  const body = {
    district_code: districtCode,
    name,
    gis_boundary: gisBoundary,
    state_code: payload.state_code != null && payload.state_code !== "" ? String(payload.state_code) : undefined,
    state_name: payload.state_name || undefined,
  };
  if (payload.district_lgd !== "" && payload.district_lgd != null) {
    body.district_lgd = Number(payload.district_lgd);
  }
  if (payload.source_properties && typeof payload.source_properties === "object") {
    body.source_properties = payload.source_properties;
  }
  if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
    body.is_active = payload.is_active !== false;
  }

  return rootAdminRequest("/api/root-admin/districts", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function updateDistrict(districtCode, payload) {
  const body = {};
  if (payload.name != null) body.name = payload.name;
  if (Object.prototype.hasOwnProperty.call(payload, "state_code")) {
    body.state_code =
      payload.state_code != null && payload.state_code !== "" ? String(payload.state_code) : undefined;
  }
  if (Object.prototype.hasOwnProperty.call(payload, "state_name")) {
    body.state_name = payload.state_name || undefined;
  }
  if (
    Object.prototype.hasOwnProperty.call(payload, "district_lgd") ||
    payload.clear_district_lgd
  ) {
    if (payload.clear_district_lgd || payload.district_lgd === "" || payload.district_lgd == null) {
      body.clear_district_lgd = true;
    } else {
      body.district_lgd = Number(payload.district_lgd);
    }
  }
  const gisBoundary = parseOptionalGisBoundary(payload.gis_boundary);
  if (gisBoundary) body.gis_boundary = gisBoundary;
  if (payload.reason != null && String(payload.reason).trim()) {
    body.reason = String(payload.reason).trim();
  }
  if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
    body.is_active = Boolean(payload.is_active);
  }
  return rootAdminRequest(`/api/root-admin/districts/${encodeURIComponent(districtCode)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export async function saveDistrict(payload, isEdit = false) {
  if (!isEdit) {
    return createDistrict(payload);
  }
  return updateDistrict(payload.district_code, payload);
}

export async function listConstituencyOptions(params = {}) {
  const query = new URLSearchParams();
  if (params.district_code != null && params.district_code !== "ALL") {
    query.set("district_code", String(params.district_code));
  }
  return rootAdminRequest(`/api/root-admin/constituencies/options${query.size ? `?${query}` : ""}`);
}

export async function listConstituencies(params = {}) {
  const query = geographySearchParams(params);
  return rootAdminRequest(`/api/root-admin/constituencies?${query}`);
}

export async function getConstituency(acNo, params = {}) {
  const search = new URLSearchParams();
  if (params.include_geojson) search.set("include_geojson", params.include_geojson);
  const qs = search.toString();
  return rootAdminRequest(
    `/api/root-admin/constituencies/${encodeURIComponent(acNo)}${qs ? `?${qs}` : ""}`
  );
}

export async function updateConstituency(acNo, payload) {
  const body = {};
  if (payload.name != null) body.name = payload.name;
  if (Object.prototype.hasOwnProperty.call(payload, "district_code") || payload.set_district) {
    body.district_code =
      payload.district_code === "" || payload.district_code == null
        ? null
        : Number(payload.district_code);
    body.set_district = true;
  }
  if (Object.prototype.hasOwnProperty.call(payload, "geojson_name")) {
    body.geojson_name = String(payload.geojson_name || "").trim() || undefined;
  }
  if (payload.clear_location) {
    body.clear_location = true;
  } else {
    const lat = payload.lat !== undefined && payload.lat !== "" ? Number(payload.lat) : null;
    const lng = payload.lng !== undefined && payload.lng !== "" ? Number(payload.lng) : null;
    if (Number.isFinite(lat) && Number.isFinite(lng)) {
      body.lat = lat;
      body.lng = lng;
    }
  }
  const gisBoundary = parseOptionalGisBoundary(payload.gis_boundary);
  if (gisBoundary) body.gis_boundary = gisBoundary;
  if (payload.clear_gis_boundary) body.clear_gis_boundary = true;
  if (payload.reason != null && String(payload.reason).trim()) {
    body.reason = String(payload.reason).trim();
  }
  if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
    body.is_active = Boolean(payload.is_active);
  }
  return rootAdminRequest(`/api/root-admin/constituencies/${encodeURIComponent(acNo)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export async function saveConstituency(payload, isEdit = false) {
  const name = String(payload.name || "").trim();
  const districtCode = Number(payload.district_code);
  if (!name) throw new Error("Constituency name is required.");
  if (!districtCode) throw new Error("district_code is required.");

  const lat = payload.lat !== undefined && payload.lat !== "" ? Number(payload.lat) : null;
  const lng = payload.lng !== undefined && payload.lng !== "" ? Number(payload.lng) : null;
  const body = {
    name,
    district_code: districtCode,
    geojson_name: String(payload.geojson_name || "").trim() || undefined,
    lat: Number.isFinite(lat) ? lat : undefined,
    lng: Number.isFinite(lng) ? lng : undefined,
  };
  if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
    body.is_active = payload.is_active !== false;
  }

  if (isEdit) {
    return updateConstituency(payload.ac_no, body);
  }

  const acNo = Number(payload.ac_no);
  if (!Number.isInteger(acNo) || acNo <= 0) throw new Error("ac_no must be a positive integer.");
  return rootAdminRequest("/api/root-admin/constituencies", {
    method: "POST",
    body: JSON.stringify({ ...body, ac_no: acNo }),
  });
}

export async function listVillages(params = {}) {
  const query = geographySearchParams(params);
  return rootAdminRequest(`/api/root-admin/villages?${query}`);
}

export async function getVillage(villageId) {
  return rootAdminRequest(`/api/root-admin/villages/${encodeURIComponent(villageId)}`);
}

export async function getVillageGeometry(villageId, { signal } = {}) {
  return rootAdminRequest(`/api/root-admin/villages/${encodeURIComponent(villageId)}/geometry`, { signal });
}

export async function deleteVillage(villageId) {
  return rootAdminRequest(`/api/root-admin/villages/${encodeURIComponent(villageId)}`, {
    method: "DELETE",
  });
}

export async function bulkDeleteVillages(villageIds) {
  return rootAdminRequest("/api/root-admin/villages/bulk-delete", {
    method: "POST",
    body: { village_ids: villageIds },
  });
}

export async function saveVillage(payload, isEdit = false) {
  const name = String(payload.name || "").trim();
  if (!name) throw new Error("Locality name is required.");
  const localityType = String(payload.locality_type || "unknown").trim() || "unknown";

  if (isEdit) {
    const villageId = Number(payload.village_id);
    if (!villageId) throw new Error("village_id is required for edit.");
    const body = {
      name,
      sentiment: payload.sentiment || undefined,
      locality_type: localityType,
    };
    if (payload.ac_no != null) {
      const acNo = Number(payload.ac_no);
      if (!Number.isInteger(acNo) || acNo <= 0) throw new Error("Select a valid constituency.");
      body.ac_no = acNo;
    }
    if (payload.reason?.trim()) body.reason = payload.reason.trim();
    if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
      body.is_active = Boolean(payload.is_active);
    }
    if (payload.village_code === "" || payload.village_code == null) {
      body.clear_village_code = true;
    } else {
      body.village_code = String(payload.village_code).trim();
    }
    return rootAdminRequest(`/api/root-admin/villages/${encodeURIComponent(villageId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  }

  const acNo = Number(payload.ac_no);
  if (!acNo) throw new Error("ac_no is required.");
  return rootAdminRequest("/api/root-admin/villages", {
    method: "POST",
    body: JSON.stringify({
      name,
      ac_no: acNo,
      village_code: String(payload.village_code || "").trim() || undefined,
      sentiment: payload.sentiment || undefined,
      locality_type: localityType,
      is_active: payload.is_active !== false,
    }),
  });
}

/** @deprecated Prefer listDistricts / listConstituencies / listVillages / listBoundaries */
export async function listGeographyData() {
  // Meta-only page_size=1 requests expose server totals without hydrating large tables.
  const boundariesQuery = geographySearchParams({ page: 1, page_size: 1 });
  const [districts, constituencies, villages, boundaries] = await Promise.all([
    listDistricts({ page: 1, page_size: 1 }),
    listConstituencies({ page: 1, page_size: 1 }),
    listVillages({ page: 1, page_size: 1 }),
    rootAdminRequest(`/api/root-admin/boundaries?${boundariesQuery}`),
  ]);
  return {
    states: districts.states || [],
    districts: districts.items || [],
    acs: constituencies.items || [],
    villages: villages.items || [],
    villageBoundaries: boundaries.items || [],
    totals: {
      districts: Number(districts.total || 0),
      constituencies: Number(constituencies.total || 0),
      villages: Number(villages.total || 0),
      boundaries: Number(boundaries.total || 0),
    },
    boundaryCsvMatches: [],
  };
}
