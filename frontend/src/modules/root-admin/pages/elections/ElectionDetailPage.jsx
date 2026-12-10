import { useCallback, useEffect, useEffectEvent, useState } from "react";
import { Link, useParams } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import {
  getElectionDetail,
  listNominations,
} from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function ElectionDetailPage() {
  const { id } = useParams();
  const [detail, setDetail] = useState(null);
  const [nominations, setNominations] = useState(EMPTY_ROWS);
  const [nomTotal, setNomTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);

  const loadDetail = useEffectEvent(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await getElectionDetail(id);
      setDetail(data);
      const noms = await listNominations({
        election_id: id,
        page: 1,
        page_size: 50,
      });
      setNominations(noms?.items || []);
      setNomTotal(Number(noms?.total || 0));
    } catch (err) {
      setDetail(null);
      setNominations([]);
      setNomTotal(0);
      setError(err?.message || "Election not found.");
    } finally {
      setLoading(false);
    }
  });

  useEffect(() => {
    loadDetail();
  }, [id, reloadKey]);

  const reload = useCallback(() => setReloadKey((k) => k + 1), []);

  if (loading && !detail) {
    return (
      <div className="ra-card">
        <div className="ra-card-body">Loading election details...</div>
      </div>
    );
  }

  if (error || !detail?.election) {
    return (
      <div className="ra-card">
        <div className="ra-state-box" role="alert">
          <h3>Election not found</h3>
          <p>{error || "The requested election does not exist."}</p>
          <Link to="/root-admin/elections" className="ra-btn ra-btn-primary">
            Back to Elections
          </Link>
        </div>
      </div>
    );
  }

  const { election } = detail;

  const nomColumns = [
    {
      key: "nomination_key",
      label: "Key",
      render: (r) => <span className="ra-code">{r.nomination_key}</span>,
    },
    {
      key: "candidate_name",
      label: "Candidate",
      render: (r) => <strong>{r.candidate_name || `#${r.candidate_id}`}</strong>,
    },
    {
      key: "party_abbreviation",
      label: "Party",
      render: (r) => (
        <StatusBadge tone="info">{r.party_abbreviation || "IND"}</StatusBadge>
      ),
    },
    {
      key: "ac_name",
      label: "Constituency",
      render: (r) => `AC ${r.ac_no}${r.ac_name ? ` · ${r.ac_name}` : ""}`,
    },
    {
      key: "votes_received",
      label: "votes_received",
      render: (r) =>
        r.votes_received !== null && r.votes_received !== undefined
          ? Number(r.votes_received).toLocaleString()
          : "—",
    },
  ];

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>{election.display_name || election.election_name || `Election #${election.election_id}`}</h1>
          <p>
            <span className="ra-code">election_id={election.election_id}</span> ·{" "}
            <span className="ra-code">{election.election_type}</span> · Year {election.election_year}
            {election.year_type_locked ? (
              <>
                {" "}
                · <StatusBadge tone="warning">year/type locked</StatusBadge>
              </>
            ) : null}
          </p>
        </div>
        <div className="ra-page-actions">
          <Link to="/root-admin/elections" className="ra-btn">
            ← All Elections
          </Link>
          <Link to="/root-admin/results" className="ra-btn ra-btn-primary">
            Inspect Booth Results
          </Link>
          <button type="button" className="ra-btn" onClick={reload}>
            Refresh
          </button>
        </div>
      </div>

      <section className="ra-stats-grid">
        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Election Booths</span>
          </div>
          <div className="ra-stat-value">{election.booth_count ?? detail.booth_count ?? 0}</div>
          <div className="ra-stat-meta">election_booths for this cycle</div>
        </div>
        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Constituencies</span>
          </div>
          <div className="ra-stat-value">{election.ac_count ?? detail.ac_count ?? 0}</div>
          <div className="ra-stat-meta">Distinct AC coverage</div>
        </div>
        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Nominations</span>
          </div>
          <div className="ra-stat-value">
            {election.nomination_count ?? detail.nomination_count ?? 0}
          </div>
          <div className="ra-stat-meta">election_candidates rows</div>
        </div>
        <div className="ra-stat-card">
          <div className="ra-stat-label">
            <span>Booth Results</span>
          </div>
          <div className="ra-stat-value">{election.result_count ?? detail.result_count ?? 0}</div>
          <div className="ra-stat-meta">booth_results linked via booths</div>
        </div>
      </section>

      <section className="ra-card">
        <div className="ra-card-header">
          <h2>
            Candidate Nominations (<span className="ra-code">election_candidates</span>)
          </h2>
          <Link to="/root-admin/candidates" className="ra-btn ra-btn-sm">
            Manage Candidates
          </Link>
        </div>
        <div className="ra-card-body" style={{ paddingTop: 0 }}>
          <p style={{ fontSize: "12px", color: "var(--ra-text-muted)", marginBottom: "12px" }}>
            Composite key <span className="ra-code">(election_id, ac_no, candidate_id)</span>. No
            surrogate election_candidate_id. Showing first {nominations.length} of {nomTotal}.
          </p>
          <DataTable
            columns={nomColumns}
            rows={nominations}
            getRowId={(r) => r.nomination_key}
            emptyTitle="No nominations"
            emptyDescription="No nominations linked to this election. An empty nominations table is valid."
            page={1}
            totalPages={1}
            pageSize={50}
            totalItems={nomTotal}
            onPageChange={() => {}}
            onPageSizeChange={() => {}}
          />
        </div>
      </section>
    </div>
  );
}
