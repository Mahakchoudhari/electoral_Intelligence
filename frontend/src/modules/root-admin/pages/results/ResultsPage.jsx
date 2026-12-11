import { useCallback, useEffect, useEffectEvent, useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportRowsAsCsv } from "../../hooks/exportUtils.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import {
  CORRECTABLE_FIELDS,
  correctBoothResult,
  exportBoothResults,
  getBoothResult,
  listBoothResultCorrections,
  listBoothResults,
  listResultFilterOptions,
} from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];
const EMPTY_OPTIONS = { elections: [], constituencies: [] };

const FIELD_LABELS = {
  electors: "electors",
  votes_polled: "votes_polled",
  valid_votes: "valid_votes",
  votes_other_nota: "votes_other_nota",
  votes_bjp: "votes_bjp (BJP)",
  votes_rld: "votes_rld (RLD)",
  votes_samajwadi: "votes_samajwadi (SP)",
  votes_bsp: "votes_bsp (BSP)",
  votes_inc: "votes_inc (INC)",
  votes_aap: "votes_aap (AAP)",
  votes_aimim: "votes_aimim (AIMIM)",
  votes_ind: "votes_ind (IND)",
  votes_asp: "votes_asp (ASP)",
  votes_nota: "votes_nota (NOTA)",
};

function formatVotes(value) {
  if (value == null) return "—";
  return Number(value).toLocaleString();
}

function buildCorrectionDraft(detail) {
  const draft = {};
  for (const field of CORRECTABLE_FIELDS) {
    const current = detail?.[field];
    draft[field] = current == null ? "" : String(current);
  }
  return draft;
}

function buildExpectedSnapshot(detail) {
  const expected = {};
  for (const field of CORRECTABLE_FIELDS) {
    expected[field] = detail?.[field] ?? null;
  }
  return expected;
}

