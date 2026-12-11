import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { validateGeoJsonGeometry } from "../../services/geometryValidation.js";
import {
  importBoundariesGeoJson,
  listBoundaries,
  listConstituencies,
  saveBoundary,
} from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];
const SAMPLE_POLYGON = `{
  "type": "Polygon",
  "coordinates": [
    [
      [77.22, 29.02],
      [77.23, 29.02],
      [77.23, 29.03],
      [77.22, 29.03],
      [77.22, 29.02]
    ]
  ]
}`;

async function fetchBoundariesPage() {
  const [boundaries, acs] = await Promise.all([
    listBoundaries({ page: 1, page_size: 100 }),
    listConstituencies({ page: 1, page_size: 100 }),
  ]);
  return { boundaries, acs };
}

function parseGeometryInput(raw) {
  const text = String(raw || "").trim();
  if (!text) {
    throw new Error("Geometry GeoJSON is required.");
  }
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new Error("Geometry must be valid JSON.");
  }
  if (parsed?.type === "Feature") {
    parsed = parsed.geometry;
  } else if (parsed?.type === "FeatureCollection") {
    const first = parsed.features?.[0];
    parsed = first?.geometry || null;
  }
  const check = validateGeoJsonGeometry(parsed);
  if (!check.valid) {
    throw new Error(check.errors?.[0] || "Invalid Polygon/MultiPolygon geometry.");
  }
  return parsed;
}

