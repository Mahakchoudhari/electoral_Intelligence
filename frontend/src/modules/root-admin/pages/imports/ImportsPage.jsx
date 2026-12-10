import { useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportJsonFile, exportRowsAsCsv } from "../../hooks/exportUtils.js";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { validateGeoJsonGeometry } from "../../services/geometryValidation.js";
import { commitMockImport, listOperationsData } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

const SAMPLE_CSV_TEXT = [
  "ac_no,ac_name,booth_no,village_code,village,area_type,station_name,electors,votes_polled,valid_votes",
  "50,Chhaprauli (Demo),101,UP-50-001,Kirthal East,RURAL,Govt Primary School Kirthal,1040,720,715",
  "50,Chhaprauli (Demo),101,UP-50-001,Kirthal East,RURAL,Govt Primary School Kirthal Duplicate,980,680,675",
  "999,Unknown AC,102,,Unlinked Village,RURAL,Temp Shed,600,640,630",
  "47,Meerut Cantt (Demo),205,,Sadar Bazar North,URBAN,Cantt Board Wing 3,1150,790,782",
].join("\n");

const SAMPLE_GEOJSON_TEXT = JSON.stringify(
  {
    type: "FeatureCollection",
    features: [
      {
        type: "Feature",
        properties: { name: "Kirthal East Demo Parcel", ac_no: 50, v_lgd: 118501 },
        geometry: {
          type: "Polygon",
          coordinates: [
            [
              [77.18, 29.03],
              [77.21, 29.03],
              [77.21, 29.06],
              [77.18, 29.06],
              [77.18, 29.03],
            ],
          ],
        },
      },
      {
        type: "Feature",
        properties: { name: "Broken Unclosed Parcel", ac_no: 999, v_lgd: 118999 },
        geometry: {
          type: "Polygon",
          coordinates: [
            [
              [77.22, 29.03],
              [77.24, 29.03],
              [77.24, 29.05],
            ],
          ],
        },
      },
    ],
  },
  null,
  2
);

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

