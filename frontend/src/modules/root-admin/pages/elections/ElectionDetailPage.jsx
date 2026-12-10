import { Link, useParams } from "react-router-dom";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { getElectionDetail } from "../../services/rootAdminApi.js";

export default function ElectionDetailPage() {
  const { id } = useParams();
  const { data, loading, error } = useRootAdminResource(() => getElectionDetail(id), id);

  if (loading && !data) {
    return (
      <div className="ra-card">
        <div className="ra-card-body">Loading election details...</div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="ra-card">
        <div className="ra-state-box" role="alert">
          <h3>Election not found</h3>
          <p>{error}</p>
          <Link to="/root-admin/elections" className="ra-btn ra-btn-primary">
            Back to Elections
          </Link>
        </div>
      </div>
    );
  }

  const { election, booths, results, nominations, batches, parties, candidates, acs } = data;
  const partyMap = new Map(parties.map((p) => [p.party_id, p]));
  const candidateMap = new Map(candidates.map((c) => [c.candidate_id, c.name]));
  const acMap = new Map(acs.map((a) => [a.ac_no, a.name]));

  const totalElectors = results.reduce((sum, r) => sum + (r.electors || 0), 0);
  const totalPolled = results.reduce((sum, r) => sum + (r.votes_polled || 0), 0);
  const turnoutPct = totalElectors > 0 ? ((totalPolled / totalElectors) * 100).toFixed(1) : "—";

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>{election.election_name}</h1>
          <p>
            <span className="ra-code">election_id={election.election_id}</span> ·{" "}
            <span className="ra-code">{election.election_type}</span> · Year {election.election_year}
          </p>
        </div>
        <div className="ra-page-actions">
          <Link to="/root-admin/elections" className="ra-btn">
            ← All Elections
          </Link>
          <Link to="/root-admin/results" className="ra-btn ra-btn-primary">
            Inspect Booth Results
          </Link>
        </div>
      </div>

      <section className="ra-stats-grid">
        <div className="ra-stat-card">
          <div className="ra-stat-label"><span>Election Booths</span><StatusBadge tone="warning">DEMO</StatusBadge></div>
          <div className="ra-stat-value">{booths.length}</div>
          <div className="ra-stat-meta">Registered booths in this cycle</div>
        </div>
        <div className="ra-stat-card">
          <div className="ra-stat-label"><span>Candidate Nominations</span><StatusBadge tone="warning">DEMO</StatusBadge></div>
          <div className="ra-stat-value">{nominations.length}</div>
          <div className="ra-stat-meta">Rows in election_candidates</div>
        </div>
        <div className="ra-stat-card">
          <div className="ra-stat-label"><span>Booth Results</span><StatusBadge tone="warning">DEMO</StatusBadge></div>
          <div className="ra-stat-value">{results.length}</div>
          <div className="ra-stat-meta">Sample turnout: {turnoutPct}%</div>
        </div>
        <div className="ra-stat-card">
          <div className="ra-stat-label"><span>Import Batches</span><StatusBadge tone="warning">DEMO</StatusBadge></div>
          <div className="ra-stat-value">{batches.length}</div>
          <div className="ra-stat-meta">Linked import_batches logs</div>
        </div>
      </section>

      <section className="ra-card">
        <div className="ra-card-header">
          <h2>Candidate Nominations (<span className="ra-code">election_candidates</span>)</h2>
          <Link to="/root-admin/candidates" className="ra-btn ra-btn-sm">
            Manage Candidates
          </Link>
        </div>
        {nominations.length === 0 ? (
          <div className="ra-state-box">
            <p>No synthetic nominations linked to this election yet.</p>
          </div>
        ) : (
          <div className="ra-table-scroll">
            <table className="ra-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Candidate</th>
                  <th>Party</th>
                  <th>AC</th>
                  <th>source_candidate_label</th>
                  <th>votes_received</th>
                </tr>
              </thead>
              <tbody>
                {nominations.map((n) => {
                  const party = partyMap.get(n.party_id);
                  return (
                    <tr key={n.election_candidate_id}>
                      <td><span className="ra-code">#{n.election_candidate_id}</span></td>
                      <td><strong>{candidateMap.get(n.candidate_id) || `#${n.candidate_id}`}</strong></td>
                      <td>
                        <StatusBadge tone="info">{party?.abbreviation || "IND"}</StatusBadge>
                      </td>
                      <td>AC {n.ac_no} · {acMap.get(n.ac_no) || ""}</td>
                      <td><span className="ra-code">{n.source_candidate_label}</span></td>
                      <td>{n.votes_received !== null ? n.votes_received.toLocaleString() : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
