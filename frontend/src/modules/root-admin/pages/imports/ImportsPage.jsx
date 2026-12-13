import { useCallback, useEffect, useEffectEvent, useMemo, useState } from "react";
import { useServerPagination } from "../../hooks/useServerPagination.js";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportJsonFile, exportRowsAsCsv } from "../../hooks/exportUtils.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import {
  abortImportBatch,
  commitImportBatch,
  createImportBatch,
  exportImportBatches,
  exportStagingRows,
  listImportBatches,
  listImportFilterOptions,
  listStagingRows,
  validateImportBatch,
} from "../../services/rootAdminApi.js";
import SamparkSutraSeedSection from "./SamparkSutraSeedSection.jsx";

const EMPTY_ROWS = [];
const EMPTY_OPTIONS = {
  statuses: ["loading", "validated", "completed", "failed"],
  allowed_statuses: ["loading", "validated", "completed", "failed"],
  elections: [],
};

const SAMPLE_CSV_TEXT = [
  "ac_no,ac_name,booth_no,village,station_name,electors,votes_polled,valid_votes",
  "50,Chhaprauli,101,Kirthal East,Govt Primary School Kirthal,1040,720,715",
  "50,Chhaprauli,101,Kirthal East,Govt Primary School Kirthal Duplicate,980,680,675",
  "999,Unknown AC,102,Unlinked Village,Temp Shed,600,640,630",
].join("\n");

function parseCsvLines(text) {
  const source = /[\r\n]$/.test(text) ? text : text + "\n";
  const field = /("(?:[^"]|"")*"|[^",\r\n]*)(,|\r\n|\r|\n)/gy;
  const records = [];
  let row = [];
  let line = 1;
  let rowLine = 1;
  while (field.lastIndex < source.length) {
    const match = field.exec(source);
    if (!match) throw new Error(`Malformed CSV near line ${line}.`);
    const [, value, delimiter] = match;
    row.push(value.startsWith('"') ? value.slice(1, -1).replaceAll('""', '"') : value.trim());
    line += (value.match(/\r\n|\r|\n/g) || []).length;
    if (delimiter !== ",") {
      if (row.length > 1 || row[0]) records.push({ cells: row, line: rowLine });
      row = [];
      rowLine = ++line;
    }
  }

  const headers = records.shift()?.cells.map((header) => header.trim()) ?? [];
  if (!headers.length || !records.length) throw new Error("CSV requires a header and at least one data row.");
  if (headers.some((header) => !header) || new Set(headers).size !== headers.length) {
    throw new Error("CSV column names must be non-empty and unique.");
  }
  const rows = records.map(({ cells, line: sourceLine }) => {
    if (cells.length !== headers.length) throw new Error(`CSV line ${sourceLine} has the wrong number of fields.`);
    return { values: Object.fromEntries(headers.map((header, index) => [header, cells[index]])), sourceLine };
  });
  return { headers, rows };
}

function statusTone(status) {
  const s = String(status || "").toLowerCase();
  if (s === "validated" || s === "completed" || s === "committed" || s === "completed_with_warnings") {
    return "success";
  }
  if (s === "failed" || s === "aborted") return "danger";
  if (s === "loading" || s === "staging_review") return "info";
  return "neutral";
}

const COMMITTABLE = new Set([
  "validated",
  "staging_review",
  "completed",
  "completed_with_warnings",
]);

