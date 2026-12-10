import { geographySearchParams, rootAdminRequest } from "./http.js";

export async function listDistricts(params = {}) {
  const query = geographySearchParams(params);
  return rootAdminRequest(`/api/root-admin/districts?${query}`);
}

export async function getDistrict(districtCode) {
  return rootAdminRequest(`/api/root-admin/districts/${encodeURIComponent(districtCode)}`);
}

export async function updateDistrict(districtCode, payload) {
  const body = {
    name: payload.name,
    state_code: payload.state_code != null && payload.state_code !== "" ? String(payload.state_code) : undefined,
    state_name: payload.state_name || undefined,
  };
  if (payload.district_lgd === "" || payload.district_lgd == null) {
    body.clear_district_lgd = true;
  } else {
    body.district_lgd = Number(payload.district_lgd);
  }
  return rootAdminRequest(`/api/root-admin/districts/${encodeURIComponent(districtCode)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export async function saveDistrict(payload, isEdit = false) {
  if (!isEdit) {
    throw new Error(
      "District create is disabled: gis_boundary is NOT NULL and empty polygons are forbidden."
    );
  }
  return updateDistrict(payload.district_code, payload);
}

export async function listConstituencies(params = {}) {
  const query = geographySearchParams(params);
  return rootAdminRequest(`/api/root-admin/constituencies?${query}`);
}

export async function getConstituency(acNo) {
  return rootAdminRequest(`/api/root-admin/constituencies/${encodeURIComponent(acNo)}`);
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
    return rootAdminRequest(`/api/root-admin/constituencies/${encodeURIComponent(payload.ac_no)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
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

export async function saveUrbanWard() {
  throw new Error("Urban wards are unavailable: urban_wards table not in active schema.");
}

/** @deprecated Prefer listDistricts / listConstituencies / listLocalities / listBoundaries */
export async function listGeographyData() {
  const boundariesQuery = geographySearchParams({ page_size: 100 });
  const [districts, constituencies, localities, boundaries] = await Promise.all([
    listDistricts({ page_size: 100 }),
    listConstituencies({ page_size: 100 }),
    listLocalities({ type: "village", page_size: 100 }),
    rootAdminRequest(`/api/root-admin/boundaries?${boundariesQuery}`),
  ]);
  return {
    states: districts.states || [],
    districts: districts.items || [],
    acs: constituencies.items || [],
    villages: localities.items || [],
    urbanWards: [],
    urbanWardsAvailable: false,
    villageBoundaries: boundaries.items || [],
    boundaryCsvMatches: [],
  };
}
