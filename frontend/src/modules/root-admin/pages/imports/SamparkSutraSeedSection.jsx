import { useState } from "react";
import { exportRowsAsCsv } from "../../hooks/exportUtils.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { readRootAdminToken } from "../../../../shared/auth/sessionKeys.js";

export default function SamparkSutraSeedSection() {
  const { pushToast } = useRootAdminToast();
  const [step, setStep] = useState(1);
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [validationResult, setValidationResult] = useState(null);
  const [editableRows, setEditableRows] = useState([]);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [commitResult, setCommitResult] = useState(null);

  const apiBase = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

  async function handleValidate() {
    if (!file) {
      pushToast("Select a .csv or .xlsx file first.", "error");
      return;
    }
    setBusy(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const token = readRootAdminToken();
      const res = await fetch(`${apiBase}/api/root-admin/import-batches/sampark-sutra?dry_run=true`, {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: form,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
      setValidationResult(data);
      setEditableRows(data.valid_rows || []);
      setReviewOpen(false);
      setCommitResult(null);
      setStep(2);
      pushToast(`Validated: ${data.processed} valid, ${data.skipped_invalid} dropped.`, "info");
    } catch (err) {
      pushToast(err.message || "Validation failed", "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleCommit() {
    if (!editableRows.length) return;
    setBusy(true);
    try {
      const token = readRootAdminToken();
      const res = await fetch(`${apiBase}/api/root-admin/import-batches/sampark-sutra/commit-rows`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ rows: editableRows }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
      setCommitResult(data);
      setStep(3);
      pushToast(`Seeded ${data.inserted} Sampark Sutra records.`, "success");
    } catch (err) {
      pushToast(err.message || "Commit failed", "error");
    } finally {
      setBusy(false);
    }
  }

  function handleRowChange(index, field, value) {
    setEditableRows((prev) =>
      prev.map((row, idx) => (idx === index ? { ...row, [field]: value } : row))
    );
  }

  function handleDownloadDropped() {
    const rows = validationResult?.dropped_rows || [];
    if (!rows.length) return;
    const columns = [
      { key: "row", label: "Row" },
      { key: "name", label: "Name" },
      { key: "phone", label: "Phone" },
      { key: "village", label: "Village" },
      { key: "ac", label: "AC" },
      { key: "drop_reason", label: "Drop Reason" },
    ];
    exportRowsAsCsv(rows, columns, "sampark_sutra_dropped_records.csv");
  }

  function handleReset() {
    setStep(1);
    setFile(null);
    setValidationResult(null);
    setEditableRows([]);
    setReviewOpen(false);
    setCommitResult(null);
  }

  return (
    <div className="ra-card">
      <div className="ra-card-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h2>Sampark Sutra Seed Wizard (Step {step} of 3)</h2>
        <div style={{ display: "flex", gap: "8px" }}>
          <span className={`ra-pill ${step === 1 ? "ra-pill-active" : ""}`}>1. File</span>
          <span className={`ra-pill ${step === 2 ? "ra-pill-active" : ""}`}>2. Validate</span>
          <span className={`ra-pill ${step === 3 ? "ra-pill-active" : ""}`}>3. Commit</span>
        </div>
      </div>

      {step === 1 && (
        <div style={{ display: "flex", flexDirection: "column", gap: "12px", paddingTop: "8px" }}>
          <p className="ra-muted">
            Upload a <code>.csv</code> or <code>.xlsx</code> file with mandatory columns:{" "}
            <strong>name</strong>, <strong>phone / mobile</strong>, <strong>village / gram sabha</strong>, and{" "}
            <strong>ac / vidhansabha</strong>.
          </p>
          <input type="file" accept=".csv,.xlsx" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          <div>
            <button type="button" className="ra-btn ra-btn-primary" disabled={!file || busy} onClick={handleValidate}>
              {busy ? "Validating..." : "Validate File"}
            </button>
          </div>
        </div>
      )}

      {step === 2 && validationResult && (
        <div style={{ display: "flex", flexDirection: "column", gap: "12px", paddingTop: "8px" }}>
          <div className="ra-banner ra-banner-info">
            Valid rows ready to seed: <strong>{editableRows.length}</strong> · Dropped (missing/invalid):{" "}
            <strong>{validationResult.skipped_invalid}</strong>
          </div>
          <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
            {editableRows.length > 0 && (
              <button type="button" className="ra-btn" onClick={() => setReviewOpen((v) => !v)}>
                {reviewOpen ? "Hide Validated Rows" : `Review Validated Rows (${editableRows.length})`}
              </button>
            )}
            {validationResult.dropped_rows?.length > 0 && (
              <button type="button" className="ra-btn" onClick={handleDownloadDropped}>
                Download Dropped Records CSV ({validationResult.dropped_rows.length})
              </button>
            )}
            <button
              type="button"
              className="ra-btn ra-btn-primary"
              disabled={busy || editableRows.length === 0}
              onClick={handleCommit}
            >
              {busy ? "Committing..." : `Commit ${editableRows.length} Valid Rows`}
            </button>
            <button type="button" className="ra-btn" disabled={busy} onClick={handleReset}>
              Start Over
            </button>
          </div>

          {reviewOpen && editableRows.length > 0 && (
            <div style={{ maxHeight: "360px", overflow: "auto", border: "1px solid #d1d5db", borderRadius: "8px", padding: "8px" }}>
              <table className="ra-table" style={{ width: "100%", fontSize: "13px" }}>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Name</th>
                    <th>Phone</th>
                    <th>Village</th>
                    <th>AC</th>
                    <th>Father&apos;s Name</th>
                    <th>Age</th>
                    <th>Caste</th>
                  </tr>
                </thead>
                <tbody>
                  {editableRows.map((row, idx) => (
                    <tr key={idx}>
                      <td>{idx + 1}</td>
                      <td>
                        <input
                          type="text"
                          value={row.name}
                          onChange={(e) => handleRowChange(idx, "name", e.target.value)}
                          style={{ width: "140px" }}
                        />
                      </td>
                      <td>
                        <input
                          type="text"
                          value={row.phone}
                          onChange={(e) => handleRowChange(idx, "phone", e.target.value)}
                          style={{ width: "110px" }}
                        />
                      </td>
                      <td>
                        <input
                          type="text"
                          value={row.village}
                          onChange={(e) => handleRowChange(idx, "village", e.target.value)}
                          style={{ width: "130px" }}
                        />
                      </td>
                      <td>
                        <input
                          type="text"
                          value={row.ac}
                          onChange={(e) => handleRowChange(idx, "ac", e.target.value)}
                          style={{ width: "120px" }}
                        />
                      </td>
                      <td>
                        <input
                          type="text"
                          value={row.fathers_name}
                          onChange={(e) => handleRowChange(idx, "fathers_name", e.target.value)}
                          style={{ width: "130px" }}
                        />
                      </td>
                      <td>
                        <input
                          type="text"
                          value={row.age}
                          onChange={(e) => handleRowChange(idx, "age", e.target.value)}
                          style={{ width: "55px" }}
                        />
                      </td>
                      <td>
                        <input
                          type="text"
                          value={row.caste}
                          onChange={(e) => handleRowChange(idx, "caste", e.target.value)}
                          style={{ width: "90px" }}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {step === 3 && commitResult && (
        <div style={{ display: "flex", flexDirection: "column", gap: "12px", paddingTop: "8px" }}>
          <div className="ra-banner ra-banner-success">
            Inserted: <strong>{commitResult.inserted}</strong> · Duplicates ignored:{" "}
            <strong>{commitResult.duplicates_ignored}</strong> · Dropped:{" "}
            <strong>{commitResult.skipped_invalid}</strong>
          </div>
          <div>
            <button type="button" className="ra-btn" onClick={handleReset}>
              Upload Another File
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