export default function ImportsPage() {
  const { data, loading, error, reload } = useRootAdminResource(listOperationsData);
  const { pushToast } = useRootAdminToast();

  const batches = data?.importBatches || [];
  const stagingRows = data?.stagingRows ?? EMPTY_ROWS;
  const elections = data?.elections || [];
  const constituencies = data?.acs ?? EMPTY_ROWS;

  const [step, setStep] = useState(1);
  const [importKind, setImportKind] = useState("csv");
  const [electionId, setElectionId] = useState("2");
  const [fileName, setFileName] = useState("");
  const [rawHeaders, setRawHeaders] = useState([]);
  const [rawRows, setRawRows] = useState([]);
  const [geoFeatures, setGeoFeatures] = useState([]);
  const [columnMap, setColumnMap] = useState({
    ac_no: "ac_no",
    booth_no: "booth_no",
    village_code: "village_code",
    station_name: "station_name",
    electors: "electors",
    votes_polled: "votes_polled",
    valid_votes: "valid_votes",
  });
  const [committing, setCommitting] = useState(false);
  const [inspectBatch, setInspectBatch] = useState(null);

  const loadCsvContent = (name, text) => {
    const parsed = parseCsvLines(text);
    setImportKind("csv");
    setFileName(name);
    setRawHeaders(parsed.headers);
    setRawRows(parsed.rows);
    setGeoFeatures([]);
    setColumnMap({
      ac_no: parsed.headers.includes("ac_no") ? "ac_no" : parsed.headers[0] || "",
      booth_no: parsed.headers.includes("booth_no") ? "booth_no" : parsed.headers[1] || "",
      village_code: parsed.headers.includes("village_code") ? "village_code" : "",
      station_name: parsed.headers.includes("station_name") ? "station_name" : "",
      electors: parsed.headers.includes("electors") ? "electors" : "",
      votes_polled: parsed.headers.includes("votes_polled") ? "votes_polled" : "",
      valid_votes: parsed.headers.includes("valid_votes") ? "valid_votes" : "",
    });
    setStep(2);
  };

  const loadGeoJsonContent = (name, text) => {
    const parsed = JSON.parse(text);
    const features =
      parsed.type === "FeatureCollection"
        ? parsed.features || []
        : parsed.type === "Feature"
          ? [parsed]
          : [{ type: "Feature", properties: {}, geometry: parsed }];
    if (!Array.isArray(features) || !features.length) throw new Error("GeoJSON contains no features.");
    setImportKind("geojson");
    setFileName(name);
    setGeoFeatures(features);
    setRawRows([]);
    setStep(3);
  };

  const handleFileUpload = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      const text = await file.text();
      if (file.name.toLowerCase().endsWith(".json") || file.name.toLowerCase().endsWith(".geojson")) {
        loadGeoJsonContent(file.name, text);
      } else {
        loadCsvContent(file.name, text);
      }
    } catch (err) {
      pushToast(err?.message || "Unable to parse selected file.", { type: "error" });
    }
  };

  const validatedPreview = useMemo(() => {
    const knownAcNos = new Set(constituencies.map(({ ac_no }) => String(ac_no)));
    if (importKind === "csv") {
      const seenBooths = new Set();
      return rawRows.map(({ values: row, sourceLine }, idx) => {
        const acNo = String(row[columnMap.ac_no] ?? "").trim();
        const boothNo = String(row[columnMap.booth_no] ?? "").trim();
        const villageCode = String(row[columnMap.village_code] ?? "").trim();
        const stationName = String(row[columnMap.station_name] ?? "").trim();
        const ballotCount = (field) => {
          const value = String(row[columnMap[field]] ?? "").trim();
          return value === "" ? null : Number(value);
        };
        const electors = ballotCount("electors");
        const votesPolled = ballotCount("votes_polled");
        const validVotes = ballotCount("valid_votes");
        const areaType = String(row.area_type || "UNKNOWN").trim().toUpperCase();

        const errors = [];
        const key = `${acNo}:${Number(boothNo)}`;
        if (!acNo || !knownAcNos.has(acNo)) errors.push(`Missing relationship: ac_no "${acNo || "blank"}" not found`);
        if (!Number.isSafeInteger(Number(boothNo)) || Number(boothNo) <= 0) errors.push("Invalid booth_no (must be > 0)");
        else if (seenBooths.has(key)) errors.push(`Duplicate booth_no #${boothNo} in AC ${acNo}`);
        seenBooths.add(key);
        if (!villageCode && areaType !== "URBAN") errors.push("Missing village_code relationship");
        for (const [field, count] of [["electors", electors], ["votes_polled", votesPolled], ["valid_votes", validVotes]]) {
          if (count !== null && (!Number.isSafeInteger(count) || count < 0)) {
            errors.push(`${field} must be a non-negative integer`);
          }
        }
        if (electors !== null && votesPolled !== null && votesPolled > electors) errors.push(`votes_polled (${votesPolled}) > electors (${electors})`);

        if (votesPolled !== null && validVotes !== null && validVotes > votesPolled) errors.push("valid_votes exceeds votes_polled");

        return {
          index: idx + 1,
          source_line: sourceLine,
          ac_no: acNo,
          ac_name: row.ac_name || "",
          booth_no: boothNo,
          village_code: villageCode,
          village: row.village || "",
          area_type: areaType,
          ward_name: row.ward_name || "",
          valid_votes: validVotes,
          station_name: stationName,
          electors,
          votes_polled: votesPolled,
          errors,
        };
      });
    }

    const seenNames = new Set();
    return geoFeatures.map((feat, idx) => {
      const props = feat?.properties || {};
      const name = String(props.name || `Feature #${idx + 1}`);
      const acNo = String(props.ac_no ?? "");
      const geoCheck = validateGeoJsonGeometry(feat?.geometry);
      const errors = [...geoCheck.errors];
      if (!acNo || !knownAcNos.has(acNo)) errors.push(`Missing relationship: ac_no "${acNo || "blank"}" not found`);
      if (seenNames.has(name.toLowerCase())) errors.push(`Duplicate boundary name "${name}"`);
      seenNames.add(name.toLowerCase());

      return {
        index: idx + 1,
        ac_no: acNo,
        name,
        station_name: name,
        geom_type: feat?.geometry?.type || "None",
        vertex_count: geoCheck.vertexCount || 0,
        errors,
      };
    });
  }, [importKind, rawRows, geoFeatures, columnMap, constituencies]);

  const summary = useMemo(() => {
    const total = validatedPreview.length;
    const failed = validatedPreview.filter((r) => r.errors.length > 0).length;
    return { total, valid: total - failed, failed };
  }, [validatedPreview]);

  const handleConfirmImport = async () => {
    setCommitting(true);
    try {
      const batch = await commitMockImport({
        election_id: Number(electionId),
        source_file: fileName || `demo_${importKind}_import`,
        kind: importKind,
        previewRows: validatedPreview,
        summary,
      });
      pushToast(`Recorded mock import batch #${batch.batch_id} (${batch.imported_rows}/${batch.total_rows} valid).`);
      setStep(4);
    } catch (err) {
      pushToast(err?.message || "Import confirmation failed.", { type: "error" });
    } finally {
      setCommitting(false);
    }
  };

  const batchColumns = [
    { key: "batch_id", label: "batch_id", render: (r) => <span className="ra-code">#{r.batch_id}</span> },
    { key: "source_file", label: "source_file", render: (r) => <strong>{r.source_file}</strong> },
    {
      key: "status",
      label: "status",
      render: (r) => (
        <StatusBadge
          tone={r.status === "COMPLETED" ? "success" : r.status === "COMPLETED_WITH_WARNINGS" ? "warning" : "info"}
        >
          {r.status}
        </StatusBadge>
      ),
    },
    {
      key: "counts",
      label: "Rows (Imported / Failed / Total)",
      render: (r) => (
        <span>
          <strong>{r.imported_rows}</strong> ok ·{" "}
          <span style={{ color: r.failed_rows > 0 ? "var(--ra-danger)" : "inherit" }}>{r.failed_rows} failed</span> ·{" "}
          {r.total_rows} total
        </span>
      ),
    },
    {
      key: "started_at",
      label: "Started",
      render: (r) => (r.started_at ? new Date(r.started_at).toLocaleString() : "—"),
    },
    {
      key: "actions",
      label: "Staging",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => setInspectBatch(r)}>
          Inspect Staging
        </button>
      ),
    },
  ];

  const batchStagingRows = useMemo(
    () => (inspectBatch ? stagingRows.filter((s) => s.batch_id === inspectBatch.batch_id) : []),
    [inspectBatch, stagingRows]
  );

  return (
    <div style={{ display: "grid", gap: "18px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Bulk Imports & Synthetic Export</h1>
          <p>
            Client-side CSV & GeoJSON import preview aligned to <span className="ra-code">import_batches</span> and{" "}
            <span className="ra-code">staging_election_csv</span>. Files are never uploaded to a backend.
          </p>
        </div>
        <div className="ra-page-actions">
          <button
            type="button" disabled={loading || Boolean(error)}
            className="ra-btn"
            onClick={() => {
              exportRowsAsCsv(
                batches,
                [
                  { key: "batch_id", label: "batch_id" },
                  { key: "election_id", label: "election_id" },
                  { key: "source_file", label: "source_file" },
                  { key: "status", label: "status" },
                  { key: "total_rows", label: "total_rows" },
                  { key: "imported_rows", label: "imported_rows" },
                  { key: "failed_rows", label: "failed_rows" },
                ],
                "demo_import_batches.csv"
              );
              pushToast("Exported import batches CSV.");
            }}
          >
            Export Batches CSV
          </button>
          <button
            type="button" disabled={loading || Boolean(error)}
            className="ra-btn"
            onClick={() => {
              exportJsonFile(stagingRows, "demo_staging_rows.json");
              pushToast("Exported staging rows JSON.");
            }}
          >
            Export Staging JSON
          </button>
        </div>
      </div>

      <section className="ra-card">
        <div className="ra-card-header" style={{ flexWrap: "wrap" }}>
          <h2>Simulated Import Wizard (Step {step} of 4)</h2>
          <div style={{ display: "flex", gap: "6px" }}>
            {[
              { id: 1, label: "1. File" },
              { id: 2, label: "2. Mapping" },
              { id: 3, label: "3. Validation" },
              { id: 4, label: "4. Summary" },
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
                  <label className="ra-form-label" htmlFor="ra-imp-el">Target Election Dataset</label>
                  <select
                    id="ra-imp-el"
                    className="ra-select"
                    value={electionId}
                    onChange={(e) => setElectionId(e.target.value)}
                  >
                    {elections.map((e) => (
                      <option key={e.election_id} value={e.election_id}>
                        {e.election_year} · {e.election_name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="ra-form-field">
                  <label className="ra-form-label" htmlFor="ra-imp-file">Select Local CSV or GeoJSON File</label>
                  <input
                    id="ra-imp-file"
                    type="file"
                    accept=".csv,.geojson,.json"
                    className="ra-input"
                    style={{ paddingTop: "5px" }}
                    onChange={handleFileUpload}
                  />
                </div>
              </div>
              <div style={{ display: "flex", gap: "10px", flexWrap: "wrap", alignItems: "center" }}>
                <span style={{ fontSize: "12px", color: "var(--ra-text-secondary)" }}>Or load a synthetic test payload:</span>
                <button
                  type="button"
                  className="ra-btn ra-btn-primary"
                  onClick={() => loadCsvContent("sample_polling_booths_demo.csv", SAMPLE_CSV_TEXT)}
                >
                  Load Sample Polling CSV (with errors)
                </button>
                <button
                  type="button"
                  className="ra-btn"
                  onClick={() => loadGeoJsonContent("sample_boundaries_demo.geojson", SAMPLE_GEOJSON_TEXT)}
                >
                  Load Sample GeoJSON (with invalid ring)
                </button>
              </div>
            </>
          )}

          {step === 2 && importKind === "csv" && (
            <>
              <div className="ra-alert ra-alert-info">
                Loaded <strong>{fileName}</strong> ({rawRows.length} rows). Map CSV columns to <span className="ra-code">staging_election_csv</span> fields:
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
                <button type="button" className="ra-btn ra-btn-primary" onClick={() => setStep(3)}>
                  Run Validation Preview →
                </button>
              </div>
            </>
          )}

          {step === 3 && (
            <>
              <div style={{ display: "flex", gap: "10px", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between" }}>
                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                  <StatusBadge tone="neutral">File: {fileName}</StatusBadge>
                  <StatusBadge tone="info">Total: {summary.total}</StatusBadge>
                  <StatusBadge tone="success">Valid: {summary.valid}</StatusBadge>
                  <StatusBadge tone={summary.failed > 0 ? "danger" : "success"}>Issues: {summary.failed}</StatusBadge>
                </div>
                <div style={{ display: "flex", gap: "8px" }}>
                  <button type="button" className="ra-btn" disabled={committing} onClick={() => setStep(importKind === "csv" ? 2 : 1)}>
                    Back
                  </button>
                  <button type="button" className="ra-btn ra-btn-primary" onClick={handleConfirmImport} disabled={committing || loading || !summary.total}>
                    {committing ? "Recording Batch..." : "Confirm Mock Import"}
                  </button>
                </div>
              </div>

              <div className="ra-table-scroll">
                <table className="ra-table">
                  <thead>
                    <tr>
                      <th>Row</th>
                      <th>AC</th>
                      <th>{importKind === "csv" ? "Booth / Station" : "Feature / Geometry"}</th>
                      <th>Status</th>
                      <th>Validation Findings</th>
                    </tr>
                  </thead>
                  <tbody>
                    {validatedPreview.map((item) => (
                      <tr key={item.index}>
                        <td><span className="ra-code">#{item.index}</span></td>
                        <td>{item.ac_no || "—"}</td>
                        <td>
                          {importKind === "csv" ? (
                            <>
                              <strong>Booth #{item.booth_no || "?"}</strong> · {item.station_name || "—"}
                            </>
                          ) : (
                            <>
                              <strong>{item.name}</strong> ({item.geom_type}, {item.vertex_count} pts)
                            </>
                          )}
                        </td>
                        <td>
                          <StatusBadge tone={item.errors.length === 0 ? "success" : "danger"}>
                            {item.errors.length === 0 ? "READY" : "INVALID"}
                          </StatusBadge>
                        </td>
                        <td style={{ color: item.errors.length > 0 ? "var(--ra-danger)" : "var(--ra-success)" }}>
                          {item.errors.length > 0 ? item.errors.join("; ") : "Passed duplicate, FK, and constraint checks"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {step === 4 && (
            <div className="ra-alert ra-alert-success" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "10px" }}>
              <div>
                <strong>Mock Import Confirmed:</strong> Recorded <span className="ra-code">{fileName}</span> ({summary.valid} valid, {summary.failed} flagged) into <span className="ra-code">import_batches</span> as a simulated import batch.
              </div>
              <button type="button" className="ra-btn ra-btn-sm" onClick={() => setStep(1)}>
                Start Another Import
              </button>
            </div>
          )}
        </div>
      </section>

      <DataTable
        columns={batchColumns}
        rows={batches}
        getRowId={(r) => r.batch_id}
        loading={loading && !data}
        error={error}
        onRetry={reload}
      />

      <FormDrawer
        open={Boolean(inspectBatch)}
        title={`Staging Rows · Batch #${inspectBatch?.batch_id ?? ""}`}
        subtitle={inspectBatch?.source_file}
        size="lg"
        onClose={() => setInspectBatch(null)}
      >
        {batchStagingRows.length === 0 ? (
          <div className="ra-state-box">
            <h3>No sample staging rows stored for this batch</h3>
            <p>Run a new import in the wizard above to generate live staging preview records.</p>
          </div>
        ) : (
          <div className="ra-table-scroll">
            <table className="ra-table">
              <thead>
                <tr>
                  <th>Line</th>
                  <th>AC / Booth</th>
                  <th>Station</th>
                  <th>Status</th>
                  <th>validation_error</th>
                </tr>
              </thead>
              <tbody>
                {batchStagingRows.map((s) => (
                  <tr key={s.staging_id}>
                    <td><span className="ra-code">{s.source_line}</span></td>
                    <td>AC {s.ac_no} · #{s.booth_no}</td>
                    <td>{s.station_name_raw}</td>
                    <td>
                      <StatusBadge tone={s.match_status === "MATCHED" ? "success" : s.match_status === "ERROR" ? "danger" : "warning"}>
                        {s.match_status}
                      </StatusBadge>
                    </td>
                    <td style={{ color: s.validation_error ? "var(--ra-danger)" : "inherit" }}>
                      {s.validation_error || "—"}
                    </td>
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