export default function ResultsPage() {
  const { pushToast } = useRootAdminToast();
  const [rows, setRows] = useState(EMPTY_ROWS);
  const [total, setTotal] = useState(0);
  const [schemaNotes, setSchemaNotes] = useState(null);
  const [filterOptions, setFilterOptions] = useState(EMPTY_OPTIONS);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [electionFilter, setElectionFilter] = useState("ALL");
  const [acFilter, setAcFilter] = useState("ALL");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [reloadKey, setReloadKey] = useState(0);
  const [exporting, setExporting] = useState(false);

  const [inspectOpen, setInspectOpen] = useState(false);
  const [inspectLoading, setInspectLoading] = useState(false);
  const [inspectError, setInspectError] = useState("");
  const [inspectDetail, setInspectDetail] = useState(null);

  const [correctMode, setCorrectMode] = useState(false);
  const [correctionDraft, setCorrectionDraft] = useState({});
  const [correctionReason, setCorrectionReason] = useState("");
  const [correctionConfirm, setCorrectionConfirm] = useState(false);
  const [correctionError, setCorrectionError] = useState("");
  const [savingCorrection, setSavingCorrection] = useState(false);
  const [history, setHistory] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);

  const loadFilterOptions = useEffectEvent(async () => {
    try {
      const data = await listResultFilterOptions();
      setFilterOptions({
        elections: data?.elections || [],
        constituencies: data?.constituencies || [],
      });
      if (data?.schema_notes) setSchemaNotes(data.schema_notes);
    } catch {
      // Filter dropdowns are secondary; list error surfaces separately.
    }
  });

  const loadResults = useEffectEvent(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await listBoothResults({
        q: debouncedSearch || undefined,
        election_id: electionFilter !== "ALL" ? electionFilter : undefined,
        ac_no: acFilter !== "ALL" ? acFilter : undefined,
        page,
        page_size: pageSize,
      });
      setRows(data?.items || []);
      setTotal(Number(data?.total || 0));
      setSchemaNotes(data?.schema_notes || null);
    } catch (err) {
      setRows([]);
      setTotal(0);
      setError(err?.message || "Failed to load booth results.");
    } finally {
      setLoading(false);
    }
  });

  useEffect(() => {
    loadFilterOptions();
  }, []);

  useEffect(() => {
    loadResults();
  }, [debouncedSearch, electionFilter, acFilter, page, pageSize, reloadKey]);

  const reload = useCallback(() => setReloadKey((k) => k + 1), []);
  const totalPages = Math.max(1, Math.ceil(total / pageSize) || 1);
  const correctionsAllowed = schemaNotes?.corrections_allowed !== false;

  const resetCorrectionUi = () => {
    setCorrectMode(false);
    setCorrectionDraft({});
    setCorrectionReason("");
    setCorrectionConfirm(false);
    setCorrectionError("");
    setSavingCorrection(false);
    setHistory([]);
  };

  const loadHistory = async (boothId) => {
    setHistoryLoading(true);
    try {
      const data = await listBoothResultCorrections(boothId, { page: 1, page_size: 25 });
      setHistory(data?.items || []);
    } catch {
      setHistory([]);
    } finally {
      setHistoryLoading(false);
    }
  };

  const openInspect = async (row) => {
    setInspectOpen(true);
    setInspectLoading(true);
    setInspectError("");
    setInspectDetail(null);
    resetCorrectionUi();
    try {
      const detail = await getBoothResult(row.booth_id);
      setInspectDetail(detail);
      setCorrectionDraft(buildCorrectionDraft(detail));
      await loadHistory(row.booth_id);
    } catch (err) {
      setInspectError(err?.message || "Failed to load booth result detail.");
    } finally {
      setInspectLoading(false);
    }
  };

  const handleExportCsv = async () => {
    setExporting(true);
    try {
      const data = await exportBoothResults({
        q: debouncedSearch || undefined,
        election_id: electionFilter !== "ALL" ? electionFilter : undefined,
        ac_no: acFilter !== "ALL" ? acFilter : undefined,
        max_rows: 5000,
      });
      const items = data?.items || [];
      exportRowsAsCsv(
        items.map((r) => {
          const partyMap = Object.fromEntries(
            (r.party_votes || []).map((p) => [p.party_key, p.votes])
          );
          return {
            booth_id: r.booth_id,
            election_year: r.election_year,
            election_type: r.election_type,
            ac_no: r.ac_no,
            ac_name: r.ac_name,
            booth_no: r.booth_no,
            electors: r.electors,
            votes_polled: r.votes_polled,
            valid_votes: r.valid_votes,
            turnout_pct: r.turnout_pct,
            votes_other_nota: r.votes_other_nota,
            votes_bjp: partyMap.bjp ?? "",
            votes_rld: partyMap.rld ?? "",
            votes_samajwadi: partyMap.samajwadi ?? "",
            votes_bsp: partyMap.bsp ?? "",
            votes_inc: partyMap.inc ?? "",
            votes_nota: partyMap.nota ?? r.votes_nota ?? "",
          };
        }),
        [
          { key: "booth_id", label: "booth_id" },
          { key: "election_year", label: "election_year" },
          { key: "election_type", label: "election_type" },
          { key: "ac_no", label: "ac_no" },
          { key: "ac_name", label: "ac_name" },
          { key: "booth_no", label: "booth_no" },
          { key: "electors", label: "electors" },
          { key: "votes_polled", label: "votes_polled" },
          { key: "valid_votes", label: "valid_votes" },
          { key: "turnout_pct", label: "turnout_pct" },
          { key: "votes_bjp", label: "votes_bjp" },
          { key: "votes_rld", label: "votes_rld" },
          { key: "votes_samajwadi", label: "votes_samajwadi" },
          { key: "votes_bsp", label: "votes_bsp" },
          { key: "votes_inc", label: "votes_inc" },
          { key: "votes_nota", label: "votes_nota" },
          { key: "votes_other_nota", label: "votes_other_nota" },
        ],
        "booth_results_export.csv"
      );
      const truncated = data?.truncated ? ` (truncated at ${data.max_rows} of ${data.total})` : "";
      pushToast(`Exported ${items.length} booth result row(s)${truncated}.`);
    } catch (err) {
      pushToast(err?.message || "Export failed.");
    } finally {
      setExporting(false);
    }
  };

  const changedFields = useMemo(() => {
    if (!inspectDetail) return [];
    return CORRECTABLE_FIELDS.filter((field) => {
      const draft = correctionDraft[field];
      if (draft === "" || draft == null) return false;
      const next = Number(draft);
      const prev = inspectDetail[field] ?? null;
      return Number.isFinite(next) && next !== prev;
    });
  }, [correctionDraft, inspectDetail]);

  const submitCorrection = async () => {
    setCorrectionError("");
    if (!inspectDetail) return;
    if (!correctionReason.trim()) {
      setCorrectionError("reason is required for booth result corrections.");
      return;
    }
    if (!correctionConfirm) {
      setCorrectionError("Confirm that this correction is verified against source data.");
      return;
    }
    if (changedFields.length === 0) {
      setCorrectionError("Change at least one whitelisted vote/elector field.");
      return;
    }

    const payload = {
      reason: correctionReason.trim(),
      expected: buildExpectedSnapshot(inspectDetail),
    };
    for (const field of changedFields) {
      payload[field] = Number(correctionDraft[field]);
    }

    setSavingCorrection(true);
    try {
      const updated = await correctBoothResult(inspectDetail.booth_id, payload);
      pushToast(`Applied correction to booth_id=${inspectDetail.booth_id}.`);
      setInspectDetail(updated);
      setCorrectionDraft(buildCorrectionDraft(updated));
      setCorrectMode(false);
      setCorrectionReason("");
      setCorrectionConfirm(false);
      await loadHistory(inspectDetail.booth_id);
      reload();
    } catch (err) {
      setCorrectionError(err?.message || "Correction failed.");
    } finally {
      setSavingCorrection(false);
    }
  };

  const topPartySummary = useMemo(() => {
    if (!inspectDetail?.party_votes?.length) return [];
    return [...inspectDetail.party_votes]
      .filter((p) => p.votes != null)
      .sort((a, b) => (b.votes || 0) - (a.votes || 0));
  }, [inspectDetail]);

  const columns = [
    {
      key: "booth_id",
      label: "booth_id",
      sortable: false,
      render: (r) => <span className="ra-code">#{r.booth_id}</span>,
    },
    {
      key: "booth_no",
      label: "Booth / AC",
      sortable: false,
      render: (r) => (
        <div>
          <strong>Booth #{r.booth_no}</strong> ·{" "}
          <StatusBadge tone="info">{r.election_year ?? "—"}</StatusBadge>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            {r.ac_name || `AC ${r.ac_no}`}
          </div>
        </div>
      ),
    },
    {
      key: "electors",
      label: "electors",
      sortable: false,
      render: (r) => formatVotes(r.electors),
    },
    {
      key: "votes_polled",
      label: "votes_polled",
      sortable: false,
      render: (r) => (
        <span>
          {formatVotes(r.votes_polled)}
          {r.turnout_pct != null && (
            <span style={{ color: "var(--ra-text-muted)", fontSize: "11px" }}>
              {" "}
              ({r.turnout_pct}%)
            </span>
          )}
        </span>
      ),
    },
    {
      key: "valid_votes",
      label: "valid_votes",
      sortable: false,
      render: (r) => formatVotes(r.valid_votes),
    },
    {
      key: "votes_nota",
      label: "NOTA",
      sortable: false,
      render: (r) => formatVotes(r.votes_nota),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => openInspect(r)}>
          View / Correct
        </button>
      ),
    },
  ];

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Election Results</h1>
          <p>
            Historical <span className="ra-code">booth_results</span> from wide party vote columns.
            Controlled corrections append <span className="ra-code">booth_result_corrections</span>{" "}
            rows with a mandatory reason. Create and hard-delete remain forbidden.
          </p>
        </div>
        <div className="ra-page-actions">
          <button
            type="button"
            disabled={loading || Boolean(error) || exporting}
            className="ra-btn"
            onClick={handleExportCsv}
          >
            {exporting ? "Exporting…" : "Export CSV"}
          </button>
        </div>
      </div>

      {schemaNotes && (
        <div className="ra-state-box" style={{ padding: "12px 16px" }}>
          <p style={{ margin: 0, fontSize: "13px", color: "var(--ra-text-muted)" }}>
            Vote storage: <strong>{schemaNotes.vote_storage}</strong>
            {" · "}
            Corrections:{" "}
            <strong>{schemaNotes.corrections_allowed ? "enabled" : "disabled"}</strong>
            {" · "}
            Create / Delete: <strong>forbidden</strong>
            {" · "}
            Candidate votes: <strong>unavailable</strong>
            {schemaNotes.export_max_rows != null && (
              <>
                {" · "}
                Export cap: <strong>{schemaNotes.export_max_rows}</strong> rows
              </>
            )}
          </p>
        </div>
      )}

      <FilterBar
        search={search}
        onSearchChange={(v) => {
          setSearch(v);
          setPage(1);
        }}
        searchPlaceholder="Search booth_id, booth_no, or AC name…"
        onReset={() => {
          setSearch("");
          setElectionFilter("ALL");
          setAcFilter("ALL");
          setPage(1);
        }}
        filters={[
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
              ...filterOptions.elections.map((e) => ({
                value: String(e.election_id),
                label: e.election_name || `${e.election_year} · ${e.election_type}`,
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
              ...filterOptions.constituencies.map((a) => ({
                value: String(a.ac_no),
                label: `AC ${a.ac_no} · ${a.name}`,
              })),
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={rows}
        getRowId={(r) => r.booth_id}
        loading={loading}
        error={error}
        onRetry={reload}
        page={page}
        totalPages={totalPages}
        pageSize={pageSize}
        totalItems={total}
        onPageChange={setPage}
        onPageSizeChange={(size) => {
          setPageSize(size);
          setPage(1);
        }}
        emptyTitle="No booth results found"
        emptyDescription="No matching booth_results rows for the current filters."
      />

      <FormDrawer
        open={inspectOpen}
        title={
          inspectDetail
            ? `Booth Result · Booth #${inspectDetail.booth_no ?? inspectDetail.booth_id}`
            : "Booth Result"
        }
        subtitle={
          inspectDetail
            ? `booth_id=${inspectDetail.booth_id} · AC ${inspectDetail.ac_no} · ${inspectDetail.election_year ?? ""} ${inspectDetail.election_type ?? ""}`
            : undefined
        }
        size="lg"
        onClose={() => {
          setInspectOpen(false);
          setInspectDetail(null);
          setInspectError("");
          resetCorrectionUi();
        }}
        onSubmit={correctMode ? submitCorrection : undefined}
        submitting={savingCorrection}
        error={correctionError}
        submitLabel={correctMode ? "Apply correction" : undefined}
      >
        {inspectLoading && <p>Loading detail…</p>}
        {inspectError && (
          <div className="ra-state-box">
            <h3>Unable to load detail</h3>
            <p>{inspectError}</p>
          </div>
        )}
        {!inspectLoading && !inspectError && inspectDetail && (
          <div style={{ display: "grid", gap: "16px" }}>
            <div className="ra-grid-2">
              <div>
                <div className="ra-form-label">electors</div>
                <div>{formatVotes(inspectDetail.electors)}</div>
              </div>
              <div>
                <div className="ra-form-label">votes_polled</div>
                <div>
                  {formatVotes(inspectDetail.votes_polled)}
                  {inspectDetail.turnout_pct != null && ` (${inspectDetail.turnout_pct}%)`}
                </div>
              </div>
              <div>
                <div className="ra-form-label">valid_votes</div>
                <div>{formatVotes(inspectDetail.valid_votes)}</div>
              </div>
              <div>
                <div className="ra-form-label">votes_other_nota</div>
                <div>{formatVotes(inspectDetail.votes_other_nota)}</div>
              </div>
            </div>

            <div>
              <h3 style={{ margin: "0 0 8px", fontSize: "14px" }}>Party-wise vote totals</h3>
              {topPartySummary.length === 0 ? (
                <div className="ra-state-box">
                  <h3>No party vote columns populated</h3>
                  <p>This booth_results row has no non-null wide votes_* values.</p>
                </div>
              ) : (
                <table className="ra-table">
                  <thead>
                    <tr>
                      <th>Party</th>
                      <th>votes</th>
                      <th>share</th>
                    </tr>
                  </thead>
                  <tbody>
                    {topPartySummary.map((p) => (
                      <tr key={p.party_key}>
                        <td>
                          <StatusBadge tone="info">{p.label}</StatusBadge>
                        </td>
                        <td>{formatVotes(p.votes)}</td>
                        <td>
                          {p.share == null
                            ? "—"
                            : `${(Number(p.share) <= 1 ? Number(p.share) * 100 : Number(p.share)).toFixed(2)}%`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            {correctionsAllowed && (
              <div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" }}>
                  <h3 style={{ margin: 0, fontSize: "14px" }}>Controlled correction</h3>
                  <button
                    type="button"
                    className="ra-btn ra-btn-sm"
                    onClick={() => {
                      setCorrectMode((v) => !v);
                      setCorrectionError("");
                      setCorrectionConfirm(false);
                      if (!correctMode) {
                        setCorrectionDraft(buildCorrectionDraft(inspectDetail));
                      }
                    }}
                  >
                    {correctMode ? "Cancel correction" : "Correct votes"}
                  </button>
                </div>
                {correctMode && (
                  <div style={{ display: "grid", gap: "12px", marginTop: "12px" }}>
                    <div className="ra-grid-2">
                      {CORRECTABLE_FIELDS.map((field) => (
                        <div className="ra-form-field" key={field}>
                          <label className="ra-form-label" htmlFor={`ra-corr-${field}`}>
                            {FIELD_LABELS[field] || field}
                          </label>
                          <input
                            id={`ra-corr-${field}`}
                            type="number"
                            min={0}
                            step={1}
                            className="ra-input"
                            value={correctionDraft[field] ?? ""}
                            onChange={(e) =>
                              setCorrectionDraft((p) => ({ ...p, [field]: e.target.value }))
                            }
                          />
                        </div>
                      ))}
                    </div>
                    <div className="ra-form-field">
                      <label className="ra-form-label" htmlFor="ra-corr-reason">
                        reason (required)
                      </label>
                      <textarea
                        id="ra-corr-reason"
                        className="ra-input"
                        rows={3}
                        value={correctionReason}
                        onChange={(e) => setCorrectionReason(e.target.value)}
                        required
                        placeholder="Verified source / transcription fix rationale"
                      />
                    </div>
                    <label style={{ display: "flex", gap: "8px", alignItems: "flex-start", fontSize: "13px" }}>
                      <input
                        type="checkbox"
                        checked={correctionConfirm}
                        onChange={(e) => setCorrectionConfirm(e.target.checked)}
                      />
                      <span>
                        I confirm this correction is verified against source data.{" "}
                        {changedFields.length > 0
                          ? `Fields to update: ${changedFields.join(", ")}.`
                          : "No fields changed yet."}
                      </span>
                    </label>
                  </div>
                )}
              </div>
            )}

            <div>
              <h3 style={{ margin: "0 0 8px", fontSize: "14px" }}>Correction history</h3>
              {historyLoading ? (
                <p>Loading history…</p>
              ) : history.length === 0 ? (
                <div className="ra-state-box">
                  <p style={{ margin: 0 }}>No corrections recorded for this booth yet.</p>
                </div>
              ) : (
                <table className="ra-table">
                  <thead>
                    <tr>
                      <th>When</th>
                      <th>Field</th>
                      <th>Previous</th>
                      <th>New</th>
                      <th>Reason</th>
                      <th>By</th>
                    </tr>
                  </thead>
                  <tbody>
                    {history.map((h) => (
                      <tr key={h.correction_id}>
                        <td>{h.created_at || "—"}</td>
                        <td>
                          <span className="ra-code">{h.field_name}</span>
                        </td>
                        <td>{h.previous_value ?? "—"}</td>
                        <td>{h.new_value ?? "—"}</td>
                        <td>{h.reason}</td>
                        <td>{h.acting_username}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <div className="ra-state-box">
              <h3>Still forbidden</h3>
              <p>
                Creating booth_results rows and hard-deleting historical results remain disabled.
                Candidate-level <span className="ra-code">booth_votes</span> is not in the active
                schema.
              </p>
            </div>
          </div>
        )}
      </FormDrawer>
    </div>
  );
}