export default function ImportsPage() {
  const { pushToast } = useRootAdminToast();

  const [filterOptions, setFilterOptions] = useState(EMPTY_OPTIONS);
  const [schemaNotesFromFilters, setSchemaNotesFromFilters] = useState(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [electionFilter, setElectionFilter] = useState("ALL");
  const [exporting, setExporting] = useState(false);

  const [step, setStep] = useState(1);
  const [electionId, setElectionId] = useState("");
  const [fileName, setFileName] = useState("");
  const [rawHeaders, setRawHeaders] = useState([]);
  const [rawRows, setRawRows] = useState([]);
  const [columnMap, setColumnMap] = useState({
    ac_no: "ac_no",
    booth_no: "booth_no",
    village: "village",
    station_name: "station_name",
    electors: "electors",
    votes_polled: "votes_polled",
    valid_votes: "valid_votes",
    ac_name: "ac_name",
  });
  const [uploading, setUploading] = useState(false);
  const [lastBatch, setLastBatch] = useState(null);
  const [lastValidation, setLastValidation] = useState(null);

  const [inspectBatch, setInspectBatch] = useState(null);
  const [stagingRows, setStagingRows] = useState(EMPTY_ROWS);
  const [stagingTotal, setStagingTotal] = useState(0);
  const [stagingLoading, setStagingLoading] = useState(false);
  const [stagingError, setStagingError] = useState("");
  const [actionBusy, setActionBusy] = useState(false);

  const [commitOpen, setCommitOpen] = useState(false);
  const [commitTarget, setCommitTarget] = useState(null);
  const [commitReason, setCommitReason] = useState("");
  const [commitNotes, setCommitNotes] = useState("");
  const [commitConfirm, setCommitConfirm] = useState(false);
  const [commitBusy, setCommitBusy] = useState(false);

  const loadFilterOptions = useEffectEvent(async () => {
    try {
      const data = await listImportFilterOptions();
      setFilterOptions({
        statuses: data?.statuses || EMPTY_OPTIONS.statuses,
        allowed_statuses: data?.allowed_statuses || EMPTY_OPTIONS.allowed_statuses,
        elections: data?.elections || [],
      });
      if (data?.schema_notes) setSchemaNotesFromFilters(data.schema_notes);
      if (!electionId && data?.elections?.length) {
        setElectionId(String(data.elections[0].election_id));
      }
    } catch {
      // Filter dropdowns are secondary.
    }
  });

  useEffect(() => {
    loadFilterOptions();
  }, []);

  const filterKey = `${search}|${statusFilter}|${electionFilter}`;
  const {
    rows: batches,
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
      listImportBatches({
        q: search || undefined,
        status: statusFilter !== "ALL" ? statusFilter : undefined,
        election_id: electionFilter !== "ALL" ? electionFilter : undefined,
        page: p,
        page_size,
      }),
  });

  const schemaNotes = extra?.schema_notes ?? schemaNotesFromFilters;

  const loadCsvContent = (name, text) => {
    const parsed = parseCsvLines(text);
    setFileName(name);
    setRawHeaders(parsed.headers);
    setRawRows(parsed.rows);
    setColumnMap({
      ac_no: parsed.headers.includes("ac_no") ? "ac_no" : parsed.headers[0] || "",
      booth_no: parsed.headers.includes("booth_no") ? "booth_no" : parsed.headers[1] || "",
      village: parsed.headers.includes("village") ? "village" : "",
      station_name: parsed.headers.includes("station_name")
        ? "station_name"
        : parsed.headers.includes("booth_name")
          ? "booth_name"
          : parsed.headers.includes("station_name_raw")
          ? "station_name_raw"
          : "",
      electors: parsed.headers.includes("electors") ? "electors" : "",
      votes_polled: parsed.headers.includes("votes_polled") ? "votes_polled" : "",
      valid_votes: parsed.headers.includes("valid_votes") ? "valid_votes" : "",
      ac_name: parsed.headers.includes("ac_name") ? "ac_name" : "",
    });
    setLastBatch(null);
    setLastValidation(null);
    setStep(2);
  };

  const handleFileUpload = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    const lower = file.name.toLowerCase();
    if (lower.endsWith(".json") || lower.endsWith(".geojson")) {
      pushToast(
        schemaNotes?.geojson_disabled_reason ||
          "GeoJSON / boundary import is not available. CSV staging only.",
        { type: "error" }
      );
      return;
    }
    try {
      const text = await file.text();
      loadCsvContent(file.name, text);
    } catch (err) {
      pushToast(err?.message || "Unable to parse selected file.", { type: "error" });
    }
  };

  const mappedRows = useMemo(() => {
    return rawRows.map(({ values: row, sourceLine }) => {
      const station = String(row[columnMap.station_name] ?? "").trim();
      return {
        ac_no: String(row[columnMap.ac_no] ?? "").trim() || null,
        ac_name: String(row[columnMap.ac_name] ?? row.ac_name ?? "").trim() || null,
        booth_no: String(row[columnMap.booth_no] ?? "").trim() || null,
        village: String(row[columnMap.village] ?? "").trim() || null,
        station_name_raw: station || null,
        electors: String(row[columnMap.electors] ?? "").trim() || null,
        votes_polled: String(row[columnMap.votes_polled] ?? "").trim() || null,
        valid_votes: String(row[columnMap.valid_votes] ?? "").trim() || null,
        source_line: sourceLine,
        source_metadata: { ...row },
        votes_bjp: row.votes_bjp ?? row.votes_BJP ?? null,
        votes_rld: row.votes_rld ?? row.votes_RLD ?? null,
        votes_other_nota: row.votes_other_nota ?? null,
        votes_itemised: row.votes_itemised ?? null,
        share_bjp: row.share_bjp ?? row.share_BJP ?? null,
        share_rld: row.share_rld ?? row.share_RLD ?? null,
      };
    });
  }, [rawRows, columnMap]);

  const handleUploadToStaging = async () => {
    if (!mappedRows.length) {
      pushToast("No rows to upload.", { type: "error" });
      return;
    }
    setUploading(true);
    try {
      const batch = await createImportBatch({
        election_id: electionId || null,
        source_file: fileName || "upload.csv",
        rows: mappedRows,
      });
      setLastBatch(batch);
      setLastValidation(null);
      pushToast(`Staged batch #${batch.batch_id} (${batch.total_rows} rows, status=${batch.status}).`);
      setStep(3);
      reload();
    } catch (err) {
      pushToast(err?.message || "Upload to staging failed.", { type: "error" });
    } finally {
      setUploading(false);
    }
  };

  const handleValidate = async (batchId) => {
    setActionBusy(true);
    try {
      const result = await validateImportBatch(batchId);
      setLastValidation(result);
      if (result?.batch) setLastBatch(result.batch);
      const s = result?.summary;
      pushToast(
        `Validation: ${s?.valid ?? 0} valid · ${s?.failed ?? 0} failed → ${s?.status || "done"}`
      );
      reload();
      if (inspectBatch?.batch_id === batchId) {
        setInspectBatch(result.batch);
      }
    } catch (err) {
      pushToast(err?.message || "Validation failed.", { type: "error" });
    } finally {
      setActionBusy(false);
    }
  };

  const handleAbort = async (batchId, deleteStaging = false) => {
    setActionBusy(true);
    try {
      await abortImportBatch(batchId, { delete_staging: deleteStaging });
      pushToast(
        deleteStaging
          ? `Aborted batch #${batchId} and deleted staging rows.`
          : `Aborted batch #${batchId}.`
      );
      reload();
      if (inspectBatch?.batch_id === batchId) setInspectBatch(null);
      if (lastBatch?.batch_id === batchId) {
        setLastBatch((prev) => (prev ? { ...prev, status: "aborted" } : prev));
      }
    } catch (err) {
      pushToast(err?.message || "Abort failed.", { type: "error" });
    } finally {
      setActionBusy(false);
    }
  };

  const openCommit = (batch) => {
    setCommitTarget(batch);
    setCommitReason("");
    setCommitNotes("");
    setCommitConfirm(false);
    setCommitOpen(true);
  };

  const handleCommit = async (e) => {
    e.preventDefault();
    if (!commitTarget) return;
    if (!commitConfirm) {
      pushToast("Confirm is required to commit.", { type: "error" });
      return;
    }
    setCommitBusy(true);
    try {
      const result = await commitImportBatch(commitTarget.batch_id, {
        reason: commitReason,
        confirm: true,
        notes: commitNotes || undefined,
      });
      const summary = result?.summary || {};
      const idempotent = summary.idempotent ? " (idempotent)" : "";
      pushToast(
        `Committed batch #${commitTarget.batch_id}${idempotent}: `
          + `${summary.booths_created ?? 0} booths created, `
          + `${summary.booths_updated ?? 0} updated, `
          + `${summary.results_upserted ?? 0} results.`
      );
      if (result?.batch) {
        setLastBatch(result.batch);
        if (inspectBatch?.batch_id === result.batch.batch_id) {
          setInspectBatch(result.batch);
        }
      }
      setCommitOpen(false);
      setCommitTarget(null);
      reload();
    } catch (err) {
      pushToast(err?.message || "Commit failed.", { type: "error" });
      reload();
    } finally {
      setCommitBusy(false);
    }
  };

  const commitAllowed = schemaNotes?.commit_allowed !== false;

  const openInspect = useCallback(async (batch) => {
    setInspectBatch(batch);
    setStagingLoading(true);
    setStagingError("");
    setStagingRows([]);
    setStagingTotal(0);
    try {
      const data = await listStagingRows(batch.batch_id, { page: 1, page_size: 100 });
      setStagingRows(data?.items || []);
      setStagingTotal(Number(data?.total || 0));
    } catch (err) {
      setStagingError(err?.message || "Failed to load staging rows.");
    } finally {
      setStagingLoading(false);
    }
  }, []);

  const handleExportBatches = async () => {
    setExporting(true);
    try {
      const data = await exportImportBatches({
        q: search || undefined,
        status: statusFilter !== "ALL" ? statusFilter : undefined,
        election_id: electionFilter !== "ALL" ? electionFilter : undefined,
        max_rows: 5000,
      });
      exportRowsAsCsv(
        data?.items || [],
        [
          { key: "batch_id", label: "batch_id" },
          { key: "election_id", label: "election_id" },
          { key: "source_file", label: "source_file" },
          { key: "status", label: "status" },
          { key: "total_rows", label: "total_rows" },
          { key: "started_at", label: "started_at" },
        ],
        "import_batches.csv"
      );
      pushToast(
        data?.truncated
          ? `Exported ${data.exported} of ${data.total} batches (truncated).`
          : `Exported ${data?.exported ?? 0} batches.`
      );
    } catch (err) {
      pushToast(err?.message || "Export failed.", { type: "error" });
    } finally {
      setExporting(false);
    }
  };

  const handleExportStaging = async () => {
    if (!inspectBatch) return;
    try {
      const data = await exportStagingRows(inspectBatch.batch_id, { max_rows: 5000 });
      exportJsonFile(data?.items || [], `staging_batch_${inspectBatch.batch_id}.json`);
      pushToast(`Exported ${data?.exported ?? 0} staging rows.`);
    } catch (err) {
      pushToast(err?.message || "Staging export failed.", { type: "error" });
    }
  };

  const batchColumns = [
    { key: "batch_id", label: "batch_id", render: (r) => <span className="ra-code">#{r.batch_id}</span> },
    { key: "source_file", label: "source_file", render: (r) => <strong>{r.source_file || "—"}</strong> },
    {
      key: "status",
      label: "status",
      render: (r) => <StatusBadge tone={statusTone(r.status)}>{r.status}</StatusBadge>,
    },
    {
      key: "counts",
      label: "Rows",
      render: (r) => <span>{r.total_rows ?? 0} staged</span>,
    },
    {
      key: "election_id",
      label: "election_id",
      render: (r) => (r.election_id != null ? <span className="ra-code">#{r.election_id}</span> : "—"),
    },
    {
      key: "started_at",
      label: "Started",
      render: (r) => (r.started_at ? new Date(r.started_at).toLocaleString() : "—"),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
          <button type="button" className="ra-btn ra-btn-sm" onClick={() => openInspect(r)}>
            Staging
          </button>
          <button
            type="button"
            className="ra-btn ra-btn-sm"
            disabled={actionBusy}
            onClick={() => handleValidate(r.batch_id)}
          >
            Validate
          </button>
          <button
            type="button"
            className="ra-btn ra-btn-sm"
            disabled={actionBusy}
            onClick={() => handleAbort(r.batch_id, false)}
          >
            Abort
          </button>
          {commitAllowed && COMMITTABLE.has(String(r.status || "").toLowerCase()) ? (
            <button
              type="button"
              className="ra-btn ra-btn-sm ra-btn-primary"
              disabled={actionBusy || r.election_id == null}
              onClick={() => openCommit(r)}
            >
              Commit
            </button>
          ) : null}
        </div>
      ),
    },
  ];

  const [seedSection, setSeedSection] = useState("form20");

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Bulk Imports</h1>
          <p>
            Upload CSV into <span className="ra-code">staging_election_csv</span>, validate against
            live ACs, then commit into <span className="ra-code">election_booths</span> /{" "}
            <span className="ra-code">booth_results</span>. Production refresh and GeoJSON import
            remain blocked.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn" disabled={exporting || loading} onClick={handleExportBatches}>
            {exporting ? "Exporting…" : "Export Batches CSV"}
          </button>
          <button type="button" className="ra-btn" disabled={loading} onClick={() => reload()}>
            Refresh
          </button>
        </div>
      </div>

      <div style={{ display: "flex", gap: "8px", marginBottom: "16px" }}>
        <button
          type="button"
          className={`ra-btn ${seedSection === "form20" ? "ra-btn-primary" : ""}`}
          onClick={() => setSeedSection("form20")}
        >
          Form 20 Seed
        </button>
        <button
          type="button"
          className={`ra-btn ${seedSection === "sampark_sutra" ? "ra-btn-primary" : ""}`}
          onClick={() => setSeedSection("sampark_sutra")}
        >
          Sampark Sutra Seed
        </button>
      </div>

      {seedSection === "sampark_sutra" && <SamparkSutraSeedSection />}

      {seedSection === "form20" && (
        <>

      {schemaNotes && (
        <div className="ra-alert ra-alert-info">
          Commit allowed: <strong>{String(schemaNotes.commit_allowed)}</strong>
          {" · "}
          Refresh allowed: <strong>{String(schemaNotes.refresh_allowed)}</strong>
          {" · "}
          GeoJSON: <strong>{String(schemaNotes.geojson_import_allowed)}</strong>
          {" · "}
          Statuses: {(schemaNotes.allowed_statuses || []).join(", ")}
        </div>
      )}

      <section className="ra-card">
        <div className="ra-card-header" style={{ flexWrap: "wrap" }}>
          <h2>CSV Import Wizard (Step {step} of 3)</h2>
          <div style={{ display: "flex", gap: "6px" }}>
            {[
              { id: 1, label: "1. File" },
              { id: 2, label: "2. Map & Upload" },
              { id: 3, label: "3. Validate & Commit" },
            ].map((s) => (
              <StatusBadge key={s.id} tone={step === s.id ? "info" : step > s.id ? "success" : "neutral"}>
                {s.label}
              </StatusBadge>
            ))}
          </div>
        </div>

        <div className="ra-card-body" style={{ display: "grid", gap: "14px" }}>
          {step === 1 && (
            <>
              <div className="ra-grid-2">
                <div className="ra-form-field">
                  <label className="ra-form-label" htmlFor="ra-imp-el">Target Election (optional)</label>
                  <select
                    id="ra-imp-el"
                    className="ra-select"
                    value={electionId}
                    onChange={(e) => setElectionId(e.target.value)}
                  >
                    <option value="">— None —</option>
                    {(filterOptions.elections || []).map((e) => (
                      <option key={e.election_id} value={e.election_id}>
                        {e.election_year} · {e.election_name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="ra-form-field">
                  <label className="ra-form-label" htmlFor="ra-imp-file">Select CSV File</label>
                  <input
                    id="ra-imp-file"
                    type="file"
                    accept=".csv,text/csv"
                    className="ra-input"
                    style={{ paddingTop: "5px" }}
                    onChange={handleFileUpload}
                  />
                </div>
              </div>
              <div style={{ display: "flex", gap: "10px", flexWrap: "wrap", alignItems: "center" }}>
                <span style={{ fontSize: "12px", color: "var(--ra-text-secondary)" }}>
                  GeoJSON import is blocked. Or load a sample CSV:
                </span>
                <button
                  type="button"
                  className="ra-btn ra-btn-primary"
                  onClick={() => loadCsvContent("sample_polling_booths.csv", SAMPLE_CSV_TEXT)}
                >
                  Load Sample CSV
                </button>
              </div>
            </>
          )}

          {step === 2 && (
            <>
              <div className="ra-alert ra-alert-info">
                Loaded <strong>{fileName}</strong> ({rawRows.length} rows). Map columns, then upload to staging
                (max 5000). No electoral tables are written yet.
              </div>
              <div className="ra-grid-3">
                {Object.keys(columnMap).map((targetField) => (
                  <div className="ra-form-field" key={targetField}>
                    <label className="ra-form-label">{targetField}</label>
                    <select
                      className="ra-select"
                      value={columnMap[targetField]}
                      onChange={(e) => setColumnMap((p) => ({ ...p, [targetField]: e.target.value }))}
                    >
                      <option value="">— Unmapped —</option>
                      {rawHeaders.map((h) => (
                        <option key={h} value={h}>{h}</option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
              <div style={{ display: "flex", gap: "8px", justifyContent: "flex-end" }}>
                <button type="button" className="ra-btn" onClick={() => setStep(1)}>Back</button>
                <button
                  type="button"
                  className="ra-btn ra-btn-primary"
                  disabled={uploading || !mappedRows.length}
                  onClick={handleUploadToStaging}
                >
                  {uploading ? "Uploading…" : "Upload to Staging →"}
                </button>
              </div>
            </>
          )}

          {step === 3 && lastBatch && (
            <>
              <div className="ra-alert ra-alert-success">
                Staged batch <span className="ra-code">#{lastBatch.batch_id}</span> ·{" "}
                {lastBatch.source_file} · {lastBatch.total_rows} rows · status={" "}
                <StatusBadge tone={statusTone(lastBatch.status)}>{lastBatch.status}</StatusBadge>
              </div>
              {lastValidation?.summary && (
                <div className="ra-alert">
                  Last validation: {lastValidation.summary.valid} valid · {lastValidation.summary.failed} failed
                  {lastValidation.row_errors?.length > 0 && (
                    <ul style={{ margin: "8px 0 0", paddingLeft: "18px" }}>
                      {lastValidation.row_errors.slice(0, 8).map((re) => (
                        <li key={re.staging_id}>
                          line {re.source_line}: {re.errors.join("; ")}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
              <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="ra-btn ra-btn-primary"
                  disabled={actionBusy}
                  onClick={() => handleValidate(lastBatch.batch_id)}
                >
                  Run Dry-Run Validate
                </button>
                <button
                  type="button"
                  className="ra-btn"
                  disabled={actionBusy}
                  onClick={() => openInspect(lastBatch)}
                >
                  Inspect Staging
                </button>
                <button
                  type="button"
                  className="ra-btn"
                  disabled={actionBusy}
                  onClick={() => handleAbort(lastBatch.batch_id, false)}
                >
                  Abort Batch
                </button>
                {commitAllowed && COMMITTABLE.has(String(lastBatch.status || "").toLowerCase()) ? (
                  <button
                    type="button"
                    className="ra-btn ra-btn-primary"
                    disabled={actionBusy || lastBatch.election_id == null}
                    onClick={() => openCommit(lastBatch)}
                  >
                    Commit to Electoral Tables
                  </button>
                ) : null}
                <button
                  type="button"
                  className="ra-btn"
                  onClick={() => {
                    setStep(1);
                    setRawRows([]);
                    setFileName("");
                    setLastBatch(null);
                    setLastValidation(null);
                  }}
                >
                  Start Another
                </button>
              </div>
              {lastBatch.election_id == null && commitAllowed ? (
                <p style={{ fontSize: "12px", color: "var(--ra-text-secondary)", margin: 0 }}>
                  Commit requires a target election_id — re-upload with an election selected.
                </p>
              ) : null}
            </>
          )}
        </div>
      </section>

      <FilterBar
        search={search}
        onSearchChange={(v) => {
          setSearch(v);
          setPage(1);
        }}
        searchPlaceholder="Search batch id / status / source…"
        onReset={() => {
          setSearch("");
          setStatusFilter("ALL");
          setElectionFilter("ALL");
          setPage(1);
        }}
        filters={[
          {
            key: "status",
            label: "Status",
            value: statusFilter,
            onChange: (v) => {
              setStatusFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All statuses" },
              ...(filterOptions.statuses || []).map((s) => ({ value: s, label: s })),
            ],
          },
          {
            key: "election_id",
            label: "Election",
            value: electionFilter,
            onChange: (v) => {
              setElectionFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All elections" },
              ...(filterOptions.elections || []).map((e) => ({
                value: String(e.election_id),
                label: `${e.election_year} · ${e.election_name}`,
              })),
            ],
          },
        ]}
      />

      <DataTable
        columns={batchColumns}
        rows={batches}
        getRowId={(r) => r.batch_id}
        loading={loading}
        error={error}
        onRetry={() => reload()}
        emptyTitle="No import batches"
        emptyDescription="Upload a CSV to create a staging batch."
        page={page}
        totalPages={totalPages}
        pageSize={pageSize}
        totalItems={total}
        onPageChange={setPage}
        onPageSizeChange={setPageSize}
      />

      <FormDrawer
        open={Boolean(inspectBatch)}
        title={`Staging Rows · Batch #${inspectBatch?.batch_id ?? ""}`}
        subtitle={inspectBatch?.source_file}
        size="lg"
        onClose={() => setInspectBatch(null)}
      >
        <div style={{ display: "flex", gap: "8px", marginBottom: "12px", flexWrap: "wrap" }}>
          <button
            type="button"
            className="ra-btn ra-btn-sm"
            disabled={actionBusy || !inspectBatch}
            onClick={() => inspectBatch && handleValidate(inspectBatch.batch_id)}
          >
            Validate
          </button>
          <button type="button" className="ra-btn ra-btn-sm" onClick={handleExportStaging}>
            Export JSON
          </button>
          <button
            type="button"
            className="ra-btn ra-btn-sm"
            disabled={actionBusy || !inspectBatch}
            onClick={() => inspectBatch && handleAbort(inspectBatch.batch_id, true)}
          >
            Abort + Delete Staging
          </button>
          {commitAllowed
            && inspectBatch
            && COMMITTABLE.has(String(inspectBatch.status || "").toLowerCase()) ? (
            <button
              type="button"
              className="ra-btn ra-btn-sm ra-btn-primary"
              disabled={actionBusy || inspectBatch.election_id == null}
              onClick={() => openCommit(inspectBatch)}
            >
              Commit
            </button>
          ) : null}
          <span style={{ fontSize: "12px", color: "var(--ra-text-secondary)", alignSelf: "center" }}>
            {stagingTotal} row{stagingTotal === 1 ? "" : "s"}
          </span>
        </div>
        {stagingLoading ? (
          <div className="ra-state-box"><h3>Loading staging…</h3></div>
        ) : stagingError ? (
          <div className="ra-state-box">
            <h3>Failed to load staging</h3>
            <p>{stagingError}</p>
          </div>
        ) : stagingRows.length === 0 ? (
          <div className="ra-state-box">
            <h3>No staging rows</h3>
            <p>This batch has no rows in staging_election_csv (or they were deleted).</p>
          </div>
        ) : (
          <div className="ra-table-scroll">
            <table className="ra-table">
              <thead>
                <tr>
                  <th>Line</th>
                  <th>AC / Booth</th>
                  <th>Station</th>
                  <th>Electors</th>
                  <th>Votes</th>
                </tr>
              </thead>
              <tbody>
                {stagingRows.map((s) => (
                  <tr key={s.staging_id}>
                    <td><span className="ra-code">{s.source_line ?? "—"}</span></td>
                    <td>AC {s.ac_no || "—"} · #{s.booth_no || "?"}</td>
                    <td>{s.station_name_raw || "—"}</td>
                    <td>{s.electors ?? "—"}</td>
                    <td>{s.votes_polled ?? "—"} / {s.valid_votes ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </FormDrawer>

      <FormDrawer
        open={commitOpen}
        title="Commit import batch"
        subtitle={
          commitTarget
            ? `Batch #${commitTarget.batch_id} · ${commitTarget.source_file || "CSV"}`
            : undefined
        }
        onClose={() => {
          if (!commitBusy) {
            setCommitOpen(false);
            setCommitTarget(null);
          }
        }}
      >
        <form onSubmit={handleCommit} style={{ display: "grid", gap: 12 }}>
          <p style={{ margin: 0, fontSize: 13, color: "var(--ra-text-secondary)" }}>
            Promotes staging rows into{" "}
            <span className="ra-code">election_booths</span> /{" "}
            <span className="ra-code">booth_results</span> for election #
            {commitTarget?.election_id ?? "—"}. Failed commits roll back fully; already-committed
            batches are idempotent.
          </p>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-import-commit-reason">
              Reason (required)
            </label>
            <textarea
              id="ra-import-commit-reason"
              className="ra-input"
              rows={3}
              minLength={3}
              required
              value={commitReason}
              onChange={(e) => setCommitReason(e.target.value)}
              placeholder="Why this batch is being committed to electoral tables…"
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-import-commit-notes">
              Notes (optional)
            </label>
            <textarea
              id="ra-import-commit-notes"
              className="ra-input"
              rows={2}
              value={commitNotes}
              onChange={(e) => setCommitNotes(e.target.value)}
              placeholder="Operator notes stored on the audit row…"
            />
          </div>
          <label className="ra-checkbox-card">
            <input
              type="checkbox"
              checked={commitConfirm}
              onChange={(e) => setCommitConfirm(e.target.checked)}
            />
            <div>
              <strong>Confirm commit</strong>
              <div className="ra-form-hint">
                Writes electoral rows and an audit entry in the same transaction. Staging remains
                for inspection; batch status becomes committed or failed.
              </div>
            </div>
          </label>
          <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
            <button
              type="button"
              className="ra-btn"
              disabled={commitBusy}
              onClick={() => {
                setCommitOpen(false);
                setCommitTarget(null);
              }}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="ra-btn ra-btn-primary"
              disabled={commitBusy || !commitConfirm}
            >
              {commitBusy ? "Committing…" : "Commit Batch"}
            </button>
          </div>
        </form>
      </FormDrawer>
        </>
      )}
    </div>
  );
}
