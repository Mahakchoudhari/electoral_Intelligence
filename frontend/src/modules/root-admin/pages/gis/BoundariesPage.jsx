import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportJsonFile } from "../../hooks/exportUtils.js";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import {
  approximateAreaSqKm,
  countGeometryVertices,
  validateGeoJsonGeometry,
} from "../../services/geometryValidation.js";
import { listGeographyData, saveBoundary } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function BoundariesPage() {
  const navigate = useNavigate();
  const { data, loading, error, reload } = useRootAdminResource(listGeographyData);
  const { pushToast } = useRootAdminToast();

  const boundaries = data?.villageBoundaries ?? EMPTY_ROWS;
  const villages = data?.villages ?? EMPTY_ROWS;
  const acs = data?.acs ?? EMPTY_ROWS;

  const enriched = useMemo(() => {
    const villageMap = new Map(villages.map((v) => [v.village_id, v.name]));
    const acMap = new Map(acs.map((a) => [a.ac_no, a.name]));
    return boundaries.map((b) => {
      const validation = validateGeoJsonGeometry(b.gis_object);
      return {
        ...b,
        village_name: b.village_id ? villageMap.get(b.village_id) || `Village #${b.village_id}` : null,
        ac_name: b.ac_no ? acMap.get(b.ac_no) || `AC ${b.ac_no}` : "Unassigned",
        geom_type: b.gis_object?.type || "None",
        vertex_count: countGeometryVertices(b.gis_object),
        area_sq_km: approximateAreaSqKm(b.gis_object),
        is_valid: validation.valid,
      };
    });
  }, [boundaries, villages, acs]);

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
  const [form, setForm] = useState({ name: "", alternate_name: "", ac_no: "", village_id: "", v_lgd: "" });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  const handleCreateBoundary = async () => {
    setFormError("");
    if (!form.name.trim()) {
      setFormError("Boundary name is required.");
      return;
    }
    setSaving(true);
    try {
      const created = await saveBoundary(
        {
          ...form,
          gis_object: {
            type: "Polygon",
            coordinates: [
              [
                [77.20, 29.00],
                [77.23, 29.00],
                [77.23, 29.03],
                [77.20, 29.03],
                [77.20, 29.00],
              ],
            ],
          },
        },
        false
      );
      setDrawerOpen(false);
      pushToast(`Created boundary #${created.objectid}. Opening GIS Editor...`);
      navigate(`/root-admin/geography/boundaries/${created.objectid}/edit`);
    } catch (err) {
      setFormError(err?.message || "Failed to create boundary.");
    } finally {
      setSaving(false);
    }
  };

  const handleExportGeoJson = () => {
    const fc = {
      type: "FeatureCollection",
      features: table.filteredRows.map((b) => ({
        type: "Feature",
        id: b.objectid,
        properties: {
          objectid: b.objectid,
          name: b.name,
          ac_no: b.ac_no,
          village_id: b.village_id,
          v_lgd: b.v_lgd,
        },
        geometry: b.gis_object,
      })),
    };
    exportJsonFile(fc, "demo_village_boundaries.geojson");
    pushToast(`Exported ${fc.features.length} boundary features as GeoJSON.`);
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
        <StatusBadge tone={r.is_valid ? "success" : "danger"}>
          {r.is_valid ? "Valid" : "Invalid"}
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
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>GIS Boundaries</h1>
          <p>
            Inspect and edit spatial geometries stored in <span className="ra-code">village_boundaries</span> (SRID 4326 Polygon / MultiPolygon).
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" disabled={loading || Boolean(error)} className="ra-btn" onClick={handleExportGeoJson}>
            Export GeoJSON
          </button>
          <button
            type="button"
            className="ra-btn ra-btn-primary"
            onClick={() => {
              setForm({
                name: "",
                alternate_name: "",
                ac_no: String(acs[0]?.ac_no || ""),
                village_id: "",
                v_lgd: "",
              });
              setFormError("");
              setDrawerOpen(true);
            }}
          >
            <IconPlus size={15} />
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
        title="Create Synthetic Boundary Parcel"
        subtitle="Creates a baseline polygon and opens the interactive Leaflet GIS Editor."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleCreateBoundary}
        submitLabel="Create & Open Editor"
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-b-name">name</label>
          <input
            id="ra-b-name"
            className="ra-input"
            value={form.name}
            onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
            placeholder="e.g. New Parcel Demo"
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-b-alt">alternate_name</label>
          <input
            id="ra-b-alt"
            className="ra-input"
            value={form.alternate_name}
            onChange={(e) => setForm((p) => ({ ...p, alternate_name: e.target.value }))}
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-b-ac">ac_no (FK → ac)</label>
          <select
            id="ra-b-ac"
            className="ra-select"
            value={form.ac_no}
            onChange={(e) => setForm((p) => ({ ...p, ac_no: e.target.value }))}
          >
            <option value="">— Unassigned —</option>
            {acs.map((a) => (
              <option key={a.ac_no} value={a.ac_no}>
                AC {a.ac_no} · {a.name}
              </option>
            ))}
          </select>
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-b-village">village_id (FK → villages)</label>
          <select
            id="ra-b-village"
            className="ra-select"
            value={form.village_id}
            onChange={(e) => setForm((p) => ({ ...p, village_id: e.target.value }))}
          >
            <option value="">— Unlinked (NULL) —</option>
            {villages.map((v) => (
              <option key={v.village_id} value={v.village_id}>
                #{v.village_id} · {v.name} (AC {v.ac_no})
              </option>
            ))}
          </select>
        </div>
      </FormDrawer>
    </div>
  );
}
