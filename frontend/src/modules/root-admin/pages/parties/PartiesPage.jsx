import { useState } from "react";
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
import { listParties, saveParty } from "../../services/rootAdminApi.js";

export default function PartiesPage() {
  const { pushToast } = useRootAdminToast();
  const [search, setSearch] = useState("");
  const [activeFilter, setActiveFilter] = useState("ALL");

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({ party_id: "", name: "", abbreviation: "", is_active: true });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  const filterKey = `${search}|${activeFilter}`;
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
    extra,
  } = useServerPagination({
    filterKey,
    fetcher: ({ page: p, page_size }) =>
      listParties({
        q: search || undefined,
        is_active: activeFilter !== "ALL" ? activeFilter : undefined,
        page: p,
        page_size,
      }),
  });

  const schemaNotes = extra?.schema_notes ?? null;

  const openCreate = () => {
    setIsEdit(false);
    setForm({ party_id: "", name: "", abbreviation: "", is_active: true });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (row) => {
    setIsEdit(true);
    setForm({
      party_id: String(row.party_id),
      name: row.name || "",
      abbreviation: row.abbreviation || "",
      is_active: row.is_active !== false,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveParty(
        {
          ...form,
          clear_abbreviation: isEdit && form.abbreviation === "",
        },
        isEdit
      );
      pushToast(`${isEdit ? "Updated" : "Created"} party "${form.name}".`);
      setDrawerOpen(false);
      reload();
    } catch (err) {
      setFormError(err?.message || "Failed to save party.");
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    {
      key: "party_id",
      label: "party_id",
      sortable: false,
      render: (r) => <span className="ra-code">#{r.party_id}</span>,
    },
    {
      key: "abbreviation",
      label: "abbreviation",
      sortable: false,
      render: (r) =>
        r.abbreviation ? (
          <StatusBadge tone="info">{r.abbreviation}</StatusBadge>
        ) : (
          <span style={{ color: "var(--ra-text-muted)" }}>—</span>
        ),
    },
    {
      key: "name",
      label: "Party Name",
      sortable: false,
      render: (r) => <strong>{r.name}</strong>,
    },
    {
      key: "candidate_count",
      label: "Candidates",
      render: (r) => r.candidate_count,
    },
    {
      key: "nomination_count",
      label: "Nominations",
      render: (r) => r.nomination_count,
    },
    {
      key: "is_active",
      label: "Status",
      render: (r) => <CatalogActiveStatus isActive={r.is_active} />,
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
          <h1>Political Parties</h1>
          <p>
            Normalized <span className="ra-code">parties</span> registry. Historical votes remain in
            wide <span className="ra-code">booth_results</span> columns and are not inferred as party
            rows.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Add Party
          </button>
        </div>
      </div>

      {schemaNotes && !schemaNotes.normalized_table_populated ? (
        <div className="ra-state-box" style={{ padding: "10px 14px" }}>
          <p style={{ margin: 0, fontSize: "13px" }}>
            The normalized parties table is currently empty. That is a valid empty state — not mock
            data. Create parties only when you have verified source identities.
          </p>
        </div>
      ) : null}

      <FilterBar
        search={search}
        onSearchChange={(v) => {
          setSearch(v);
          setPage(1);
        }}
        searchPlaceholder="Search party name or abbreviation..."
        onReset={() => {
          setSearch("");
          setActiveFilter("ALL");
          setPage(1);
        }}
        filters={[
          {
            key: "is_active",
            label: "Catalog status",
            value: activeFilter,
            onChange: (v) => {
              setActiveFilter(v);
              setPage(1);
            },
            options: CATALOG_ACTIVE_FILTER_OPTIONS,
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={rows}
        getRowId={(r) => r.party_id}
        loading={loading}
        error={error}
        onRetry={reload}
        emptyTitle="No parties found"
        emptyDescription="No parties in the normalized registry yet. An empty table is valid."
        page={page}
        totalPages={totalPages}
        pageSize={pageSize}
        totalItems={total}
        onPageChange={setPage}
        onPageSizeChange={setPageSize}
      />

      <FormDrawer
        open={drawerOpen}
        title={isEdit ? `Edit Party #${form.party_id}` : "Create Party"}
        subtitle="Unique constraints on name and abbreviation."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-party-name">
            name
          </label>
          <input
            id="ra-party-name"
            className="ra-input"
            value={form.name}
            onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-party-abbr">
            abbreviation (optional, unique)
          </label>
          <input
            id="ra-party-abbr"
            className="ra-input"
            value={form.abbreviation}
            onChange={(e) =>
              setForm((p) => ({ ...p, abbreviation: e.target.value.toUpperCase() }))
            }
            maxLength={32}
          />
        </div>
        <CatalogActiveField
          id="ra-party-active"
          checked={form.is_active}
          onChange={(is_active) => setForm((p) => ({ ...p, is_active }))}
        />
      </FormDrawer>
    </div>
  );
}
