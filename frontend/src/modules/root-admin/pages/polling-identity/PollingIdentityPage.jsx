import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Pagination from "../../components/Pagination.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { DEFAULT_PAGE_SIZE } from "../../services/api/pagination.js";
import { listConstituencyOptions, listDistrictOptions } from "../../services/api/geographyApi.js";
import { getWorkersStatus } from "../../services/api/gisIntegrityApi.js";
import * as api from "../../services/api/pollingIdentityApi.js";
import { useJobEventStream } from "../../hooks/useJobEventStream.js";
import { JOB_STREAM_DOMAINS } from "../../hooks/jobStreamDomains.js";
import "./PollingIdentity.css";
import {
  BATCH_MAX,
  TABS,
  TERMINAL_JOB_STATUSES,
  encodingLabel,
  formatWhen,
  humanizeJobError,
  isStep4BulkAction,
  jobDisplayTitle,
  jobStatusTone,
  kindLabel,
  previewCell,
  shortJobId,
  summarizeApplyJobResult,
  summarizeScanJobResult,
  formatScanJobStage,
  SCAN_STATIONS_CORRECTIONS_HINT,
  isWorkerHealthy,
  mergeJobLists,
} from "./pollingIdentityUtils.js";

const EMPTY = [];
const APPLY_JOB_POLL_MS = 2000;
const APPLY_JOB_TIMEOUT_MS = 15 * 60 * 1000;
const AI_RETRY_KINDS = new Set(["normalize_station_name", "set_booth_name", "set_locality_type"]);

function batchBusyLabel(action, busyAction) {
  const key = `batch_${action}`;
  if (busyAction !== key) {
    return { approve: "Approve", apply: "Apply", reject: "Reject", rollback: "Rollback" }[action] || action;
  }
  return { approve: "Approving…", apply: "Applying…", reject: "Rejecting…", rollback: "Rolling back…" }[action] || "…";
}

