import { useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listElectoralData, saveCandidateNomination } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function CandidatesPage() {
  const { data, loading, error, reload } = useRootAdminResource(listElectoralData);
  const { pushToast } = useRootAdminToast();

  const elections = data?.elections ?? EMPTY_ROWS;
  const parties = data?.parties ?? EMPTY_ROWS;
  const candidates = data?.candidates ?? EMPTY_ROWS;
  const nominations = data?.electionCandidates ?? EMPTY_ROWS;
  const acs = data?.acs ?? EMPTY_ROWS;

  const enriched = useMemo(() => {
    const elMap = new Map(elections.map((e) => [e.election_id, e]));
    const candMap = new Map(candidates.map((c) => [c.candidate_id, c.name]));
    const partyMap = new Map(parties.map((p) => [p.party_id, p]));
    const acMap = new Map(acs.map((a) => [a.ac_no, a.name]));

    return nominations.map((ec) => {
      const el = elMap.get(ec.election_id);
      const party = partyMap.get(ec.party_id);
      return {
        ...ec,
        candidate_name: candMap.get(ec.candidate_id) || `Candidate #${ec.candidate_id}`,
        election_year: el?.election_year || "—",
        party_abbr: party?.abbreviation || "IND",
        party_name: party?.name || "Independent",
        ac_name: acMap.get(ec.ac_no) || `AC ${ec.ac_no}`,
      };
    });
  }, [elections, parties, candidates, nominations, acs]);

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.election_id && filters.election_id !== "ALL" && String(row.election_id) !== filters.election_id) return false;
      if (filters.party_id && filters.party_id !== "ALL" && String(row.party_id) !== filters.party_id) return false;
      if (filters.ac_no && filters.ac_no !== "ALL" && String(row.ac_no) !== filters.ac_no) return false;
      return true;
    },
    []
  );

  const table = useTableState(enriched, {
    initialSortKey: "election_candidate_id",
    initialSortDir: "desc",
    searchFields: ["candidate_name", "source_candidate_label", "party_abbr", "ac_name"],
    getRowId: (r) => r.election_candidate_id,
    filterPredicate,
  });

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({
    election_candidate_id: "",
    candidate_id: "",
    candidate_name: "",
    election_id: "",
    ac_no: "",
    party_id: "",
    source_candidate_label: "",
    votes_received: "",
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  const openCreate = () => {
    setIsEdit(false);
    setForm({
      election_candidate_id: "",
      candidate_id: "",
      candidate_name: "",
      election_id: String(elections[1]?.election_id || elections[0]?.election_id || ""),
      ac_no: String(acs[0]?.ac_no || ""),
      party_id: String(parties[0]?.party_id || ""),
      source_candidate_label: "",
      votes_received: "",
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (row) => {
    setIsEdit(true);
    setForm({
      election_candidate_id: String(row.election_candidate_id),
      candidate_id: String(row.candidate_id),
      candidate_name: row.candidate_name,
      election_id: String(row.election_id),
      ac_no: String(row.ac_no),
      party_id: row.party_id ? String(row.party_id) : "",
      source_candidate_label: row.source_candidate_label,
      votes_received: row.votes_received !== null ? String(row.votes_received) : "",
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveCandidateNomination(form, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} nomination for "${form.candidate_name}".`);
      setDrawerOpen(false);
    } catch (err) {
      setFormError(err?.message || "Failed to save nomination.");
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    { key: "election_candidate_id", label: "ID", sortable: true, render: (r) => <span className="ra-code">#{r.election_candidate_id}</span> },
    {
      key: "candidate_name",
      label: "Candidate",
      sortable: true,
      render: (r) => (
        <div>
          <strong>{r.candidate_name}</strong>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            source_candidate_label: <span className="ra-code">{r.source_candidate_label}</span>
          </div>
        </div>
      ),
    },
    { key: "election_year", label: "Year", sortable: true, render: (r) => <StatusBadge tone="info">{r.election_year}</StatusBadge> },
    { key: "ac_name", label: "Constituency", sortable: true },
    { key: "party_abbr", label: "Party", sortable: true, render: (r) => <StatusBadge tone="neutral">{r.party_abbr}</StatusBadge> },
    {
      key: "votes_received",
      label: "votes_received",
      sortable: true,
      render: (r) => (r.votes_received !== null ? r.votes_received.toLocaleString() : "—"),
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
          <h1>Candidates & Nominations</h1>
          <p>
            Manage fictionalized <span className="ra-code">candidates</span> and <span className="ra-code">election_candidates</span> records.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Add Nomination
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search candidate name, source label, party, or AC..."
        onReset={table.resetFilters}
        filters={[
          {
            key: "election_id",
            label: "Filter by election",
            value: table.filters.election_id || "ALL",
            onChange: (v) => table.setFilter("election_id", v),
            options: [
              { value: "ALL", label: "All Elections" },
              ...elections.map((e) => ({ value: String(e.election_id), label: `${e.election_year} · ${e.election_type}` })),
            ],
          },
          {
            key: "party_id",
            label: "Filter by party",
            value: table.filters.party_id || "ALL",
            onChange: (v) => table.setFilter("party_id", v),
            options: [
              { value: "ALL", label: "All Parties" },
              ...parties.map((p) => ({ value: String(p.party_id), label: `${p.abbreviation} · ${p.name}` })),
            ],
          },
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
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.election_candidate_id}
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
        title={isEdit ? `Edit Nomination #${form.election_candidate_id}` : "Create Candidate Nomination"}
        subtitle="Maps candidate_id + party_id onto election_id + ac_no."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-cand-name">Candidate Name (candidates.name)</label>
          <input
            id="ra-cand-name"
            className="ra-input"
            value={form.candidate_name}
            onChange={(e) => setForm((p) => ({ ...p, candidate_name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-cand-el">election_id</label>
            <select
              id="ra-cand-el"
              className="ra-select"
              value={form.election_id}
              onChange={(e) => setForm((p) => ({ ...p, election_id: e.target.value }))}
            >
              {elections.map((e) => (
                <option key={e.election_id} value={e.election_id}>
                  {e.election_year} · {e.election_type}
                </option>
              ))}
            </select>
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-cand-ac">ac_no</label>
            <select
              id="ra-cand-ac"
              className="ra-select"
              value={form.ac_no}
              onChange={(e) => setForm((p) => ({ ...p, ac_no: e.target.value }))}
            >
              {acs.map((a) => (
                <option key={a.ac_no} value={a.ac_no}>
                  AC {a.ac_no} · {a.name}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-cand-party">party_id</label>
            <select
              id="ra-cand-party"
              className="ra-select"
              value={form.party_id}
              onChange={(e) => setForm((p) => ({ ...p, party_id: e.target.value }))}
            >
              <option value="">Independent (NULL)</option>
              {parties.map((p) => (
                <option key={p.party_id} value={p.party_id}>
                  {p.abbreviation} · {p.name}
                </option>
              ))}
            </select>
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-cand-votes">votes_received</label>
            <input
              id="ra-cand-votes"
              type="number"
              min="0"
              className="ra-input"
              value={form.votes_received}
              onChange={(e) => setForm((p) => ({ ...p, votes_received: e.target.value }))}
            />
          </div>
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-cand-label">source_candidate_label</label>
          <input
            id="ra-cand-label"
            className="ra-input"
            value={form.source_candidate_label}
            onChange={(e) => setForm((p) => ({ ...p, source_candidate_label: e.target.value }))}
            placeholder="Auto-generated if left blank"
          />
        </div>
      </FormDrawer>
    </div>
  );
}
