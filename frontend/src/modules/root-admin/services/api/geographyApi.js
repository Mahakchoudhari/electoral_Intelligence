import { geographySearchParams, rootAdminRequest } from "./http.js";

export async function listDistricts(params = {}) {
  const query = geographySearchParams(params);
  return rootAdminRequest(`/api/root-admin/districts?${query}`);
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

export async function listLocalities(params = {}) {
  const query = geographySearchParams({ ...params, type: params.type || "village" });
  return rootAdminRequest(`/api/root-admin/localities?${query}`);
}

export async function getLocality(villageId) {
  return rootAdminRequest(`/api/root-admin/localities/${encodeURIComponent(villageId)}`);
}

export async function saveVillage(payload, isEdit = false) {
  const name = String(payload.name || "").trim();
  if (!name) throw new Error("Village name is required.");

  if (isEdit) {
    const villageId = Number(payload.village_id);
    if (!villageId) throw new Error("village_id is required for edit.");
    const body = {
      name,
      sentiment: payload.sentiment || undefined,
    };
    if (payload.village_code === "" || payload.village_code == null) {
      body.clear_village_code = true;
    } else {
      body.village_code = String(payload.village_code).trim();
    }
    return rootAdminRequest(`/api/root-admin/localities/${encodeURIComponent(villageId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  }

  const acNo = Number(payload.ac_no);
  if (!acNo) throw new Error("ac_no is required.");
  return rootAdminRequest("/api/root-admin/localities", {
    method: "POST",
    body: JSON.stringify({
      name,
      ac_no: acNo,
      village_code: String(payload.village_code || "").trim() || undefined,
      sentiment: payload.sentiment || undefined,
    }),
  });
}

export async function listUrbanWards(params = {}) {
  const search = new URLSearchParams(geographySearchParams(params));
  if (params.include_inactive) search.set("include_inactive", "true");
  return rootAdminRequest(`/api/root-admin/urban-wards?${search.toString()}`);
}

export async function getUrbanWard(wardId) {
  return rootAdminRequest(`/api/root-admin/urban-wards/${encodeURIComponent(wardId)}`);
}

export async function saveUrbanWard(payload, isEdit = false) {
  const wardName = String(payload.ward_name || payload.name || "").trim();
  if (!wardName) throw new Error("ward_name is required.");

  let gisBoundary = payload.gis_boundary;
  if (typeof gisBoundary === "string") {
    const raw = gisBoundary.trim();
    if (raw) {
      try {
        gisBoundary = JSON.parse(raw);
      } catch {
        throw new Error("gis_boundary must be valid GeoJSON JSON.");
      }
    } else {
      gisBoundary = undefined;
    }
  }

  if (isEdit) {
    const wardId = Number(payload.ward_id);
    if (!wardId) throw new Error("ward_id is required for edit.");
    const body = {
      ward_name: wardName,
      is_active: payload.is_active,
    };
    if (payload.ward_code === "" || payload.ward_code == null) {
      body.clear_ward_code = true;
    } else if (payload.ward_code != null) {
      body.ward_code = String(payload.ward_code).trim();
    }
    if (payload.ward_name_hi === "" || payload.ward_name_hi == null) {
      body.clear_ward_name_hi = true;
    } else if (payload.ward_name_hi != null) {
      body.ward_name_hi = String(payload.ward_name_hi).trim();
    }
    if (payload.ac_no === "" || payload.ac_no == null) {
      body.clear_ac_no = true;
    } else {
      body.ac_no = Number(payload.ac_no);
      body.set_ac_no = true;
    }
    if (gisBoundary) body.gis_boundary = gisBoundary;
    if (payload.clear_gis_boundary) body.clear_gis_boundary = true;

    return rootAdminRequest(`/api/root-admin/urban-wards/${encodeURIComponent(wardId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  }

  const districtCode = Number(payload.district_code);
  if (!districtCode) throw new Error("district_code is required.");
  const body = {
    district_code: districtCode,
    ward_name: wardName,
    ward_code: String(payload.ward_code || "").trim() || undefined,
    ward_name_hi: String(payload.ward_name_hi || "").trim() || undefined,
    is_active: payload.is_active !== false,
  };
  if (payload.ac_no !== "" && payload.ac_no != null) {
    body.ac_no = Number(payload.ac_no);
  }
  if (gisBoundary) body.gis_boundary = gisBoundary;

  return rootAdminRequest("/api/root-admin/urban-wards", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** @deprecated Prefer listDistricts / listConstituencies / listLocalities / listBoundaries */
export async function listGeographyData() {
  // Meta-only page_size=1 requests expose server totals without hydrating large tables.
  const boundariesQuery = geographySearchParams({ page: 1, page_size: 1 });
  const [districts, constituencies, localities, wards, boundaries] = await Promise.all([
    listDistricts({ page: 1, page_size: 1 }),
    listConstituencies({ page: 1, page_size: 1 }),
    listLocalities({ type: "village", page: 1, page_size: 1 }),
    listLocalities({ type: "ward", page: 1, page_size: 1 }),
    rootAdminRequest(`/api/root-admin/boundaries?${boundariesQuery}`),
  ]);
  return {
    states: districts.states || [],
    districts: districts.items || [],
    acs: constituencies.items || [],
    villages: localities.items || [],
    urbanWards: wards.items || [],
    urbanWardsAvailable: wards.available !== false,
    villageBoundaries: boundaries.items || [],
    totals: {
      districts: Number(districts.total || 0),
      constituencies: Number(constituencies.total || 0),
      villages: Number(localities.total || 0),
      urbanWards: Number(wards.total || 0),
      boundaries: Number(boundaries.total || 0),
    },
    boundaryCsvMatches: [],
  };
}
