import { useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listElectoralData, saveParty } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function PartiesPage() {
  const { data, loading, error, reload } = useRootAdminResource(listElectoralData);
  const { pushToast } = useRootAdminToast();

  const parties = data?.parties ?? EMPTY_ROWS;
  const nominations = data?.electionCandidates ?? EMPTY_ROWS;

  const enriched = useMemo(
    () =>
      parties.map((p) => ({
        ...p,
        nomination_count: nominations.filter((n) => n.party_id === p.party_id).length,
      })),
    [parties, nominations]
  );

  const table = useTableState(enriched, {
    initialSortKey: "party_id",
    initialSortDir: "asc",
    searchFields: ["name", "abbreviation", "party_id"],
    getRowId: (r) => r.party_id,
  });

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({ party_id: "", name: "", abbreviation: "" });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  const openCreate = () => {
    setIsEdit(false);
    setForm({ party_id: "", name: "", abbreviation: "" });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (row) => {
    setIsEdit(true);
    setForm({ party_id: String(row.party_id), name: row.name, abbreviation: row.abbreviation });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveParty(form, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} party "${form.name}".`);
      setDrawerOpen(false);
    } catch (err) {
      setFormError(err?.message || "Failed to save party.");
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    { key: "party_id", label: "party_id", sortable: true, render: (r) => <span className="ra-code">#{r.party_id}</span> },
    { key: "abbreviation", label: "abbreviation", sortable: true, render: (r) => <StatusBadge tone="info">{r.abbreviation}</StatusBadge> },
    { key: "name", label: "Party Name", sortable: true, render: (r) => <strong>{r.name}</strong> },
    { key: "nomination_count", label: "Nominations", sortable: true },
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
          <h1>Political Parties</h1>
          <p>
            Manage fictionalized party registry aligned to <span className="ra-code">parties</span>.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Add Party
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search party name or abbreviation..."
        onReset={table.resetFilters}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.party_id}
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
        title={isEdit ? `Edit Party #${form.party_id}` : "Create Synthetic Party"}
        subtitle="Unique constraint on abbreviation."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-party-name">name</label>
          <input
            id="ra-party-name"
            className="ra-input"
            value={form.name}
            onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-party-abbr">abbreviation (Unique)</label>
          <input
            id="ra-party-abbr"
            className="ra-input"
            value={form.abbreviation}
            onChange={(e) => setForm((p) => ({ ...p, abbreviation: e.target.value.toUpperCase() }))}
            maxLength={12}
            required
          />
        </div>
      </FormDrawer>
    </div>
  );
}