export default function BoundariesPage() {
  const navigate = useNavigate();
  const { data, loading, error, reload } = useRootAdminResource(
    fetchBoundariesPage,
    "boundaries"
  );
  const { pushToast } = useRootAdminToast();

  const boundaries = data?.boundaries?.items ?? EMPTY_ROWS;
  const acs = data?.acs?.items ?? EMPTY_ROWS;

  const enriched = useMemo(
    () =>
      boundaries.map((b) => ({
        ...b,
        village_name: b.village_name || (b.village_id ? `Village #${b.village_id}` : null),
        ac_name: b.ac_name || (b.ac_no ? `AC ${b.ac_no}` : "Unassigned"),
        geom_type: b.geom_type || "Unknown",
        vertex_count: b.vertex_count ?? "—",
        area_sq_km:
          b.area_sq_km != null && Number.isFinite(Number(b.area_sq_km))
            ? Number(b.area_sq_km).toFixed(3)
            : "—",
        is_valid: b.is_valid,
      })),
    [boundaries]
  );

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.ac_no && filters.ac_no !== "ALL" && String(row.ac_no) !== filters.ac_no) {
        return false;
      }
      if (filters.link === "UNLINKED" && row.village_id) return false;
      if (filters.link === "LINKED" && !row.village_id) return false;
      return true;
    },
    []
  );

  const table = useTableState(enriched, {
    initialSortKey: "objectid",
    initialSortDir: "asc",
    searchFields: ["name", "alternate_name", "objectid", "v_lgd", "village_name", "ac_name"],
    getRowId: (r) => r.objectid,
    filterPredicate,
  });

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [form, setForm] = useState({
    name: "",
    ac_no: "",
    district_code: "",
    village_id: "",
    vil_lgd: "",
    alternate_name: "",
    reason: "",
    geometry: SAMPLE_POLYGON,
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [importBusy, setImportBusy] = useState(false);

  const openCreate = () => {
    setForm({
      name: "",
      ac_no: acs[0] ? String(acs[0].ac_no) : "",
      district_code: "",
      village_id: "",
      vil_lgd: "",
      alternate_name: "",
      reason: "Create boundary parcel from Root Admin list",
      geometry: SAMPLE_POLYGON,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleCreate = async (event) => {
    event?.preventDefault?.();
    setFormError("");
    setSaving(true);
    try {
      const geometry = parseGeometryInput(form.geometry);
      if (!form.name.trim()) {
        throw new Error("name is required.");
      }
      if (!form.ac_no) {
        throw new Error("ac_no is required.");
      }
      const result = await saveBoundary({
        name: form.name.trim(),
        ac_no: Number(form.ac_no),
        district_code: form.district_code ? Number(form.district_code) : undefined,
        village_id: form.village_id ? Number(form.village_id) : undefined,
        vil_lgd: form.vil_lgd ? Number(form.vil_lgd) : undefined,
        alternate_name: form.alternate_name.trim() || undefined,
        reason: form.reason.trim() || undefined,
        geometry,
      });
      const created = result?.boundary || result;
      const objectid = created?.objectid;
      pushToast(`Created boundary #${objectid ?? "?"} · ${created?.name || form.name}`);
      setDrawerOpen(false);
      await reload();
      if (objectid != null) {
        navigate(`/root-admin/geography/boundaries/${objectid}/edit`);
      }
    } catch (err) {
      setFormError(err?.message || "Failed to create boundary.");
    } finally {
      setSaving(false);
    }
  };

  const handleImportFile = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setImportBusy(true);
    try {
      const text = await file.text();
      let parsed;
      try {
        parsed = JSON.parse(text);
      } catch {
        throw new Error("Import file must be valid GeoJSON JSON.");
      }
      const result = await importBoundariesGeoJson({
        geojson: parsed,
        reason: `Bulk GeoJSON import from ${file.name}`,
        apply: true,
      });
      const created = result?.created_count ?? result?.created?.length ?? 0;
      const skipped = result?.skipped_count ?? result?.skipped?.length ?? 0;
      pushToast(`Import complete: ${created} created, ${skipped} skipped.`);
      await reload();
    } catch (err) {
      pushToast(err?.message || "GeoJSON import failed.", { type: "error" });
    } finally {
      setImportBusy(false);
    }
  };

  const columns = [
    { key: "objectid", label: "objectid", sortable: true, render: (r) => <span className="ra-code">#{r.objectid}</span> },
    {
      key: "name",
      label: "Boundary Parcel",
      sortable: true,
      render: (r) => (
        <div>
          <strong>{r.name}</strong>
          {r.alternate_name && (
            <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>alt: {r.alternate_name}</div>
          )}
        </div>
      ),
    },
    { key: "ac_name", label: "AC", sortable: true },
    {
      key: "village_name",
      label: "Linked Village (village_id)",
      render: (r) =>
        r.village_name ? (
          <StatusBadge tone="success">{r.village_name}</StatusBadge>
        ) : (
          <StatusBadge tone="danger">Unlinked (NULL)</StatusBadge>
        ),
    },
    {
      key: "geom_type",
      label: "Geometry",
      render: (r) => (
        <div>
          <StatusBadge tone="info">{r.geom_type}</StatusBadge>
          <span style={{ marginLeft: "6px", fontSize: "11px", color: "var(--ra-text-muted)" }}>
            {r.vertex_count} pts · {r.area_sq_km} km²
          </span>
        </div>
      ),
    },
    {
      key: "is_valid",
      label: "SRID 4326 Check",
      render: (r) => (
        <StatusBadge tone={r.is_valid ? "success" : r.is_valid === false ? "danger" : "warning"}>
          {r.is_valid ? "Valid" : r.is_valid === false ? "Invalid" : "Unknown"}
        </StatusBadge>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <Link to={`/root-admin/geography/boundaries/${r.objectid}/edit`} className="ra-btn ra-btn-sm ra-btn-primary">
          Open GIS Editor
        </Link>
      ),
    },
  ];

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>GIS Boundaries</h1>
          <p>
            Live <span className="ra-code">village_boundaries</span> parcels (SRID 4326). Create parcels here,
            then open the editor for draw, vertex edit, snap/split/merge, version history, and rollback.
          </p>
        </div>
        <div className="ra-page-actions">
          <label className="ra-btn" style={{ cursor: importBusy ? "wait" : "pointer" }}>
            {importBusy ? "Importing…" : "Import GeoJSON"}
            <input
              type="file"
              accept=".json,.geojson,application/geo+json,application/json"
              hidden
              disabled={importBusy}
              onChange={handleImportFile}
            />
          </label>
          <button
            type="button"
            className="ra-btn"
            disabled={!boundaries.length}
            title="Open a boundary editor and use Export GeoJSON for a full Feature download."
            onClick={() =>
              pushToast("Open a boundary in the editor to export its GeoJSON Feature.", {
                type: "info",
              })
            }
          >
            Export GeoJSON
          </button>
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            New Boundary Parcel
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search boundary name, objectid, v_lgd, or village..."
        onReset={table.resetFilters}
        filters={[
          {
            key: "ac_no",
            label: "Filter by AC",
            value: table.filters.ac_no || "ALL",
            onChange: (v) => table.setFilter("ac_no", v),
            options: [
              { value: "ALL", label: "All Constituencies" },
              ...acs.map((a) => ({ value: String(a.ac_no), label: `AC ${a.ac_no} · ${a.name}` })),
            ],
          },
          {
            key: "link",
            label: "Filter by village link",
            value: table.filters.link || "ALL",
            onChange: (v) => table.setFilter("link", v),
            options: [
              { value: "ALL", label: "All Link States" },
              { value: "LINKED", label: "Linked to Village" },
              { value: "UNLINKED", label: "Unlinked (Missing FK)" },
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.objectid}
        loading={loading && !data}
        error={error}
        onRetry={reload}
        sortKey={table.sortKey}
        sortDir={table.sortDir}
        onSort={table.toggleSort}
        page={table.page}
        totalPages={table.totalPages}
        pageSize={table.pageSize}
        totalItems={table.sortedRows.length}
        onPageChange={table.setPage}
        onPageSizeChange={table.setPageSize}
      />

      <FormDrawer
        open={drawerOpen}
        title="Create Boundary Parcel"
        subtitle="name + ac_no + valid Polygon/MultiPolygon geometry required. Server PostGIS validation applies."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleCreate}
        submitting={saving}
        error={formError}
        size="lg"
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-bnd-name">name</label>
          <input
            id="ra-bnd-name"
            className="ra-input"
            value={form.name}
            onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-bnd-ac">ac_no</label>
          <select
            id="ra-bnd-ac"
            className="ra-select"
            value={form.ac_no}
            onChange={(e) => setForm((p) => ({ ...p, ac_no: e.target.value }))}
            required
          >
            <option value="">Select constituency</option>
            {acs.map((a) => (
              <option key={a.ac_no} value={a.ac_no}>
                AC {a.ac_no} · {a.name}
              </option>
            ))}
          </select>
        </div>
        <div className="ra-grid-2" style={{ gap: "10px" }}>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-bnd-district">district_code (optional)</label>
            <input
              id="ra-bnd-district"
              type="number"
              className="ra-input"
              value={form.district_code}
              onChange={(e) => setForm((p) => ({ ...p, district_code: e.target.value }))}
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-bnd-village">village_id (optional)</label>
            <input
              id="ra-bnd-village"
              type="number"
              className="ra-input"
              value={form.village_id}
              onChange={(e) => setForm((p) => ({ ...p, village_id: e.target.value }))}
            />
          </div>
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-bnd-alt">alternate_name</label>
          <input
            id="ra-bnd-alt"
            className="ra-input"
            value={form.alternate_name}
            onChange={(e) => setForm((p) => ({ ...p, alternate_name: e.target.value }))}
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-bnd-reason">reason</label>
          <input
            id="ra-bnd-reason"
            className="ra-input"
            value={form.reason}
            onChange={(e) => setForm((p) => ({ ...p, reason: e.target.value }))}
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-bnd-geom">
            geometry (GeoJSON Polygon or MultiPolygon)
          </label>
          <textarea
            id="ra-bnd-geom"
            className="ra-input"
            rows={12}
            value={form.geometry}
            onChange={(e) => setForm((p) => ({ ...p, geometry: e.target.value }))}
            required
            spellCheck={false}
            style={{ fontFamily: "ui-monospace, monospace", fontSize: "12px" }}
          />
          <p style={{ margin: "6px 0 0", fontSize: "12px", color: "var(--ra-text-muted)" }}>
            Feature / FeatureCollection wrappers are accepted; the first geometry is used. Invalid rings are rejected by PostGIS.
          </p>
        </div>
      </FormDrawer>
    </div>
  );
}
