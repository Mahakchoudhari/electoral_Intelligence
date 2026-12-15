import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import Pagination from "../../components/Pagination.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { DEFAULT_PAGE_SIZE } from "../../services/api/pagination.js";
import { listConstituencyOptions, listDistrictOptions } from "../../services/api/geographyApi.js";
import * as api from "../../services/api/pollingIdentityApi.js";
import { useJobEventStream } from "../../hooks/useJobEventStream.js";
import { JOB_STREAM_DOMAINS } from "../../hooks/jobStreamDomains.js";

const EMPTY = [];
const BATCH_MAX = 200;
const TERMINAL_JOB_STATUSES = new Set(["completed", "failed", "cancelled"]);
const APPLY_JOB_POLL_MS = 2000;
const APPLY_JOB_TIMEOUT_MS = 15 * 60 * 1000;

function isStep4BulkAction(action) {
  return (
    action === "approve_scoped" ||
    action === "apply_scoped" ||
    (typeof action === "string" && action.startsWith("batch_"))
  );
}

function batchBusyLabel(action, busyAction) {
  const key = `batch_${action}`;
  if (busyAction !== key) {
    const titles = {
      approve: "Approve selected",
      apply: "Apply selected",
      reject: "Reject selected",
      rollback: "Rollback selected",
    };
    return titles[action] || action;
  }
  const progress = {
    approve: "Approving selected…",
    apply: "Applying selected…",
    reject: "Rejecting selected…",
    rollback: "Rolling back selected…",
  };
  return progress[action] || `${action}…`;
}

const STEPS = [
  { id: 1, title: "Scope", hint: "District, AC & scan" },
  { id: 2, title: "Jobs", hint: "Track identity jobs" },
  { id: 3, title: "Review", hint: "Filter proposals" },
  { id: 4, title: "Apply", hint: "Approve & commit" },
];

function shortJobId(jobId) {
  if (!jobId) return "—";
  return jobId.length > 8 ? `${jobId.slice(0, 8)}…` : jobId;
}

function jobStatusTone(status, cancelRequested) {
  if (cancelRequested) return "warning";
  if (status === "completed") return "success";
  if (status === "failed") return "danger";
  if (status === "cancelled") return "neutral";
  if (status === "running" || status === "queued") return "info";
  return "neutral";
}

