import { useState } from "react";
import { Link } from "react-router-dom";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { fetchDashboardSummary, resetAllDemoData } from "../../services/rootAdminApi.js";

function formatShortTime(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export default function DashboardPage() {
  const { data, loading, error, reload } = useRootAdminResource(fetchDashboardSummary);
  const { pushToast } = useRootAdminToast();
  const [confirmReset, setConfirmReset] = useState(false);
  const [resetting, setResetting] = useState(false);

  const handleResetDemo = async () => {
    setResetting(true);
    try {
      await resetAllDemoData();
      setConfirmReset(false);
      pushToast("Synthetic demonstration dataset restored to initial baseline.", { type: "success" });
    } catch (err) {
      pushToast(err?.message || "Reset failed", { type: "error" });
    } finally {
      setResetting(false);
    }
  };

  if (loading && !data) {
    return (
      <div className="ra-stats-grid" aria-busy="true">
        {[1, 2, 3, 4, 5, 6].map((i) => (
          <div key={i} className="ra-stat-card">
            <div className="ra-skeleton-row" style={{ width: "55%" }} />
            <div className="ra-skeleton-row" style={{ width: "35%", height: "28px" }} />
            <div className="ra-skeleton-row" style={{ width: "80%" }} />
          </div>
        ))}
      </div>
    );
  }

  if (error) {
    return (
      <div className="ra-alert ra-alert-error" role="alert">
        {error}{" "}
        <button type="button" className="ra-btn ra-btn-sm" onClick={reload} style={{ marginLeft: "10px" }}>
          Retry
        </button>
      </div>
    );
  }

  const m = data?.metrics || {};

  return (
    <div style={{ display: "grid", gap: "18px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Administration Overview</h1>
          <p>
            Synthetic operational summary across centralized users, geography, polling infrastructure, and election datasets.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn" onClick={() => setConfirmReset(true)}>
            Reset Demo Data
          </button>
          <Link to="/root-admin/users" className="ra-btn ra-btn-primary">
            Manage Users
          </Link>
        </div>
      </div>

      <section className="ra-stats-grid" aria-label="Demonstration metrics">
        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>User Accounts</span>
            <StatusBadge tone="warning">DEMO</StatusBadge>
          </div>
          <div className="ra-stat-value">{m.totalUsers}</div>
          <div className="ra-stat-meta">
            <strong>{m.activeUsers}</strong> active · <strong>{m.blockedUsers}</strong> blocked · {m.mustChangePassword} pending rotation
          </div>
        </div>

        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Districts & ACs</span>
            <StatusBadge tone="warning">DEMO</StatusBadge>
          </div>
          <div className="ra-stat-value">
            {m.districts} / {m.constituencies}
          </div>
          <div className="ra-stat-meta">
            {m.districts} districts · {m.constituencies} assembly constituencies
          </div>
        </div>

        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Villages & Wards</span>
            <StatusBadge tone="warning">DEMO</StatusBadge>
          </div>
          <div className="ra-stat-value">{(m.villages || 0) + (m.urbanWards || 0)}</div>
          <div className="ra-stat-meta">
            {m.villages} villages · {m.urbanWards} urban wards · {m.boundaries} GIS parcels
          </div>
        </div>

        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Stations & Booths</span>
            <StatusBadge tone="warning">DEMO</StatusBadge>
          </div>
          <div className="ra-stat-value">
            {m.pollingStations} / {m.electionBooths}
          </div>
          <div className="ra-stat-meta">
            {m.pollingStations} physical buildings · {m.electionBooths} election booths
          </div>
        </div>

        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Election Datasets</span>
            <StatusBadge tone="warning">DEMO</StatusBadge>
          </div>
          <div className="ra-stat-value">{m.elections}</div>
          <div className="ra-stat-meta">
            {m.parties} parties · {m.candidates} candidates · {m.boothResults} booth results
          </div>
        </div>

        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Data Quality Issues</span>
            <StatusBadge tone={m.openQualityIssues > 0 ? "danger" : "success"}>
              {m.openQualityIssues > 0 ? "ACTION" : "CLEAR"}
            </StatusBadge>
          </div>
          <div className="ra-stat-value">{m.openQualityIssues}</div>
          <div className="ra-stat-meta">
            <strong>{m.errorQualityIssues}</strong> critical errors · {m.importBatches} import batches
          </div>
        </div>
      </section>

      <div className="ra-grid-2">
        <section className="ra-card">
          <div className="ra-card-header">
            <h2>Quick Administrative Actions</h2>
            <StatusBadge tone="info">Prototype</StatusBadge>
          </div>
          <div className="ra-card-body" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: "10px" }}>
            <Link to="/root-admin/users" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              + Provision User Account
            </Link>
            <Link to="/root-admin/geography/boundaries/7001/edit" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              Open GIS Boundary Editor
            </Link>
            <Link to="/root-admin/polling/booths" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              Map Election Booths
            </Link>
            <Link to="/root-admin/imports" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              Launch CSV / GeoJSON Import
            </Link>
            <Link to="/root-admin/data-quality" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              Review Quality Findings ({m.openQualityIssues})
            </Link>
            <Link to="/root-admin/audit-logs" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              Inspect Audit Trail
            </Link>
          </div>
        </section>

        <section className="ra-card">
          <div className="ra-card-header">
            <h2>Priority Data Quality Queue</h2>
            <Link to="/root-admin/data-quality" className="ra-btn ra-btn-sm">
              View All
            </Link>
          </div>
          <div className="ra-card-body" style={{ padding: "0" }}>
            {(data?.topIssues || []).length === 0 ? (
              <div className="ra-state-box" style={{ padding: "24px" }}>
                <p>No unresolved demonstration data quality findings.</p>
              </div>
            ) : (
              <table className="ra-table">
                <tbody>
                  {data.topIssues.map((issue) => (
                    <tr key={issue.id}>
                      <td style={{ width: "86px" }}>
                        <StatusBadge
                          tone={
                            issue.severity === "ERROR"
                              ? "danger"
                              : issue.severity === "WARNING"
                                ? "warning"
                                : "info"
                          }
                        >
                          {issue.severity}
                        </StatusBadge>
                      </td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{issue.entity_label}</div>
                        <div style={{ fontSize: "11.5px", color: "var(--ra-text-secondary)" }}>
                          {issue.description}
                        </div>
                      </td>
                      <td style={{ width: "80px", textAlign: "right" }}>
                        <Link to={issue.target_route} className="ra-btn ra-btn-sm">
                          Inspect
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </section>
      </div>

      <section className="ra-card">
        <div className="ra-card-header">
          <h2>Recent Administrative Activity (Simulated Audit Feed)</h2>
          <Link to="/root-admin/audit-logs" className="ra-btn ra-btn-sm">
            Full Audit Log
          </Link>
        </div>
        <div className="ra-table-scroll">
          <table className="ra-table">
            <thead>
              <tr>
                <th>Timestamp</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Affected Entity</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {(data?.recentActivity || []).map((entry) => (
                <tr key={entry.audit_id}>
                  <td style={{ whiteSpace: "nowrap", color: "var(--ra-text-secondary)" }}>
                    {formatShortTime(entry.timestamp)}
                  </td>
                  <td>
                    <span className="ra-code">{entry.acting_admin}</span>
                  </td>
                  <td>
                    <strong>{entry.action}</strong>
                  </td>
                  <td>
                    {entry.entity_label}{" "}
                    <span style={{ color: "var(--ra-text-muted)", fontSize: "11px" }}>
                      ({entry.entity_type})
                    </span>
                  </td>
                  <td>
                    <StatusBadge
                      tone={
                        entry.status === "SUCCESS"
                          ? "success"
                          : entry.status === "WARNING"
                            ? "warning"
                            : "danger"
                      }
                    >
                      {entry.status}
                    </StatusBadge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <ConfirmDialog
        open={confirmReset}
        title="Reset all demonstration data?"
        message="This restores all synthetic users, geography, GIS boundaries, polling stations, booths, elections, imports, and audit entries back to the initial prototype baseline."
        confirmLabel="Reset Demo State"
        tone="danger"
        busy={resetting}
        onCancel={() => setConfirmReset(false)}
        onConfirm={handleResetDemo}
      />
    </div>
  );
}
