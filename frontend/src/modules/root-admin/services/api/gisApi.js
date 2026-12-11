import { geographySearchParams, rootAdminRequest } from "./http.js";
import { listConstituencies, listLocalities } from "./geographyApi.js";
import { fetchCatalogPages } from "./pagination.js";

export async function listBoundaries(params = {}) {
  const query = geographySearchParams(params);
  return rootAdminRequest(`/api/root-admin/boundaries?${query}`);
}

export async function getBoundaryById(objectid, { include_geojson = "full" } = {}) {
  const search = new URLSearchParams({ include_geojson });
  const detail = await rootAdminRequest(
    `/api/root-admin/boundaries/${encodeURIComponent(objectid)}?${search.toString()}`
  );
  const acNo = detail?.boundary?.ac_no ?? detail?.ac_no;
  // Companion catalogs for editor dropdowns — page through small AC set; scope
  // same-AC boundaries/villages so we never hydrate the full 15k/36k tables.
  const [boundaries, localities, constituencies] = await Promise.all([
    fetchCatalogPages(listBoundaries, acNo != null ? { ac_no: acNo } : {}, {
      maxItems: 500,
      maxPages: 5,
    }),
    fetchCatalogPages(
      listLocalities,
      { type: "village", ...(acNo != null ? { ac_no: acNo } : {}) },
      { maxItems: 500, maxPages: 5 }
    ),
    fetchCatalogPages(listConstituencies, {}),
  ]);
  const readOnly = detail?.read_only === true || detail?.writable === false;
  return {
    ...detail,
    allBoundaries: boundaries.items || [],
    villages: localities.items || [],
    acs: constituencies.items || [],
    read_only: readOnly,
    writable: !readOnly,
    expected_version_no:
      detail?.expected_version_no ??
      detail?.boundary?.version_no ??
      0,
  };
}

/**
 * Persist boundary geometry / metadata via PATCH (edit) or POST (create).
 * @param {object} payload
 * @param {number} [payload.objectid] — when set, PATCH existing
 * @param {object} payload.geometry — GeoJSON Polygon/MultiPolygon
 * @param {number} payload.expected_version_no — required for PATCH concurrency
 * @param {string} payload.reason — required when overwriting geometry
 */
export async function saveBoundary(payload = {}) {
  const {
    objectid,
    geometry,
    gis_object,
    expected_version_no,
    name,
    alternate_name,
    village_id,
    clear_village_id,
    vil_lgd,
    clear_vil_lgd,
    ac_no,
    district_code,
    source_properties,
    reason,
  } = payload;

  const geom = geometry || gis_object;
  if (!geom) {
    throw new Error("geometry is required to save a boundary.");
  }

  if (objectid != null) {
    if (expected_version_no == null || Number.isNaN(Number(expected_version_no))) {
      throw new Error("expected_version_no is required for concurrent boundary updates.");
    }
    if (!reason || !String(reason).trim()) {
      throw new Error("reason is required when overwriting boundary geometry.");
    }
    const body = {
      expected_version_no: Number(expected_version_no),
      geometry: geom,
      reason: String(reason).trim(),
    };
    if (name != null) body.name = name;
    if (alternate_name != null) body.alternate_name = alternate_name;
    if (village_id != null) body.village_id = Number(village_id);
    if (clear_village_id) body.clear_village_id = true;
    if (vil_lgd != null) body.vil_lgd = Number(vil_lgd);
    if (clear_vil_lgd) body.clear_vil_lgd = true;
    if (source_properties != null) body.source_properties = source_properties;
    return rootAdminRequest(`/api/root-admin/boundaries/${encodeURIComponent(objectid)}`, {
      method: "PATCH",
      body,
    });
  }

  if (!name || !String(name).trim()) {
    throw new Error("name is required to create a boundary.");
  }
  if (ac_no == null) {
    throw new Error("ac_no is required to create a boundary.");
  }
  return rootAdminRequest("/api/root-admin/boundaries", {
    method: "POST",
    body: {
      name: String(name).trim(),
      ac_no: Number(ac_no),
      district_code: district_code != null ? Number(district_code) : undefined,
      village_id: village_id != null ? Number(village_id) : undefined,
      vil_lgd: vil_lgd != null ? Number(vil_lgd) : undefined,
      alternate_name: alternate_name || undefined,
      geometry: geom,
      source_properties: source_properties || undefined,
      reason: reason ? String(reason).trim() : undefined,
    },
  });
}

export async function validateBoundaryGeometry(geometry) {
  return rootAdminRequest("/api/root-admin/boundaries/validate", {
    method: "POST",
    body: { geometry },
  });
}

export async function listBoundaryVersions(objectid, params = {}) {
  const query = geographySearchParams(params);
  return rootAdminRequest(
    `/api/root-admin/boundaries/${encodeURIComponent(objectid)}/versions?${query}`
  );
}

export async function getBoundaryVersion(objectid, versionNo, { include_geojson = true } = {}) {
  const search = new URLSearchParams({
    include_geojson: include_geojson ? "true" : "false",
  });
  return rootAdminRequest(
    `/api/root-admin/boundaries/${encodeURIComponent(objectid)}/versions/${encodeURIComponent(versionNo)}?${search}`
  );
}

export async function rollbackBoundary(objectid, { target_version_no, expected_version_no, reason }) {
  return rootAdminRequest(`/api/root-admin/boundaries/${encodeURIComponent(objectid)}/rollback`, {
    method: "POST",
    body: {
      target_version_no: Number(target_version_no),
      expected_version_no: Number(expected_version_no),
      reason: String(reason || "").trim(),
    },
  });
}

export async function exportBoundaryGeoJson(objectid) {
  return rootAdminRequest(`/api/root-admin/boundaries/${encodeURIComponent(objectid)}/export`);
}

export async function importBoundariesGeoJson({
  geojson,
  reason,
  default_ac_no,
  default_district_code,
  apply = true,
}) {
  return rootAdminRequest("/api/root-admin/boundaries/import", {
    method: "POST",
    body: {
      geojson,
      reason: String(reason || "").trim(),
      default_ac_no: default_ac_no != null ? Number(default_ac_no) : undefined,
      default_district_code:
        default_district_code != null ? Number(default_district_code) : undefined,
      apply: Boolean(apply),
    },
  });
}

export async function snapBoundary(objectid, payload = {}) {
  return rootAdminRequest(`/api/root-admin/boundaries/${encodeURIComponent(objectid)}/snap`, {
    method: "POST",
    body: {
      expected_version_no: Number(payload.expected_version_no),
      reason: String(payload.reason || "").trim(),
      tolerance_deg: payload.tolerance_deg,
      reference_objectid: payload.reference_objectid,
    },
  });
}

export async function splitBoundary(objectid, payload = {}) {
  return rootAdminRequest(`/api/root-admin/boundaries/${encodeURIComponent(objectid)}/split`, {
    method: "POST",
    body: {
      expected_version_no: Number(payload.expected_version_no),
      reason: String(payload.reason || "").trim(),
      blade: payload.blade,
    },
  });
}

export async function mergeBoundaries(payload = {}) {
  return rootAdminRequest("/api/root-admin/boundaries/merge", {
    method: "POST",
    body: {
      target_objectid: Number(payload.target_objectid),
      source_objectid: Number(payload.source_objectid),
      expected_version_no: Number(payload.expected_version_no),
      reason: String(payload.reason || "").trim(),
      retire_source: Boolean(payload.retire_source),
    },
  });
}
