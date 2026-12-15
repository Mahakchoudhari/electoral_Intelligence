import { useCallback, useEffect, useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import Pagination from "../../components/Pagination.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { DEFAULT_PAGE_SIZE } from "../../services/api/pagination.js";
import { listConstituencyOptions, listDistrictOptions } from "../../services/api/geographyApi.js";
import * as api from "../../services/api/pollingIdentityApi.js";
import { useJobEventStream } from "../../hooks/useJobEventStream.js";
import { JOB_STREAM_DOMAINS } from "../../hooks/jobStreamDomains.js";

const EMPTY = [];
const BATCH_MAX = 200;

function previewCell(row) {
  const p = row.preview || {};
  if (row.kind === "normalize_station_name") {
    return `${p.before_station_name || "—"} → ${p.after_station_name || "—"}`;
  }
  if (row.kind === "set_booth_name") {
    return `${p.before_booth_name || "(none)"} → ${p.after_booth_name || "—"}`;
  }
  if (row.kind === "set_locality_type") {
    return `${p.before_locality_type || "—"} → ${p.after_locality_type || "—"}`;
  }
  if (row.kind === "link_station_locality") {
    const vn = p.village_name ? ` (${p.village_name})` : "";
    return `village_id → ${p.after_village_id || "—"}${vn}`;
  }
  if (row.kind === "link_booth_locality") {
    return `booth ${p.booth_no || "?"} → vil ${p.after_village_id || "—"} (${p.match_method || "—"})`;
  }
  if (row.kind === "investigate_village_conflict") {
    return `conflict: ${p.original_value || "—"} vs ${p.proposed_value || "?"}`;
  }
  if (row.kind === "unresolved_encoding") {
    return `unresolved: ${p.original_value || "—"}`;
  }
  if (p.decoded_unicode) {
    return `${p.before_station_name || "—"} → ${p.decoded_unicode}`;
  }
  return JSON.stringify(p).slice(0, 120);
}

function encodingLabel(row) {
  const sr = row.evidence?.script_repair;
  if (!sr) return "—";
  return sr.encoding_type || "—";
}

export default function PollingIdentityPage() {
  const { pushToast } = useRootAdminToast();
  const [districts, setDistricts] = useState(EMPTY);
  const [acs, setAcs] = useState(EMPTY);
  const [district, setDistrict] = useState("");
  const [ac, setAc] = useState("");
  const [jobs, setJobs] = useState(EMPTY);
  const [proposals, setProposals] = useState(EMPTY);
  const [proposalsTotal, setProposalsTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [selected, setSelected] = useState(() => new Set());
  const [statusFilter, setStatusFilter] = useState("draft");
  const [reason, setReason] = useState("Identity repair after AC scan review");
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [aiMode, setAiMode] = useState("hybrid");
  const [encodingFilter, setEncodingFilter] = useState("all");

  useEffect(() => {
    let stopped = false;
    listDistrictOptions()
      .then((data) => {
        if (!stopped) setDistricts(data.items || []);
      })
      .catch(() => {
        if (!stopped) setDistricts([]);
      });
    return () => {
      stopped = true;
    };
  }, []);

  useEffect(() => {
    let stopped = false;
    if (!district) {
      setAcs([]);
      return undefined;
    }
    listConstituencyOptions({ district_code: district })
      .then((data) => {
        if (!stopped) setAcs(data.items || []);
      })
      .catch(() => {
        if (!stopped) setAcs([]);
      });
    return () => {
      stopped = true;
    };
  }, [district]);

  const reload = useCallback(async () => {
    if (!ac) {
      setJobs([]);
      setProposals([]);
      setProposalsTotal(0);
      return;
    }
    setError("");
    try {
      const [j, p] = await Promise.all([
        api.listIdentityJobs({ ac_no: ac, limit: 20, summary: true }),
        api.listIdentityProposals({
          ac_no: ac,
          status: statusFilter !== "ALL" ? statusFilter : undefined,
          page,
          page_size: pageSize,
        }),
      ]);
      setJobs(j.items || []);
      setProposals(p.items || []);
      setProposalsTotal(Number(p.total) || 0);
    } catch (err) {
      setError(err?.message || "Failed to load polling identity data");
    }
  }, [ac, statusFilter, page, pageSize]);

  useEffect(() => {
    reload();
  }, [reload]);

  const onJobEvent = useCallback(
    (envelope) => {
      if (envelope?.domain && envelope.domain !== "polling_identity") return;
      const jobId = envelope?.job_id;
      const payload = envelope?.payload || {};
      if (envelope?.type === "job.completed" || envelope?.type === "proposals.batch") {
        reload();
        return;
      }
      if (!jobId) return;
      if (envelope.type === "job.progress" || envelope.type === "job.phase" || envelope.type === "job.started") {
        setJobs((prev) =>
          prev.map((row) =>
            row.job_id === jobId
              ? {
                  ...row,
                  progress: payload.progress ?? row.progress,
                  phase: payload.phase ?? row.phase,
                  status: row.status === "queued" ? "running" : row.status,
                }
              : row
          )
        );
      }
      if (envelope.type === "job.failed" || envelope.type === "job.cancelled") {
        reload();
      }
    },
    [reload]
  );

  const { streamHealthy } = useJobEventStream({
    acNo: ac ? Number(ac) : null,
    domains: JOB_STREAM_DOMAINS,
    onEvent: onJobEvent,
    enabled: Boolean(ac),
  });

  const hasActiveJobs = useMemo(
    () =>
      jobs.some(
        (j) => (j.status === "queued" || j.status === "running") && !j.cancel_requested
      ),
    [jobs]
  );

  useEffect(() => {
    if (!ac || !hasActiveJobs || streamHealthy) return undefined;
    let stopped = false;
    const pollJobs = async () => {
      try {
        const j = await api.listIdentityJobs({
          ac_no: Number(ac),
          limit: 10,
          summary: true,
          active_only: true,
        });
        if (stopped) return;
        const active = j.items || [];
        if (active.length === 0) {
          await reload();
          return;
        }
        setJobs((prev) => {
          const touch = new Map(active.map((row) => [row.job_id, row]));
          const merged = prev.map((row) =>
            touch.has(row.job_id) ? { ...row, ...touch.get(row.job_id) } : row
          );
          for (const row of active) {
            if (!merged.some((m) => m.job_id === row.job_id)) merged.unshift(row);
          }
          return merged;
        });
      } catch {
        /* keep last snapshot on transient poll failures */
      }
    };
    const timer = setInterval(pollJobs, 5000);
    void pollJobs();
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [ac, hasActiveJobs, reload, streamHealthy]);

  useEffect(() => {
    setPage(1);
    setSelected(new Set());
  }, [ac, statusFilter]);

  const previewScan = async () => {
    if (!ac) return;
    setBusy(true);
    setError("");
    try {
      const res = await api.scanPollingIdentityAc(Number(ac));
      pushToast(
        `Scan: ${res.count} findings — encodings: ${JSON.stringify(res.summary?.by_encoding_type || {})}`
      );
    } catch (err) {
      setError(err?.message || "Scan failed");
    } finally {
      setBusy(false);
    }
  };

  const submitJob = async () => {
    if (!ac) {
      setError("Select an AC first");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const job = await api.submitIdentityJob({
        scope_type: "ac",
        ac_no: Number(ac),
        ai_mode: aiMode,
        idempotency_key: `ac-${ac}-${Date.now()}`,
      });
      pushToast(
        job.deduplicated
          ? `Reused queued identity job ${job.job_id}`
          : `Submitted identity job ${job.job_id}`
      );
      await reload();
    } catch (err) {
      setError(err?.message || "Failed to submit identity job");
    } finally {
      setBusy(false);
    }
  };

  const cancelJob = async (jobId) => {
    if (!jobId) return;
    setBusy(true);
    setError("");
    try {
      const job = await api.cancelIdentityJob(jobId);
      pushToast(
        job.status === "cancelled"
          ? `Cancelled job ${job.job_id}`
          : `Cancel requested for job ${job.job_id} (stops on next heartbeat)`
      );
      await reload();
    } catch (err) {
      setError(err?.message || "Failed to cancel identity job");
    } finally {
      setBusy(false);
    }
  };

  const runBatch = async (action) => {
    const ids = [...selected];
    if (!ac || ids.length === 0) {
      setError("Select at least one proposal");
      return;
    }
    const expectedApply = `APPLY AC ${ac}`;
    const expectedRollback = `ROLLBACK AC ${ac}`;
    if ((action === "approve" || action === "apply") && confirmation.trim() !== expectedApply) {
      setError(`Confirmation must be exactly "${expectedApply}"`);
      return;
    }
    if (action === "rollback" && confirmation.trim() !== expectedRollback) {
      setError(`Confirmation must be exactly "${expectedRollback}"`);
      return;
    }
    setBusy(true);
    setError("");
    try {
      let processed = 0;
      for (let i = 0; i < ids.length; i += BATCH_MAX) {
        const proposal_ids = ids.slice(i, i + BATCH_MAX);
        const body = {
          ac_no: Number(ac),
          proposal_ids,
          reason: reason.trim(),
          confirmation: confirmation.trim(),
        };
        if (action === "approve") await api.approveIdentityProposals(body);
        else if (action === "reject")
          await api.rejectIdentityProposals({
            ac_no: Number(ac),
            proposal_ids,
            reason: reason.trim(),
          });
        else if (action === "apply") await api.applyIdentityProposals(body);
        else if (action === "rollback") await api.rollbackIdentityProposals(body);
        processed += proposal_ids.length;
      }
      pushToast(`${action} completed for ${processed} proposal(s)`);
      setSelected(new Set());
      await reload();
    } catch (err) {
      setError(err?.message || `Failed to ${action}`);
    } finally {
      setBusy(false);
    }
  };

  const triggerAcApplyJob = async () => {
    if (!ac) return;
    const expectedApply = `APPLY AC ${ac}`;
    if (confirmation.trim() !== expectedApply) {
      setError(`Confirmation must be exactly "${expectedApply}"`);
      return;
    }
    if (selected.size > BATCH_MAX) {
      setError(`Selection exceeds ${BATCH_MAX}; clear selection and use Apply all AC`);
      return;
    }
    if (selected.size > 0) {
      if (statusFilter === "draft") {
        await runBatch("approve");
        await runBatch("apply");
      } else if (statusFilter === "approved") {
        await runBatch("apply");
      } else {
        setError('Use status "draft" or "approved" when applying a manual selection');
      }
      return;
    }
    if (statusFilter !== "draft" && statusFilter !== "approved") {
      setError('Use proposal status "draft" or "approved" for AC-wide apply');
      return;
    }
    setBusy(true);
    setError("");
    try {
      const mode = statusFilter === "draft" ? "approve_and_apply" : "apply_approved";
      const res = await api.triggerApplyAc({
        ac_no: Number(ac),
        mode,
        reason: reason.trim(),
        confirmation: confirmation.trim(),
      });
      const count = res.counts?.to_apply ?? proposalsTotal;
      pushToast(
        res.deduplicated
          ? `Apply job already running (${res.job_id})`
          : `Queued apply job ${res.job_id} for ${count} proposal(s). Watch Recent jobs.`
      );
      setSelected(new Set());
      await reload();
    } catch (err) {
      setError(err?.message || "Failed to queue AC apply job");
    } finally {
      setBusy(false);
    }
  };

  const visibleProposals = useMemo(() => {
    if (encodingFilter === "all") return proposals;
    if (encodingFilter === "encoded") {
      return proposals.filter((r) => {
        const t = r.evidence?.script_repair?.encoding_type;
        return t && !["readable_english", "unicode_devanagari", "readable_latin"].includes(t);
      });
    }
    return proposals.filter((r) => r.evidence?.script_repair?.encoding_type === encodingFilter);
  }, [proposals, encodingFilter]);

  const toggleRow = (proposalId) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(proposalId)) next.delete(proposalId);
      else next.add(proposalId);
      return next;
    });
  };

  const toggleAllVisible = () => {
    const visibleIds = visibleProposals.map((row) => row.proposal_id);
    const allVisible = visibleIds.length > 0 && visibleIds.every((id) => selected.has(id));
    setSelected((prev) => {
      const next = new Set(prev);
      if (allVisible) {
        visibleIds.forEach((id) => next.delete(id));
      } else {
        visibleIds.forEach((id) => next.add(id));
      }
      return next;
    });
  };

  const columns = [
    { key: "kind", label: "Kind", render: (r) => <span className="ra-code">{r.kind}</span> },
    {
      key: "encoding",
      label: "Encoding",
      render: (r) => <span className="ra-muted">{encodingLabel(r)}</span>,
    },
    { key: "status", label: "Status", render: (r) => r.status },
    {
      key: "confidence",
      label: "Conf.",
      render: (r) => (r.confidence != null ? Number(r.confidence).toFixed(2) : "—"),
    },
    { key: "source", label: "Source" },
    {
      key: "preview",
      label: "Before → After",
      render: (r) => <span className="ra-muted">{previewCell(r)}</span>,
    },
    {
      key: "ids",
      label: "Targets",
      render: (r) => (
        <span className="ra-muted">
          ps={r.ps_id ?? "—"} booth={r.booth_id ?? "—"} vil={r.village_id ?? "—"}
        </span>
      ),
    },
  ];

  return (
    <div className="ra-page">
      <header className="ra-page-header">
        <div>
          <h1>Polling Identity</h1>
          <p className="ra-muted">
            Script repair (Kruti Dev / case corruption), compound-name parsing, and village linking.
            Never rewrites ECI booth_no. Informational proposals (conflicts, unresolved encoding) require manual review.
          </p>
        </div>
      </header>

      {error ? <div className="ra-alert ra-alert-error">{error}</div> : null}

      <section className="ra-panel" style={{ display: "grid", gap: "0.75rem", marginBottom: "1rem" }}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.75rem", alignItems: "end" }}>
          <label className="ra-form-field">
            <span className="ra-form-label">District</span>
            <select
              className="ra-input"
              value={district}
              onChange={(e) => {
                setDistrict(e.target.value);
                setAc("");
                setPage(1);
                setSelected(new Set());
              }}
            >
              <option value="">Select district</option>
              {districts.map((d) => (
                <option key={d.district_code} value={d.district_code}>
                  {d.name} ({d.district_code})
                </option>
              ))}
            </select>
          </label>
          <label className="ra-form-field">
            <span className="ra-form-label">Assembly Constituency</span>
            <select
              className="ra-input"
              value={ac}
              disabled={!district}
              onChange={(e) => {
                setAc(e.target.value);
                setPage(1);
                setSelected(new Set());
              }}
            >
              <option value="">{district ? "Select AC" : "Select a district first"}</option>
              {acs.map((row) => (
                <option key={row.ac_no} value={row.ac_no}>
                  AC {row.ac_no} — {row.name}
                </option>
              ))}
            </select>
          </label>
          <label className="ra-form-field">
            <span className="ra-form-label">AI mode</span>
            <select className="ra-input" value={aiMode} onChange={(e) => setAiMode(e.target.value)}>
              <option value="deterministic">Deterministic</option>
              <option value="hybrid">Hybrid</option>
              <option value="full_ai">Full AI</option>
            </select>
          </label>
          <button type="button" className="ra-btn" disabled={busy || !ac} onClick={previewScan}>
            Preview AC scan
          </button>
          <button type="button" className="ra-btn ra-btn-primary" disabled={busy || !ac} onClick={submitJob}>
            Submit AC Identity Job
          </button>
          <button type="button" className="ra-btn" disabled={busy || !ac} onClick={reload}>
            Refresh
          </button>
        </div>
      </section>

      <section className="ra-panel" style={{ marginBottom: "1rem" }}>
        <h2>Recent jobs</h2>
        {jobs.length === 0 ? (
          <p className="ra-muted">No identity jobs for this AC yet.</p>
        ) : (
          <ul className="ra-list">
            {jobs.map((j) => {
              const cancellable =
                (j.status === "queued" || j.status === "running") && !j.cancel_requested;
              return (
                <li
                  key={j.job_id}
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    gap: "0.5rem",
                    alignItems: "center",
                    marginBottom: "0.35rem",
                  }}
                >
                  <span className="ra-code">{j.job_id}</span>
                  <span>
                    — {j.status}
                    {j.cancel_requested ? " (cancel requested)" : ""} — {j.phase} ({j.progress}%)
                  </span>
                  {cancellable ? (
                    <button
                      type="button"
                      className="ra-btn ra-btn-sm"
                      disabled={busy}
                      onClick={() => cancelJob(j.job_id)}
                    >
                      Cancel
                    </button>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className="ra-panel" style={{ marginBottom: "1rem" }}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.75rem", alignItems: "end", marginBottom: "0.75rem" }}>
          <label className="ra-form-field">
            <span className="ra-form-label">Encoding filter</span>
            <select
              className="ra-input"
              value={encodingFilter}
              onChange={(e) => setEncodingFilter(e.target.value)}
            >
              <option value="all">All findings</option>
              <option value="encoded">Any suspected encoding</option>
              <option value="krutidev_010_case_corrupted">Kruti + case corruption</option>
              <option value="krutidev_010">Kruti Dev 010</option>
              <option value="unicode_devanagari">Unicode Hindi (Devanagari)</option>
              <option value="mixed_devanagari_latin">Mixed Hindi + English</option>
              <option value="unresolved_legacy_latin">Unresolved legacy Latin</option>
            </select>
          </label>
          <label className="ra-form-field">
            <span className="ra-form-label">Proposal status</span>
            <select
              className="ra-input"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
                setSelected(new Set());
              }}
            >
              <option value="ALL">All</option>
              <option value="draft">draft</option>
              <option value="approved">approved</option>
              <option value="applied">applied</option>
              <option value="rejected">rejected</option>
              <option value="rolled_back">rolled_back</option>
            </select>
          </label>
          <label className="ra-form-field" style={{ minWidth: "16rem", flex: 1 }}>
            <span className="ra-form-label">Reason</span>
            <input className="ra-input" value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <label className="ra-form-field" style={{ minWidth: "12rem" }}>
            <span className="ra-form-label">Confirmation</span>
            <input
              className="ra-input"
              placeholder={ac ? `APPLY AC ${ac}` : "APPLY AC n"}
              value={confirmation}
              onChange={(e) => setConfirmation(e.target.value)}
            />
          </label>
          <button type="button" className="ra-btn" disabled={busy} onClick={() => runBatch("approve")}>
            Approve selected
          </button>
          <button type="button" className="ra-btn ra-btn-primary" disabled={busy} onClick={() => runBatch("apply")}>
            Apply selected
          </button>
          <button
            type="button"
            className="ra-btn ra-btn-primary"
            disabled={busy || !ac || (statusFilter !== "draft" && statusFilter !== "approved")}
            onClick={triggerAcApplyJob}
            title={
              selected.size > 0
                ? "Approve and apply only the checked rows (batches of 200)."
                : "One worker job: approve (if draft) and apply every proposal for this AC — no browser pagination."
            }
          >
            {statusFilter === "approved"
              ? selected.size > 0
                ? `Apply selected (${selected.size})`
                : `Apply all AC (${proposalsTotal})`
              : selected.size > 0
                ? `Approve & apply selected (${selected.size})`
                : `Apply all AC (${proposalsTotal})`}
          </button>
          <button type="button" className="ra-btn" disabled={busy} onClick={() => runBatch("reject")}>
            Reject
          </button>
          <button type="button" className="ra-btn" disabled={busy} onClick={() => runBatch("rollback")}>
            Rollback
          </button>
        </div>
        <DataTable
          columns={columns}
          rows={visibleProposals}
          getRowId={(row) => row.proposal_id}
          selectable
          selectedIds={selected}
          onToggleRow={toggleRow}
          onToggleAll={toggleAllVisible}
          onClearSelection={() => setSelected(new Set())}
          emptyTitle="No proposals for this filter."
        />
        <Pagination
          page={page}
          pageSize={pageSize}
          totalItems={proposalsTotal}
          disabled={busy || !ac}
          onPageChange={setPage}
          onPageSizeChange={(size) => {
            setPageSize(size);
            setPage(1);
          }}
        />
      </section>
    </div>
  );
}