export default function PollingIdentityPage() {
  const { pushToast } = useRootAdminToast();
  const [districts, setDistricts] = useState(EMPTY);
  const [acs, setAcs] = useState(EMPTY);
  const [district, setDistrict] = useState("");
  const [ac, setAc] = useState("");
  const [activeTab, setActiveTab] = useState("overview");

  const [jobs, setJobs] = useState(EMPTY);
  const [proposals, setProposals] = useState(EMPTY);
  const [proposalsTotal, setProposalsTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [selected, setSelected] = useState(() => new Set());
  const [focusedProposalId, setFocusedProposalId] = useState(null);

  const [statusFilter, setStatusFilter] = useState("draft");
  const [reason, setReason] = useState("Identity repair after AC scan review");
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [busyAction, setBusyAction] = useState("");
  const [error, setError] = useState("");

  const [aiMode, setAiMode] = useState("adaptive_ai");
  const [batchSize, setBatchSize] = useState(10);
  const [provider, setProvider] = useState("openai");
  const [model, setModel] = useState("");
  const [costLimit, setCostLimit] = useState(0.5);
  const [totalStations, setTotalStations] = useState(null);
  const [encodingFilter, setEncodingFilter] = useState("all");
  const [jobFilter, setJobFilter] = useState("");
  const [kindFilter, setKindFilter] = useState("");
  const [scopeSummary, setScopeSummary] = useState(null);
  const [acMetrics, setAcMetrics] = useState(null);

  const [loadingJobs, setLoadingJobs] = useState(false);
  const [loadingProposals, setLoadingProposals] = useState(false);
  const [loadingScope, setLoadingScope] = useState(false);
  const [loadingMetrics, setLoadingMetrics] = useState(false);

  const [workerOnline, setWorkerOnline] = useState(false);
  const [identityConfig, setIdentityConfig] = useState(null);
  const [applyJobTrack, setApplyJobTrack] = useState(null);
  const trackedApplyJobIdRef = useRef(null);
  const activeAcRef = useRef(ac);
  const initializedJobFilterAcRef = useRef(null);

  useEffect(() => {
    activeAcRef.current = ac;
  }, [ac]);

  const step4BulkInFlight = busy && isStep4BulkAction(busyAction);
  const step4ApplyGuard = step4BulkInFlight || Boolean(applyJobTrack);

  const acLabel = useMemo(() => {
    const row = acs.find((r) => String(r.ac_no) === String(ac));
    return row ? `AC ${row.ac_no} — ${row.name}` : ac ? `AC ${ac}` : "";
  }, [acs, ac]);

  const districtLabel = useMemo(() => {
    const row = districts.find((d) => String(d.district_code) === String(district));
    return row?.name || "";
  }, [districts, district]);

  useEffect(() => {
    let stopped = false;
    api.getPollingIdentityConfig().then((cfg) => {
      if (!stopped) {
        setIdentityConfig(cfg);
        if (cfg?.correction_defaults?.provider) setProvider(cfg.correction_defaults.provider);
        if (cfg?.recommended_mode) setAiMode(cfg.recommended_mode);
        if (cfg?.correction_defaults?.max_batch_size) setBatchSize(cfg.correction_defaults.max_batch_size);
        if (cfg?.correction_defaults?.max_cost_usd != null) setCostLimit(cfg.correction_defaults.max_cost_usd);
      }
    }).catch(() => {});
    return () => {
      stopped = true;
    };
  }, []);

  useEffect(() => {
    if (!ac) { setTotalStations(null); return undefined; }
    let stopped = false;
    api.getIdentityStationCount(ac).then((result) => {
      if (!stopped) setTotalStations(result.total_records);
    }).catch(() => { if (!stopped) setTotalStations(null); });
    return () => { stopped = true; };
  }, [ac]);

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

  const loadAcMetrics = useCallback(async () => {
    if (!ac) {
      setAcMetrics(null);
      return;
    }
    const reqAc = ac;
    setLoadingMetrics(true);
    try {
      const acNo = Number(reqAc);
      const [draft, approved, applied, breakdown] = await Promise.all([
        api.getProposalScopeSummary({ ac_no: acNo, status: "draft" }),
        api.getProposalScopeSummary({ ac_no: acNo, status: "approved" }),
        api.getProposalScopeSummary({ ac_no: acNo, status: "applied" }),
        api.getProposalBreakdown(acNo),
      ]);
      if (activeAcRef.current !== reqAc) return;
      const conflicts = breakdown?.field_conflicts_among_active?.length || 0;
      const byKind = breakdown?.by_kind || {};
      const informational =
        (byKind.investigate_village_conflict || 0) + (byKind.unresolved_encoding || 0);
      setAcMetrics({
        pending: draft.eligible_count ?? 0,
        readyToApply: approved.eligible_count ?? 0,
        applied: applied.eligible_count ?? 0,
        needsInvestigation: conflicts + informational,
        latestScanJobId: draft.latest_completed_scan_job_id,
      });
      if (initializedJobFilterAcRef.current !== reqAc) {
        initializedJobFilterAcRef.current = reqAc;
        if (draft.latest_completed_scan_job_id) {
          setJobFilter(draft.latest_completed_scan_job_id);
        }
      }
    } catch {
      if (activeAcRef.current === reqAc) setAcMetrics(null);
    } finally {
      if (activeAcRef.current === reqAc) setLoadingMetrics(false);
    }
  }, [ac]);

  const loadJobs = useCallback(
    async ({ silent = false, fullDetail = false } = {}) => {
      if (!ac) {
        setJobs([]);
        return;
      }
      const reqAc = ac;
      if (!silent) setLoadingJobs(true);
      try {
        const j = await api.listIdentityJobs({
          ac_no: reqAc,
          limit: 25,
          summary: !fullDetail,
        });
        if (activeAcRef.current !== reqAc) return;
        setJobs(j.items || []);
      } catch (err) {
        if (activeAcRef.current === reqAc && !silent) {
          setError(err?.message || "Failed to load jobs");
        }
      } finally {
        if (activeAcRef.current === reqAc && !silent) setLoadingJobs(false);
      }
    },
    [ac]
  );

  const loadProposals = useCallback(
    async ({ silent = false } = {}) => {
      if (!ac) {
        setProposals([]);
        setProposalsTotal(0);
        setScopeSummary(null);
        return;
      }
      if (!silent) {
        setLoadingProposals(true);
        setLoadingScope(true);
      }
      try {
        const scopeParams = {
          ac_no: Number(ac),
          status: statusFilter !== "ALL" ? statusFilter : "draft",
          job_id: jobFilter || undefined,
          kind: kindFilter || undefined,
          encoding_filter: encodingFilter !== "all" ? encodingFilter : undefined,
        };
        const [p, scope] = await Promise.all([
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
        setProposals(p.items || []);
        setProposalsTotal(Number(p.total) || 0);
        setScopeSummary(scope);
      } catch (err) {
        setError(err?.message || "Failed to load proposals");
      } finally {
        if (!silent) {
          setLoadingProposals(false);
          setLoadingScope(false);
        }
      }
    },
    [ac, statusFilter, page, pageSize, jobFilter, kindFilter, encodingFilter]
  );

  useEffect(() => {
    if (!ac) return;
    loadAcMetrics();
  }, [ac, loadAcMetrics]);

  useEffect(() => {
    if (!ac) return undefined;
    if (activeTab === "jobs") loadJobs({ fullDetail: true });
    else if (activeTab === "review" || activeTab === "history") {
      loadProposals();
      loadJobs({ silent: true, fullDetail: false });
    } else if (activeTab === "overview") loadJobs({ silent: true, fullDetail: false });
    return undefined;
  }, [ac, activeTab, loadJobs, loadProposals]);

  useEffect(() => {
    if (activeTab === "history" && statusFilter === "draft") {
      setStatusFilter("applied");
      setPage(1);
    }
    if (activeTab === "review" && (statusFilter === "applied" || statusFilter === "rejected")) {
      setStatusFilter("draft");
      setPage(1);
    }
  }, [activeTab]); // eslint-disable-line react-hooks/exhaustive-deps -- tab-driven defaults only

  useEffect(() => {
    if (activeTab === "review" || activeTab === "history") loadProposals();
  }, [page, pageSize, statusFilter, jobFilter, kindFilter, encodingFilter]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    setPage(1);
    setSelected(new Set());
    setFocusedProposalId(null);
    setJobFilter("");
    initializedJobFilterAcRef.current = null;
    trackedApplyJobIdRef.current = null;
    setApplyJobTrack(null);
    if (!ac) setActiveTab("overview");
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
          const summary = summarizeApplyJobResult(payload.result || payload);
          pushToast(
            summary
              ? `Apply done: ${summary.applied} applied, ${summary.skipped} skipped (of ~${summary.targeted})`
              : `Apply job ${shortJobId(jobId)} completed`
          );
        }
        else if (envelope.type === "job.failed") setError(payload.error || payload.message || "Apply job failed");
        loadAcMetrics();
        if (activeTab === "jobs") loadJobs({ fullDetail: true, silent: true });
        if (activeTab === "review" || activeTab === "history") loadProposals({ silent: true });
        return;
      }

      if (envelope?.type === "job.completed" || envelope?.type === "proposals.batch") {
        loadAcMetrics();
        if (activeTab === "jobs") loadJobs({ fullDetail: true, silent: true });
        loadProposals({ silent: true });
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
        loadJobs({ fullDetail: true, silent: true });
      }
    },
    [activeTab, loadAcMetrics, loadJobs, loadProposals, pushToast]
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
    if (!ac) return undefined;
    let stopped = false;
    let inFlight = false;
    let sawActive = hasActiveJobs;
    let activeController = null;
    const reqAc = ac;
    const pollWorkerStatus = () => {
      if (stopped || inFlight) return;
      inFlight = true;
      const controller = new AbortController();
      activeController = controller;
      getWorkersStatus({ ac_no: Number(reqAc) }, { signal: controller.signal })
        .then((ws) => {
          if (stopped || activeAcRef.current !== reqAc || !ws) return;
          setWorkerOnline((ws.workers || []).some(isWorkerHealthy));
          const active = ws.active_polling_identity_jobs;
          if (active?.length) {
            sawActive = true;
            setJobs((prev) => mergeJobLists(prev, active));
          } else if (sawActive) {
            sawActive = false;
            if (!streamHealthy) {
              loadJobs({ fullDetail: activeTab === "jobs", silent: true });
              loadAcMetrics();
            }
          }
        })
        .catch((err) => {
          if (!stopped && err?.name !== "AbortError") setWorkerOnline(false);
        })
        .finally(() => {
          if (activeController === controller) activeController = null;
          inFlight = false;
        });
    };
    pollWorkerStatus();
    const intervalMs =
      hasActiveJobs && (activeTab === "jobs" || activeTab === "overview")
        ? streamHealthy
          ? 8000
          : 4000
        : streamHealthy
          ? 60000
          : 15000;
    const id = window.setInterval(pollWorkerStatus, intervalMs);
    return () => {
      stopped = true;
      clearInterval(id);
      if (activeController) activeController.abort();
    };
  }, [ac, streamHealthy, hasActiveJobs, activeTab, loadJobs, loadAcMetrics]);

  useEffect(() => {
    if (!applyJobTrack?.jobId) return undefined;
    let stopped = false;
    const startedAt = applyJobTrack.queuedAt || Date.now();
    const poll = async () => {
      if (stopped) return;
      if (Date.now() - startedAt > APPLY_JOB_TIMEOUT_MS) {
        trackedApplyJobIdRef.current = null;
        setApplyJobTrack(null);
        pushToast("Bulk apply still running — check Jobs tab.");
        return;
      }
      try {
        const job = await api.getIdentityJob(applyJobTrack.jobId);
        if (stopped) return;
        if (TERMINAL_JOB_STATUSES.has(job.status)) {
          trackedApplyJobIdRef.current = null;
          setApplyJobTrack(null);
          if (job.status === "completed") pushToast(`Apply job ${shortJobId(job.job_id)} completed`);
          else if (job.status === "failed") setError(job.error || "Apply job failed");
          loadAcMetrics();
          loadJobs({ fullDetail: true, silent: true });
          loadProposals({ silent: true });
        }
      } catch {
        /* ignore */
      }
    };
    poll();
    const id = window.setInterval(poll, APPLY_JOB_POLL_MS);
    return () => {
      stopped = true;
      clearInterval(id);
    };
  }, [applyJobTrack, loadAcMetrics, loadJobs, loadProposals, pushToast]);

  const latestCompletedJob = useMemo(
    () =>
      jobs.find(
        (j) =>
          j.status === "completed" &&
          j.payload?.op !== "apply_ac" &&
          j.payload?.op !== "retry_ai"
      ),
    [jobs]
  );

  const focusedProposal = useMemo(
    () => proposals.find((p) => p.proposal_id === focusedProposalId) || null,
    [proposals, focusedProposalId]
  );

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

  const eligibleBulkCount = useMemo(() => {
    if (selected.size > 0) return selected.size;
    if (statusFilter !== "draft" && statusFilter !== "approved") return 0;
    return Number(scopeSummary?.eligible_count) || 0;
  }, [selected.size, scopeSummary, statusFilter]);

  const expectedApply = ac ? `APPLY AC ${ac}` : "";
  const expectedRollback = ac ? `ROLLBACK AC ${ac}` : "";

  const submitJob = async () => {
    if (!ac) return;
    setBusy(true);
    setBusyAction("submit");
    setError("");
    try {
      const job = await api.submitIdentityJob({
        scope_type: "ac",
        ac_no: Number(ac),
        ai_mode: aiMode,
        batch_size: Number(batchSize),
        ai_provider: provider,
        ai_model: model.trim() || null,
        max_cost_usd: Number(costLimit),
        idempotency_key: `ac-${ac}-${Date.now()}`,
      });
      pushToast(job.deduplicated ? `Job already queued (${shortJobId(job.job_id)})` : `Scan queued (${shortJobId(job.job_id)})`);
      setActiveTab("jobs");
      await loadJobs({ fullDetail: true });
    } catch (err) {
      setError(err?.message || "Failed to start scan");
    } finally {
      setBusy(false);
      setBusyAction("");
    }
  };

  const cancelJob = async (jobId) => {
    setBusy(true);
    setBusyAction("cancel");
    try {
      const job = await api.cancelIdentityJob(jobId);
      pushToast(job.status === "cancelled" ? "Job cancelled" : "Cancel requested");
      await loadJobs({ fullDetail: true });
    } catch (err) {
      setError(err?.message || "Cancel failed");
    } finally {
      setBusy(false);
      setBusyAction("");
    }
  };

  const resumeJob = async (jobId, maxCostUsd = null) => {
    setBusy(true);
    try { await api.resumeIdentityJob(jobId, maxCostUsd == null ? {} : { max_cost_usd: Number(maxCostUsd) }); await loadJobs({ fullDetail: true }); }
    catch (err) { setError(err?.message || "Resume failed"); }
    finally { setBusy(false); }
  };
  const editProposal = async (proposalId, value) => {
    setBusy(true);
    try { await api.editIdentityProposal(proposalId, { value, reason }); await loadProposals(); pushToast("Manual correction saved for approval"); }
    catch (err) { setError(err?.message || "Edit failed"); }
    finally { setBusy(false); }
  };
  const retryProposalAi = async (proposalId, notes = "") => {
    if (!proposalId) return;
    setBusy(true);
    setBusyAction("retry_ai");
    setError("");
    try {
      const res = await api.retryIdentityProposalAi(proposalId, { notes: notes || null });
      pushToast(
        res.deduplicated
          ? `AI retry already queued (${shortJobId(res.job_id)})`
          : `AI retry queued on worker (${shortJobId(res.job_id)})`
      );
      setActiveTab("jobs");
      await loadJobs({ fullDetail: true });
    } catch (err) {
      const msg = err?.message || "AI retry failed";
      setError(msg);
      pushToast(msg);
    } finally {
      setBusy(false);
      setBusyAction("");
    }
  };

  const runBatch = async (action) => {
    const ids = [...selected];
    if (!ac || ids.length === 0) {
      setError("Select at least one correction");
      return;
    }
    if ((action === "approve" || action === "apply") && confirmation.trim() !== expectedApply) {
      setError(`Type exactly: ${expectedApply}`);
      return;
    }
    if (action === "rollback" && confirmation.trim() !== expectedRollback) {
      setError(`Type exactly: ${expectedRollback}`);
      return;
    }
    setBusy(true);
    setBusyAction(`batch_${action}`);
    setError("");
    try {
      for (let i = 0; i < ids.length; i += BATCH_MAX) {
        const proposal_ids = ids.slice(i, i + BATCH_MAX);
        const body = { ac_no: Number(ac), proposal_ids, reason: reason.trim(), confirmation: confirmation.trim() };
        if (action === "approve") await api.approveIdentityProposals(body);
        else if (action === "reject") await api.rejectIdentityProposals({ ac_no: Number(ac), proposal_ids, reason: reason.trim() });
        else if (action === "apply") await api.applyIdentityProposals(body);
        else if (action === "rollback") await api.rollbackIdentityProposals(body);
      }
      pushToast(`${action} completed for ${ids.length} correction(s)`);
      setSelected(new Set());
      await loadProposals();
      await loadAcMetrics();
    } catch (err) {
      setError(err?.message || `Failed to ${action}`);
    } finally {
      setBusy(false);
      setBusyAction("");
    }
  };

  const ensureApplyConfirmation = () => {
    if (confirmation.trim() !== expectedApply) {
      const msg = `Type exactly: ${expectedApply}`;
      setError(msg);
      pushToast(msg);
      return false;
    }
    if (reason.trim().length < 10) {
      const msg = "Reason must be at least 10 characters.";
      setError(msg);
      pushToast(msg);
      return false;
    }
    return true;
  };

  const approveScopedBulk = async () => {
    if (!ensureApplyConfirmation()) return;
    setBusy(true);
    setBusyAction("approve_scoped");
    try {
      const res = await api.approveScopedAc({
        ac_no: Number(ac),
        reason: reason.trim(),
        confirmation: confirmation.trim(),
        job_id: jobFilter || undefined,
        kind: kindFilter || undefined,
        encoding_filter: encodingFilter !== "all" ? encodingFilter : undefined,
      });
      pushToast(`Approved ${res.approved_count} correction(s)`);
      await loadProposals();
      await loadAcMetrics();
    } catch (err) {
      setError(err?.message || "Scoped approve failed");
    } finally {
      setBusy(false);
      setBusyAction("");
    }
  };

  const triggerAcApplyJob = async () => {
    if (!ensureApplyConfirmation()) return;
    if (selected.size > 0) {
      if (statusFilter === "draft") {
        await runBatch("approve");
        await runBatch("apply");
      } else if (statusFilter === "approved") {
        await runBatch("apply");
      }
      return;
    }
    if (statusFilter !== "approved") {
      setError('Filter status to "approved" or approve drafts first.');
      return;
    }
    setBusy(true);
    setBusyAction("apply_scoped");
    try {
      const res = await api.triggerApplyAc({
        ac_no: Number(ac),
        mode: "apply_approved",
        reason: reason.trim(),
        confirmation: confirmation.trim(),
        job_id: jobFilter || undefined,
        kind: kindFilter || undefined,
        encoding_filter: encodingFilter !== "all" ? encodingFilter : undefined,
      });
      trackedApplyJobIdRef.current = res.job_id;
      setApplyJobTrack({ jobId: res.job_id, count: res.counts?.to_apply, queuedAt: Date.now() });
      const refreshed = res.approval_window_refreshed;
      pushToast(
        res.deduplicated
          ? `Apply already queued (${shortJobId(res.job_id)})`
          : `Apply queued for ${res.counts?.to_apply ?? "?"} correction(s)` +
              (refreshed ? ` · approval window refreshed (${refreshed})` : "")
      );
      setActiveTab("jobs");
      await loadJobs({ fullDetail: true });
    } catch (err) {
      const msg = err?.message || "Failed to queue apply";
      setError(msg);
      pushToast(msg);
    } finally {
      setBusy(false);
      setBusyAction("");
    }
  };

  const goReviewForJob = (jobId) => {
    if (jobId) setJobFilter(jobId);
    setStatusFilter("draft");
    setActiveTab("review");
  };

  return (
    <div className="ra-page pi-workspace">
      <header className="pi-workspace-header">
        <h1>Polling Identity</h1>
        <p className="ra-muted">
          Investigate and correct polling station records for the selected constituency. Scans and apply
          jobs run on the dedicated worker — details stay on Jobs unless you need them.
        </p>
      </header>

      {error ? (
        <div className="ra-alert ra-alert-error" role="alert">
          {error}
          <button type="button" className="ra-btn ra-btn-sm" style={{ marginLeft: 8 }} onClick={() => setError("")}>
            Dismiss
          </button>
        </div>
      ) : null}

      <div className="pi-scope-bar">
        <label className="ra-form-field">
          <span className="ra-form-label">District</span>
          <select
            className="ra-input"
            value={district}
            onChange={(e) => {
              setDistrict(e.target.value);
              setAc("");
            }}
          >
            <option value="">Select district</option>
            {districts.map((d) => (
              <option key={d.district_code} value={d.district_code}>
                {d.name}
              </option>
            ))}
          </select>
        </label>
        <label className="ra-form-field">
          <span className="ra-form-label">Assembly constituency</span>
          <select className="ra-input" value={ac} disabled={!district} onChange={(e) => setAc(e.target.value)}>
            <option value="">{district ? "Select AC" : "Select district first"}</option>
            {acs.map((row) => (
              <option key={row.ac_no} value={row.ac_no}>
                AC {String(row.ac_no).padStart(2, "0")} — {row.name}
              </option>
            ))}
          </select>
        </label>
        {ac ? (
          <div className="pi-scope-meta">
            <span
              className={`pi-worker-pill ${workerOnline ? "is-online" : "is-offline"}`}
              title={
                workerOnline
                  ? "GIS worker heartbeats are fresh in the database"
                  : "No fresh heartbeat in gis_worker_heartbeats (Railway may still show the container as running)"
              }
            >
              {workerOnline ? "Worker online" : "Worker offline"}
            </span>
            {latestCompletedJob ? (
              <span className="ra-muted">Last scan: {formatWhen(latestCompletedJob.finished_at)}</span>
            ) : null}
            {districtLabel && acLabel ? (
              <span className="ra-muted">
                {districtLabel} · {acLabel}
              </span>
            ) : null}
          </div>
        ) : null}
      </div>

      {ac ? (
        <div className="pi-metrics" aria-live="polite">
          {[
            { label: "Pending corrections", value: acMetrics?.pending, load: loadingMetrics },
            { label: "Ready to apply", value: acMetrics?.readyToApply, load: loadingMetrics },
            { label: "Needs investigation", value: acMetrics?.needsInvestigation, load: loadingMetrics },
            { label: "Applied corrections", value: acMetrics?.applied, load: loadingMetrics },
          ].map((m) => (
            <div key={m.label} className="pi-metric-card">
              <h3>{m.label}</h3>
              <strong>{m.load ? "…" : (m.value ?? "—")}</strong>
            </div>
          ))}
        </div>
      ) : null}

      <nav className="pi-tabs" aria-label="Polling identity sections">
        {TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            className={`pi-tab ${activeTab === tab.id ? "is-active" : ""}`}
            disabled={!ac && tab.id !== "overview"}
            onClick={() => setActiveTab(tab.id)}
          >
            {tab.label}
          </button>
        ))}
      </nav>

      {!ac ? (
        <section className="pi-panel">
          <p className="ra-muted">Select a district and assembly constituency to open this workspace.</p>
        </section>
      ) : null}

      {ac && activeTab === "overview" ? (
        <section className="pi-panel">
          <h2 style={{ marginTop: 0 }}>Polling station correction</h2>
          <div className="ra-action-row">
            <span>Total records: <strong>{totalStations ?? "…"}</strong></span>
            <span>Processing strategy: <strong>{aiMode === "adaptive_ai" ? "Adaptive AI First" : aiMode.replaceAll("_", " ")}</strong></span>
            <label>Maximum estimated spending limit (USD) <input type="number" min={0.01} max={100} step={0.01} value={costLimit} onChange={(e) => setCostLimit(e.target.value)} /></label>
          </div>
          <details style={{ marginTop: 12 }}>
            <summary>Advanced Configuration</summary>
            <CardScanModes aiMode={aiMode} setAiMode={setAiMode} />
            {aiMode !== "deterministic" ? <div className="ra-action-row" style={{ marginTop: 12 }}>
              <label>Provider <select value={provider} onChange={(e) => { setProvider(e.target.value); setModel(""); }}><option value="openai">OpenAI</option><option value="gemini">Gemini</option></select></label>
              <label>Model <input value={model} list="polling-identity-models" maxLength={120} placeholder={identityConfig?.ai?.providers?.[provider]?.model || "Configured default"} onChange={(e) => setModel(e.target.value)} /></label>
              <datalist id="polling-identity-models">{provider === "openai" ? <option value="gpt-6-luna" /> : null}</datalist>
              <label>Maximum batch size <input type="number" min={1} max={aiMode === "adaptive_ai" ? 20 : 50} value={batchSize} onChange={(e) => setBatchSize(e.target.value)} /></label>
            </div> : null}
            <p className="ra-form-hint">Concurrency: {identityConfig?.ai?.max_concurrency ?? 3} · Prompt limit: {identityConfig?.ai?.max_prompt_chars ?? 18000} characters · Transient retries: {identityConfig?.correction_defaults?.max_transient_retries ?? 2} · Deadline: {identityConfig?.correction_defaults?.deadline_seconds ?? 3600} seconds</p>
          </details>
          <div className="ra-action-row" style={{ marginTop: 16 }}>
            <button type="button" className="ra-btn ra-btn-primary" disabled={busy} onClick={submitJob}>
              {busyAction === "submit" ? "Starting…" : "Start Correction Job"}
            </button>
          </div>
          {latestCompletedJob ? (
            <div className="ra-alert ra-alert-info" style={{ marginTop: 16 }}>
              <strong>Last scan completed</strong>
              <p style={{ margin: "6px 0 4px", fontSize: 13 }}>
                {formatScanJobStage(latestCompletedJob)}
              </p>
              <p className="ra-form-hint" style={{ margin: "4px 0 0" }}>
                {acMetrics?.pending ?? "—"} pending in Review now. {SCAN_STATIONS_CORRECTIONS_HINT}{" "}
                <button type="button" className="ra-btn ra-btn-sm" onClick={() => goReviewForJob(latestCompletedJob.job_id)}>
                  Open in Review
                </button>
              </p>
            </div>
          ) : null}
        </section>
      ) : null}

      {ac && activeTab === "jobs" ? (
        <section className="pi-panel" aria-busy={loadingJobs}>
          <h2 style={{ marginTop: 0 }}>Job activity</h2>
          <p className="ra-form-hint" style={{ marginTop: 0, marginBottom: 12 }}>
            {SCAN_STATIONS_CORRECTIONS_HINT}
          </p>
          {applyJobTrack ? (
            <div className="ra-alert ra-alert-info" role="status">
              Apply job in progress ({shortJobId(applyJobTrack.jobId)})…
            </div>
          ) : null}
          {loadingJobs && jobs.length === 0 ? (
            <p className="ra-muted">Loading jobs…</p>
          ) : jobs.length === 0 ? (
            <p className="ra-muted">No jobs yet. Start a scan from Overview.</p>
          ) : (
            <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 12 }}>
              {jobs.map((j) => (
                <li key={j.job_id}>
                  <JobCard
                    job={j}
                    busy={busy}
                    onCancel={() => cancelJob(j.job_id)}
                    onResume={(budget) => resumeJob(j.job_id, budget)}
                    onReview={() => goReviewForJob(j.job_id)}
                    onRequeueApply={() => {
                      setActiveTab("review");
                      setStatusFilter("approved");
                    }}
                    onOpenHistory={() => {
                      setActiveTab("history");
                      setStatusFilter("applied");
                    }}
                  />
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      {ac && activeTab === "review" ? (
        <ReviewWorkspace
          proposals={visibleProposals}
          total={proposalsTotal}
          loading={loadingProposals}
          focused={focusedProposal}
          focusedId={focusedProposalId}
          onFocus={setFocusedProposalId}
          selected={selected}
          onToggle={(id) =>
            setSelected((prev) => {
              const next = new Set(prev);
              if (next.has(id)) next.delete(id);
              else next.add(id);
              return next;
            })
          }
          statusFilter={statusFilter}
          setStatusFilter={(v) => {
            setStatusFilter(v);
            setPage(1);
          }}
          jobFilter={jobFilter}
          setJobFilter={setJobFilter}
          kindFilter={kindFilter}
          setKindFilter={setKindFilter}
          encodingFilter={encodingFilter}
          setEncodingFilter={setEncodingFilter}
          jobs={jobs}
          scopeSummary={scopeSummary}
          loadingScope={loadingScope}
          eligibleBulkCount={eligibleBulkCount}
          expectedApply={expectedApply}
          expectedRollback={expectedRollback}
          confirmation={confirmation}
          setConfirmation={setConfirmation}
          reason={reason}
          setReason={setReason}
          busy={busy}
          busyAction={busyAction}
          step4ApplyGuard={step4ApplyGuard}
          onApproveScoped={approveScopedBulk}
          onApplyScoped={triggerAcApplyJob}
          onBatch={runBatch}
          onRetryAi={retryProposalAi}
          onEdit={editProposal}
          aiEnabled={Boolean(identityConfig?.ai?.enabled)}
          aiRetryKinds={AI_RETRY_KINDS}
          selectedCount={selected.size}
          page={page}
          pageSize={pageSize}
          onPageChange={setPage}
          onPageSizeChange={(s) => {
            setPageSize(s);
            setPage(1);
          }}
          mode="review"
          approvalTtlMinutes={identityConfig?.approval_ttl_minutes}
          acWideDraftCount={acMetrics?.pending}
        />
      ) : null}

      {ac && activeTab === "history" ? (
        <ReviewWorkspace
          proposals={visibleProposals}
          total={proposalsTotal}
          loading={loadingProposals}
          focused={focusedProposal}
          focusedId={focusedProposalId}
          onFocus={setFocusedProposalId}
          selected={selected}
          onToggle={(id) =>
            setSelected((prev) => {
              const next = new Set(prev);
              if (next.has(id)) next.delete(id);
              else next.add(id);
              return next;
            })
          }
          statusFilter={statusFilter}
          setStatusFilter={(v) => {
            setStatusFilter(v);
            setPage(1);
          }}
          jobFilter={jobFilter}
          setJobFilter={setJobFilter}
          kindFilter={kindFilter}
          setKindFilter={setKindFilter}
          encodingFilter={encodingFilter}
          setEncodingFilter={setEncodingFilter}
          jobs={jobs}
          expectedApply={expectedApply}
          expectedRollback={expectedRollback}
          confirmation={confirmation}
          setConfirmation={setConfirmation}
          reason={reason}
          setReason={setReason}
          busy={busy}
          busyAction={busyAction}
          step4ApplyGuard={step4ApplyGuard}
          onBatch={runBatch}
          selectedCount={selected.size}
          page={page}
          pageSize={pageSize}
          onPageChange={setPage}
          onPageSizeChange={(s) => {
            setPageSize(s);
            setPage(1);
          }}
          mode="history"
        />
      ) : null}
    </div>
  );
}

function CardScanModes({ aiMode, setAiMode }) {
  const modes = [
    { id: "adaptive_ai", title: "Adaptive AI First (default)", hint: "Batch interpretation with verification only for uncertain results" },
    { id: "deterministic", title: "Deterministic scan", hint: "Fast, rule-based" },
    { id: "ai_first", title: "AI first (recommended)", hint: "Interpret every selected station in batches" },
    { id: "deep_ai", title: "Deep AI", hint: "AI first with verification of uncertain results" },
    { id: "hybrid", title: "Hybrid scan", hint: "AI for ambiguous cases" },
    { id: "full_ai", title: "Full AI investigation", hint: "Comprehensive (slower)" },
  ];
  return (
    <div className="pi-scan-modes">
      {modes.map((m) => (
        <label key={m.id} className="pi-scan-mode">
          <input type="radio" name="pi-ai-mode" checked={aiMode === m.id} onChange={() => setAiMode(m.id)} />
          <span>
            <strong>{m.title}</strong>
            <span className="ra-muted" style={{ display: "block", fontSize: 12 }}>
              {m.hint}
            </span>
          </span>
        </label>
      ))}
    </div>
  );
}

function JobCard({ job, busy, onResume, onCancel, onReview, onRequeueApply, onOpenHistory }) {
  const [resumeBudget, setResumeBudget] = useState("");
  const progress = Math.min(100, Math.max(0, Number(job.progress) || 0));
  const aiMetrics = job.result?.ai_metrics || job.payload?.ai_metrics;
  const aiSpend = aiMetrics?.estimated_cost_usd;
  const legacyUsageMissing = job.status === "completed" && job.ai_mode === "full_ai" &&
    !job.payload?.processing_mode && Number(job.result?.processed_records || 0) > 0 &&
    !Number(aiMetrics?.provider_requests || 0);
  const budgetPaused = job.status === "failed" && /spending budget limit reached/i.test(job.phase || "");
  const elapsedSeconds = Math.max(0, Math.floor((new Date(job.finished_at || Date.now()).getTime() - new Date(job.started_at || job.created_at).getTime()) / 1000));
  const draftCount = job.result?.proposals_drafted ?? job.payload?.proposals_drafted ?? Number((job.phase || "").match(/(\d+) draft correction/)?.[1] || 0);
  const cancellable = (job.status === "queued" || job.status === "running") && !job.cancel_requested;
  const isApply = job.payload?.op === "apply_ac";
  const isRetryAi = job.payload?.op === "retry_ai";
  const retryLooksLikeScan =
    isRetryAi &&
    (job.status === "running" || job.status === "queued") &&
    typeof job.phase === "string" &&
    (/\bstations processed\b/i.test(job.phase) ||
      /\bdrafted \d+\/\d+ findings\b/i.test(job.phase) ||
      /\bScanning\b/i.test(job.phase) ||
      /\bScanned AC\b/i.test(job.phase));
  const retriesExhausted =
    job.status === "failed" && job.attempt != null && job.max_attempts != null && job.attempt >= job.max_attempts;
  const applySummary = summarizeApplyJobResult(job.result);
  const friendlyError = job.status === "failed" && job.error && !budgetPaused ? humanizeJobError(job.error, job) : null;

  return (
    <article className="pi-job-card">
      <div className="pi-job-card-header">
        <div>
          <h3 className="pi-job-card-title">{jobDisplayTitle(job)}</h3>
          <p className="ra-muted" style={{ margin: "4px 0 0", fontSize: 12 }}>
            AC {job.ac_no} · Job {shortJobId(job.job_id)}
          </p>
        </div>
        <StatusBadge tone={jobStatusTone(job.status, job.cancel_requested)}>
          {budgetPaused ? "Paused · budget limit" : job.cancel_requested ? `${job.status} · cancelling` : job.status}
        </StatusBadge>
      </div>
      <dl className="pi-job-meta-grid">
        <div>
          <dt>Progress</dt>
          <dd>{progress}%</dd>
        </div>
        <div>
          <dt>{isApply || isRetryAi ? "Stage" : "Stations → corrections"}</dt>
          <dd>{isApply || isRetryAi ? job.phase || "—" : formatScanJobStage(job)}</dd>
        </div>
        <div>
          <dt>Retries</dt>
          <dd>
            {job.attempt != null ? `${job.attempt}/${job.max_attempts ?? "?"}` : "—"}
            {retriesExhausted ? " · exhausted" : ""}
          </dd>
        </div>
        <div>
          <dt>{job.finished_at ? "Finished" : "Started"}</dt>
          <dd>{formatWhen(job.finished_at || job.created_at)}</dd>
        </div>
        {job.payload?.processing_mode ? <>
          <div><dt>Processed stations</dt><dd>{job.result?.processed_records ?? job.payload?.processed_records ?? 0} / {job.result?.total_records ?? job.payload?.total_records ?? "—"}</dd></div>
          <div><dt>Generated corrections</dt><dd>{draftCount}</dd></div>
          <div><dt>Elapsed time</dt><dd>{Math.floor(elapsedSeconds / 60)}m {elapsedSeconds % 60}s</dd></div>
          <div><dt>API requests</dt><dd>{aiMetrics?.provider_requests ?? 0}</dd></div>
        </> : null}
        {legacyUsageMissing ? <div>
          <dt>AI spend (USD)</dt>
          <dd>Usage not recorded for this job</dd>
        </div> : aiSpend != null ? <div>
          <dt>{job.status === "completed" ? "Estimated AI spend (USD)" : "Estimated AI spend so far (USD)"}</dt>
          <dd>${Number(aiSpend).toFixed(6)}</dd>
        </div> : null}
      </dl>
      {job.result?.ai_metrics || job.payload?.ai_metrics ? <dl className="pi-job-meta-grid">
        {Object.entries(job.result?.ai_metrics || job.payload?.ai_metrics || {}).map(([key, value]) => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{typeof value === "number" ? Number(value.toFixed(6)) : String(value)}</dd></div>)}
      </dl> : null}
      <div className="ra-progress-track" role="progressbar" aria-valuenow={progress} aria-valuemin={0} aria-valuemax={100}>
        <div className="ra-progress-fill" style={{ width: `${progress}%` }} />
      </div>
      {retryLooksLikeScan ? (
        <p className="ra-alert ra-alert-danger" style={{ margin: 0, fontSize: 13 }}>
          This job is labeled <strong>AI retry</strong> but the worker is running a <strong>full AC scan</strong>{" "}
          (old GIS worker build). <strong>Cancel</strong> this job, redeploy the GIS worker, then retry on one
          correction again. Stage should say &quot;Calling AI provider&quot;, not hundreds of findings.
        </p>
      ) : null}
      {job.status === "completed" && isRetryAi ? (
        <p className="ra-alert ra-alert-info" style={{ margin: 0, fontSize: 13 }}>
          AI updated the draft correction. Open Review to see the new preview.
        </p>
      ) : null}
      {job.status === "completed" && !isApply && !isRetryAi && summarizeScanJobResult(job) ? (
        <p className="ra-alert ra-alert-info" style={{ margin: 0, fontSize: 13 }}>
          {formatScanJobStage(job)}. {SCAN_STATIONS_CORRECTIONS_HINT}
        </p>
      ) : null}
      {job.status === "completed" && isApply && applySummary ? (
        <p className="ra-alert ra-alert-info" style={{ margin: 0, fontSize: 13 }}>
          Applied <strong>{applySummary.applied}</strong>, skipped <strong>{applySummary.skipped}</strong>
          {applySummary.targeted ? ` (targeted ~${applySummary.targeted})` : ""}. Already-applied corrections are
          never run twice.
        </p>
      ) : null}
      {friendlyError ? (
        <div className="pi-job-error-block">
          <strong>{friendlyError.title}</strong>
          <p>{friendlyError.detail}</p>
          <p className="ra-muted" style={{ fontSize: 11, margin: "8px 0 0" }}>
            Technical: {job.error}
          </p>
        </div>
      ) : null}
      {budgetPaused ? <p className="ra-form-hint">Progress is saved. Increase the maximum spending limit to resume this correction job.</p> : null}
      <div className="ra-action-row">
        {["failed", "cancelled"].includes(job.status) && ["ai_first", "deep_ai", "adaptive_ai"].includes(job.payload?.processing_mode) ? <>
          {budgetPaused ? <label>New maximum spending limit (USD) <input type="number" min={Number(job.payload?.max_cost_usd || 0) + 0.01} max={100} step={0.01} value={resumeBudget} onChange={(e) => setResumeBudget(e.target.value)} /></label> : null}
          <button type="button" className="ra-btn ra-btn-sm" disabled={busy || (budgetPaused && !(Number(resumeBudget) > Number(job.payload?.max_cost_usd || 0)))} onClick={() => onResume(budgetPaused ? resumeBudget : null)}>Resume saved scan</button>
        </> : null}
        {job.status === "completed" && !isApply ? (
          <button type="button" className="ra-btn ra-btn-primary ra-btn-sm" onClick={onReview}>
            Review results
          </button>
        ) : null}
        {job.status === "failed" && isApply && friendlyError?.action === "history" ? (
          <button type="button" className="ra-btn ra-btn-sm" onClick={onOpenHistory}>
            Open History
          </button>
        ) : null}
        {job.status === "failed" && isApply && friendlyError?.action !== "history" ? (
          <button type="button" className="ra-btn ra-btn-primary ra-btn-sm" onClick={onRequeueApply}>
            Review remaining &amp; queue new apply
          </button>
        ) : null}
        {cancellable ? (
          <button type="button" className="ra-btn ra-btn-sm" disabled={busy} onClick={onCancel}>
            Cancel
          </button>
        ) : null}
        <details className="pi-tech-details">
          <summary>Technical details</summary>
          <pre>{JSON.stringify({ job_id: job.job_id, payload: job.payload, error: job.error }, null, 2)}</pre>
        </details>
      </div>
    </article>
  );
}

function ReviewWorkspace({
  proposals,
  total,
  loading,
  focused,
  focusedId,
  onFocus,
  selected,
  onToggle,
  statusFilter,
  setStatusFilter,
  jobFilter,
  setJobFilter,
  kindFilter,
  setKindFilter,
  encodingFilter,
  setEncodingFilter,
  jobs,
  scopeSummary,
  loadingScope,
  eligibleBulkCount,
  expectedApply,
  expectedRollback,
  confirmation,
  setConfirmation,
  reason,
  setReason,
  busy,
  busyAction,
  step4ApplyGuard,
  onApproveScoped,
  onApplyScoped,
  onBatch,
  onRetryAi,
  onEdit,
  aiEnabled,
  aiRetryKinds,
  selectedCount,
  page,
  pageSize,
  onPageChange,
  onPageSizeChange,
  mode,
  approvalTtlMinutes,
  acWideDraftCount,
}) {
  const [editValue, setEditValue] = useState("");
  const [retryNotes, setRetryNotes] = useState("");
  const isHistory = mode === "history";
  const ttl = approvalTtlMinutes ?? 15;
  const jobScopedEmpty =
    !isHistory && jobFilter && !loading && total === 0 && (acWideDraftCount ?? 0) > 0;
  return (
    <section className="pi-panel">
      <h2 style={{ marginTop: 0 }}>{isHistory ? "Correction history" : "Review and apply"}</h2>
      {!isHistory && scopeSummary ? (
        <p className="ra-scope-callout" role="status">
          <strong>Scope</strong> — {loadingScope ? "…" : eligibleBulkCount} eligible ·{" "}
          {scopeSummary.unique_polling_stations ?? "—"} stations · {scopeSummary.unique_booths ?? "—"} booths
        </p>
      ) : null}
      {jobScopedEmpty ? (
        <p className="ra-scope-callout" role="status">
          No rows match this scan job filter, but AC {scopeSummary?.ac_no ?? "—"} still has{" "}
          <strong>{acWideDraftCount}</strong> draft(s) overall. Set{" "}
          <button type="button" className="ra-btn ra-btn-sm" onClick={() => setJobFilter("")}>
            All jobs
          </button>{" "}
          to review them. (After deploy, reused corrections also appear under the scan that re-ran them.)
        </p>
      ) : null}
      {!isHistory && jobFilter && !loading && total === 0 && eligibleBulkCount === 0 && (acWideDraftCount ?? 0) === 0 ? (
        <p className="ra-scope-callout" role="status">
          This completed scan has no draft corrections in scope. Check the Jobs tab: if the result shows{" "}
          <code>execution_mode: reused</code> with <code>proposals: 0</code>, data did not change since the prior run.
          Try a new scan with <strong>force full scan</strong> from the API, or confirm the worker finished without error.
        </p>
      ) : null}

      <div className="ra-filter-bar" style={{ marginBottom: 12 }}>
        <label className="ra-form-field">
          <span className="ra-form-label">Status</span>
          <select className="ra-input" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            {isHistory ? (
              <>
                <option value="applied">applied</option>
                <option value="rejected">rejected</option>
                <option value="rolled_back">rolled_back</option>
              </>
            ) : (
              <>
                <option value="draft">draft</option>
                <option value="approved">approved</option>
                <option value="ALL">all active</option>
              </>
            )}
          </select>
        </label>
        <label className="ra-form-field">
          <span className="ra-form-label">Scan job</span>
          <select className="ra-input" value={jobFilter} onChange={(e) => setJobFilter(e.target.value)}>
            <option value="">All jobs</option>
            {jobs.map((j) => (
              <option key={j.job_id} value={j.job_id}>
                {shortJobId(j.job_id)} — {jobDisplayTitle(j)}
              </option>
            ))}
          </select>
        </label>
        <label className="ra-form-field">
          <span className="ra-form-label">Kind</span>
          <select className="ra-input" value={kindFilter} onChange={(e) => setKindFilter(e.target.value)}>
            <option value="">All kinds</option>
            <option value="normalize_station_name">Rename station</option>
            <option value="link_booth_locality">Link booth</option>
            <option value="unresolved_encoding">Unresolved encoding</option>
          </select>
        </label>
        <label className="ra-form-field">
          <span className="ra-form-label">Encoding</span>
          <select className="ra-input" value={encodingFilter} onChange={(e) => setEncodingFilter(e.target.value)}>
            <option value="all">All</option>
            <option value="encoded">Any suspected encoding</option>
            <option value="krutidev_010">Kruti Dev</option>
          </select>
        </label>
      </div>

      {!isHistory ? (
        <div className="pi-bulk-safety">
          <p className="ra-form-hint" style={{ marginTop: 0 }}>
            Type <span className="ra-code">{expectedApply}</span> for approve / apply.{" "}
            <strong>Queue apply job</strong> only processes rows still in <span className="ra-code">approved</span>
            — already <span className="ra-code">applied</span> corrections are skipped automatically. On enqueue,
            the API refreshes the approval window for the current filter. Manual single-row apply still respects a{" "}
            {ttl}-minute approval TTL.
          </p>
          <div style={{ display: "grid", gap: 12, maxWidth: 480 }}>
            <label className="ra-form-field">
              <span className="ra-form-label">Reason (min 10 characters)</span>
              <input className="ra-input" value={reason} onChange={(e) => setReason(e.target.value)} />
            </label>
            <label className="ra-form-field">
              <span className="ra-form-label">Confirmation</span>
              <input
                className="ra-input"
                placeholder={expectedApply}
                value={confirmation}
                onChange={(e) => setConfirmation(e.target.value)}
                autoComplete="off"
              />
            </label>
          </div>
        </div>
      ) : null}

      <div className="pi-review-split">
        <div>
          {loading && proposals.length === 0 ? (
            <p className="ra-muted">Loading corrections…</p>
          ) : proposals.length === 0 ? (
            <p className="ra-muted">No corrections for this filter.</p>
          ) : (
            <ul className="pi-correction-list">
              {proposals.map((row) => (
                <li key={row.proposal_id}>
                  <button
                    type="button"
                    className={`pi-correction-row ${focusedId === row.proposal_id ? "is-selected" : ""}`}
                    onClick={() => onFocus(row.proposal_id)}
                  >
                    <span style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                      <strong style={{ fontSize: 13 }}>{kindLabel(row.kind)}</strong>
                      <StatusBadge tone={row.has_conflict ? "warning" : "neutral"}>{row.status}</StatusBadge>
                    </span>
                    <span className="ra-muted" style={{ fontSize: 12 }}>
                      {previewCell(row)}
                    </span>
                    <span className="ra-muted" style={{ fontSize: 11 }}>
                      {encodingLabel(row)} · conf {row.confidence != null ? Number(row.confidence).toFixed(2) : "—"}
                    </span>
                  </button>
                  {!isHistory ? (
                    <label
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 8,
                        padding: "4px 12px 8px",
                        fontSize: 12,
                        borderBottom: "1px solid var(--ra-border)",
                      }}
                    >
                      <input
                        type="checkbox"
                        checked={selected.has(row.proposal_id)}
                        onChange={() => onToggle(row.proposal_id)}
                      />
                      Select for bulk action
                    </label>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
          <Pagination
            page={page}
            pageSize={pageSize}
            totalItems={total}
            disabled={busy || loading}
            onPageChange={onPageChange}
            onPageSizeChange={onPageSizeChange}
          />
        </div>

        <aside className="pi-detail-panel">
          {!focused ? (
            <p className="ra-muted">Select a correction to see evidence and actions.</p>
          ) : (
            <>
              <h3>{kindLabel(focused.kind)}</h3>
              <StatusBadge tone={focused.has_conflict ? "warning" : "info"}>{focused.status}</StatusBadge>
              <div className="pi-job-meta-grid" style={{ margin: "12px 0" }}>
                <div><strong>Current value</strong><p>{focused.preview?.before_station_name ?? focused.preview?.before_booth_name ?? focused.preview?.original_value ?? "—"}</p></div>
                <div><strong>Proposed value</strong><p>{focused.preview?.after_station_name ?? focused.preview?.after_booth_name ?? focused.preview?.proposed_value ?? focused.preview?.village_name ?? "—"}</p></div>
              </div>
              {focused.evidence?.original_raw_value ? <p>Original source: {focused.evidence.original_raw_value}</p> : null}
              {focused.evidence?.script_repair?.decoded_unicode ? <p>Decoded: {focused.evidence.script_repair.decoded_unicode}</p> : null}
              <p>{focused.reason}</p>
              {!isHistory && focused.status === "draft" && ["normalize_station_name", "set_booth_name"].includes(focused.kind) ? <div>
                <label>Manual corrected value <input value={editValue} onChange={(e) => setEditValue(e.target.value)} maxLength={200} /></label>
                <button type="button" className="ra-btn" disabled={busy || !editValue.trim()} onClick={() => { onEdit(focused.proposal_id, editValue); setEditValue(""); }}>Save for approval</button>
                <label>AI retry notes <textarea value={retryNotes} maxLength={2000} onChange={(e) => setRetryNotes(e.target.value)} /></label>
              </div> : null}
              <dl className="pi-job-meta-grid">
                <div>
                  <dt>Confidence</dt>
                  <dd>{focused.confidence != null ? Number(focused.confidence).toFixed(2) : "—"}</dd>
                </div>
                <div>
                  <dt>Encoding</dt>
                  <dd>{encodingLabel(focused)}</dd>
                </div>
                <div>
                  <dt>Targets</dt>
                  <dd>
                    ps {focused.ps_id ?? "—"} · booth {focused.booth_id ?? "—"}
                  </dd>
                </div>
              </dl>
              {focused.has_conflict || focused.evidence?.needs_review ? (
                <div className="ra-alert ra-alert-warning">Needs investigation before apply.</div>
              ) : null}
              <details className="pi-tech-details">
                <summary>Evidence and preview (JSON)</summary>
                <pre>{JSON.stringify({ preview: focused.preview, evidence: focused.evidence }, null, 2)}</pre>
              </details>
              {!isHistory &&
              aiEnabled &&
              focused.status === "draft" &&
              aiRetryKinds?.has(focused.kind) ? (
                <button
                  type="button"
                  className="ra-btn"
                  style={{ marginBottom: 8, width: "100%" }}
                  disabled={busy}
                  onClick={() => onRetryAi(focused.proposal_id, retryNotes)}
                >
                  {busyAction === "retry_ai" ? "Queueing…" : "Retry with AI (worker)"}
                </button>
              ) : null}
              {!isHistory ? (
                <div className="pi-actions-sticky">
                  <button type="button" className="ra-btn" disabled={step4ApplyGuard || !selectedCount} onClick={() => onBatch("approve")}>
                    {batchBusyLabel("approve", busyAction)}
                  </button>
                  <button type="button" className="ra-btn ra-btn-primary" disabled={step4ApplyGuard || !selectedCount} onClick={() => onBatch("apply")}>
                    {batchBusyLabel("apply", busyAction)}
                  </button>
                  <button type="button" className="ra-btn" disabled={busy || !selectedCount} onClick={() => onBatch("reject")}>
                    Reject selected
                  </button>
                </div>
              ) : (
                <div className="pi-actions-sticky">
                  <button type="button" className="ra-btn" disabled={busy || !selectedCount} onClick={() => onBatch("rollback")}>
                    Rollback selected ({expectedRollback})
                  </button>
                </div>
              )}
            </>
          )}
          {!isHistory ? (
            <div style={{ marginTop: 16 }}>
              <p className="ra-form-hint">Bulk scoped actions (current filters, no row selection):</p>
              <div className="ra-action-row">
                <button
                  type="button"
                  className="ra-btn"
                  disabled={step4ApplyGuard || statusFilter !== "draft"}
                  title={statusFilter !== "draft" ? 'Set status filter to "draft"' : undefined}
                  onClick={onApproveScoped}
                >
                  Approve scoped ({eligibleBulkCount ?? "…"})
                </button>
                <button
                  type="button"
                  className="ra-btn ra-btn-primary"
                  disabled={step4ApplyGuard || statusFilter !== "approved"}
                  title={
                    step4ApplyGuard
                      ? "An apply job is already in progress"
                      : statusFilter !== "approved"
                        ? 'Set status filter to "approved"'
                        : `Requires confirmation: ${expectedApply}`
                  }
                  aria-busy={busyAction === "apply_scoped" || undefined}
                  onClick={onApplyScoped}
                >
                  {busyAction === "apply_scoped"
                    ? "Queuing apply job…"
                    : `Queue apply job (${eligibleBulkCount ?? "…"})`}
                </button>
              </div>
            </div>
          ) : null}
        </aside>
      </div>
    </section>
  );
}
