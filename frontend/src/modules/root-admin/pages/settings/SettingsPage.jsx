import { useEffect, useEffectEvent, useState } from "react";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import {
  changeRootAdminPassword,
  getConsolePreferences,
  getSettingsCapabilities,
  resetConsolePreferences,
  saveConsolePreferences,
} from "../../services/rootAdminApi.js";
import { rootAdminRequest } from "../../services/api/http.js";

const EMPTY_CAPS = null;

function Flag({ ok, label }) {
  return (
    <li style={{ display: "flex", gap: "8px", alignItems: "center" }}>
      <StatusBadge tone={ok ? "success" : "neutral"}>{ok ? "ON" : "OFF"}</StatusBadge>
      <span>{label}</span>
    </li>
  );
}

export default function SettingsPage() {
  const { pushToast } = useRootAdminToast();
  const [prefs, setPrefs] = useState(() => getConsolePreferences());
  const [edits, setEdits] = useState({});
  const [saving, setSaving] = useState(false);
  const [capabilities, setCapabilities] = useState(EMPTY_CAPS);
  const [capsError, setCapsError] = useState("");
  const [capsLoading, setCapsLoading] = useState(true);
  const [actor, setActor] = useState(null);
  const [pwForm, setPwForm] = useState({
    current_password: "",
    new_password: "",
    confirm_password: "",
  });
  const [pwSaving, setPwSaving] = useState(false);

  const form = { ...prefs, ...edits };

  const loadCapabilities = useEffectEvent(async () => {
    setCapsLoading(true);
    setCapsError("");
    try {
      const data = await getSettingsCapabilities();
      setCapabilities(data?.capabilities || null);
    } catch (err) {
      setCapabilities(null);
      setCapsError(err?.message || "Failed to load capability metadata.");
    } finally {
      setCapsLoading(false);
    }
  });

  const loadActor = useEffectEvent(async () => {
    try {
      const me = await rootAdminRequest("/api/root-admin/me");
      setActor({
        username: me?.username || me?.root_admin_username || "—",
        root_admin_id: me?.root_admin_id ?? null,
        role: me?.role || "root_admin",
      });
    } catch {
      setActor(null);
    }
  });

  useEffect(() => {
    loadCapabilities();
    loadActor();
  }, []);

  const handleSave = (e) => {
    e.preventDefault();
    setSaving(true);
    try {
      const saved = saveConsolePreferences(edits);
      setPrefs(saved);
      setEdits({});
      pushToast("Saved browser-local console preferences.");
    } catch (err) {
      pushToast(err?.message || "Failed to save preferences.", { type: "error" });
    } finally {
      setSaving(false);
    }
  };

  const handleResetPrefs = () => {
    const cleared = resetConsolePreferences();
    setPrefs(cleared);
    setEdits({});
    pushToast("Browser-local preferences restored to defaults.");
  };

  const handleChangePassword = async (e) => {
    e.preventDefault();
    if (pwForm.new_password !== pwForm.confirm_password) {
      pushToast("New password and confirmation do not match.", { type: "error" });
      return;
    }
    setPwSaving(true);
    try {
      await changeRootAdminPassword({
        current_password: pwForm.current_password,
        new_password: pwForm.new_password,
      });
      setPwForm({ current_password: "", new_password: "", confirm_password: "" });
      pushToast("Password updated. Session refreshed.");
      await loadActor();
    } catch (err) {
      pushToast(err?.message || "Password change failed.", { type: "error" });
    } finally {
      setPwSaving(false);
    }
  };

  const modules = capabilities?.modules || {};
  const security = capabilities?.security || {};
  const limits = capabilities?.limits || {};
  const importCaps = modules.imports || {};
  const dqCaps = modules.data_quality || {};

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Console Settings</h1>
          <p>
            Browser-local UI preferences and live application capability information from the Root Admin API.
          </p>
        </div>
      </div>

      <div className="ra-grid-2">
        <form className="ra-card" onSubmit={handleSave}>
          <div className="ra-card-header">
            <h2>UI Preferences</h2>
            <StatusBadge tone="info">Browser local</StatusBadge>
          </div>
          <div className="ra-card-body" style={{ display: "grid", gap: "14px" }}>
            <div className="ra-alert ra-alert-info">
              Preferences are stored in this browser only. They do not change server security,
              validation, or database behavior.
            </div>

            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-set-page">Default page size</label>
              <select
                id="ra-set-page"
                className="ra-select"
                value={form.default_page_size ?? 25}
                onChange={(e) =>
                  setEdits((p) => ({ ...p, default_page_size: Number(e.target.value) }))
                }
              >
                {[10, 25, 50, 100].map((n) => (
                  <option key={n} value={n}>{n} rows</option>
                ))}
              </select>
            </div>

            <label className="ra-checkbox-card">
              <input
                type="checkbox"
                checked={Boolean(form.dense_tables)}
                onChange={(e) => setEdits((p) => ({ ...p, dense_tables: e.target.checked }))}
              />
              <div>
                <strong>Prefer dense tables</strong>
                <div className="ra-form-hint">Hint for future table density; pages may adopt gradually.</div>
              </div>
            </label>

            <label className="ra-checkbox-card">
              <input
                type="checkbox"
                checked={form.confirm_destructive !== false}
                onChange={(e) =>
                  setEdits((p) => ({ ...p, confirm_destructive: e.target.checked }))
                }
              />
              <div>
                <strong>Confirm destructive actions</strong>
                <div className="ra-form-hint">Prompt before abort/delete-style actions when supported.</div>
              </div>
            </label>

            <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
              <button
                type="submit"
                className="ra-btn ra-btn-primary"
                disabled={saving || !Object.keys(edits).length}
              >
                {saving ? "Saving…" : "Save Preferences"}
              </button>
              <button type="button" className="ra-btn" onClick={handleResetPrefs}>
                Reset Local Defaults
              </button>
            </div>
          </div>
        </form>

        <section className="ra-card">
          <div className="ra-card-header">
            <h2>Session & Guardrails</h2>
            <StatusBadge tone="success">Live</StatusBadge>
          </div>
          <div className="ra-card-body" style={{ display: "grid", gap: "12px" }}>
            {actor ? (
              <div className="ra-alert">
                Signed in as <strong>{actor.username}</strong>
                {actor.root_admin_id != null && (
                  <> · <span className="ra-code">#{actor.root_admin_id}</span></>
                )}
                {" · "}
                {actor.role}
              </div>
            ) : (
              <div className="ra-alert">Root Admin session identity unavailable.</div>
            )}

            <ul style={{ margin: 0, paddingLeft: 0, listStyle: "none", display: "grid", gap: "8px" }}>
              <Flag ok={security.credentials_exposed === false} label="Credentials never exposed in Settings" />
              <Flag ok={security.jwt_secrets_exposed === false} label="JWT secrets never exposed" />
              <Flag ok={security.demo_reset_available === false} label="Synthetic data reset unavailable" />
              <Flag ok={security.simulated_latency_available === false} label="Simulated latency removed" />
              <Flag ok={security.mock_audit_toggle_available === false} label="Mock audit toggle removed" />
            </ul>

            <div style={{ fontSize: "12px", color: "var(--ra-text-secondary)" }}>
              Export max rows: {limits.export_max_rows ?? 5000}
              {" · "}
              Import upload max: {limits.import_upload_max_rows ?? 5000}
              {" · "}
              Page size max: {limits.page_size_max ?? 100}
            </div>
          </div>
        </section>
      </div>

      <form className="ra-card" onSubmit={handleChangePassword}>
        <div className="ra-card-header">
          <h2>Change Password</h2>
          <StatusBadge tone="warning">Required when flagged</StatusBadge>
        </div>
        <div className="ra-card-body" style={{ display: "grid", gap: "12px", maxWidth: 420 }}>
          <p className="ra-form-hint" style={{ margin: 0 }}>
            Domain Root Admin APIs return 403 until a flagged account rotates its password.
          </p>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-pw-current">Current password</label>
            <input
              id="ra-pw-current"
              type="password"
              className="ra-input"
              autoComplete="current-password"
              value={pwForm.current_password}
              onChange={(e) => setPwForm((p) => ({ ...p, current_password: e.target.value }))}
              required
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-pw-new">New password</label>
            <input
              id="ra-pw-new"
              type="password"
              className="ra-input"
              autoComplete="new-password"
              minLength={8}
              value={pwForm.new_password}
              onChange={(e) => setPwForm((p) => ({ ...p, new_password: e.target.value }))}
              required
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-pw-confirm">Confirm new password</label>
            <input
              id="ra-pw-confirm"
              type="password"
              className="ra-input"
              autoComplete="new-password"
              minLength={8}
              value={pwForm.confirm_password}
              onChange={(e) => setPwForm((p) => ({ ...p, confirm_password: e.target.value }))}
              required
            />
          </div>
          <button type="submit" className="ra-btn ra-btn-primary" disabled={pwSaving}>
            {pwSaving ? "Updating…" : "Update Password"}
          </button>
        </div>
      </form>

      <section className="ra-card">
        <div className="ra-card-header">
          <h2>Module Capabilities</h2>
          {capsLoading ? (
            <StatusBadge tone="info">Loading…</StatusBadge>
          ) : capsError ? (
            <StatusBadge tone="danger">Error</StatusBadge>
          ) : (
            <StatusBadge tone="success">Contract</StatusBadge>
          )}
        </div>
        <div className="ra-card-body">
          {capsError && <p role="alert">{capsError}</p>}
          {!capsError && (
            <div className="ra-grid-2" style={{ gap: "14px" }}>
              <ul style={{ margin: 0, paddingLeft: 0, listStyle: "none", display: "grid", gap: "8px" }}>
                <Flag ok={!!modules.users?.write} label="Users & roles management" />
                <Flag ok={!!modules.polling_stations?.write} label="Polling stations write" />
                <Flag ok={!!modules.elections?.write} label="Elections / parties / candidates write" />
                <Flag ok={!!modules.booth_results?.corrections} label="Booth result corrections enabled" />
                <Flag ok={!!modules.geography?.districts?.create} label="District create (geometry required)" />
                <Flag ok={!!modules.geography?.urban_wards?.available} label="Urban wards available" />
                <Flag ok={!!modules.gis_boundaries?.write} label="GIS boundaries writable" />
                <Flag ok={!!modules.gis_boundaries?.advanced_editing} label="GIS snap / split / merge" />
                <Flag ok={!!modules.gis_boundaries?.versioning && !!modules.gis_boundaries?.rollback} label="GIS versioning & rollback" />
                <Flag ok={modules.audit_logs?.delete === false} label="Audit logs immutable" />
              </ul>
              <ul style={{ margin: 0, paddingLeft: 0, listStyle: "none", display: "grid", gap: "8px" }}>
                <Flag ok={!!importCaps.upload_staging} label="Import CSV → staging" />
                <Flag ok={!!importCaps.validate_dry_run} label="Import dry-run validate" />
                <Flag ok={!!importCaps.commit} label="Import commit enabled" />
                <Flag ok={!!importCaps.abort} label="Import abort enabled" />
                <Flag ok={importCaps.production_refresh === false} label="Production refresh blocked" />
                <Flag ok={importCaps.geojson === false} label="Batch GeoJSON import blocked (use GIS /boundaries/import)" />
                <Flag ok={!!modules.gis_boundaries?.geojson_import} label="GIS GeoJSON import endpoint" />
                <Flag ok={!!dqCaps.resolve_persistent} label="DQ persistent resolve enabled" />
                <Flag ok={dqCaps.fabricated_scores === false} label="No fabricated DQ scores" />
                <Flag ok={!!modules.audit_logs?.entity_filters} label="Audit entity_type/entity_id filters" />
              </ul>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
