import { useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportRowsAsCsv } from "../../hooks/exportUtils.js";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listElectoralData, saveBoothResult } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function ResultsPage() {
  const { data, loading, error, reload } = useRootAdminResource(listElectoralData);
  const { pushToast } = useRootAdminToast();

  const results = data?.boothResults ?? EMPTY_ROWS;
  const booths = data?.electionBooths ?? EMPTY_ROWS;
  const elections = data?.elections ?? EMPTY_ROWS;
  const acs = data?.acs ?? EMPTY_ROWS;
  const boothVotes = data?.boothVotes ?? EMPTY_ROWS;
  const nominations = data?.electionCandidates ?? EMPTY_ROWS;
  const candidates = data?.candidates ?? EMPTY_ROWS;
  const parties = data?.parties ?? EMPTY_ROWS;

  const enriched = useMemo(() => {
    const boothMap = new Map(booths.map((b) => [b.booth_id, b]));
    const elMap = new Map(elections.map((e) => [e.election_id, e]));
    const acMap = new Map(acs.map((a) => [a.ac_no, a.name]));

    return results.map((r) => {
      const booth = boothMap.get(r.booth_id);
      const el = booth ? elMap.get(booth.election_id) : null;
      const turnout = r.electors > 0 ? ((r.votes_polled / r.electors) * 100).toFixed(1) : "0.0";
      return {
        ...r,
        election_id: booth?.election_id ?? null,
        election_year: el?.election_year ?? "—",
        ac_no: booth?.ac_no ?? null,
        ac_name: booth ? acMap.get(booth.ac_no) || `AC ${booth.ac_no}` : "—",
        booth_no: booth?.booth_no ?? "—",
        turnout,
        vote_rows: boothVotes.filter((v) => v.booth_id === r.booth_id).length,
      };
    });
  }, [results, booths, elections, acs, boothVotes]);

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.election_id && filters.election_id !== "ALL" && String(row.election_id) !== filters.election_id) return false;
      if (filters.ac_no && filters.ac_no !== "ALL" && String(row.ac_no) !== filters.ac_no) return false;
      return true;
    },
    []
  );

  const table = useTableState(enriched, {
    initialSortKey: "booth_id",
    initialSortDir: "asc",
    searchFields: ["booth_id", "booth_no", "ac_name", "election_year"],
    getRowId: (r) => r.booth_id,
    filterPredicate,
  });

  const [editDrawer, setEditDrawer] = useState(false);
  const [form, setForm] = useState({
    booth_id: "",
    electors: "",
    votes_polled: "",
    valid_votes: "",
    votes_itemised: "",
    votes_other_nota: "",
    votes_nota: "",
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [inspectBooth, setInspectBooth] = useState(null);

  const openEdit = (row) => {
    setForm({
      booth_id: String(row.booth_id),
      electors: String(row.electors ?? 0),
      votes_polled: String(row.votes_polled ?? 0),
      valid_votes: String(row.valid_votes ?? 0),
      votes_itemised: String(row.votes_itemised ?? 0),
      votes_other_nota: String(row.votes_other_nota ?? 0),
      votes_nota: String(row.votes_nota ?? 0),
    });
    setFormError("");
    setEditDrawer(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveBoothResult(form);
      pushToast(`Saved booth_results for Booth #${form.booth_id}.`);
      setEditDrawer(false);
    } catch (err) {
      setFormError(err?.message || "Failed to save booth result.");
    } finally {
      setSaving(false);
    }
  };

  const handleExportCsv = () => {
    exportRowsAsCsv(
      table.filteredRows,
      [
        { key: "booth_id", label: "booth_id" },
        { key: "election_year", label: "election_year" },
        { key: "ac_no", label: "ac_no" },
        { key: "booth_no", label: "booth_no" },
        { key: "electors", label: "electors" },
        { key: "votes_polled", label: "votes_polled" },
        { key: "valid_votes", label: "valid_votes" },
        { key: "votes_nota", label: "votes_nota" },
      ],
      "demo_booth_results.csv"
    );
    pushToast("Exported synthetic booth_results CSV.");
  };

  const inspectedVotes = useMemo(() => {
    if (!inspectBooth) return [];
    const ecMap = new Map(nominations.map((n) => [n.election_candidate_id, n]));
    const candMap = new Map(candidates.map((c) => [c.candidate_id, c.name]));
    const partyMap = new Map(parties.map((p) => [p.party_id, p.abbreviation]));

    return boothVotes
      .filter((v) => v.booth_id === inspectBooth.booth_id)
      .map((v) => {
        const ec = ecMap.get(v.election_candidate_id);
        return {
          ...v,
          candidate_name: ec ? candMap.get(ec.candidate_id) || ec.source_candidate_label : `#${v.election_candidate_id}`,
          party_abbr: ec ? partyMap.get(ec.party_id) || "IND" : "—",
        };
      })
      .sort((a, b) => b.votes - a.votes);
  }, [inspectBooth, boothVotes, nominations, candidates, parties]);

  const columns = [
    { key: "booth_id", label: "booth_id", sortable: true, render: (r) => <span className="ra-code">#{r.booth_id}</span> },
    {
      key: "booth_no",
      label: "Booth / AC",
      sortable: true,
      render: (r) => (
        <div>
          <strong>Booth #{r.booth_no}</strong> · <StatusBadge tone="info">{r.election_year}</StatusBadge>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>{r.ac_name}</div>
        </div>
      ),
    },
    { key: "electors", label: "electors", sortable: true },
    {
      key: "votes_polled",
      label: "votes_polled",
      sortable: true,
      render: (r) => (
        <span>
          {r.votes_polled} <span style={{ color: "var(--ra-text-muted)", fontSize: "11px" }}>({r.turnout}%)</span>
        </span>
      ),
    },
    { key: "valid_votes", label: "valid_votes", sortable: true },
    { key: "votes_nota", label: "NOTA", sortable: true },
    {
      key: "vote_rows",
      label: "Candidate Votes",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => setInspectBooth(r)}>
          Inspect ({r.vote_rows})
        </button>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEdit(r)}>
          Edit Totals
        </button>
      ),
    },
  ];

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Election Results</h1>
          <p>
            Manage <span className="ra-code">booth_results</span> ballot summaries and inspect per-candidate <span className="ra-code">booth_votes</span>.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" disabled={loading || Boolean(error)} className="ra-btn" onClick={handleExportCsv}>
            Export CSV
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search booth_id, booth_no, AC, or year..."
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
        getRowId={(r) => r.booth_id}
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
        open={editDrawer}
        title={`Edit Booth Result · Booth #${form.booth_id}`}
        subtitle="Enforces SQL check constraints: valid_votes <= votes_polled <= electors."
        onClose={() => setEditDrawer(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-res-elec">electors</label>
            <input id="ra-res-elec" type="number" min="0" className="ra-input" value={form.electors} onChange={(e) => setForm((p) => ({ ...p, electors: e.target.value }))} required />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-res-polled">votes_polled</label>
            <input id="ra-res-polled" type="number" min="0" className="ra-input" value={form.votes_polled} onChange={(e) => setForm((p) => ({ ...p, votes_polled: e.target.value }))} required />
          </div>
        </div>
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-res-valid">valid_votes</label>
            <input id="ra-res-valid" type="number" min="0" className="ra-input" value={form.valid_votes} onChange={(e) => setForm((p) => ({ ...p, valid_votes: e.target.value }))} required />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-res-item">votes_itemised</label>
            <input id="ra-res-item" type="number" min="0" className="ra-input" value={form.votes_itemised} onChange={(e) => setForm((p) => ({ ...p, votes_itemised: e.target.value }))} required />
          </div>
        </div>
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-res-other">votes_other_nota</label>
            <input id="ra-res-other" type="number" min="0" className="ra-input" value={form.votes_other_nota} onChange={(e) => setForm((p) => ({ ...p, votes_other_nota: e.target.value }))} required />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-res-nota">votes_nota</label>
            <input id="ra-res-nota" type="number" min="0" className="ra-input" value={form.votes_nota} onChange={(e) => setForm((p) => ({ ...p, votes_nota: e.target.value }))} required />
          </div>
        </div>
      </FormDrawer>

      <FormDrawer
        open={Boolean(inspectBooth)}
        title={`Candidate Booth Votes · Booth #${inspectBooth?.booth_no ?? ""}`}
        subtitle={`booth_id=${inspectBooth?.booth_id ?? ""} · ${inspectBooth?.ac_name ?? ""}`}
        size="lg"
        onClose={() => setInspectBooth(null)}
      >
        {inspectedVotes.length === 0 ? (
          <div className="ra-state-box">
            <h3>No itemised candidate rows</h3>
            <p>This synthetic booth currently has aggregate ballot totals only.</p>
          </div>
        ) : (
          <table className="ra-table">
            <thead>
              <tr>
                <th>Candidate</th>
                <th>Party</th>
                <th>votes</th>
                <th>vote_share</th>
              </tr>
            </thead>
            <tbody>
              {inspectedVotes.map((v) => (
                <tr key={v.election_candidate_id}>
                  <td><strong>{v.candidate_name}</strong></td>
                  <td><StatusBadge tone="info">{v.party_abbr}</StatusBadge></td>
                  <td>{v.votes.toLocaleString()}</td>
                  <td>{(Number(v.vote_share || 0) * 100).toFixed(2)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </FormDrawer>
    </div>
  );
}
