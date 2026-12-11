import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import {
  fetchDashboardSummary,
  listDataQualityIssues,
} from "../../services/rootAdminApi.js";

function formatShortTime(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export default function DashboardPage() {
  const { data, loading, error, reload } = useRootAdminResource(
    fetchDashboardSummary,
    "dashboard"
  );
  const [topIssues, setTopIssues] = useState([]);
  const [topIssuesError, setTopIssuesError] = useState("");
  const [topIssuesLoading, setTopIssuesLoading] = useState(false);

  const m = data?.metrics || {};
  const wardsAvailable = m.urbanWardsAvailable !== false && data?.availability?.urbanWards !== false;
  const qualityAvailable = m.qualityAvailable === true || data?.availability?.dataQuality === true;

  useEffect(() => {
    if (!data || !qualityAvailable) {
      setTopIssues([]);
      setTopIssuesError("");
      return undefined;
    }
    let cancelled = false;
    setTopIssuesLoading(true);
    setTopIssuesError("");
    listDataQualityIssues({ page: 1, page_size: 5, severity: "ERROR" })
      .then((payload) => {
        if (cancelled) return;
        setTopIssues(Array.isArray(payload?.items) ? payload.items : []);
      })
      .catch((err) => {
        if (cancelled) return;
        setTopIssues([]);
        setTopIssuesError(err?.message || "Unable to load priority findings.");
      })
      .finally(() => {
        if (!cancelled) setTopIssuesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [data, qualityAvailable, m.openQualityIssues]);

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

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Administration Overview</h1>
          <p>
            Live operational summary across centralized users, geography, polling infrastructure, and election datasets.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn" onClick={reload}>
            Refresh
          </button>
          <Link to="/root-admin/users" className="ra-btn ra-btn-primary">
            Manage Users
          </Link>
        </div>
      </div>

      <section className="ra-stats-grid" aria-label="Live metrics">
        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>User Accounts</span>
            <StatusBadge tone="success">LIVE</StatusBadge>
          </div>
          <div className="ra-stat-value">{m.totalUsers}</div>
          <div className="ra-stat-meta">
            <strong>{m.activeUsers}</strong> active · <strong>{m.blockedUsers}</strong> blocked · {m.mustChangePassword} pending rotation
          </div>
        </div>

        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Districts & ACs</span>
            <StatusBadge tone="success">LIVE</StatusBadge>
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
            <StatusBadge tone="success">LIVE</StatusBadge>
          </div>
          <div className="ra-stat-value">{m.villages || 0}</div>
          <div className="ra-stat-meta">
            {m.villages} villages ·{" "}
            {wardsAvailable ? `${m.urbanWards} urban wards` : "urban wards unavailable"} · {m.boundaries} GIS parcels
          </div>
        </div>

        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Stations & Booths</span>
            <StatusBadge tone="success">LIVE</StatusBadge>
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
            <StatusBadge tone="success">LIVE</StatusBadge>
          </div>
          <div className="ra-stat-value">{m.elections}</div>
          <div className="ra-stat-meta">
            {m.parties} parties · {m.candidates} candidates · {m.boothResults} booth results
          </div>
        </div>

        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Data Quality Issues</span>
            <StatusBadge tone={qualityAvailable ? (m.openQualityIssues > 0 ? "danger" : "success") : "warning"}>
              {qualityAvailable ? (m.openQualityIssues > 0 ? "ACTION" : "CLEAR") : "N/A"}
            </StatusBadge>
          </div>
          <div className="ra-stat-value">{qualityAvailable ? m.openQualityIssues : "—"}</div>
          <div className="ra-stat-meta">
            {qualityAvailable ? (
              <>
                <strong>{m.errorQualityIssues}</strong> critical errors · {m.importBatches} import batches
              </>
            ) : (
              <>Data quality summary unavailable · {m.importBatches} import batches</>
            )}
          </div>
        </div>
      </section>

      <div className="ra-grid-2">
        <section className="ra-card">
          <div className="ra-card-header">
            <h2>Quick Administrative Actions</h2>
            <StatusBadge tone="success">LIVE</StatusBadge>
          </div>
          <div className="ra-card-body" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: "10px" }}>
            <Link to="/root-admin/users" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              + Provision User Account
            </Link>
            <Link to="/root-admin/geography/boundaries" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              Browse GIS Boundaries
            </Link>
            <Link to="/root-admin/geography/districts" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              Manage Districts
            </Link>
            <Link to="/root-admin/geography/constituencies" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              Manage Constituencies
            </Link>
            <Link to="/root-admin/data-quality" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              Review Data Quality
            </Link>
            <Link to="/root-admin/audit-logs" className="ra-btn" style={{ justifyContent: "flex-start" }}>
              Inspect Audit Trail
            </Link>
          </div>
        </section>

        <section className="ra-card">
          <div className="ra-card-header">
            <h2>Priority Data Quality Queue</h2>
            {qualityAvailable ? (
              <StatusBadge tone={m.errorQualityIssues > 0 ? "danger" : "success"}>
                {m.errorQualityIssues > 0 ? `${m.errorQualityIssues} ERRORS` : "CLEAR"}
              </StatusBadge>
            ) : (
              <StatusBadge tone="warning">Unavailable</StatusBadge>
            )}
          </div>
          <div className="ra-card-body" style={{ padding: "0" }}>
            {!qualityAvailable ? (
              <div className="ra-state-box" style={{ padding: "24px" }}>
                <p>Data quality findings are unavailable from the live summary API.</p>
              </div>
            ) : topIssuesLoading && topIssues.length === 0 ? (
              <div className="ra-state-box" style={{ padding: "24px" }}>
                <p>Loading critical findings…</p>
              </div>
            ) : topIssuesError ? (
              <div className="ra-state-box" style={{ padding: "24px" }}>
                <p>{topIssuesError}</p>
                <Link to="/root-admin/data-quality" className="ra-btn ra-btn-sm" style={{ marginTop: "12px" }}>
                  Open Data Quality
                </Link>
              </div>
            ) : topIssues.length === 0 ? (
              <div className="ra-state-box" style={{ padding: "24px" }}>
                <p>
                  No critical ERROR findings in the current sample.
                  {m.openQualityIssues > 0
                    ? ` ${m.openQualityIssues} open issues remain across all severities.`
                    : " Queue is clear."}
                </p>
                <Link to="/root-admin/data-quality" className="ra-btn ra-btn-sm" style={{ marginTop: "12px" }}>
                  Open Data Quality
                </Link>
              </div>
            ) : (
              <div className="ra-table-scroll">
                <table className="ra-table">
                  <thead>
                    <tr>
                      <th>Finding</th>
                      <th>Entity</th>
                      <th>Severity</th>
                    </tr>
                  </thead>
                  <tbody>
                    {topIssues.map((issue) => (
                      <tr key={issue.id}>
                        <td>
                          <strong>{issue.category || issue.check_id}</strong>
                          <div style={{ color: "var(--ra-text-muted)", fontSize: "12px" }}>
                            {issue.description}
                          </div>
                        </td>
                        <td>
                          <Link
                            to={issue.target_route || "/root-admin/data-quality"}
                            className="ra-link"
                          >
                            {issue.entity_label || issue.entity_type || "—"}
                          </Link>
                        </td>
                        <td>
                          <StatusBadge tone="danger">{issue.severity || "ERROR"}</StatusBadge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div style={{ padding: "12px 16px", borderTop: "1px solid var(--ra-border)" }}>
                  <Link to="/root-admin/data-quality" className="ra-btn ra-btn-sm">
                    View all {m.openQualityIssues} findings
                  </Link>
                </div>
              </div>
            )}
          </div>
        </section>
      </div>

      <section className="ra-card">
        <div className="ra-card-header">
          <h2>Recent Administrative Activity</h2>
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
              {(data?.recentActivity || []).length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ padding: "24px", color: "var(--ra-text-muted)" }}>
                    No recent audit activity.
                  </td>
                </tr>
              ) : (
                (data?.recentActivity || []).map((entry) => (
                  <tr key={entry.audit_id}>
                    <td style={{ whiteSpace: "nowrap", color: "var(--ra-text-secondary)" }}>
                      {formatShortTime(entry.timestamp || entry.created_at)}
                    </td>
                    <td>
                      <span className="ra-code">{entry.acting_admin || entry.acting_username}</span>
                    </td>
                    <td>
                      <strong>{entry.action}</strong>
                    </td>
                    <td>
                      {entry.entity_label || "—"}{" "}
                      {entry.entity_type ? (
                        <span style={{ color: "var(--ra-text-muted)", fontSize: "11px" }}>
                          ({entry.entity_type})
                        </span>
                      ) : null}
                    </td>
                    <td>
                      <StatusBadge
                        tone={
                          entry.status === "SUCCESS" || entry.outcome === "SUCCESS"
                            ? "success"
                            : entry.status === "WARNING" || entry.outcome === "WARNING"
                              ? "warning"
                              : "danger"
                        }
                      >
                        {entry.status || entry.outcome || "—"}
                      </StatusBadge>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
