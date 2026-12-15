import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import {
  CatalogActiveField,
  CatalogActiveStatus,
  CATALOG_ACTIVE_FILTER_OPTIONS,
} from "../../components/CatalogActiveStatus.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { useServerPagination } from "../../hooks/useServerPagination.js";
import { fetchCatalogPages } from "../../services/api/pagination.js";
import { listConstituencies, listDistricts, saveConstituency } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function ConstituenciesPage() {
  const { pushToast } = useRootAdminToast();

  const [districts, setDistricts] = useState(EMPTY_ROWS);
  const [search, setSearch] = useState("");
  const [districtFilter, setDistrictFilter] = useState("ALL");
  const [activeFilter, setActiveFilter] = useState("ALL");

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({
    ac_no: "",
    name: "",
    district_code: "",
    geojson_name: "",
    lat: "",
    lng: "",
    is_active: true,
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    fetchCatalogPages(listDistricts, {})
      .then((data) => {
        if (active) setDistricts(data.items || []);
      })
      .catch(() => {
        if (active) setDistricts([]);
      });
    return () => {
      active = false;
    };
  }, []);

  const filterKey = `${search}|${districtFilter}|${activeFilter}`;
  const {
    rows,
    total,
    page,
    setPage,
    pageSize,
    setPageSize,
    totalPages,
    loading,
    error,
    reload,
  } = useServerPagination({
    filterKey,
    fetcher: ({ page: p, page_size }) =>
      listConstituencies({
        q: search || undefined,
        district_code: districtFilter !== "ALL" ? districtFilter : undefined,
        is_active: activeFilter !== "ALL" ? activeFilter : undefined,
        page: p,
        page_size,
      }),
    mapItems: (items) =>
      items.map((a) => ({
        ...a,
        district_name: a.district_name || `District #${a.district_code}`,
        village_count: a.village_count ?? 0,
      })),
  });

  const resetFilters = () => {
    setSearch("");
    setDistrictFilter("ALL");
    setActiveFilter("ALL");
  };

  const openCreate = () => {
    setIsEdit(false);
    setForm({
      ac_no: "",
      name: "",
      district_code: String(districts[0]?.district_code || ""),
      geojson_name: "",
      lat: "",
      lng: "",
      is_active: true,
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
      is_active: row.is_active !== false,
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
      sortable: false,
      render: (row) => (
        <span className="ra-code">
          AC {row.ac_no}
        </span>
      ),
    },
    {
      key: "name",
      label: "Constituency Name",
      sortable: false,
      render: (row) => (
        <div>
          <strong>{row.name}</strong>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            geojson_name: {row.geojson_name || "—"}
          </div>
        </div>
      ),
    },
    { key: "district_name", label: "District (district_code)", sortable: false },
    {
      key: "villages",
      label: "Localities",
      render: (row) => (
        <span style={{ fontSize: "12px", color: "var(--ra-text-secondary)" }}>
          {row.village_count} localities
        </span>
      ),
    },
    {
      key: "gis_boundary",
      label: "Boundary",
      render: (row) => (
        <StatusBadge tone={row.has_geometry || row.gis_boundary ? "success" : "warning"}>
          {row.gis_boundary?.type || (row.has_geometry ? "Present" : "None")}
        </StatusBadge>
      ),
    },
    {
      key: "is_active",
      label: "Status",
      render: (row) => <CatalogActiveStatus isActive={row.is_active} />,
    },
    {
      key: "actions",
      label: "Actions",
      render: (row) => (
        <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
          <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEdit(row)}>
            Edit
          </button>
          <Link
            to={`/root-admin/geography/constituencies/${encodeURIComponent(row.ac_no)}/boundary`}
            className="ra-btn ra-btn-sm"
          >
            Edit boundary
          </Link>
        </div>
      ),
    },
  ];

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Assembly Constituencies</h1>
          <p>
            Manage <span className="ra-code">ac</span> records linked to{" "}
            <span className="ra-code">districts.district_code</span>. Use{" "}
            <strong>Edit boundary</strong> to set or replace the AC MultiPolygon.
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
        search={search}
        onSearchChange={setSearch}
        searchPlaceholder="Search ac_no, name, geojson_name, or district..."
        onReset={resetFilters}
        filters={[
          {
            key: "district",
            label: "Filter by district",
            value: districtFilter,
            onChange: setDistrictFilter,
            options: [
              { value: "ALL", label: "All Districts" },
              ...districts.map((d) => ({
                value: String(d.district_code),
                label: d.name,
              })),
            ],
          },
          {
            key: "is_active",
            label: "Catalog status",
            value: activeFilter,
            onChange: setActiveFilter,
            options: CATALOG_ACTIVE_FILTER_OPTIONS,
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={rows}
        getRowId={(row) => row.ac_no}
        loading={loading}
        error={error}
        onRetry={reload}
        page={page}
        totalPages={totalPages}
        pageSize={pageSize}
        totalItems={total}
        onPageChange={setPage}
        onPageSizeChange={setPageSize}
      />

      <FormDrawer
        open={drawerOpen}
        title={isEdit ? `Edit AC #${form.ac_no}` : "Create Assembly Constituency"}
        subtitle="Aligned to SQLAlchemy Ac table. Metadata edits here; map geometry via Edit boundary."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ac-no">
            ac_no (PK)
          </label>
          <input
            id="ra-ac-no"
            type="number"
            className="ra-input"
            value={form.ac_no}
            disabled={isEdit}
            onChange={(e) => setForm((f) => ({ ...f, ac_no: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ac-name">
            name
          </label>
          <input
            id="ra-ac-name"
            className="ra-input"
            value={form.name}
            onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ac-dist">
            district_code (FK → districts)
          </label>
          <select
            id="ra-ac-dist"
            className="ra-select"
            value={form.district_code}
            onChange={(e) => setForm((f) => ({ ...f, district_code: e.target.value }))}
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
          <label className="ra-form-label" htmlFor="ra-ac-geojson">
            geojson_name
          </label>
          <input
            id="ra-ac-geojson"
            className="ra-input"
            value={form.geojson_name}
            onChange={(e) => setForm((f) => ({ ...f, geojson_name: e.target.value }))}
            placeholder="e.g. CHHAPRAULI"
          />
        </div>
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-ac-lat">
              Centroid Latitude
            </label>
            <input
              id="ra-ac-lat"
              type="number"
              step="0.0001"
              className="ra-input"
              value={form.lat}
              onChange={(e) => setForm((f) => ({ ...f, lat: e.target.value }))}
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-ac-lng">
              Centroid Longitude
            </label>
            <input
              id="ra-ac-lng"
              type="number"
              step="0.0001"
              className="ra-input"
              value={form.lng}
              onChange={(e) => setForm((f) => ({ ...f, lng: e.target.value }))}
            />
          </div>
        </div>
        <CatalogActiveField
          id="ra-ac-active"
          checked={form.is_active}
          onChange={(is_active) => setForm((f) => ({ ...f, is_active }))}
        />
      </FormDrawer>
    </div>
  );
}
