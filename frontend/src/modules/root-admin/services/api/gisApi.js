import { geographySearchParams, rootAdminRequest } from "./http.js";
import { listConstituencies, listLocalities } from "./geographyApi.js";

export async function listBoundaries(params = {}) {
  const query = geographySearchParams(params);
  return rootAdminRequest(`/api/root-admin/boundaries?${query}`);
}

export async function getBoundaryById(objectid, { include_geojson = "full" } = {}) {
  const search = new URLSearchParams({ include_geojson });
  const detail = await rootAdminRequest(
    `/api/root-admin/boundaries/${encodeURIComponent(objectid)}?${search.toString()}`
  );
  const [boundaries, localities, constituencies] = await Promise.all([
    listBoundaries({ page_size: 100 }),
    listLocalities({ type: "village", page_size: 100 }),
    listConstituencies({ page_size: 100 }),
  ]);
  return {
    ...detail,
    allBoundaries: boundaries.items || [],
    villages: localities.items || [],
    acs: constituencies.items || [],
    read_only: true,
  };
}

export async function saveBoundary() {
  throw new Error("GIS boundary create/update is disabled in Phase 1 (read-only).");
}
