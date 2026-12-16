import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Pagination from "../../components/Pagination.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { DEFAULT_PAGE_SIZE } from "../../services/api/pagination.js";
import {
  getConstituency,
  listConstituencyOptions,
  listDistrictOptions,
} from "../../services/api/geographyApi.js";
import { getWorkersStatus } from "../../services/api/gisIntegrityApi.js";
import * as api from "../../services/api/pollingIdentityApi.js";
import { useJobEventStream } from "../../hooks/useJobEventStream.js";
import { JOB_STREAM_DOMAINS } from "../../hooks/jobStreamDomains.js";
import "./PollingIdentity.css";
import {
  BATCH_MAX,
  CORRECTION_STRATEGY,
  CORRECTION_STRATEGY_LABEL,
  DEFAULT_SPEND_LIMIT_USD,
  defaultModelForProvider,
  modelOptionsForProvider,
  TABS,
  TERMINAL_JOB_STATUSES,
  encodingLabel,
  formatCount,
  formatUsd,
  formatWhen,
  getEffectiveBatchTarget,
  getJobPauseKind,
  humanizeJobError,
  isBudgetPausedJob,
  isProviderPausedJob,
  isScanCorrectionJob,
  isStep4BulkAction,
  jobDisplayTitle,
  jobStatusCssClass,
  jobStatusLabel,
  jobStatusTone,
  kindLabel,
  proposalReviewFields,
  formatProposalReviewSummary,
  shortJobId,
  shouldMonitorScanJob,
  summarizeApplyJobResult,
  summarizeLiveJobMetrics,
  summarizeScanJobResult,
  formatScanJobStage,
  SCAN_STATIONS_CORRECTIONS_HINT,
  isWorkerHealthy,
  mergeJobLists,
  normalizeBreakdownByKind,
  PROPOSAL_KIND_FILTER_OPTIONS,
} from "./pollingIdentityUtils.js";

