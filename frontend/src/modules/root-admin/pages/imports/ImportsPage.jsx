import { useCallback, useEffect, useEffectEvent, useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportJsonFile, exportRowsAsCsv } from "../../hooks/exportUtils.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import {
  abortImportBatch,
  createImportBatch,
  exportImportBatches,
  exportStagingRows,
  listImportBatches,
  listImportFilterOptions,
  listStagingRows,
  validateImportBatch,
} from "../../services/rootAdminApi.js";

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
  if (s === "validated" || s === "completed") return "success";
  if (s === "failed") return "danger";
  if (s === "loading") return "info";
  return "neutral";
}

export default function ImportsPage() {
  const { pushToast } = useRootAdminToast();

  const [batches, setBatches] = useState(EMPTY_ROWS);
  const [total, setTotal] = useState(0);
  const [filterOptions, setFilterOptions] = useState(EMPTY_OPTIONS);
  const [schemaNotes, setSchemaNotes] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [electionFilter, setElectionFilter] = useState("ALL");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [reloadKey, setReloadKey] = useState(0);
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

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);

  const loadFilterOptions = useEffectEvent(async () => {
    try {
      const data = await listImportFilterOptions();
      setFilterOptions({
        statuses: data?.statuses || EMPTY_OPTIONS.statuses,
        allowed_statuses: data?.allowed_statuses || EMPTY_OPTIONS.allowed_statuses,
        elections: data?.elections || [],
      });
      if (data?.schema_notes) setSchemaNotes(data.schema_notes);
      if (!electionId && data?.elections?.length) {
        setElectionId(String(data.elections[0].election_id));
      }
    } catch {
      // Filter dropdowns are secondary.
    }
  });

  const loadBatches = useEffectEvent(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await listImportBatches({
        q: debouncedSearch || undefined,
        status: statusFilter !== "ALL" ? statusFilter : undefined,
        election_id: electionFilter !== "ALL" ? electionFilter : undefined,
        page,
        page_size: pageSize,
      });
      setBatches(data?.items || []);
      setTotal(Number(data?.total || 0));
      setSchemaNotes(data?.schema_notes || null);
    } catch (err) {
      setBatches([]);
      setTotal(0);
      setError(err?.message || "Failed to load import batches.");
    } finally {
      setLoading(false);
    }
  });

  useEffect(() => {
    loadFilterOptions();
  }, []);

  useEffect(() => {
    loadBatches();
  }, [debouncedSearch, statusFilter, electionFilter, page, pageSize, reloadKey]);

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
      setReloadKey((k) => k + 1);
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
      setReloadKey((k) => k + 1);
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
          : `Aborted batch #${batchId} (status=failed).`
      );
      setReloadKey((k) => k + 1);
      if (inspectBatch?.batch_id === batchId) setInspectBatch(null);
    } catch (err) {
      pushToast(err?.message || "Abort failed.", { type: "error" });
    } finally {
      setActionBusy(false);
    }
  };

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
        q: debouncedSearch || undefined,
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
        </div>
      ),
    },
  ];

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div style={{ display: "grid", gap: "18px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Bulk Imports (Staging)</h1>
          <p>
            Upload CSV into <span className="ra-code">staging_election_csv</span> via{" "}
            <span className="ra-code">import_batches</span>. Validate dry-run against live ACs.
            Promotion to electoral tables and production refresh stay disabled.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn" disabled={exporting || loading} onClick={handleExportBatches}>
            {exporting ? "Exporting…" : "Export Batches CSV"}
          </button>
          <button type="button" className="ra-btn" disabled={loading} onClick={() => setReloadKey((k) => k + 1)}>
            Refresh
          </button>
        </div>
      </div>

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
          <h2>CSV Staging Wizard (Step {step} of 3)</h2>
          <div style={{ display: "flex", gap: "6px" }}>
            {[
              { id: 1, label: "1. File" },
              { id: 2, label: "2. Map & Upload" },
              { id: 3, label: "3. Validate" },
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
              <p style={{ fontSize: "12px", color: "var(--ra-text-secondary)", margin: 0 }}>
                Commit / apply to electoral tables is not available through this console.
              </p>
            </>
          )}
        </div>
      </section>

      <FilterBar>
        <input
          className="ra-input"
          placeholder="Search batch id / status / source…"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
        />
        <select
          className="ra-select"
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value);
            setPage(1);
          }}
        >
          <option value="ALL">All statuses</option>
          {(filterOptions.statuses || []).map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
        <select
          className="ra-select"
          value={electionFilter}
          onChange={(e) => {
            setElectionFilter(e.target.value);
            setPage(1);
          }}
        >
          <option value="ALL">All elections</option>
          {(filterOptions.elections || []).map((e) => (
            <option key={e.election_id} value={e.election_id}>
              {e.election_year} · {e.election_name}
            </option>
          ))}
        </select>
      </FilterBar>

      <DataTable
        columns={batchColumns}
        rows={batches}
        getRowId={(r) => r.batch_id}
        loading={loading}
        error={error}
        onRetry={() => setReloadKey((k) => k + 1)}
      />

      <div style={{ display: "flex", gap: "10px", alignItems: "center", justifyContent: "flex-end" }}>
        <span style={{ fontSize: "12px", color: "var(--ra-text-secondary)" }}>
          {total} batch{total === 1 ? "" : "es"} · page {page}/{totalPages}
        </span>
        <select
          className="ra-select"
          value={pageSize}
          onChange={(e) => {
            setPageSize(Number(e.target.value));
            setPage(1);
          }}
        >
          {[25, 50, 100].map((n) => (
            <option key={n} value={n}>{n}/page</option>
          ))}
        </select>
        <button type="button" className="ra-btn ra-btn-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
          Prev
        </button>
        <button
          type="button"
          className="ra-btn ra-btn-sm"
          disabled={page >= totalPages}
          onClick={() => setPage((p) => p + 1)}
        >
          Next
        </button>
      </div>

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
    </div>
  );
}
