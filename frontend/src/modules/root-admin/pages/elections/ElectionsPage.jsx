import { useCallback, useEffect, useEffectEvent, useState } from "react";
import { Link } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listElections, saveElection } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

const ELECTION_TYPES = [
  { value: "assembly", label: "assembly" },
  { value: "lok_sabha", label: "lok_sabha" },
  { value: "municipal", label: "municipal" },
];

export default function ElectionsPage() {
  const { pushToast } = useRootAdminToast();
  const [rows, setRows] = useState(EMPTY_ROWS);
  const [total, setTotal] = useState(0);
  const [schemaNotes, setSchemaNotes] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [typeFilter, setTypeFilter] = useState("ALL");
  const [yearFilter, setYearFilter] = useState("ALL");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [reloadKey, setReloadKey] = useState(0);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({
    election_id: "",
    election_year: "2027",
    election_type: "assembly",
    election_name: "",
    year_type_locked: false,
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);

  const loadElections = useEffectEvent(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await listElections({
        q: debouncedSearch || undefined,
        election_type: typeFilter !== "ALL" ? typeFilter : undefined,
        election_year: yearFilter !== "ALL" ? yearFilter : undefined,
        page,
        page_size: pageSize,
      });
      setRows(data?.items || []);
      setTotal(Number(data?.total || 0));
      setSchemaNotes(data?.schema_notes || null);
    } catch (err) {
      setRows([]);
      setTotal(0);
      setError(err?.message || "Failed to load elections.");
    } finally {
      setLoading(false);
    }
  });

  useEffect(() => {
    loadElections();
  }, [debouncedSearch, typeFilter, yearFilter, page, pageSize, reloadKey]);

  const reload = useCallback(() => setReloadKey((k) => k + 1), []);
  const totalPages = Math.max(1, Math.ceil(total / pageSize) || 1);

  const yearOptions = Array.from(
    new Set(rows.map((r) => r.election_year).filter(Boolean))
  ).sort((a, b) => b - a);

  const openCreate = () => {
    setIsEdit(false);
    setForm({
      election_id: "",
      election_year: "2027",
      election_type: "assembly",
      election_name: "",
      year_type_locked: false,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (row) => {
    setIsEdit(true);
    setForm({
      election_id: String(row.election_id),
      election_year: String(row.election_year),
      election_type: row.election_type,
      election_name: row.election_name || "",
      year_type_locked: Boolean(row.year_type_locked),
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveElection(form, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} election.`);
      setDrawerOpen(false);
      reload();
    } catch (err) {
      setFormError(err?.message || "Failed to save election.");
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    {
      key: "election_id",
      label: "election_id",
      sortable: false,
      render: (r) => <span className="ra-code">#{r.election_id}</span>,
    },
    {
      key: "election_year",
      label: "Year",
      sortable: false,
      render: (r) => <StatusBadge tone="info">{r.election_year}</StatusBadge>,
    },
    {
      key: "display_name",
      label: "Election",
      sortable: false,
      render: (r) => (
        <Link
          to={`/root-admin/elections/${r.election_id}`}
          style={{ fontWeight: 600, color: "var(--ra-primary)", textDecoration: "none" }}
        >
          {r.display_name || r.election_name || `${r.election_year} ${r.election_type}`}
        </Link>
      ),
    },
    {
      key: "election_type",
      label: "Type",
      sortable: false,
      render: (r) => <span className="ra-code">{r.election_type}</span>,
    },
    {
      key: "coverage",
      label: "Linked Records",
      render: (r) => (
        <span style={{ fontSize: "12px", color: "var(--ra-text-secondary)" }}>
          {r.booth_count} booths · {r.ac_count} ACs · {r.nomination_count} nominations ·{" "}
          {r.result_count} results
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
            Manage <span className="ra-code">elections</span> master records. Unique on{" "}
            <span className="ra-code">(election_year, election_type)</span>. Deletion is disabled.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Create Election
          </button>
        </div>
      </div>

      {schemaNotes?.historical_votes_source ? (
        <div className="ra-state-box" style={{ padding: "10px 14px" }}>
          <p style={{ margin: 0, fontSize: "13px" }}>
            Historical party votes remain in wide <span className="ra-code">booth_results</span>{" "}
            columns. Year/type become locked once booths or results exist.
          </p>
        </div>
      ) : null}

      <FilterBar
        search={search}
        onSearchChange={(v) => {
          setSearch(v);
          setPage(1);
        }}
        searchPlaceholder="Search election name, year, or type..."
        onReset={() => {
          setSearch("");
          setTypeFilter("ALL");
          setYearFilter("ALL");
          setPage(1);
        }}
        filters={[
          {
            key: "type",
            label: "Filter by type",
            value: typeFilter,
            onChange: (v) => {
              setTypeFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Types" },
              ...ELECTION_TYPES,
            ],
          },
          {
            key: "year",
            label: "Filter by year",
            value: yearFilter,
            onChange: (v) => {
              setYearFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Years" },
              ...yearOptions.map((y) => ({ value: String(y), label: String(y) })),
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={rows}
        getRowId={(r) => r.election_id}
        loading={loading}
        error={error}
        onRetry={reload}
        emptyTitle="No elections found"
        emptyDescription="No elections match the current filters."
        page={page}
        totalPages={totalPages}
        pageSize={pageSize}
        totalItems={total}
        onPageChange={setPage}
        onPageSizeChange={(size) => {
          setPageSize(size);
          setPage(1);
        }}
      />

      <FormDrawer
        open={drawerOpen}
        title={isEdit ? `Edit Election #${form.election_id}` : "Create Election"}
        subtitle={
          form.year_type_locked
            ? "Year and type are locked because booths or results exist. Only the display name can change."
            : "Unique constraint on (election_year, election_type)."
        }
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-el-year">
              election_year
            </label>
            <input
              id="ra-el-year"
              type="number"
              className="ra-input"
              value={form.election_year}
              onChange={(e) => setForm((p) => ({ ...p, election_year: e.target.value }))}
              disabled={form.year_type_locked}
              required
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-el-type">
              election_type
            </label>
            <select
              id="ra-el-type"
              className="ra-select"
              value={form.election_type}
              onChange={(e) => setForm((p) => ({ ...p, election_type: e.target.value }))}
              disabled={form.year_type_locked}
            >
              {ELECTION_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-el-name">
            election_name (optional)
          </label>
          <input
            id="ra-el-name"
            className="ra-input"
            value={form.election_name}
            onChange={(e) => setForm((p) => ({ ...p, election_name: e.target.value }))}
            placeholder="e.g. UP Assembly Election 2027"
          />
        </div>
      </FormDrawer>
    </div>
  );
}
