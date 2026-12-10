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
import { listGeographyData, saveDistrict } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function DistrictsPage() {
  const { data, loading, error, reload } = useRootAdminResource(listGeographyData);
  const { pushToast } = useRootAdminToast();

  const districts = data?.districts ?? EMPTY_ROWS;
  const states = data?.states ?? EMPTY_ROWS;
  const acs = data?.acs ?? EMPTY_ROWS;

  const enriched = useMemo(() => {
    const stateMap = new Map(states.map((s) => [s.state_code, s.state_name]));
    return districts.map((d) => ({
      ...d,
      state_name: stateMap.get(d.state_code) || `State #${d.state_code}`,
      ac_count: acs.filter((a) => a.district_code === d.district_code).length,
      has_geometry: Boolean(d.gis_boundary),
    }));
  }, [districts, states, acs]);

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
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({ district_code: "", district_lgd: "", name: "", state_code: "9" });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  const openCreate = () => {
    setIsEdit(false);
    setForm({ district_code: "", district_lgd: "", name: "", state_code: String(states[0]?.state_code || 9) });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (row) => {
    setIsEdit(true);
    setForm({
      district_code: String(row.district_code),
      district_lgd: row.district_lgd ? String(row.district_lgd) : "",
      name: row.name,
      state_code: String(row.state_code || 9),
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveDistrict(form, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} district "${form.name}".`);
      setDrawerOpen(false);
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
          {r.has_geometry ? r.gis_boundary.type : "Missing"}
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
          <h1>Districts</h1>
          <p>
            Manage administrative districts mapped to <span className="ra-code">districts</span> and <span className="ra-code">states</span>.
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
        title={isEdit ? `Edit District #${form.district_code}` : "Create Synthetic District"}
        subtitle="Field names aligned to SQLAlchemy Districts model."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-dist-code">district_code (PK)</label>
          <input
            id="ra-dist-code"
            type="number"
            className="ra-input"
            value={form.district_code}
            disabled={isEdit}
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
          <label className="ra-form-label" htmlFor="ra-dist-state">state_code (FK → states)</label>
          <select
            id="ra-dist-state"
            className="ra-select"
            value={form.state_code}
            onChange={(e) => setForm((p) => ({ ...p, state_code: e.target.value }))}
          >
            {states.map((s) => (
              <option key={s.state_code} value={s.state_code}>
                {s.state_code} · {s.state_name}
              </option>
            ))}
          </select>
        </div>
      </FormDrawer>
    </div>
  );
}
