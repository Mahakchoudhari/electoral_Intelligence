import { useState } from "react";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportJsonFile } from "../../hooks/exportUtils.js";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import {
  getDemoSnapshotForExport,
  listOperationsData,
  resetAllDemoData,
  updateConsoleSettings,
} from "../../services/rootAdminApi.js";

export default function SettingsPage() {
  const { data, loading, error } = useRootAdminResource(listOperationsData);
  const { pushToast } = useRootAdminToast();

  const [edits, setEdits] = useState({});
  const form = { ...data?.settings, ...edits };
  const [saving, setSaving] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const [resetting, setResetting] = useState(false);

  const handleSave = async (e) => {
    e.preventDefault();
    setSaving(true);
    try {
      await updateConsoleSettings(edits);
      setEdits({});
      pushToast("Saved demonstration console settings.");
    } catch (err) {
      pushToast(err?.message || "Failed to save settings.", { type: "error" });
    } finally {
      setSaving(false);
    }
  };

  const handleReset = async () => {
    setResetting(true);
    try {
      await resetAllDemoData();
      setEdits({});
      setConfirmReset(false);
      pushToast("All synthetic demonstration data restored to initial baseline.");
    } catch (err) {
      pushToast(err?.message || "Reset failed.", { type: "error" });
    } finally {
      setResetting(false);
    }
  };

  return (
    <div style={{ display: "grid", gap: "18px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Console Settings & Demo Controls</h1>
          <p>
            Configure mock service behavior, export the synthetic repository snapshot, or reset demonstration data.
          </p>
        </div>
      </div>

      <div className="ra-grid-2">
        <form className="ra-card" onSubmit={handleSave}>
          <div className="ra-card-header">
            <h2>Mock Service Adapter Preferences</h2>
            <StatusBadge tone="warning">DEMO MODE</StatusBadge>
          </div>
          <div className="ra-card-body" style={{ display: "grid", gap: "14px" }}>
            {error && <p role="alert">{error}</p>}
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-set-lat">Simulated API Latency (ms)</label>
              <select
                id="ra-set-lat"
                className="ra-select"
                value={form.simulated_latency_ms ?? 140}
                onChange={(e) => setEdits((p) => ({ ...p, simulated_latency_ms: Number(e.target.value) }))}
                disabled={loading}
              >
                <option value={0}>0 ms (Instant)</option>
                <option value={140}>140 ms (Realistic local API)</option>
                <option value={500}>500 ms (Test loading skeletons)</option>
              </select>
            </div>

            <label className="ra-checkbox-card">
              <input
                type="checkbox"
                checked={Boolean(form.auto_audit_enabled)}
                onChange={(e) => setEdits((p) => ({ ...p, auto_audit_enabled: e.target.checked }))}
              />
              <div>
                <strong>Auto-record simulated audit entries</strong>
                <div className="ra-form-hint">Appends audit trail records for every mock create/update/block/import.</div>
              </div>
            </label>

            <label className="ra-checkbox-card">
              <input
                type="checkbox"
                checked={Boolean(form.strict_geometry_validation)}
                onChange={(e) => setEdits((p) => ({ ...p, strict_geometry_validation: e.target.checked }))}
              />
              <div>
                <strong>Strict SRID 4326 geometry validation</strong>
                <div className="ra-form-hint">Rejects unclosed rings or self-intersecting polygons on GIS save.</div>
              </div>
            </label>

            <div>
              <button type="submit" className="ra-btn ra-btn-primary" disabled={saving || loading || !data || !Object.keys(edits).length}>
                {saving ? "Saving..." : "Save Preferences"}
              </button>
            </div>
          </div>
        </form>

        <section className="ra-card">
          <div className="ra-card-header">
            <h2>Demo State & Architecture Guardrails</h2>
            <StatusBadge tone="success">Protected</StatusBadge>
          </div>
          <div className="ra-card-body" style={{ display: "grid", gap: "12px" }}>
            <div className="ra-alert ra-alert-info">
              <strong>Preserved Security & Architecture Constraints:</strong>
              <ul style={{ margin: "6px 0 0", paddingLeft: "18px", display: "grid", gap: "4px" }}>
                <li>Real Root Admin authentication & token verification preserved (<span className="ra-code">/api/root-admin/*</span>).</li>
                <li>Centralized RBAC (<span className="ra-code">auth_roles</span> / <span className="ra-code">user_role_assignments</span>) with zero AC-level user assignments.</li>
                <li>No Neon writes, no backend edits, no SQLAlchemy/Alembic modifications.</li>
              </ul>
            </div>

            <div style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}>
              <button
                type="button"
                className="ra-btn"
                onClick={() => {
                  exportJsonFile(getDemoSnapshotForExport(), "root_admin_demo_snapshot.json");
                  pushToast("Downloaded synthetic repository snapshot JSON.");
                }}
              >
                Export Full Demo Snapshot
              </button>
              <button
                type="button"
                className="ra-btn ra-btn-danger"
                onClick={() => setConfirmReset(true)}
              >
                Reset All Demo Data
              </button>
            </div>
          </div>
        </section>
      </div>

      <ConfirmDialog
        open={confirmReset}
        title="Reset all demonstration data?"
        message="This will clear all browser-local mock edits and restore the initial synthetic dataset."
        confirmLabel="Reset Demo Data"
        tone="danger"
        busy={resetting}
        onCancel={() => setConfirmReset(false)}
        onConfirm={handleReset}
      />
    </div>
  );
}
