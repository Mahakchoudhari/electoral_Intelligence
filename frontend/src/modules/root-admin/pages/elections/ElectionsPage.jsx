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
import { listElectoralData, saveElection } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function ElectionsPage() {
  const { data, loading, error, reload } = useRootAdminResource(listElectoralData);
  const { pushToast } = useRootAdminToast();

  const elections = data?.elections ?? EMPTY_ROWS;
  const booths = data?.electionBooths ?? EMPTY_ROWS;
  const candidates = data?.electionCandidates ?? EMPTY_ROWS;
  const results = data?.boothResults ?? EMPTY_ROWS;

  const enriched = useMemo(() => {
    const resultBoothSet = new Set(results.map((r) => r.booth_id));
    return elections.map((el) => {
      const elBooths = booths.filter((b) => b.election_id === el.election_id);
      const resultCount = elBooths.filter((b) => resultBoothSet.has(b.booth_id)).length;
      const candCount = candidates.filter((c) => c.election_id === el.election_id).length;
      return {
        ...el,
        booth_count: elBooths.length,
        candidate_count: candCount,
        result_count: resultCount,
      };
    });
  }, [elections, booths, candidates, results]);

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.type && filters.type !== "ALL" && row.election_type !== filters.type) return false;
      return true;
    },
    []
  );

  const table = useTableState(enriched, {
    initialSortKey: "election_year",
    initialSortDir: "desc",
    searchFields: ["election_name", "election_year", "election_type"],
    getRowId: (r) => r.election_id,
    filterPredicate,
  });

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({
    election_id: "",
    election_year: "2026",
    election_type: "VIDHAN_SABHA",
    election_name: "",
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  const openCreate = () => {
    setIsEdit(false);
    setForm({ election_id: "", election_year: "2026", election_type: "VIDHAN_SABHA", election_name: "" });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (row) => {
    setIsEdit(true);
    setForm({
      election_id: String(row.election_id),
      election_year: String(row.election_year),
      election_type: row.election_type,
      election_name: row.election_name,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveElection(form, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} election "${form.election_name}".`);
      setDrawerOpen(false);
    } catch (err) {
      setFormError(err?.message || "Failed to save election.");
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    { key: "election_id", label: "election_id", sortable: true, render: (r) => <span className="ra-code">#{r.election_id}</span> },
    { key: "election_year", label: "Year", sortable: true, render: (r) => <StatusBadge tone="info">{r.election_year}</StatusBadge> },
    {
      key: "election_name",
      label: "Election Dataset",
      sortable: true,
      render: (r) => (
        <Link to={`/root-admin/elections/${r.election_id}`} style={{ fontWeight: 600, color: "var(--ra-primary)", textDecoration: "none" }}>
          {r.election_name}
        </Link>
      ),
    },
    { key: "election_type", label: "Type", sortable: true, render: (r) => <span className="ra-code">{r.election_type}</span> },
    {
      key: "coverage",
      label: "Linked Records",
      render: (r) => (
        <span style={{ fontSize: "12px", color: "var(--ra-text-secondary)" }}>
          {r.booth_count} booths · {r.candidate_count} nominations · {r.result_count} results
        </span>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <div style={{ display: "flex", gap: "6px" }}>
          <Link to={`/root-admin/elections/${r.election_id}`} className="ra-btn ra-btn-sm">
            Details
          </Link>
          <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEdit(r)}>
            Edit
          </button>
        </div>
      ),
    },
  ];

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Elections</h1>
          <p>
            Manage <span className="ra-code">elections</span> datasets and inspect linked booths, candidate nominations, and results.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Create Election
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search election name, year, or type..."
        onReset={table.resetFilters}
        filters={[
          {
            key: "type",
            label: "Filter by type",
            value: table.filters.type || "ALL",
            onChange: (v) => table.setFilter("type", v),
            options: [
              { value: "ALL", label: "All Types" },
              { value: "VIDHAN_SABHA", label: "VIDHAN_SABHA" },
              { value: "LOK_SABHA", label: "LOK_SABHA" },
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.election_id}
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
        title={isEdit ? `Edit Election #${form.election_id}` : "Create Synthetic Election"}
        subtitle="Unique constraint on (election_year, election_type, election_name)."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-el-year">election_year</label>
            <input
              id="ra-el-year"
              type="number"
              className="ra-input"
              value={form.election_year}
              onChange={(e) => setForm((p) => ({ ...p, election_year: e.target.value }))}
              required
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-el-type">election_type</label>
            <select
              id="ra-el-type"
              className="ra-select"
              value={form.election_type}
              onChange={(e) => setForm((p) => ({ ...p, election_type: e.target.value }))}
            >
              <option value="VIDHAN_SABHA">VIDHAN_SABHA</option>
              <option value="LOK_SABHA">LOK_SABHA</option>
              <option value="MUNICIPAL">MUNICIPAL</option>
            </select>
          </div>
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-el-name">election_name</label>
          <input
            id="ra-el-name"
            className="ra-input"
            value={form.election_name}
            onChange={(e) => setForm((p) => ({ ...p, election_name: e.target.value }))}
            placeholder="e.g. State Legislative Assembly Election 2027 (Demo)"
            required
          />
        </div>
      </FormDrawer>
    </div>
  );
}
