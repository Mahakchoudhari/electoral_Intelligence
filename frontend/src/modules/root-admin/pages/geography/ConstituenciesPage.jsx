import { useEffect, useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listConstituencies, listDistricts, saveConstituency } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

async function fetchConstituenciesPage() {
  const [acs, districts] = await Promise.all([
    listConstituencies({ page: 1, page_size: 100 }),
    listDistricts({ page: 1, page_size: 100 }),
  ]);
  return { acs, districts };
}

export default function ConstituenciesPage() {
  const { data, loading, error, reload } = useRootAdminResource(
    fetchConstituenciesPage,
    "constituencies",
    { subscribeMock: false }
  );
  const { pushToast } = useRootAdminToast();

  const acs = data?.acs?.items ?? EMPTY_ROWS;
  const districts = data?.districts?.items ?? EMPTY_ROWS;

  const enriched = useMemo(
    () =>
      acs.map((a) => ({
        ...a,
        district_name: a.district_name || `District #${a.district_code}`,
        village_count: a.village_count ?? 0,
        ward_count: a.ward_count_available === false ? null : a.ward_count,
      })),
    [acs]
  );

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.district && filters.district !== "ALL" && String(row.district_code) !== filters.district) {
        return false;
      }
      return true;
    },
    []
  );

  const table = useTableState(enriched, {
    initialSortKey: "ac_no",
    initialSortDir: "asc",
    searchFields: ["name", "ac_no", "geojson_name", "district_name"],
    getRowId: (r) => r.ac_no,
    filterPredicate,
  });

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({
    ac_no: "",
    name: "",
    district_code: "",
    geojson_name: "",
    lat: "",
    lng: "",
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!form.district_code && districts[0]?.district_code) {
      setForm((p) => ({ ...p, district_code: String(districts[0].district_code) }));
    }
  }, [districts, form.district_code]);

  const openCreate = () => {
    setIsEdit(false);
    setForm({
      ac_no: "",
      name: "",
      district_code: String(districts[0]?.district_code || ""),
      geojson_name: "",
      lat: "",
      lng: "",
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (row) => {
    setIsEdit(true);
    const coords = row.location?.coordinates || [];
    setForm({
      ac_no: String(row.ac_no),
      name: row.name,
      district_code: String(row.district_code || ""),
      geojson_name: row.geojson_name || "",
      lng: coords[0] ?? "",
      lat: coords[1] ?? "",
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveConstituency(form, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} constituency AC #${form.ac_no}.`);
      setDrawerOpen(false);
      reload();
    } catch (err) {
      setFormError(err?.message || "Failed to save constituency.");
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    {
      key: "ac_no",
      label: "ac_no",
      sortable: true,
      render: (r) => <span className="ra-code">AC {r.ac_no}</span>,
    },
    {
      key: "name",
      label: "Constituency Name",
      sortable: true,
      render: (r) => (
        <div>
          <strong>{r.name}</strong>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            geojson_name: {r.geojson_name || "—"}
          </div>
        </div>
      ),
    },
    {
      key: "district_name",
      label: "District (district_code)",
      sortable: true,
    },
    {
      key: "localities",
      label: "Mapped Localities",
      render: (r) => (
        <span style={{ fontSize: "12px", color: "var(--ra-text-secondary)" }}>
          {r.village_count} villages · {r.ward_count == null ? "—" : r.ward_count} wards
        </span>
      ),
    },
    {
      key: "gis_boundary",
      label: "Boundary",
      render: (r) => (
        <StatusBadge tone={r.has_geometry || r.gis_boundary ? "success" : "warning"}>
          {r.gis_boundary?.type || (r.has_geometry ? "Present" : "None")}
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
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Assembly Constituencies</h1>
          <p>
            Manage <span className="ra-code">ac</span> records linked to <span className="ra-code">districts.district_code</span>.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Add Constituency
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search ac_no, name, geojson_name, or district..."
        onReset={table.resetFilters}
        filters={[
          {
            key: "district",
            label: "Filter by district",
            value: table.filters.district || "ALL",
            onChange: (v) => table.setFilter("district", v),
            options: [
              { value: "ALL", label: "All Districts" },
              ...districts.map((d) => ({ value: String(d.district_code), label: d.name })),
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.ac_no}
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
        title={isEdit ? `Edit AC #${form.ac_no}` : "Create Assembly Constituency"}
        subtitle="Aligned to SQLAlchemy Ac table. Geometry replace is not supported in Phase 1."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ac-no">ac_no (PK)</label>
          <input
            id="ra-ac-no"
            type="number"
            className="ra-input"
            value={form.ac_no}
            disabled={isEdit}
            onChange={(e) => setForm((p) => ({ ...p, ac_no: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ac-name">name</label>
          <input
            id="ra-ac-name"
            className="ra-input"
            value={form.name}
            onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ac-dist">district_code (FK → districts)</label>
          <select
            id="ra-ac-dist"
            className="ra-select"
            value={form.district_code}
            onChange={(e) => setForm((p) => ({ ...p, district_code: e.target.value }))}
            required
          >
            {districts.map((d) => (
              <option key={d.district_code} value={d.district_code}>
                {d.district_code} · {d.name}
              </option>
            ))}
          </select>
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ac-geojson">geojson_name</label>
          <input
            id="ra-ac-geojson"
            className="ra-input"
            value={form.geojson_name}
            onChange={(e) => setForm((p) => ({ ...p, geojson_name: e.target.value }))}
            placeholder="e.g. CHHAPRAULI"
          />
        </div>
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-ac-lat">Centroid Latitude</label>
            <input
              id="ra-ac-lat"
              type="number"
              step="0.0001"
              className="ra-input"
              value={form.lat}
              onChange={(e) => setForm((p) => ({ ...p, lat: e.target.value }))}
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-ac-lng">Centroid Longitude</label>
            <input
              id="ra-ac-lng"
              type="number"
              step="0.0001"
              className="ra-input"
              value={form.lng}
              onChange={(e) => setForm((p) => ({ ...p, lng: e.target.value }))}
            />
          </div>
        </div>
      </FormDrawer>
    </div>
  );
}