function computeDefaultStep({ hasActiveJobs, proposalsTotal, jobsCount }) {
  if (hasActiveJobs) return 2;
  if (proposalsTotal > 0) return 3;
  if (jobsCount > 0) return 2;
  return 1;
}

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
  const [busyAction, setBusyAction] = useState("");
  const [error, setError] = useState("");
  const [aiMode, setAiMode] = useState("hybrid");
  const [encodingFilter, setEncodingFilter] = useState("all");
  const [jobFilter, setJobFilter] = useState("");
  const [kindFilter, setKindFilter] = useState("");
  const [scopeSummary, setScopeSummary] = useState(null);
  const [breakdown, setBreakdown] = useState(null);
  const [showBreakdown, setShowBreakdown] = useState(false);
  const [loadingJobs, setLoadingJobs] = useState(false);
  const [loadingProposals, setLoadingProposals] = useState(false);
  const [loadingScope, setLoadingScope] = useState(false);
  const [loadingBreakdown, setLoadingBreakdown] = useState(false);
  const [activeStep, setActiveStep] = useState(1);
  const [stepTouched, setStepTouched] = useState(false);
  const [showMoreFilters, setShowMoreFilters] = useState(false);
  const [applyJobTrack, setApplyJobTrack] = useState(null);
  const trackedApplyJobIdRef = useRef(null);

  const dataLoading = loadingJobs || loadingProposals || loadingScope;
  const step4BulkInFlight = busy && isStep4BulkAction(busyAction);
  const step4ApplyGuard = step4BulkInFlight || Boolean(applyJobTrack);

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

  const reload = useCallback(async (options = {}) => {
    const { silent = false } = options;
    if (!ac) {
      setJobs([]);
      setProposals([]);
      setProposalsTotal(0);
      setScopeSummary(null);
      setLoadingJobs(false);
      setLoadingProposals(false);
      setLoadingScope(false);
      return;
    }
    if (!silent) {
      setLoadingJobs(true);
      setLoadingProposals(true);
      setLoadingScope(true);
    }
    setError("");
    try {
      const scopeParams = {
        ac_no: Number(ac),
        status: statusFilter !== "ALL" ? statusFilter : "draft",
        job_id: jobFilter || undefined,
        kind: kindFilter || undefined,
        encoding_filter: encodingFilter !== "all" ? encodingFilter : undefined,
      };
      const [j, p, scope] = await Promise.all([
        api.listIdentityJobs({ ac_no: ac, limit: 20, summary: true }),
        api.listIdentityProposals({
          ac_no: ac,
          status: statusFilter !== "ALL" ? statusFilter : undefined,
          job_id: jobFilter || undefined,
          kind: kindFilter || undefined,
          page,
          page_size: pageSize,
        }),
        api.getProposalScopeSummary(scopeParams),
      ]);
      setJobs(j.items || []);
      setProposals(p.items || []);
      setProposalsTotal(Number(p.total) || 0);
      setScopeSummary(scope);
    } catch (err) {
      setError(err?.message || "Failed to load polling identity data");
    } finally {
      if (!silent) {
        setLoadingJobs(false);
        setLoadingProposals(false);
        setLoadingScope(false);
      }
    }
  }, [ac, statusFilter, page, pageSize, jobFilter, kindFilter, encodingFilter]);

  useEffect(() => {
    reload();
  }, [reload]);

  useEffect(() => {
    if (!ac) return undefined;
    let stopped = false;
    api
      .getProposalScopeSummary({ ac_no: Number(ac), status: "draft" })
      .then((scope) => {
        if (!stopped && scope?.latest_completed_scan_job_id) {
          setJobFilter(scope.latest_completed_scan_job_id);
        }
      })
      .catch(() => {});
    return () => {
      stopped = true;
    };
  }, [ac]);

  const onJobEvent = useCallback(
    (envelope) => {
      if (envelope?.domain && envelope.domain !== "polling_identity") return;
      const jobId = envelope?.job_id;
      const payload = envelope?.payload || {};
      if (
        trackedApplyJobIdRef.current &&
        jobId === trackedApplyJobIdRef.current &&
        (envelope?.type === "job.completed" ||
          envelope?.type === "job.failed" ||
          envelope?.type === "job.cancelled")
      ) {
        trackedApplyJobIdRef.current = null;
        setApplyJobTrack(null);
        if (envelope.type === "job.completed") {
          pushToast(`Apply job ${shortJobId(jobId)} completed`);
        } else if (envelope.type === "job.failed") {
          setError(payload.error || payload.message || "Apply job failed");
        } else {
          pushToast(`Apply job ${shortJobId(jobId)} ${envelope.type.replace("job.", "")}`);
        }
        reload({ silent: true });
        return;
      }
      if (envelope?.type === "job.completed" || envelope?.type === "proposals.batch") {
        reload({ silent: true });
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
        reload({ silent: true });
      }
    },
    [reload, pushToast]
  );

  useEffect(() => {
    if (!applyJobTrack?.jobId) return undefined;
    let stopped = false;
    const startedAt = applyJobTrack.queuedAt || Date.now();
    const poll = async () => {
      if (stopped) return;
      if (Date.now() - startedAt > APPLY_JOB_TIMEOUT_MS) {
        trackedApplyJobIdRef.current = null;
        setApplyJobTrack(null);
        pushToast("Bulk apply still running — open Jobs to monitor.");
        return;
      }
      try {
        const job = await api.getIdentityJob(applyJobTrack.jobId);
        if (stopped) return;
        if (TERMINAL_JOB_STATUSES.has(job.status)) {
          trackedApplyJobIdRef.current = null;
          setApplyJobTrack(null);
          if (job.status === "completed") {
            pushToast(`Apply job ${shortJobId(job.job_id)} completed`);
          } else if (job.status === "failed") {
            setError("Apply job failed");
          }
          await reload({ silent: true });
        }
      } catch {
        /* transient poll errors */
      }
    };
    poll();
    const id = window.setInterval(poll, APPLY_JOB_POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(id);
    };
  }, [applyJobTrack, reload, pushToast]);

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

  const stepComplete = useMemo(
    () => ({
      1: Boolean(ac),
      2: jobs.length > 0 && !hasActiveJobs,
      3: proposalsTotal > 0,
      4: false,
    }),
    [ac, jobs.length, hasActiveJobs, proposalsTotal]
  );

  const goToStep = (stepId) => {
    if (!ac && stepId > 1) return;
    setStepTouched(true);
    setActiveStep(stepId);
  };

  useEffect(() => {
    setStepTouched(false);
    trackedApplyJobIdRef.current = null;
    setApplyJobTrack(null);
    if (!ac) setActiveStep(1);
  }, [ac]);

  useEffect(() => {
    if (!ac || stepTouched || dataLoading) return;
    setActiveStep(
      computeDefaultStep({
        hasActiveJobs,
        proposalsTotal,
        jobsCount: jobs.length,
      })
    );
  }, [ac, stepTouched, dataLoading, hasActiveJobs, proposalsTotal, jobs.length]);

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
          await reload({ silent: true });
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
    setJobFilter("");
    setKindFilter("");
    setBreakdown(null);
  }, [ac, statusFilter]);

  const loadBreakdown = async () => {
    if (!ac) return;
    setLoadingBreakdown(true);
    setError("");
    try {
      const data = await api.getProposalBreakdown(Number(ac));
      setBreakdown(data);
      setShowBreakdown(true);
    } catch (err) {
      setError(err?.message || "Breakdown failed");
    } finally {
      setLoadingBreakdown(false);
    }
  };

  const eligibleBulkCount = useMemo(() => {
    if (selected.size > 0) return selected.size;
    if (statusFilter !== "draft" && statusFilter !== "approved") return 0;
    return Number(scopeSummary?.eligible_count) || 0;
  }, [selected.size, scopeSummary, statusFilter]);

  const previewScan = async () => {
    if (!ac) return;
    setBusy(true);
    setBusyAction("preview");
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
      setBusyAction("");
    }
  };

  const submitJob = async () => {
    if (!ac) {
      setError("Select an AC first");
      return;
    }
    setBusy(true);
    setBusyAction("submit");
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
      setActiveStep(2);
      setStepTouched(true);
      await reload({ silent: true });
    } catch (err) {
      setError(err?.message || "Failed to submit identity job");
    } finally {
      setBusy(false);
      setBusyAction("");
    }
  };

  const cancelJob = async (jobId) => {
    if (!jobId) return;
    setBusy(true);
    setBusyAction("cancel");
    setError("");
    try {
      const job = await api.cancelIdentityJob(jobId);
      pushToast(
        job.status === "cancelled"
          ? `Cancelled job ${job.job_id}`
          : `Cancel requested for job ${job.job_id} (stops on next heartbeat)`
      );
      await reload({ silent: true });
    } catch (err) {
      setError(err?.message || "Failed to cancel identity job");
    } finally {
      setBusy(false);
      setBusyAction("");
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
    setBusyAction(`batch_${action}`);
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
      await reload({ silent: true });
    } catch (err) {
      setError(err?.message || `Failed to ${action}`);
    } finally {
      setBusy(false);
      setBusyAction("");
    }
  };

  const approveScopedBulk = async () => {
    if (!ac) return;
    const expectedApply = `APPLY AC ${ac}`;
    if (confirmation.trim() !== expectedApply) {
      setError(`Confirmation must be exactly "${expectedApply}"`);
      return;
    }
    if (statusFilter !== "draft") {
      setError('Scoped bulk approve requires proposal status "draft".');
      return;
    }
    setBusy(true);
    setBusyAction("approve_scoped");
    setError("");
    try {
      const res = await api.approveScopedAc({
        ac_no: Number(ac),
        reason: reason.trim(),
        confirmation: confirmation.trim(),
        job_id: jobFilter || undefined,
        kind: kindFilter || undefined,
        encoding_filter: encodingFilter !== "all" ? encodingFilter : undefined,
      });
      pushToast(`Approved ${res.approved_count} proposal(s) in scope`);
      await reload({ silent: true });
    } catch (err) {
      setError(err?.message || "Scoped approve failed");
    } finally {
      setBusy(false);
      setBusyAction("");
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
    if (statusFilter !== "approved") {
      setError('Set proposal status to "approved" before scoped apply (approve scoped drafts first).');
      return;
    }
    setBusy(true);
    setBusyAction("apply_scoped");
    setError("");
    try {
      const res = await api.triggerApplyAc({
        ac_no: Number(ac),
        mode: "apply_approved",
        reason: reason.trim(),
        confirmation: confirmation.trim(),
        job_id: selected.size > 0 ? undefined : jobFilter || undefined,
        kind: kindFilter || undefined,
        encoding_filter: encodingFilter !== "all" ? encodingFilter : undefined,
      });
      const count = res.counts?.to_apply ?? eligibleBulkCount;
      pushToast(
        res.deduplicated
          ? `Apply job already running (${res.job_id})`
          : `Queued apply job ${res.job_id} for ${count} proposal(s). Watch Recent jobs.`
      );
      trackedApplyJobIdRef.current = res.job_id;
      setApplyJobTrack({
        jobId: res.job_id,
        count,
        deduplicated: Boolean(res.deduplicated),
        queuedAt: Date.now(),
      });
      setSelected(new Set());
      setActiveStep(4);
      await reload({ silent: true });
    } catch (err) {
      setError(err?.message || "Failed to queue AC apply job");
    } finally {
      setBusy(false);
      setBusyAction("");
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
    { key: "status", label: "Status", render: (r) => (r.has_conflict ? `${r.status} ⚠` : r.status) },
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

  const scopeCallout =
    ac && scopeSummary ? (
      <p className="ra-scope-callout" role="status">
        <strong>Scope</strong> — {loadingScope ? "…" : eligibleBulkCount} eligible ·{" "}
        {loadingScope ? "…" : scopeSummary.unique_polling_stations} stations ·{" "}
        {loadingScope ? "…" : scopeSummary.unique_booths} booths ·{" "}
        {loadingScope ? "…" : scopeSummary.unique_villages} villages (current filters).
      </p>
    ) : ac && loadingScope && !scopeSummary ? (
      <p className="ra-scope-callout ra-muted" role="status" aria-live="polite">
        Loading scope summary…
      </p>
    ) : null;

  const expectedApply = ac ? `APPLY AC ${ac}` : "APPLY AC n";
  const expectedRollback = ac ? `ROLLBACK AC ${ac}` : "ROLLBACK AC n";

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

      <nav className="ra-stepper" aria-label="Polling identity workflow">
        {STEPS.map((step) => {
          const isActive = activeStep === step.id;
          const isComplete = stepComplete[step.id];
          const disabled = step.id > 1 && !ac;
          return (
            <button
              key={step.id}
              type="button"
              className={[
                "ra-stepper-item",
                isActive ? "is-active" : "",
                isComplete ? "is-complete" : "",
              ]
                .filter(Boolean)
                .join(" ")}
              disabled={disabled}
              aria-current={isActive ? "step" : undefined}
              onClick={() => goToStep(step.id)}
            >
              <span className="ra-stepper-index" aria-hidden="true">
                {isComplete && !isActive ? "✓" : step.id}
              </span>
              <span className="ra-stepper-label">
                <strong>
                  Step {step.id} — {step.title}
                </strong>
                <span>{step.hint}</span>
              </span>
            </button>
          );
        })}
      </nav>

      {activeStep === 1 ? (
        <section className="ra-panel" style={{ display: "grid", gap: "0.75rem", marginBottom: "1rem" }}>
          <h2>Choose scope</h2>
          <p className="ra-muted" style={{ margin: 0 }}>
            Pick district and assembly constituency, then preview findings or submit a full identity job.
          </p>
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
          </div>
          <div className="ra-action-row">
            <button
              type="button"
              className="ra-btn ra-btn-primary"
              disabled={busy || !ac}
              aria-busy={busyAction === "submit"}
              onClick={submitJob}
            >
              {busyAction === "submit" ? "Submitting…" : "Submit AC identity job"}
            </button>
            <button
              type="button"
              className="ra-btn"
              disabled={busy || !ac}
              aria-busy={busyAction === "preview"}
              onClick={previewScan}
            >
              {busyAction === "preview" ? "Running scan…" : "Preview AC scan"}
            </button>
            <button
              type="button"
              className="ra-btn"
              disabled={busy || !ac || dataLoading}
              aria-busy={dataLoading}
              onClick={() => reload()}
            >
              {dataLoading ? "Refreshing…" : "Refresh data"}
            </button>
            {ac ? (
              <button type="button" className="ra-btn" disabled={!ac} onClick={() => goToStep(2)}>
                Next: Jobs →
              </button>
            ) : null}
          </div>
        </section>
      ) : null}

      {activeStep === 2 ? (
        <section
          className="ra-panel"
          style={{ marginBottom: "1rem" }}
          aria-busy={loadingJobs || undefined}
        >
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "8px",
              marginBottom: "0.75rem",
            }}
          >
            <h2 style={{ margin: 0 }}>Recent jobs</h2>
            <div className="ra-action-row">
              <button
                type="button"
                className="ra-btn"
                disabled={busy || !ac || dataLoading}
                aria-busy={dataLoading}
                onClick={() => reload()}
              >
                {dataLoading ? "Refreshing…" : "Refresh"}
              </button>
              <button type="button" className="ra-btn" onClick={() => goToStep(3)} disabled={!ac}>
                Review proposals →
              </button>
            </div>
          </div>
          {!ac ? (
            <p className="ra-muted">Complete Step 1 and select an assembly constituency.</p>
          ) : loadingJobs && jobs.length === 0 ? (
            <div style={{ display: "grid", gap: "10px" }} role="status" aria-live="polite">
              <span className="ra-muted">Loading identity jobs…</span>
              {[1, 2, 3].map((i) => (
                <div key={i} className="ra-skeleton-row" style={{ width: `${72 - i * 6}%` }} />
              ))}
            </div>
          ) : jobs.length === 0 ? (
            <p className="ra-muted">No identity jobs for this AC yet. Submit a job from Step 1.</p>
          ) : (
            <ul className="ra-list" style={{ listStyle: "none", padding: 0, margin: 0 }}>
              {jobs.map((j) => {
                const cancellable =
                  (j.status === "queued" || j.status === "running") && !j.cancel_requested;
                const progress = Math.min(100, Math.max(0, Number(j.progress) || 0));
                const statusLabel = j.cancel_requested ? `${j.status} · cancel requested` : j.status;
                return (
                  <li key={j.job_id}>
                    <article className="ra-job-card">
                      <div className="ra-job-card-meta">
                        <span className="ra-code" title={j.job_id}>
                          Job {shortJobId(j.job_id)}
                        </span>
                        <StatusBadge tone={jobStatusTone(j.status, j.cancel_requested)}>
                          {statusLabel}
                        </StatusBadge>
                        <span className="ra-muted" style={{ fontSize: "12px" }}>
                          {j.phase || "—"}
                        </span>
                      </div>
                      <div
                        className="ra-progress-track"
                        role="progressbar"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={progress}
                        aria-label={`Job ${shortJobId(j.job_id)} progress`}
                      >
                        <div className="ra-progress-fill" style={{ width: `${progress}%` }} />
                      </div>
                      <span className="ra-muted" style={{ fontSize: "12px", minWidth: "2.5rem" }}>
                        {progress}%
                      </span>
                      {cancellable ? (
                        <button
                          type="button"
                          className="ra-btn ra-btn-sm"
                          disabled={busy}
                          aria-busy={busyAction === "cancel"}
                          onClick={() => cancelJob(j.job_id)}
                        >
                          Cancel
                        </button>
                      ) : null}
                    </article>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      ) : null}

      {activeStep === 3 ? (
        <section
          className="ra-panel"
          style={{ marginBottom: "1rem" }}
          aria-busy={loadingProposals || loadingScope || undefined}
        >
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "8px",
              marginBottom: "0.75rem",
            }}
          >
            <h2 style={{ margin: 0 }}>Review proposals</h2>
            <button
              type="button"
              className="ra-btn ra-btn-primary"
              disabled={!ac}
              onClick={() => goToStep(4)}
            >
              Continue to apply →
            </button>
          </div>
          {scopeCallout}
          <div
            className="ra-filter-bar"
            style={{ marginBottom: "0.75rem", alignItems: "flex-end" }}
          >
            <div className="ra-filter-controls">
              <label className="ra-form-field" style={{ minWidth: "12rem" }}>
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
              <label className="ra-form-field" style={{ minWidth: "14rem" }}>
                <span className="ra-form-label">Scan job</span>
                <select
                  className="ra-input"
                  value={jobFilter}
                  onChange={(e) => {
                    setJobFilter(e.target.value);
                    setPage(1);
                  }}
                >
                  <option value="">All jobs</option>
                  {jobs.map((j) => (
                    <option key={j.job_id} value={j.job_id}>
                      {shortJobId(j.job_id)} ({j.status})
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                className="ra-collapse-trigger"
                aria-expanded={showMoreFilters}
                onClick={() => setShowMoreFilters((open) => !open)}
              >
                {showMoreFilters ? "Hide" : "More"} filters
              </button>
            </div>
            <span className="ra-muted" style={{ fontSize: "12px" }}>
              {selected.size > 0 ? `${selected.size} selected` : "Select rows to apply individually"}
            </span>
          </div>
          {showMoreFilters ? (
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: "0.75rem",
                alignItems: "end",
                marginBottom: "0.75rem",
              }}
            >
              <label className="ra-form-field">
                <span className="ra-form-label">Proposal kind</span>
                <select
                  className="ra-input"
                  value={kindFilter}
                  onChange={(e) => {
                    setKindFilter(e.target.value);
                    setPage(1);
                  }}
                >
                  <option value="">All kinds</option>
                  <option value="normalize_station_name">normalize_station_name</option>
                  <option value="set_booth_name">set_booth_name</option>
                  <option value="set_locality_type">set_locality_type</option>
                  <option value="link_station_locality">link_station_locality</option>
                  <option value="link_booth_locality">link_booth_locality</option>
                  <option value="unresolved_encoding">unresolved_encoding</option>
                </select>
              </label>
              <label className="ra-form-field" style={{ minWidth: "14rem" }}>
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
              <button
                type="button"
                className="ra-btn"
                disabled={!ac || busy || loadingBreakdown}
                aria-busy={loadingBreakdown}
                onClick={loadBreakdown}
              >
                {loadingBreakdown ? "Loading…" : "Breakdown"}
              </button>
            </div>
          ) : null}
          <DataTable
            columns={columns}
            rows={visibleProposals}
            getRowId={(row) => row.proposal_id}
            loading={loadingProposals}
            selectable
            selectedIds={selected}
            onToggleRow={toggleRow}
            onToggleAll={toggleAllVisible}
            onClearSelection={() => setSelected(new Set())}
            emptyTitle="No proposals for this filter."
          />
          {showBreakdown && breakdown ? (
            <pre className="ra-muted" style={{ fontSize: "11px", maxHeight: "200px", overflow: "auto" }}>
              {JSON.stringify(
                {
                  total_rows: breakdown.total_rows,
                  distinct_canonical_draft: breakdown.distinct_canonical_draft_corrections,
                  duplicate_excess: breakdown.interpretation?.duplicate_excess,
                  by_status: breakdown.by_status,
                  by_kind: breakdown.by_kind,
                  conflicts: breakdown.field_conflicts_among_active?.length,
                },
                null,
                2
              )}
            </pre>
          ) : null}
          <Pagination
            page={page}
            pageSize={pageSize}
            totalItems={proposalsTotal}
            disabled={busy || !ac || loadingProposals}
            onPageChange={setPage}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setPage(1);
            }}
          />
        </section>
      ) : null}

      {activeStep === 4 ? (
        <section
          className="ra-panel"
          style={{ marginBottom: "1rem" }}
          aria-busy={step4BulkInFlight || applyJobTrack ? true : undefined}
        >
          <h2>Approve & apply</h2>
          {step4BulkInFlight ? (
            <div className="ra-alert ra-alert-info pi-step4-busy-banner" role="status" aria-live="polite">
              <span>
                {busyAction === "apply_scoped"
                  ? "Queuing scoped apply…"
                  : busyAction === "approve_scoped"
                    ? "Approving scoped proposals…"
                    : busyAction === "batch_apply"
                      ? "Applying selected proposals…"
                      : busyAction === "batch_approve"
                        ? "Approving selected proposals…"
                        : "Working on bulk action…"}
              </span>
            </div>
          ) : null}
          {!step4BulkInFlight && applyJobTrack ? (
            <div className="ra-alert ra-alert-info pi-step4-busy-banner" role="status" aria-live="polite">
              <div>
                <strong>Applying proposals…</strong>
                <p className="ra-form-hint" style={{ margin: "4px 0 0" }}>
                  {applyJobTrack.deduplicated ? "Bulk apply already queued — " : "Bulk apply queued — "}
                  tracking job{" "}
                  <span className="ra-code" title={applyJobTrack.jobId}>
                    {applyJobTrack.jobId}
                  </span>
                  {applyJobTrack.count != null ? ` (${applyJobTrack.count} proposal(s))` : null}.
                </p>
              </div>
              <button type="button" className="ra-btn ra-btn-sm" onClick={() => goToStep(2)}>
                View jobs
              </button>
            </div>
          ) : null}
          {scopeCallout}
          <div className="ra-alert ra-alert-warning" style={{ marginBottom: "12px" }}>
            Type <span className="ra-code">{expectedApply}</span> to approve or apply. Use{" "}
            <span className="ra-code">{expectedRollback}</span> for rollback. Scoped actions use current
            filters from Review (status, job, kind, encoding).
          </div>
          <div style={{ display: "grid", gap: "12px", marginBottom: "12px" }}>
            <label className="ra-form-field">
              <span className="ra-form-label">Reason</span>
              <input className="ra-input" value={reason} onChange={(e) => setReason(e.target.value)} />
            </label>
            <label className="ra-form-field">
              <span className="ra-form-label">Confirmation</span>
              <input
                className="ra-input"
                placeholder={expectedApply}
                value={confirmation}
                onChange={(e) => setConfirmation(e.target.value)}
              />
            </label>
          </div>
          <div className="ra-action-group" style={{ marginBottom: "12px" }}>
            <h3>
              Selected proposals{" "}
              <span className="ra-muted" style={{ fontWeight: 500 }}>
                ({selected.size} row{selected.size === 1 ? "" : "s"})
              </span>
            </h3>
            <p className="ra-form-hint" style={{ margin: 0 }}>
              Requires rows checked on Review. Reject does not need confirmation text.
            </p>
            <div className="ra-action-row">
              <button
                type="button"
                className="ra-btn"
                disabled={step4ApplyGuard || selected.size === 0}
                aria-busy={busyAction === "batch_approve" || undefined}
                onClick={() => runBatch("approve")}
              >
                {batchBusyLabel("approve", busyAction)}
              </button>
              <button
                type="button"
                className="ra-btn ra-btn-primary"
                disabled={step4ApplyGuard || selected.size === 0}
                aria-busy={busyAction === "batch_apply" || undefined}
                onClick={() => runBatch("apply")}
              >
                {batchBusyLabel("apply", busyAction)}
              </button>
              <button
                type="button"
                className="ra-btn"
                disabled={step4BulkInFlight || busy || selected.size === 0}
                aria-busy={busyAction === "batch_reject" || undefined}
                onClick={() => runBatch("reject")}
              >
                {batchBusyLabel("reject", busyAction)}
              </button>
              <button
                type="button"
                className="ra-btn"
                disabled={step4BulkInFlight || busy || selected.size === 0}
                aria-busy={busyAction === "batch_rollback" || undefined}
                onClick={() => runBatch("rollback")}
              >
                {batchBusyLabel("rollback", busyAction)}
              </button>
            </div>
          </div>
          <div className="ra-action-group">
            <h3>
              Scoped bulk{" "}
              <span className="ra-muted" style={{ fontWeight: 500 }}>
                ({loadingScope ? "…" : eligibleBulkCount} eligible with filters)
              </span>
            </h3>
            <p className="ra-form-hint" style={{ margin: 0 }}>
              Clear row selection first. Approve scoped works on <strong>draft</strong>; apply scoped
              queues a worker for <strong>approved</strong> proposals.
            </p>
            <div className="ra-action-row">
              <button
                type="button"
                className="ra-btn"
                disabled={step4ApplyGuard || !ac || statusFilter !== "draft" || selected.size > 0}
                aria-busy={busyAction === "approve_scoped" || undefined}
                onClick={approveScopedBulk}
              >
                {busyAction === "approve_scoped"
                  ? "Approving scoped…"
                  : `Approve scoped (${loadingScope ? "…" : eligibleBulkCount})`}
              </button>
              <button
                type="button"
                className="ra-btn ra-btn-primary"
                disabled={step4ApplyGuard || !ac || statusFilter !== "approved" || selected.size > 0}
                aria-busy={busyAction === "apply_scoped" || undefined}
                onClick={triggerAcApplyJob}
              >
                {busyAction === "apply_scoped"
                  ? "Applying scoped…"
                  : `Apply scoped (${loadingScope ? "…" : eligibleBulkCount})`}
              </button>
            </div>
          </div>
          <div className="ra-action-row" style={{ marginTop: "12px" }}>
            <button type="button" className="ra-btn" onClick={() => goToStep(3)}>
              ← Back to review
            </button>
            <button
              type="button"
              className="ra-btn"
              disabled={busy || !ac || dataLoading}
              aria-busy={dataLoading}
              onClick={() => reload()}
            >
              {dataLoading ? "Refreshing…" : "Refresh"}
            </button>
          </div>
        </section>
      ) : null}
    </div>
  );
}