const EMPTY = [];
const APPLY_JOB_POLL_MS = 5000;
const APPLY_JOB_TIMEOUT_MS = 15 * 60 * 1000;
const LIVE_JOB_POLL_MS_ACTIVE = 5000;
const LIVE_JOB_POLL_MS_PAUSED = 30000;
const ACTIVE_JOBS_POLL_MS = 5000;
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

  const [provider, setProvider] = useState("openai");
  const [model, setModel] = useState("");
  const [costLimit, setCostLimit] = useState(DEFAULT_SPEND_LIMIT_USD);
  const [totalStations, setTotalStations] = useState(null);
  const [totalBooths, setTotalBooths] = useState(null);
  const [liveJobDetail, setLiveJobDetail] = useState(null);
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
  const liveJobPollInFlightRef = useRef(false);
  const activeAcRef = useRef(ac);
  const initializedJobFilterAcRef = useRef(null);
  const providerTouchedRef = useRef(false);

  useEffect(() => {
    activeAcRef.current = ac;
  }, [ac]);

  const step4BulkInFlight = busy && isStep4BulkAction(busyAction);
  const step4ApplyGuard = step4BulkInFlight || Boolean(applyJobTrack);

  const resetAcWorkspaceState = useCallback(() => {
    setPage(1);
    setSelected(new Set());
    setFocusedProposalId(null);
    setJobFilter("");
    initializedJobFilterAcRef.current = null;
    trackedApplyJobIdRef.current = null;
    setApplyJobTrack(null);
    setJobs([]);
    setProposals([]);
    setProposalsTotal(0);
    setScopeSummary(null);
    setAcMetrics(null);
    setLiveJobDetail(null);
    setTotalStations(null);
    setTotalBooths(null);
  }, []);

  const acListOptions = district ? acs : EMPTY;
  const overviewStationCount = ac ? totalStations : null;
  const overviewBoothCount = ac ? totalBooths : null;

  const selectTab = useCallback(
    (tabId) => {
      if (tabId === "history" && (statusFilter === "draft" || statusFilter === "approved" || statusFilter === "ALL")) {
        setStatusFilter("applied");
      }
      if ((tabId === "review" || tabId === "needs_review") && (statusFilter === "applied" || statusFilter === "rejected" || statusFilter === "rolled_back")) {
        setStatusFilter("draft");
      }
      if (tabId !== activeTab) {
        setPage(1);
      }
      setActiveTab(tabId);
    },
    [activeTab, statusFilter]
  );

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
        if (!providerTouchedRef.current) {
          const defaultProv = cfg?.correction_defaults?.provider || cfg?.ai?.default_provider;
          if (defaultProv) setProvider(defaultProv);
          const defaultMod = defaultModelForProvider(cfg, defaultProv || "openai");
          if (defaultMod) setModel((prev) => prev || defaultMod);
        }
        if (cfg?.correction_defaults?.max_cost_usd != null) {
          setCostLimit(cfg.correction_defaults.max_cost_usd);
        }
      }
    }).catch(() => {});
    return () => {
      stopped = true;
    };
  }, []);

  useEffect(() => {
    if (!ac) return undefined;
    let stopped = false;
    const reqAc = ac;
    Promise.all([api.getIdentityStationCount(reqAc), getConstituency(Number(reqAc))])
      .then(([stationRes, acRow]) => {
        if (stopped || activeAcRef.current !== reqAc) return;
        setTotalStations(stationRes?.total_records ?? null);
        setTotalBooths(acRow?.booth_count ?? null);
      })
      .catch(() => {
        if (!stopped && activeAcRef.current === reqAc) {
          setTotalStations(null);
          setTotalBooths(null);
        }
      });
    return () => {
      stopped = true;
    };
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
    if (!district) return undefined;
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
      const byKind = normalizeBreakdownByKind(breakdown?.by_kind);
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
            needs_review: activeTab === "needs_review" ? true : undefined,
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
    [ac, activeTab, statusFilter, page, pageSize, jobFilter, kindFilter, encodingFilter]
  );

  useEffect(() => {
    if (!ac) return undefined;
    queueMicrotask(() => {
      void loadAcMetrics();
    });
    return undefined;
  }, [ac, loadAcMetrics]);

  useEffect(() => {
    if (!ac) return undefined;
    queueMicrotask(() => {
      if (activeTab === "jobs") void loadJobs({ fullDetail: true });
      else if (activeTab === "review" || activeTab === "needs_review" || activeTab === "history") {
        void loadProposals();
        void loadJobs({ silent: true, fullDetail: false });
      } else if (activeTab === "overview") void loadJobs({ silent: true, fullDetail: false });
    });
    return undefined;
  }, [
    ac,
    activeTab,
    page,
    pageSize,
    statusFilter,
    jobFilter,
    kindFilter,
    encodingFilter,
    loadJobs,
    loadProposals,
  ]);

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
        if (activeTab === "review" || activeTab === "needs_review" || activeTab === "history") loadProposals({ silent: true });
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

  const trackedCorrectionJob = useMemo(() => {
    return (
      jobs.find(
        (j) => String(j.ac_no) === String(ac) && shouldMonitorScanJob(j) && !j.cancel_requested
      ) ||
      jobs.find((j) => isScanCorrectionJob(j) && shouldMonitorScanJob(j) && !j.cancel_requested) ||
      null
    );
  }, [jobs, ac]);

  const displayScanJob = useMemo(() => {
    if (!trackedCorrectionJob || !shouldMonitorScanJob(trackedCorrectionJob)) return null;
    if (liveJobDetail?.job_id === trackedCorrectionJob.job_id) return liveJobDetail;
    return trackedCorrectionJob;
  }, [trackedCorrectionJob, liveJobDetail]);

  useEffect(() => {
    if (!trackedCorrectionJob?.job_id || !shouldMonitorScanJob(trackedCorrectionJob)) {
      return undefined;
    }
    let stopped = false;
    const jobId = trackedCorrectionJob.job_id;
    const pauseKind = getJobPauseKind(trackedCorrectionJob);
    const intervalMs =
      pauseKind != null ||
      trackedCorrectionJob.status === "failed"
        ? LIVE_JOB_POLL_MS_PAUSED
        : LIVE_JOB_POLL_MS_ACTIVE;
    const poll = () => {
      if (stopped || liveJobPollInFlightRef.current) return;
      liveJobPollInFlightRef.current = true;
      api
        .getIdentityJob(jobId)
        .then((row) => {
          if (!stopped && row?.job_id === jobId) {
            setLiveJobDetail(row);
            if (TERMINAL_JOB_STATUSES.has(row.status) && !shouldMonitorScanJob(row)) {
              loadJobs({ silent: true, fullDetail: activeTab === "jobs" });
            }
          }
        })
        .catch(() => {})
        .finally(() => {
          liveJobPollInFlightRef.current = false;
        });
    };
    poll();
    const id = window.setInterval(poll, intervalMs);
    return () => {
      stopped = true;
      clearInterval(id);
      liveJobPollInFlightRef.current = false;
    };
  }, [trackedCorrectionJob, activeTab, loadJobs]);

  useEffect(() => {
    if (!ac || !hasActiveJobs) return undefined;
    const id = window.setInterval(() => {
      loadJobs({ silent: true, fullDetail: activeTab === "jobs" });
    }, ACTIVE_JOBS_POLL_MS);
    return () => clearInterval(id);
  }, [ac, hasActiveJobs, activeTab, loadJobs]);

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
    if (!ac) {
      setError("Select an assembly constituency before starting a correction job.");
      return;
    }
    if (displayScanJob) return;
    setBusy(true);
    setBusyAction("submit");
    setError("");
    try {
      const batchSize = getEffectiveBatchTarget(identityConfig);
      const job = await api.submitIdentityJob({
        scope_type: "ac",
        ac_no: Number(ac),
        ai_mode: CORRECTION_STRATEGY,
        batch_size: batchSize,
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
    try {
      const body = {};
      if (maxCostUsd != null) body.max_cost_usd = Number(maxCostUsd);
      if (providerTouchedRef.current) {
        body.ai_provider = provider;
        body.ai_model = model.trim() || defaultModelForProvider(identityConfig, provider) || null;
      }
      await api.resumeIdentityJob(jobId, body);
      await loadJobs({ fullDetail: true });
    }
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
      const res = await api.retryIdentityProposalAi(proposalId, {
        notes: notes || null,
        ai_provider: provider,
        ai_model: model.trim() || defaultModelForProvider(identityConfig, provider) || null,
      });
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
      const msg = "Select at least one correction";
      setError(msg);
      pushToast(msg);
      return;
    }
    if ((action === "approve" || action === "apply") && confirmation.trim() !== expectedApply) {
      const msg = `Type ${expectedApply} in the Confirmation box first.`;
      setError(msg);
      pushToast(msg);
      return;
    }
    if (action === "rollback" && confirmation.trim() !== expectedRollback) {
      const msg = `Type ${expectedRollback} in the Confirmation box first.`;
      setError(msg);
      pushToast(msg);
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
        else if (action === "acknowledge_collision") await api.acknowledgeProposalCollisions({ ac_no: Number(ac), proposal_ids, reason: reason.trim() });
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

  const acknowledgeCollisionGroup = async (proposalIds) => {
    const ids = [...new Set((proposalIds || []).filter(Boolean))];
    if (!ids.length) return;
    if (reason.trim().length < 10) {
      setError("Reason must be at least 10 characters.");
      return;
    }
    setBusy(true);
    setBusyAction("batch_acknowledge_collision");
    setError("");
    try {
      for (let i = 0; i < ids.length; i += BATCH_MAX) {
        await api.acknowledgeProposalCollisions({
          ac_no: Number(ac),
          proposal_ids: ids.slice(i, i + BATCH_MAX),
          reason: reason.trim(),
        });
      }
      pushToast(`Allowed shared school name for ${ids.length} room(s)`);
      setSelected((prev) => {
        const next = new Set(prev);
        ids.forEach((id) => next.delete(id));
        return next;
      });
      await loadProposals();
      await loadAcMetrics();
    } catch (err) {
      setError(err?.message || "Failed to allow shared school name");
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
              const nextDistrict = e.target.value;
              setDistrict(nextDistrict);
              setAc("");
              resetAcWorkspaceState();
              if (!nextDistrict) setActiveTab("overview");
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
          <select
            className="ra-input"
            value={ac}
            disabled={!district}
            onChange={(e) => {
              const nextAc = e.target.value;
              if (nextAc !== ac) resetAcWorkspaceState();
              setAc(nextAc);
              if (!nextAc) setActiveTab("overview");
            }}
          >
            <option value="">{district ? "Select AC" : "Select district first"}</option>
            {acListOptions.map((row) => (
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
            onClick={() => selectTab(tab.id)}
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
          <h2 style={{ marginTop: 0 }}>Correction job</h2>
          <p className="ra-form-hint" style={{ marginTop: 0 }}>
            One scan drafts proposals for human review — nothing is applied automatically.
          </p>
          <dl className="pi-ac-counts">
            <div>
              <dt>Polling stations</dt>
              <dd>{overviewStationCount ?? "…"}</dd>
            </div>
            <div>
              <dt>Election booths</dt>
              <dd>{overviewBoothCount ?? "…"}</dd>
            </div>
            <div>
              <dt>Strategy</dt>
              <dd>{CORRECTION_STRATEGY_LABEL}</dd>
            </div>
          </dl>
          <label className="ra-form-field pi-spend-limit">
            <span className="ra-form-label">
              Maximum estimated job budget (USD)
              <span className="ra-muted" style={{ fontWeight: 400, marginLeft: 6 }}>
                default {DEFAULT_SPEND_LIMIT_USD.toFixed(2)}
              </span>
            </span>
            <input
              className="ra-input"
              type="number"
              min={0.01}
              max={100}
              step={0.01}
              value={costLimit}
              onChange={(e) => setCostLimit(e.target.value)}
            />
          </label>
          <details className="pi-advanced" style={{ marginTop: 12 }}>
            <summary>Advanced configuration</summary>
            <div className="ra-action-row" style={{ marginTop: 12 }}>
              <label className="ra-form-field">
                <span className="ra-form-label">AI provider</span>
                <select
                  className="ra-input"
                  value={provider}
                  onChange={(e) => {
                    const nextProvider = e.target.value;
                    providerTouchedRef.current = true;
                    setProvider(nextProvider);
                    setModel(defaultModelForProvider(identityConfig, nextProvider));
                  }}
                >
                  <option value="openai">OpenAI</option>
                  <option value="gemini">Gemini</option>
                </select>
              </label>
              <label className="ra-form-field">
                <span className="ra-form-label">Model</span>
                {(() => {
                  const options = modelOptionsForProvider(identityConfig, provider);
                  const isKnown = options.includes(model);
                  return (
                    <>
                      <select
                        className="ra-input"
                        value={isKnown ? model : "__custom__"}
                        onChange={(e) => {
                          providerTouchedRef.current = true;
                          const val = e.target.value;
                          setModel(val === "__custom__" ? "" : val);
                        }}
                      >
                        {options.map((m) => (
                          <option key={m} value={m}>
                            {m}
                          </option>
                        ))}
                        <option value="__custom__">Custom model…</option>
                      </select>
                      {!isKnown ? (
                        <input
                          className="ra-input"
                          style={{ marginTop: 6 }}
                          value={model}
                          maxLength={120}
                          placeholder={
                            defaultModelForProvider(identityConfig, provider) || "Enter model name"
                          }
                          onChange={(e) => {
                            providerTouchedRef.current = true;
                            setModel(e.target.value);
                          }}
                        />
                      ) : null}
                    </>
                  );
                })()}
              </label>
            </div>
            <p className="ra-form-hint">
              Server batch target: {getEffectiveBatchTarget(identityConfig)} record(s) per request (adaptive
              reduction on the worker). Concurrency: {identityConfig?.ai?.max_concurrency ?? 3} · V2 prompt envelope:{" "}
              48,000 characters (server legacy cap: {identityConfig?.ai?.max_prompt_chars ?? 18000}).
              {identityConfig?.ai?.providers?.[provider]?.configured === false
                ? ` Selected provider (${provider}) has no API keys configured on the server.`
                : ""}
            </p>
          </details>
          <div className="ra-action-row" style={{ marginTop: 16 }}>
            <button
              type="button"
              className="ra-btn ra-btn-primary"
              disabled={busy || Boolean(displayScanJob)}
              onClick={submitJob}
            >
              {busyAction === "submit" ? "Starting…" : "Start correction job"}
            </button>
            {displayScanJob ? (
              <span className="ra-muted" style={{ fontSize: 13 }}>
                A correction job is already {jobStatusLabel(displayScanJob).toLowerCase()}.
              </span>
            ) : null}
            {!workerOnline ? (
              <span className="ra-muted" style={{ fontSize: 13 }}>
                GIS worker appears offline — the job will queue until a worker is available.
              </span>
            ) : null}
          </div>
          {displayScanJob ? (
            <LiveCorrectionProgress
              job={displayScanJob}
              onCancel={() => cancelJob(displayScanJob.job_id)}
              onResume={(budget) => resumeJob(displayScanJob.job_id, budget)}
              busy={busy}
            />
          ) : null}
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

      {ac && (activeTab === "review" || activeTab === "needs_review") ? (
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
          onAcknowledgeGroup={acknowledgeCollisionGroup}
          onSelectGroup={(ids) =>
            setSelected((prev) => {
              const next = new Set(prev);
              ids.forEach((id) => next.add(id));
              return next;
            })
          }
          onClearSelected={() => setSelected(new Set())}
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
          mode={activeTab === "needs_review" ? "needs_review" : "review"}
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

function LiveMetric({ label, value }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function LiveCorrectionProgress({ job, onCancel, onResume, busy }) {
  const [resumeBudget, setResumeBudget] = useState("");
  const m = summarizeLiveJobMetrics(job);
  const progress = m.processing.percent ?? Math.min(100, Math.max(0, Number(job.progress) || 0));
  const statusClass = jobStatusCssClass(job);
  const budgetPaused = isBudgetPausedJob(job);
  const providerPaused = isProviderPausedJob(job);
  const usageLabel =
    m.cost.usageUsd != null
      ? formatUsd(m.cost.usageUsd)
      : m.cost.hasInFlightReservation
        ? "— (in flight)"
        : "—";
  return (
    <section className={`pi-live-job pi-job-card ${statusClass}`} aria-live="polite">
      <div className="pi-job-card-header">
        <h3 className="pi-job-card-title" style={{ margin: 0, fontSize: "1rem" }}>
          Live correction progress
        </h3>
        <StatusBadge tone={jobStatusTone(job.status, job.cancel_requested, job)}>
          {jobStatusLabel(job)}
        </StatusBadge>
      </div>
      <p className="ra-muted" style={{ margin: "4px 0 12px", fontSize: 13 }}>
        {job.phase || formatScanJobStage(job)}
      </p>
      <div
        className="ra-progress-track"
        role="progressbar"
        aria-valuenow={progress}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div className="ra-progress-fill" style={{ width: `${progress}%` }} />
      </div>
      <h4 className="pi-live-section-title">Processing</h4>
      <dl className="pi-job-meta-grid">
        <LiveMetric
          label="Stations"
          value={`${formatCount(m.processing.processed)} / ${formatCount(m.processing.total)}`}
        />
        <LiveMetric label="Remaining" value={formatCount(m.processing.remaining)} />
        <LiveMetric
          label="Progress"
          value={m.processing.percent != null ? `${m.processing.percent}%` : "—"}
        />
      </dl>
      <h4 className="pi-live-section-title">Corrections</h4>
      <dl className="pi-job-meta-grid">
        <LiveMetric label="Proposals drafted" value={formatCount(m.corrections.proposals)} />
        <LiveMetric label="Failed stations" value={formatCount(m.corrections.failedStations)} />
        <LiveMetric label="Unresolved stations" value={formatCount(m.corrections.unresolvedStations)} />
      </dl>
      {m.corrections.failedStationCountPublic != null && m.corrections.failedStationCountPublic > 0 ? (
        <p className="ra-form-hint" style={{ marginTop: 0 }}>
          {formatCount(m.corrections.failedStationCountPublic)} station(s) could not be interpreted — counts are from
          the job summary only (no checkpoint blobs in the UI).
        </p>
      ) : null}
      <h4 className="pi-live-section-title">AI usage</h4>
      <dl className="pi-job-meta-grid">
        <LiveMetric label="Provider" value={m.ai.provider || "—"} />
        <LiveMetric label="Model" value={m.ai.model || "—"} />
        <LiveMetric label="API requests" value={formatCount(m.ai.apiRequests)} />
        <LiveMetric label="Input tokens" value={formatCount(m.ai.promptTokens)} />
        <LiveMetric label="Output tokens" value={formatCount(m.ai.outputTokens)} />
        <LiveMetric label="Total tokens" value={formatCount(m.ai.totalTokens)} />
        <LiveMetric label="Cache hits" value={formatCount(m.ai.cacheHits)} />
      </dl>
      <h4 className="pi-live-section-title">Cost</h4>
      <dl className="pi-job-meta-grid">
        <LiveMetric label="Maximum budget" value={formatUsd(m.cost.maxSpendLimit)} />
        <LiveMetric label="Reserved" value={formatUsd(m.cost.reservedUsd)} />
        <LiveMetric label="Estimated spend" value={usageLabel} />
        <LiveMetric label="Available" value={formatUsd(m.cost.availableUsd)} />
      </dl>
      <h4 className="pi-live-section-title">Reliability</h4>
      <dl className="pi-job-meta-grid">
        <LiveMetric
          label="Job attempts"
          value={
            m.reliability.attempt != null
              ? `${m.reliability.attempt}/${m.reliability.maxAttempts ?? "?"}`
              : "—"
          }
        />
        <LiveMetric label="Schema failures" value={formatCount(m.reliability.schemaFailures)} />
        <LiveMetric label="Failed records" value={formatCount(m.reliability.failedRecords)} />
        <LiveMetric label="Recovered records" value={formatCount(m.reliability.recoveredRecords)} />
      </dl>
      {budgetPaused ? (
        <p className="ra-form-hint">
          Paused at the maximum spending limit. Increase the budget below to resume with saved checkpoints.
        </p>
      ) : null}
      {providerPaused ? (
        <p className="ra-form-hint">
          Paused by the provider ({job.phase || m.reliability.pauseReason || "see phase"}). Resume when the
          provider is ready or after the automatic wait window.
        </p>
      ) : null}
      <div className="ra-action-row">
        {budgetPaused ? (
          <label className="ra-form-field">
            New maximum budget (USD)
            <input
              type="number"
              min={Number(job.payload?.max_cost_usd || 0) + 0.01}
              max={100}
              step={0.01}
              value={resumeBudget}
              onChange={(e) => setResumeBudget(e.target.value)}
            />
          </label>
        ) : null}
        {(budgetPaused || providerPaused) &&
        ["ai_first", "deep_ai", "adaptive_ai"].includes(job.payload?.processing_mode) ? (
          <button
            type="button"
            className="ra-btn ra-btn-sm"
            disabled={
              busy ||
              (budgetPaused && !(Number(resumeBudget) > Number(job.payload?.max_cost_usd || 0)))
            }
            onClick={() => onResume(budgetPaused ? resumeBudget : null)}
          >
            Resume job
          </button>
        ) : null}
        {(job.status === "queued" || job.status === "running") && !job.cancel_requested ? (
          <button type="button" className="ra-btn ra-btn-sm" disabled={busy} onClick={onCancel}>
            Cancel job
          </button>
        ) : null}
      </div>
    </section>
  );
}

function JobCard({ job, busy, onResume, onCancel, onReview, onRequeueApply, onOpenHistory }) {
  const [resumeBudget, setResumeBudget] = useState("");
  const progress = Math.min(100, Math.max(0, Number(job.progress) || 0));
  const liveMetrics = summarizeLiveJobMetrics(job);
  const aiMetrics = job.result?.ai_metrics || job.payload?.ai_metrics;
  const legacyUsageMissing = job.status === "completed" && job.ai_mode === "full_ai" &&
    !job.payload?.processing_mode && Number(job.result?.processed_records || 0) > 0 &&
    !Number(aiMetrics?.provider_requests || 0);
  const budgetPaused = isBudgetPausedJob(job);
  const providerPaused = isProviderPausedJob(job);
  const statusClass = jobStatusCssClass(job);
  const elapsedEnd = job.finished_at || job.heartbeat_at || null;
  const elapsedSeconds =
    elapsedEnd && (job.started_at || job.created_at)
      ? Math.max(
          0,
          Math.floor(
            (new Date(elapsedEnd).getTime() -
              new Date(job.started_at || job.created_at).getTime()) /
              1000
          )
        )
      : null;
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
  const friendlyError =
    job.status === "failed" && job.error && !budgetPaused && !providerPaused
      ? humanizeJobError(job.error, job)
      : null;

  return (
    <article className={`pi-job-card ${statusClass}`}>
      <div className="pi-job-card-header">
        <div>
          <h3 className="pi-job-card-title">{jobDisplayTitle(job)}</h3>
          <p className="ra-muted" style={{ margin: "4px 0 0", fontSize: 12 }}>
            AC {job.ac_no} · Job {shortJobId(job.job_id)}
          </p>
        </div>
        <StatusBadge tone={jobStatusTone(job.status, job.cancel_requested, job)}>
          {jobStatusLabel(job)}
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
          <div>
            <dt>Processed stations</dt>
            <dd>
              {formatCount(liveMetrics.processing.processed)}
              {liveMetrics.processing.total != null
                ? ` / ${formatCount(liveMetrics.processing.total)}`
                : ""}
            </dd>
          </div>
          <div>
            <dt>Proposals</dt>
            <dd>{formatCount(liveMetrics.corrections.proposals ?? draftCount)}</dd>
          </div>
          <div>
            <dt>Elapsed time</dt>
            <dd>
              {elapsedSeconds != null
                ? `${Math.floor(elapsedSeconds / 60)}m ${elapsedSeconds % 60}s`
                : "—"}
            </dd>
          </div>
          <div><dt>API requests</dt><dd>{formatCount(liveMetrics.ai.apiRequests)}</dd></div>
          <div><dt>Total tokens</dt><dd>{formatCount(liveMetrics.ai.totalTokens)}</dd></div>
          <div><dt>Schema failures</dt><dd>{formatCount(liveMetrics.reliability.schemaFailures)}</dd></div>
          <div>
            <dt>Failed / unresolved stations</dt>
            <dd>
              {formatCount(liveMetrics.corrections.failedStations)}
              {liveMetrics.corrections.unresolvedStations != null &&
              liveMetrics.corrections.unresolvedStations !== liveMetrics.corrections.failedStations
                ? ` · unresolved ${formatCount(liveMetrics.corrections.unresolvedStations)}`
                : ""}
            </dd>
          </div>
        </> : null}
        {legacyUsageMissing ? <div>
          <dt>AI spend (USD)</dt>
          <dd>Usage not recorded for this job</dd>
        </div> : liveMetrics.cost.usageUsd != null ? <div>
          <dt>{job.status === "completed" ? "Estimated spend (USD)" : "Estimated spend so far (USD)"}</dt>
          <dd>{formatUsd(liveMetrics.cost.usageUsd, { digits: 6 })}</dd>
        </div> : liveMetrics.cost.hasInFlightReservation ? <div>
          <dt>Estimated spend (USD)</dt>
          <dd>— (reserved {formatUsd(liveMetrics.cost.reservedUsd)})</dd>
        </div> : null}
      </dl>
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
          <button type="button" className="ra-btn ra-btn-sm" disabled={busy || (budgetPaused && !(Number(resumeBudget) > Number(job.payload?.max_cost_usd || 0)))} onClick={() => onResume(budgetPaused ? resumeBudget : null)}>{providerPaused ? "Resume paused scan" : "Resume saved scan"}</button>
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
  onAcknowledgeGroup,
  onSelectGroup,
  onClearSelected,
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
  const isNeedsReview = mode === "needs_review";
  const ttl = approvalTtlMinutes ?? 15;
  const jobScopedEmpty =
    !isHistory && jobFilter && !loading && total === 0 && (acWideDraftCount ?? 0) > 0;
  return (
    <section className="pi-panel">
      <h2 style={{ marginTop: 0 }}>
        {isHistory ? "Correction history" : isNeedsReview ? "Needs manual review" : "Review and apply"}
      </h2>
      {isNeedsReview ? (
        <p className="ra-scope-callout" role="status">
          <strong>Manual review queue ({total})</strong> — Step 1: <strong>Link station</strong> (select &amp;
          Approve → Apply) · Step 2: <strong>Rename station</strong> collisions (click{" "}
          <em>Allow shared school name</em>, then Approve → Apply) · Step 3: <strong>Village conflict</strong> (warning
          only — Reject to clear).
        </p>
      ) : null}
      {!isHistory && !isNeedsReview && scopeSummary ? (
        <p className="ra-scope-callout" role="status">
          <strong>Scope</strong> — {loadingScope ? "…" : eligibleBulkCount} clear draft(s) ready ·{" "}
          {scopeSummary.unique_polling_stations ?? "—"} stations · {scopeSummary.unique_booths ?? "—"} booths
          {(scopeSummary.blocked_by_cross_proposal_review ?? 0) > 0
            ? ` · ${scopeSummary.blocked_by_cross_proposal_review} in Needs review`
            : ""}
          {" · "}
          <span className="ra-muted">
            Flow: Approve clear drafts → switch Status to “approved” → Queue apply job.
          </span>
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
            {PROPOSAL_KIND_FILTER_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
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
                placeholder={`Type ${expectedApply} to confirm`}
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
            <>
              {!isHistory ? (
                <div className="ra-action-row" style={{ marginBottom: 8, alignItems: "center" }}>
                  <button
                    type="button"
                    className="ra-btn ra-btn-sm"
                    disabled={busy}
                    onClick={() => onSelectGroup(proposals.map((r) => r.proposal_id))}
                  >
                    Select all on page ({proposals.length})
                  </button>
                  {selectedCount > 0 ? (
                    <button
                      type="button"
                      className="ra-btn ra-btn-sm"
                      disabled={busy}
                      onClick={onClearSelected}
                    >
                      Clear selection ({selectedCount})
                    </button>
                  ) : null}
                </div>
              ) : null}
              <ul className="pi-correction-list">
              {proposals.map((row) => {
                const review = proposalReviewFields(row);
                return (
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
                      {formatProposalReviewSummary(row)}
                    </span>
                    <span className="ra-muted" style={{ fontSize: 11 }}>
                      ps {row.ps_id ?? "—"}
                      {review.investigationRequired ? " · needs investigation" : ""}
                      {review.duplicateWarning ? " · duplicate warning" : ""}
                      {" · "}
                      {encodingLabel(row)} · conf{" "}
                      {row.confidence != null ? Number(row.confidence).toFixed(2) : "—"}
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
              );
              })}
              </ul>
            </>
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
              {(() => {
                const rf = proposalReviewFields(focused);
                return (
                  <>
                    <div className="pi-review-flags">
                      {rf.investigationRequired ? (
                        <StatusBadge tone="warning">Investigation required</StatusBadge>
                      ) : null}
                      {rf.duplicateWarning ? (
                        <StatusBadge tone="warning">Duplicate / conflict warning</StatusBadge>
                      ) : null}
                      <span className="ra-muted">Polling station #{focused.ps_id ?? "—"}</span>
                    </div>
                    <div className="pi-job-meta-grid" style={{ margin: "12px 0" }}>
                      <div>
                        <strong>Station name</strong>
                        <p>
                          {rf.stationBefore ?? "—"} → {rf.stationAfter ?? "—"}
                        </p>
                      </div>
                      <div>
                        <strong>Booth name</strong>
                        <p>
                          {rf.boothBefore ?? "—"} → {rf.boothAfter ?? "—"}
                        </p>
                      </div>
                      <div>
                        <strong>Village</strong>
                        <p>
                          {rf.villageBefore ?? "—"} → {rf.villageAfter ?? "—"}
                        </p>
                      </div>
                    </div>
                  </>
                );
              })()}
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
              {focused.cross_proposal_review ? (
                <div className="ra-alert ra-alert-warning">
                  <div>
                    {focused.cross_proposal_review.status === "village_unresolved"
                      ? "Village relationship is unresolved. Verify the source village before approving this station name."
                      : `Proposed station name also matches station ID(s) ${[
                          ...new Set([
                            ...(focused.cross_proposal_review.peer_ps_ids || []),
                            ...(focused.cross_proposal_review.current_ps_ids || []),
                          ]),
                        ].join(", ")}. Check original rooms and site evidence; stations stay separate.`}
                  </div>
                  {!isHistory && focused.cross_proposal_review.status !== "village_unresolved" ? (
                    <div className="ra-action-row" style={{ marginTop: 8 }}>
                      {(() => {
                        const groupIds = [
                          focused.proposal_id,
                          ...(focused.cross_proposal_review.peer_proposal_ids || []),
                        ];
                        return (
                          <>
                            <button
                              type="button"
                              className="ra-btn ra-btn-sm"
                              disabled={busy}
                              onClick={() => onSelectGroup(groupIds)}
                            >
                              Select school group ({groupIds.length})
                            </button>
                            <button
                              type="button"
                              className="ra-btn ra-btn-sm ra-btn-primary"
                              disabled={busy}
                              onClick={() => onAcknowledgeGroup(groupIds)}
                            >
                              {busyAction === "batch_acknowledge_collision"
                                ? "Saving…"
                                : `Allow shared school name (${groupIds.length})`}
                            </button>
                          </>
                        );
                      })()}
                    </div>
                  ) : null}
                </div>
              ) : null}
              <details className="pi-tech-details">
                <summary>Evidence and preview (JSON)</summary>
                <pre>{JSON.stringify({ preview: focused.preview, evidence: focused.evidence,
                  cross_proposal_review: focused.cross_proposal_review }, null, 2)}</pre>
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
                <>
                  <div className="pi-actions-sticky">
                    <button type="button" className="ra-btn" disabled={step4ApplyGuard || !selectedCount} onClick={() => onBatch("approve")}>
                      {busyAction === "batch_approve" ? batchBusyLabel("approve", busyAction) : `Approve${selectedCount ? ` (${selectedCount})` : ""}`}
                    </button>
                    <button type="button" className="ra-btn ra-btn-primary" disabled={step4ApplyGuard || !selectedCount} onClick={() => onBatch("apply")}>
                      {busyAction === "batch_apply" ? batchBusyLabel("apply", busyAction) : `Apply${selectedCount ? ` (${selectedCount})` : ""}`}
                    </button>
                    <button
                      type="button"
                      className="ra-btn"
                      disabled={busy || !selectedCount}
                      title="Confirm selected stations are distinct rooms sharing a school name"
                      onClick={() => onBatch("acknowledge_collision")}
                    >
                      Allow shared name{selectedCount ? ` (${selectedCount})` : ""}
                    </button>
                    <button type="button" className="ra-btn" disabled={busy || !selectedCount} onClick={() => onBatch("reject")}>
                      Reject{selectedCount ? ` (${selectedCount})` : ""}
                    </button>
                  </div>
                  {selectedCount > 0 && confirmation.trim() !== expectedApply ? (
                    <p className="ra-form-hint" style={{ marginTop: 6 }}>
                      Type <span className="ra-code">{expectedApply}</span> in the Confirmation box above before clicking Approve or Apply.
                    </p>
                  ) : null}
                </>
              ) : (
                <div className="pi-actions-sticky">
                  <button type="button" className="ra-btn" disabled={busy || !selectedCount} onClick={() => onBatch("rollback")}>
                    Rollback selected ({expectedRollback})
                  </button>
                </div>
              )}
            </>
          )}
          {!isHistory && !isNeedsReview ? (
            <div style={{ marginTop: 16 }}>
              <p className="ra-form-hint">Bulk scoped actions (current filters, no row selection):</p>
              <div className="ra-action-row">
                <button
                  type="button"
                  className="ra-btn"
                  disabled={step4ApplyGuard || statusFilter !== "draft" || eligibleBulkCount === 0}
                  title={
                    statusFilter !== "draft"
                      ? 'Set status filter to "draft"'
                      : eligibleBulkCount === 0
                        ? "No clear drafts left; check the Needs review tab"
                        : undefined
                  }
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
