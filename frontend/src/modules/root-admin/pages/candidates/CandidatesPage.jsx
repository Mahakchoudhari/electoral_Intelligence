import { useEffect, useState } from "react";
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
import {
  listCandidates,
  listConstituencies,
  listElections,
  listNominations,
  listParties,
  saveCandidate,
  saveCandidateNomination,
} from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function CandidatesPage() {
  const { pushToast } = useRootAdminToast();
  const [view, setView] = useState("nominations");
  const [elections, setElections] = useState(EMPTY_ROWS);
  const [parties, setParties] = useState(EMPTY_ROWS);
  const [acs, setAcs] = useState(EMPTY_ROWS);
  const [search, setSearch] = useState("");
  const [electionFilter, setElectionFilter] = useState("ALL");
  const [partyFilter, setPartyFilter] = useState("ALL");
  const [acFilter, setAcFilter] = useState("ALL");
  const [activeFilter, setActiveFilter] = useState("ALL");

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerMode, setDrawerMode] = useState("nomination");
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({
    election_id: "",
    ac_no: "",
    candidate_id: "",
    candidate_name: "",
    party_id: "",
    votes_received: "",
    party_locked: false,
    is_active: true,
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchCatalogPages(listElections, { is_active: "true" }),
      fetchCatalogPages(listParties, { is_active: "true" }),
      fetchCatalogPages(listConstituencies, {}),
    ])
      .then(([elData, partyData, acData]) => {
        if (!active) return;
        setElections(elData.items || []);
        setParties(partyData.items || []);
        setAcs(acData.items || []);
      })
      .catch(() => {
        if (!active) return;
        setElections([]);
        setParties([]);
        setAcs([]);
      });
    return () => {
      active = false;
    };
  }, []);

  const filterKey = `${view}|${search}|${electionFilter}|${partyFilter}|${acFilter}|${activeFilter}`;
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
    fetcher: ({ page: p, page_size }) => {
      if (view === "candidates") {
        return listCandidates({
          q: search || undefined,
          party_id: partyFilter !== "ALL" ? partyFilter : undefined,
          is_active: activeFilter !== "ALL" ? activeFilter : undefined,
          page: p,
          page_size,
        });
      }
      return listNominations({
        q: search || undefined,
        election_id: electionFilter !== "ALL" ? electionFilter : undefined,
        party_id: partyFilter !== "ALL" ? partyFilter : undefined,
        ac_no: acFilter !== "ALL" ? acFilter : undefined,
        page: p,
        page_size,
      });
    },
  });

  const schemaNotes = extra?.schema_notes ?? null;

  const openCreateNomination = () => {
    setDrawerMode("nomination");
    setIsEdit(false);
    setForm({
      election_id: String(elections[0]?.election_id || ""),
      ac_no: String(acs[0]?.ac_no || ""),
      candidate_id: "",
      candidate_name: "",
      party_id: "",
      votes_received: "",
      party_locked: false,
      is_active: true,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const openCreateCandidate = () => {
    setDrawerMode("candidate");
    setIsEdit(false);
    setForm({
      election_id: "",
      ac_no: "",
      candidate_id: "",
      candidate_name: "",
      party_id: "",
      votes_received: "",
      party_locked: false,
      is_active: true,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEditNomination = (row) => {
    setDrawerMode("nomination");
    setIsEdit(true);
    setForm({
      election_id: String(row.election_id),
      ac_no: String(row.ac_no),
      candidate_id: String(row.candidate_id),
      candidate_name: row.candidate_name || "",
      party_id: row.party_id ? String(row.party_id) : "",
      votes_received:
        row.votes_received !== null && row.votes_received !== undefined
          ? String(row.votes_received)
          : "",
      party_locked: true,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEditCandidate = (row) => {
    setDrawerMode("candidate");
    setIsEdit(true);
    setForm({
      election_id: "",
      ac_no: "",
      candidate_id: String(row.candidate_id),
      candidate_name: row.name || "",
      party_id: row.party_id ? String(row.party_id) : "",
      votes_received: "",
      party_locked: Boolean(row.party_locked),
      is_active: row.is_active !== false,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      if (drawerMode === "candidate") {
        await saveCandidate(
          {
            candidate_id: form.candidate_id,
            name: form.candidate_name,
            party_id: form.party_id || "NONE",
            party_locked: form.party_locked,
            clear_party_id: isEdit && !form.party_id,
            is_active: form.is_active,
          },
          isEdit
        );
        pushToast(`${isEdit ? "Updated" : "Created"} candidate "${form.candidate_name}".`);
      } else {
        await saveCandidateNomination(form, isEdit);
        pushToast(
          `${isEdit ? "Updated" : "Created"} nomination for "${form.candidate_name || form.candidate_id}".`
        );
      }
      setDrawerOpen(false);
      reload();
    } catch (err) {
      setFormError(err?.message || "Failed to save.");
    } finally {
      setSaving(false);
    }
  };

  const nominationColumns = [
    {
      key: "nomination_key",
      label: "Key",
      render: (r) => <span className="ra-code">{r.nomination_key}</span>,
    },
    {
      key: "candidate_name",
      label: "Candidate",
      render: (r) => (
        <div>
          <strong>{r.candidate_name || `#${r.candidate_id}`}</strong>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            candidate_id={r.candidate_id}
          </div>
        </div>
      ),
    },
    {
      key: "election_year",
      label: "Election",
      render: (r) => (
        <StatusBadge tone="info">
          {r.election_year} · {r.election_type}
        </StatusBadge>
      ),
    },
    {
      key: "ac_name",
      label: "Constituency",
      render: (r) => `AC ${r.ac_no}${r.ac_name ? ` · ${r.ac_name}` : ""}`,
    },
    {
      key: "party_abbreviation",
      label: "Party",
      render: (r) => (
        <StatusBadge tone="neutral">{r.party_abbreviation || "IND"}</StatusBadge>
      ),
    },
    {
      key: "votes_received",
      label: "votes_received",
      render: (r) =>
        r.votes_received !== null && r.votes_received !== undefined
          ? Number(r.votes_received).toLocaleString()
          : "—",
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEditNomination(r)}>
          Edit votes
        </button>
      ),
    },
  ];

  const candidateColumns = [
    {
      key: "candidate_id",
      label: "candidate_id",
      render: (r) => <span className="ra-code">#{r.candidate_id}</span>,
    },
    {
      key: "name",
      label: "Name",
      render: (r) => <strong>{r.name}</strong>,
    },
    {
      key: "party_abbreviation",
      label: "Party",
      render: (r) =>
        r.party_abbreviation || r.party_name ? (
          <StatusBadge tone="info">{r.party_abbreviation || r.party_name}</StatusBadge>
        ) : (
          <span style={{ color: "var(--ra-text-muted)" }}>Independent</span>
        ),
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
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEditCandidate(r)}>
          Edit
        </button>
      ),
    },
  ];

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Candidates & Nominations</h1>
          <p>
            Master <span className="ra-code">candidates</span> and election nominations with
            composite key <span className="ra-code">(election_id, ac_no, candidate_id)</span>. Empty
            tables are valid — records are not fabricated.
          </p>
        </div>
        <div className="ra-page-actions">
          <div style={{ display: "flex", gap: "6px", marginRight: "8px" }}>
            <button
              type="button"
              className={`ra-btn ra-btn-sm${view === "nominations" ? " ra-btn-primary" : ""}`}
              onClick={() => {
                setView("nominations");
                setPage(1);
              }}
            >
              Nominations
            </button>
            <button
              type="button"
              className={`ra-btn ra-btn-sm${view === "candidates" ? " ra-btn-primary" : ""}`}
              onClick={() => {
                setView("candidates");
                setPage(1);
              }}
            >
              Candidates
            </button>
          </div>
          {view === "nominations" ? (
            <button type="button" className="ra-btn ra-btn-primary" onClick={openCreateNomination}>
              <IconPlus size={15} />
              Add Nomination
            </button>
          ) : (
            <button type="button" className="ra-btn ra-btn-primary" onClick={openCreateCandidate}>
              <IconPlus size={15} />
              Add Candidate
            </button>
          )}
        </div>
      </div>

      {schemaNotes?.empty_is_valid && total === 0 && !loading && !error ? (
        <div className="ra-state-box" style={{ padding: "10px 14px" }}>
          <p style={{ margin: 0, fontSize: "13px" }}>
            No {view} found. An empty registry is valid for the current schema and is not replaced
            with mock identities.
          </p>
        </div>
      ) : null}

      <FilterBar
        search={search}
        onSearchChange={(v) => {
          setSearch(v);
          setPage(1);
        }}
        searchPlaceholder={
          view === "nominations"
            ? "Search candidate, party, or constituency..."
            : "Search candidate name or party..."
        }
        onReset={() => {
          setSearch("");
          setElectionFilter("ALL");
          setPartyFilter("ALL");
          setAcFilter("ALL");
          setActiveFilter("ALL");
          setPage(1);
        }}
        filters={[
          ...(view === "nominations"
            ? [
                {
                  key: "election_id",
                  label: "Filter by election",
                  value: electionFilter,
                  onChange: (v) => {
                    setElectionFilter(v);
                    setPage(1);
                  },
                  options: [
                    { value: "ALL", label: "All Elections" },
                    ...elections.map((e) => ({
                      value: String(e.election_id),
                      label: `${e.election_year} · ${e.election_type}`,
                    })),
                  ],
                },
                {
                  key: "ac_no",
                  label: "Filter by AC",
                  value: acFilter,
                  onChange: (v) => {
                    setAcFilter(v);
                    setPage(1);
                  },
                  options: [
                    { value: "ALL", label: "All Constituencies" },
                    ...acs.map((a) => ({
                      value: String(a.ac_no),
                      label: `AC ${a.ac_no} · ${a.name}`,
                    })),
                  ],
                },
              ]
            : []),
          {
            key: "party_id",
            label: "Filter by party",
            value: partyFilter,
            onChange: (v) => {
              setPartyFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Parties" },
              ...parties.map((p) => ({
                value: String(p.party_id),
                label: `${p.abbreviation || "—"} · ${p.name}`,
              })),
            ],
          },
          ...(view === "candidates"
            ? [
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
              ]
            : []),
        ]}
      />

      <DataTable
        columns={view === "nominations" ? nominationColumns : candidateColumns}
        rows={rows}
        getRowId={(r) =>
          view === "nominations" ? r.nomination_key : r.candidate_id
        }
        loading={loading}
        error={error}
        onRetry={reload}
        emptyTitle={view === "nominations" ? "No nominations found" : "No candidates found"}
        emptyDescription={
          view === "nominations"
            ? "No nominations match the current filters."
            : "No candidates in the master registry yet. An empty table is valid."
        }
        page={page}
        totalPages={totalPages}
        pageSize={pageSize}
        totalItems={total}
        onPageChange={setPage}
        onPageSizeChange={setPageSize}
      />

      <FormDrawer
        open={drawerOpen}
        title={
          drawerMode === "candidate"
            ? isEdit
              ? `Edit Candidate #${form.candidate_id}`
              : "Create Candidate"
            : isEdit
              ? `Edit Nomination ${form.election_id}/${form.ac_no}/${form.candidate_id}`
              : "Create Candidate Nomination"
        }
        subtitle={
          drawerMode === "candidate"
            ? form.party_locked
              ? "Party affiliation is locked because this candidate has nominations."
              : "Creates a candidates master record. Affiliation is optional."
            : isEdit
              ? "Only votes_received is mutable. Composite PK fields are immutable."
              : "Creates a candidate (if needed) and an election_candidates nomination."
        }
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        {drawerMode === "candidate" || !isEdit ? (
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-cand-name">
              Candidate Name
            </label>
            <input
              id="ra-cand-name"
              className="ra-input"
              value={form.candidate_name}
              onChange={(e) => setForm((p) => ({ ...p, candidate_name: e.target.value }))}
              required={!isEdit || drawerMode === "candidate"}
              disabled={drawerMode === "nomination" && isEdit}
            />
          </div>
        ) : null}

        {drawerMode === "nomination" ? (
          <>
            <div className="ra-grid-2">
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-cand-el">
                  election_id
                </label>
                <select
                  id="ra-cand-el"
                  className="ra-select"
                  value={form.election_id}
                  onChange={(e) => setForm((p) => ({ ...p, election_id: e.target.value }))}
                  disabled={isEdit}
                >
                  {elections.map((e) => (
                    <option key={e.election_id} value={e.election_id}>
                      {e.election_year} · {e.election_type}
                    </option>
                  ))}
                </select>
              </div>
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-cand-ac">
                  ac_no
                </label>
                <select
                  id="ra-cand-ac"
                  className="ra-select"
                  value={form.ac_no}
                  onChange={(e) => setForm((p) => ({ ...p, ac_no: e.target.value }))}
                  disabled={isEdit}
                >
                  {acs.map((a) => (
                    <option key={a.ac_no} value={a.ac_no}>
                      AC {a.ac_no} · {a.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            {!isEdit ? (
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-cand-existing">
                  existing candidate_id (optional)
                </label>
                <input
                  id="ra-cand-existing"
                  className="ra-input"
                  value={form.candidate_id}
                  onChange={(e) => setForm((p) => ({ ...p, candidate_id: e.target.value }))}
                  placeholder="Leave blank to create a new candidate from the name above"
                />
              </div>
            ) : null}
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-cand-votes">
                votes_received
              </label>
              <input
                id="ra-cand-votes"
                type="number"
                min="0"
                className="ra-input"
                value={form.votes_received}
                onChange={(e) => setForm((p) => ({ ...p, votes_received: e.target.value }))}
              />
            </div>
          </>
        ) : null}

        {(drawerMode === "candidate" || !isEdit) && !form.party_locked ? (
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-cand-party">
              party_id
            </label>
            <select
              id="ra-cand-party"
              className="ra-select"
              value={form.party_id}
              onChange={(e) => setForm((p) => ({ ...p, party_id: e.target.value }))}
            >
              <option value="">Independent (NULL)</option>
              {parties.map((p) => (
                <option key={p.party_id} value={p.party_id}>
                  {p.abbreviation || "—"} · {p.name}
                </option>
              ))}
            </select>
          </div>
        ) : null}

        {drawerMode === "candidate" ? (
          <CatalogActiveField
            id="ra-cand-active"
            checked={form.is_active}
            onChange={(is_active) => setForm((p) => ({ ...p, is_active }))}
          />
        ) : null}
      </FormDrawer>
    </div>
  );
}
