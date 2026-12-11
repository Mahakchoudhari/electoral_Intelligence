import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { createDistrict, listDistricts, updateDistrict } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];
const SAMPLE_MULTIPOLYGON = `{
  "type": "MultiPolygon",
  "coordinates": [
    [
      [
        [77.0, 28.0],
        [77.1, 28.0],
        [77.1, 28.1],
        [77.0, 28.1],
        [77.0, 28.0]
      ]
    ]
  ]
}`;

async function fetchDistrictsPage() {
  return listDistricts({ page: 1, page_size: 100 });
}

export default function DistrictsPage() {
  const { data, loading, error, reload } = useRootAdminResource(
    fetchDistrictsPage,
    "districts"
  );
  const { pushToast } = useRootAdminToast();

  const districts = data?.items ?? EMPTY_ROWS;
  const states = data?.states ?? EMPTY_ROWS;

  const enriched = useMemo(
    () =>
      districts.map((d) => ({
        ...d,
        state_name: d.state_name || `State #${d.state_code}`,
        has_geometry: Boolean(d.has_geometry),
      })),
    [districts]
  );

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.state && filters.state !== "ALL" && String(row.state_code) !== filters.state) {
        return false;
      }
      return true;
    },
    []
  );

  const table = useTableState(enriched, {
    initialSortKey: "district_code",
    initialSortDir: "asc",
    searchFields: ["name", "district_code", "district_lgd", "state_name"],
    getRowId: (r) => r.district_code,
    filterPredicate,
  });

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isCreate, setIsCreate] = useState(false);
  const [form, setForm] = useState({
    district_code: "",
    district_lgd: "",
    name: "",
    state_code: "9",
    gis_boundary: "",
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  const openCreate = () => {
    setIsCreate(true);
    setForm({
      district_code: "",
      district_lgd: "",
      name: "",
      state_code: String(states[0]?.state_code || "9"),
      gis_boundary: SAMPLE_MULTIPOLYGON,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (row) => {
    setIsCreate(false);
    setForm({
      district_code: String(row.district_code),
      district_lgd: row.district_lgd ? String(row.district_lgd) : "",
      name: row.name,
      state_code: String(row.state_code || 9),
      gis_boundary: "",
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      if (isCreate) {
        await createDistrict(form);
        pushToast(`Created district "${form.name}".`);
      } else {
        await updateDistrict(form.district_code, form);
        pushToast(`Updated district "${form.name}".`);
      }
      setDrawerOpen(false);
      reload();
    } catch (err) {
      setFormError(err?.message || "Failed to save district.");
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    {
      key: "district_code",
      label: "district_code",
      sortable: true,
      render: (r) => <span className="ra-code">{r.district_code}</span>,
    },
    {
      key: "name",
      label: "District Name",
      sortable: true,
      render: (r) => <strong>{r.name}</strong>,
    },
    {
      key: "district_lgd",
      label: "district_lgd",
      sortable: true,
      render: (r) => (r.district_lgd ? <span className="ra-code">{r.district_lgd}</span> : "—"),
    },
    {
      key: "state_name",
      label: "State (state_code)",
      sortable: true,
    },
    {
      key: "ac_count",
      label: "ACs",
      sortable: true,
      render: (r) => (
        <Link to="/root-admin/geography/constituencies" className="ra-badge ra-badge-info" style={{ textDecoration: "none" }}>
          {r.ac_count} constituencies
        </Link>
      ),
    },
    {
      key: "has_geometry",
      label: "gis_boundary",
      render: (r) => (
        <StatusBadge tone={r.has_geometry ? "success" : "warning"}>
          {r.has_geometry ? "Present" : "Missing"}
        </StatusBadge>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEdit(r)}>
          Edit
        </button>
      ),
    },
  ];

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Districts</h1>
          <p>
            Manage administrative districts mapped to <span className="ra-code">districts</span>. Create requires a
            valid MultiPolygon <span className="ra-code">gis_boundary</span> (GeoJSON paste). Village boundary parcels
            use the GIS Boundaries studio for interactive editing.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Add District
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search district name, district_code, or LGD..."
        onReset={table.resetFilters}
        filters={[
          {
            key: "state",
            label: "Filter by state",
            value: table.filters.state || "ALL",
            onChange: (v) => table.setFilter("state", v),
            options: [
              { value: "ALL", label: "All States" },
              ...states.map((s) => ({ value: String(s.state_code), label: s.state_name })),
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.district_code}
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
        title={isCreate ? "Create District" : `Edit District #${form.district_code}`}
        subtitle={
          isCreate
            ? "district_code + name + MultiPolygon gis_boundary are required. Empty polygons are rejected."
            : "Safe fields only: name, district_lgd, state_code, state_name."
        }
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
        size={isCreate ? "lg" : "md"}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-dist-code">district_code (PK)</label>
          <input
            id="ra-dist-code"
            type="number"
            className="ra-input"
            value={form.district_code}
            disabled={!isCreate}
            onChange={(e) => setForm((p) => ({ ...p, district_code: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-dist-name">name</label>
          <input
            id="ra-dist-name"
            className="ra-input"
            value={form.name}
            onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-dist-lgd">district_lgd (Unique)</label>
          <input
            id="ra-dist-lgd"
            type="number"
            className="ra-input"
            value={form.district_lgd}
            onChange={(e) => setForm((p) => ({ ...p, district_lgd: e.target.value }))}
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-dist-state">state_code</label>
          <select
            id="ra-dist-state"
            className="ra-select"
            value={form.state_code}
            onChange={(e) => setForm((p) => ({ ...p, state_code: e.target.value }))}
          >
            {states.length === 0 ? (
              <option value={form.state_code}>{form.state_code}</option>
            ) : (
              states.map((s) => (
                <option key={s.state_code} value={s.state_code}>
                  {s.state_code} · {s.state_name}
                </option>
              ))
            )}
          </select>
        </div>
        {isCreate && (
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-dist-geom">
              gis_boundary (GeoJSON MultiPolygon)
            </label>
            <textarea
              id="ra-dist-geom"
              className="ra-input"
              rows={12}
              value={form.gis_boundary}
              onChange={(e) => setForm((p) => ({ ...p, gis_boundary: e.target.value }))}
              required
              spellCheck={false}
              style={{ fontFamily: "ui-monospace, monospace", fontSize: "12px" }}
            />
            <p style={{ margin: "6px 0 0", fontSize: "12px", color: "var(--ra-text-muted)" }}>
              Paste a GeoJSON MultiPolygon or Polygon. Server validates via PostGIS; empty / invalid geometry → 422.
            </p>
          </div>
        )}
      </FormDrawer>
    </div>
  );
}
