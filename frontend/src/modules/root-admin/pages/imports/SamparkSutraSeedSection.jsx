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
  const [commitResult, setCommitResult] = useState(null);

  async function callSamparkSutraApi(dryRun) {
    if (!file) return null;
    const form = new FormData();
    form.append("file", file);
    const token = readRootAdminToken();
    const apiBase = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";
    const res = await fetch(
      `${apiBase}/api/root-admin/import-batches/sampark-sutra?dry_run=${dryRun ? "true" : "false"}`,
      {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: form,
      }
    );
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `Request failed (${res.status})`);
    }
    return data;
  }

  async function handleValidate() {
    if (!file) {
      pushToast("Select a .csv or .xlsx file first.", "error");
      return;
    }
    setBusy(true);
    try {
      const data = await callSamparkSutraApi(true);
      setValidationResult(data);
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
    if (!file) return;
    setBusy(true);
    try {
      const data = await callSamparkSutraApi(false);
      setCommitResult(data);
      setStep(3);
      pushToast(`Seeded ${data.inserted} Sampark Sutra records.`, "success");
    } catch (err) {
      pushToast(err.message || "Commit failed", "error");
    } finally {
      setBusy(false);
    }
  }

  function handleDownloadDropped() {
    const rows = validationResult?.dropped_rows || [];
    if (!rows.length) return;
    exportRowsAsCsv("sampark_sutra_dropped_records.csv", rows);
  }

  function handleReset() {
    setStep(1);
    setFile(null);
    setValidationResult(null);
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
          <input
            type="file"
            accept=".csv,.xlsx"
            onChange={(e) => setFile(e.target.files?.[0] || null)}
          />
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
            Valid rows ready to seed: <strong>{validationResult.processed}</strong> · Dropped (missing/invalid):{" "}
            <strong>{validationResult.skipped_invalid}</strong>
          </div>
          <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
            {validationResult.dropped_rows?.length > 0 && (
              <button type="button" className="ra-btn" onClick={handleDownloadDropped}>
                Download Dropped Records CSV ({validationResult.dropped_rows.length})
              </button>
            )}
            <button
              type="button"
              className="ra-btn ra-btn-primary"
              disabled={busy || validationResult.processed === 0}
              onClick={handleCommit}
            >
              {busy ? "Committing..." : `Commit ${validationResult.processed} Valid Rows`}
            </button>
            <button type="button" className="ra-btn" disabled={busy} onClick={handleReset}>
              Start Over
            </button>
          </div>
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
