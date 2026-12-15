import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import PageHeader from "../../components/PageHeader.jsx";
import DataTable from "../../components/DataTable.jsx";
import SummaryCard from "../../components/SummaryCard.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";
import Pagination from "../../components/Pagination.jsx";
import { listConstituencies, listDistricts, listVillages } from "../../services/api/geographyApi.js";
import { fetchCatalogPages } from "../../services/api/pagination.js";
import * as api from "../../services/api/gisIntegrityApi.js";
import { useJobEventStream } from "../../hooks/useJobEventStream.js";
import { JOB_STREAM_DOMAINS } from "../../hooks/jobStreamDomains.js";
import IntegrityMap from "./IntegrityMap.jsx";
import "./GisIntegrity.css";

const EXCEPTION_TYPES = [
  "valid_cross_district_boundary",
  "shared_municipal_boundary",
  "delimitation_enclave",
  "water_body",
  "incomplete_source_coverage",
  "legitimate_containment",
  "confirmed_geographic_defect",
  "verified_enclave",
  "verified_water_body",
  "legitimate_shared_geometry",
  "historical_boundary_difference",
  "administrative_classification_difference",
  "insufficient_evidence",
];

const CLUSTER_STRATEGIES = [
  "shared_entities",
  "geometry_relationship",
  "shared_provenance",
  "repeated_pattern",
  "overlap_connected_component",
  "common_root_cause",
];

const text = (value) => String(value || "").replaceAll("_", " ");
const when = (value) => (value ? new Date(value).toLocaleString() : "—");
const fmtNum = (value, digits = 2) => (value == null || Number.isNaN(Number(value)) ? "—" : Number(value).toFixed(digits));

const tone = (status) => {
  if (["completed", "applied", "resolved", "validated", "cached"].includes(status)) return "success";
  if (["failed", "error", "rejected", "cancelled", "blocked"].includes(status)) return "danger";
  if (["awaiting_approval", "review_required", "applying", "re_auditing", "running", "queued"].includes(status)) return "warning";
  return "neutral";
};

const classificationTone = (c) => {
  if (["valid_cross_district_boundary", "potential_legitimate_gap", "verified_enclave", "verified_water_body"].includes(c)) return "success";
  if ([
    "incorrect_ac_geometry", "incorrect_district_geometry", "invalid_geometry", "overlapping_ac_polygons",
    "lgd_code_conflict", "confirmed_topology_gap", "sliver_geometry", "duplicate_or_blank_record",
    "election_year_boundary_mismatch", "historical_association_conflict",
  ].includes(c)) return "danger";
  if ([
    "duplicate_village_polygons", "incorrect_district_assignment", "incorrect_ac_assignment", "incorrect_village_mapping",
    "blank_name_boundary_records", "boundary_source_version_mismatch", "boundary_version_inconsistency",
    "village_polygon_overlap", "suspected_topology_gap", "incomplete_source_coverage",
    "polling_station_spatial_discrepancy", "orphan_gis_relationship", "spatial_topology_defect",
    "rural_urban_classification_conflict", "admin_entity_classification_conflict", "source_provenance_mismatch",
  ].includes(c)) return "warning";
  return "neutral";
};

const eligibilityTone = (e) => {
  if (e === "executable") return "success";
  if (e === "blocked") return "danger";
  if (["manual_review", "insufficient_evidence"].includes(e)) return "warning";
  return "neutral";
};

const trustTone = (t) => {
  if (t === "authoritative") return "success";
  if (t === "verified_internal") return "neutral";
  return "warning";
};

const categoryCount = (categories, key) => (categories || []).find((c) => c.category === key)?.count ?? 0;

function inferPreviewKind(selectedRows, target) {
  if (target === "all_repairs") return "composite_ac_repair";
  if (target === "all") return "duplicate_cleanup";
  const cats = new Set(selectedRows.map((r) => r.category));
  if (!cats.size) return "duplicate_cleanup";
  if ([...cats].every((c) => c === "cross_ac_duplicate" || c === "same_ac_duplicate")) return "duplicate_cleanup";
  if (cats.size === 1 && cats.has("ac_territory_transfer_candidate") && selectedRows.length === 1) return "ac_boundary_transfer";
  if (cats.size === 1 && cats.has("blank_name_boundary")) {
    return selectedRows.every((r) => r.eligible) ? "blank_name_repair" : "orphan_blank_boundary_retire";
  }
  if (cats.size === 1 && cats.has("district_ac_mismatch")) return "district_assignment_fix";
  if (cats.size === 1 && (cats.has("invalid_geometry") || cats.has("geometry_validity"))) return "geometry_repair";
  if (cats.size === 1 && cats.has("srid_mismatch")) return "srid_normalization";
  if (cats.size === 1 && cats.has("orphan_gis_relationship")) return "orphan_relationship_fix";
  if (cats.size === 1 && cats.has("lgd_code_conflict")) return "lgd_association_fix";
  return "composite_ac_repair";
}

function defaultPreviewReason(kind) {
  if (kind === "duplicate_cleanup") return "Remove only the independently verified redundant copies from this AC.";
  if (kind === "ac_boundary_transfer") return "Transfer only the independently verified external territory while retaining legitimate cross-district area.";
  if (kind === "blank_name_repair") return "Migrate valid links and retire verified blank-name boundary duplicates covered by same-AC canonicals.";
  if (kind === "orphan_blank_boundary_retire") return "Delete unlinked blank-name boundary polygons after manual review when no verified canonical merge target exists.";
  if (kind === "district_assignment_fix") return "Align district_code on verified village boundaries without modifying geometries or booth mappings.";
  if (kind === "geometry_repair") return "Apply bounded topology/validity repair with baseline version capture and historical preservation checks.";
  if (kind === "srid_normalization") return "Normalize geometry SRID to EPSG:4326 with baseline version snapshot.";
  if (kind === "orphan_relationship_fix") return "Resolve verified orphan relationship link while keeping source polygons intact.";
  if (kind === "lgd_association_fix") return "Align verified LGD association metadata with authoritative census/LGD evidence.";
  return "Execute independently verified AC repair plan while preserving valid cross-district territory and historical results.";
}

export default function GisIntegrityPage() {
  const [params] = useSearchParams();
  const [district, setDistrict] = useState(params.get("district") || "");
  const [ac, setAc] = useState(params.get("ac") || "");
  const [districts, setDistricts] = useState([]);
  const [acs, setAcs] = useState([]);
  const [audit, setAudit] = useState(null);
  const [aiConfig, setAiConfig] = useState(null);
  const [aiProvider, setAiProvider] = useState("gemini");
  const [aiMode, setAiMode] = useState("hybrid");
  const [pathHint, setPathHint] = useState("");
  const [aiTestResult, setAiTestResult] = useState(null);

  // Operational state
  const [workerStatus, setWorkerStatus] = useState(null);
  const [jobs, setJobs] = useState({ items: [], total: 0 });
  const [jobsPage, setJobsPage] = useState(1);
  const [jobStatusFilter, setJobStatusFilter] = useState("");
  const [jobScopeFilter, setJobScopeFilter] = useState("");

  // Workspace tabs: issues | manual_review | clusters | investigations | plans | versions | exceptions
  const [activeTab, setActiveTab] = useState("issues");

  // Exceptions state
  const [exceptions, setExceptions] = useState([]);
  const [exScopeAll, setExScopeAll] = useState(false);
  const [exTypeFilter, setExTypeFilter] = useState("");
  const [exActiveOnly, setExActiveOnly] = useState(true);
  const [exSearch, setExSearch] = useState("");
  const [newExType, setNewExType] = useState("valid_cross_district_boundary");

  // History & plans state
  const [repairHistory, setRepairHistory] = useState({ items: [], total: 0 });
  const [repairPage, setRepairPage] = useState(1);
  const [planHistoryDetail, setPlanHistoryDetail] = useState([]);
  const [history, setHistory] = useState({ items: [], total: 0 });
  const [historyPage, setHistoryPage] = useState(1);
  const [planHistory, setPlanHistory] = useState({ items: [], total: 0 });
  const [planPage, setPlanPage] = useState(1);

  // Issues & manual review state
  const [issues, setIssues] = useState({ items: [], total: 0, categories: [], classifications: [], severities: [], status_counts: null });
  const [manualIssues, setManualIssues] = useState({ items: [], total: 0 });
  const [manualPage, setManualPage] = useState(1);
  const [boundaryAudit, setBoundaryAudit] = useState(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [category, setCategory] = useState("");
  const [classification, setClassification] = useState("");
  const [severity, setSeverity] = useState("");
  const [status, setStatus] = useState("");
  const [eligibilityFilter, setEligibilityFilter] = useState("");
  const [clusterFilter, setClusterFilter] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState(new Set());

  // Clusters state
  const [clusters, setClusters] = useState({ items: [], total: 0 });
  const [clusterPage, setClusterPage] = useState(1);
  const [clusterStrategy, setClusterStrategy] = useState("");
  const [clusterSeverity, setClusterSeverity] = useState("");
  const [clustersLoading, setClustersLoading] = useState(false);
  const [clustersError, setClustersError] = useState("");

  // Investigations state
  const [investigations, setInvestigations] = useState({ items: [], total: 0 });
  const [invPage, setInvPage] = useState(1);
  const [invStatusFilter, setInvStatusFilter] = useState("");
  const [invLoading, setInvLoading] = useState(false);
  const [activeInvestigation, setActiveInvestigation] = useState(null);

  // Boundary versions & geometry compare state
  const [villageVersions, setVillageVersions] = useState({ items: [], total: 0 });
  const [villageVersionPage, setVillageVersionPage] = useState(1);
  const [versionObjectId, setVersionObjectId] = useState("");
  const [acVersions, setAcVersions] = useState({ items: [], total: 0, unavailable: false });
  const [acVersionPage, setAcVersionPage] = useState(1);
  const [compareEntityType, setCompareEntityType] = useState("village_boundary");
  const [compareObjectId, setCompareObjectId] = useState("");
  const [compareFromVer, setCompareFromVer] = useState("");
  const [compareToVer, setCompareToVer] = useState("");
  const [compareResult, setCompareResult] = useState(null);
  const [compareBusy, setCompareBusy] = useState(false);
  const [compareError, setCompareError] = useState("");

  // Drawers & dialogs
  const [detail, setDetail] = useState(null);
  const [plan, setPlan] = useState(null);
  const [planEvidence, setPlanEvidence] = useState(null);
  const [dialog, setDialog] = useState(null);
  const [reason, setReason] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [allowConflictResolution, setAllowConflictResolution] = useState(false);
  const [conflictResolutionNote, setConflictResolutionNote] = useState("");
  const [manualKind, setManualKind] = useState("boundary_village_link");
  const [entityId, setEntityId] = useState("");
  const [villageId, setVillageId] = useState("");
  const [villageSearch, setVillageSearch] = useState("");
  const [villages, setVillages] = useState([]);
  const [reviewDisposition, setReviewDisposition] = useState("needs_evidence");

  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let stopped = false;
    fetchCatalogPages(listDistricts, {}, { maxItems: 500, maxPages: 5 })
      .then((r) => { if (!stopped) setDistricts(r.items); })
      .catch((e) => { if (!stopped) setError(e.message); });
    api.getAiConfig().then((cfg) => {
      if (!stopped && cfg) {
        setAiConfig(cfg);
        setAiProvider(cfg.default_provider || "gemini");
        setAiMode(cfg.mode || "hybrid");
      }
    }).catch(() => {});
    return () => { stopped = true; };
  }, []);

  const hasActiveJobs = jobs.items.some((j) => ["queued", "running"].includes(j.status));
  const hasActiveInvestigations = investigations.items.some((inv) => ["queued", "running"].includes(inv.status));

  const onGisJobEvent = useCallback((envelope) => {
    if (envelope?.domain && envelope.domain !== "gis") return;
    const jobId = envelope?.job_id;
    const payload = envelope?.payload || {};
    if (envelope?.type === "job.progress" || envelope?.type === "job.phase" || envelope?.type === "job.started") {
      if (!jobId) return;
      setJobs((prev) => ({
        ...prev,
        items: (prev.items || []).map((row) =>
          row.job_id === jobId
            ? {
                ...row,
                progress: payload.progress ?? row.progress,
                phase: payload.phase ?? row.phase,
                status: row.status === "queued" ? "running" : row.status,
              }
            : row
        ),
      }));
      return;
    }
    if (["job.completed", "job.failed", "job.cancelled"].includes(envelope?.type)) {
      setRevision((v) => v + 1);
    }
  }, []);

  const { streamHealthy: gisStreamHealthy } = useJobEventStream({
    acNo: ac ? Number(ac) : null,
    domains: JOB_STREAM_DOMAINS,
    onEvent: onGisJobEvent,
    enabled: Boolean(ac),
  });

  useEffect(() => {
    let stopped = false;
    api.getWorkersStatus().then((ws) => { if (!stopped && ws) setWorkerStatus(ws); }).catch(() => {});
    const workerTimer = setInterval(() => {
      api.getWorkersStatus().then((ws) => { if (!stopped && ws) setWorkerStatus(ws); }).catch(() => {});
    }, gisStreamHealthy ? 60000 : 15000);
    return () => { stopped = true; clearInterval(workerTimer); };
  }, [gisStreamHealthy]);

  useEffect(() => {
    let stopped = false;
    api.listGisJobs({
      page: jobsPage,
      page_size: 10,
      parent_only: true,
      status: jobStatusFilter || undefined,
      scope_type: jobScopeFilter || undefined,
      ac_no: ac || undefined,
    }).then((jb) => { if (!stopped && jb) setJobs(jb); }).catch(() => {});
    return () => { stopped = true; };
  }, [ac, jobsPage, jobStatusFilter, jobScopeFilter, revision]);

  useEffect(() => {
    if (!hasActiveJobs && !hasActiveInvestigations) return undefined;
    if (gisStreamHealthy) return undefined;
    let stopped = false;
    const pollJobs = () => api.listGisJobs({
      page: jobsPage,
      page_size: 10,
      parent_only: true,
      status: jobStatusFilter || undefined,
      scope_type: jobScopeFilter || undefined,
      ac_no: ac || undefined,
    }).then((jb) => { if (!stopped && jb) setJobs(jb); }).catch(() => {});
    pollJobs();
    const timer = setInterval(pollJobs, 5000);
    return () => { stopped = true; clearInterval(timer); };
  }, [ac, jobsPage, jobStatusFilter, jobScopeFilter, hasActiveJobs, hasActiveInvestigations, gisStreamHealthy]);

  useEffect(() => {
    let stopped = false;
    api.listVerifiedExceptions({
      ac_no: exScopeAll ? undefined : (ac || undefined),
      exception_type: exTypeFilter || undefined,
      active_only: exActiveOnly,
      q: exSearch || undefined,
    }).then((ex) => { if (!stopped) setExceptions(ex?.items || []); }).catch(() => {});
    return () => { stopped = true; };
  }, [ac, exScopeAll, exTypeFilter, exActiveOnly, exSearch, revision]);

  useEffect(() => {
    let stopped = false;
    api.getRepairHistory({ ac_no: ac || undefined, page: repairPage, page_size: 10 })
      .then((rh) => { if (!stopped && rh) setRepairHistory(rh); }).catch(() => {});
    return () => { stopped = true; };
  }, [ac, repairPage, revision]);

  useEffect(() => {
    if (!district) return undefined;
    let stopped = false;
    fetchCatalogPages(listConstituencies, { district_code: district }, { maxItems: 500, maxPages: 5 })
      .then((r) => { if (!stopped) setAcs(r.items); })
      .catch((e) => { if (!stopped) setError(e.message); });
    return () => { stopped = true; };
  }, [district]);

  useEffect(() => {
    if (!ac) return undefined;
    let stopped = false;
    Promise.all([
      api.getIntegrityHistory({ ac_no: ac, page: historyPage, page_size: 10 }),
      api.getIntegrityPlans({ ac_no: ac, page: planPage, page_size: 10 }),
      api.getAcBoundaryAudit(ac, false).catch(() => null),
    ])
      .then(([h, p, ba]) => { if (!stopped) { setHistory(h); setPlanHistory(p); if (ba) setBoundaryAudit(ba); } })
      .catch((e) => { if (!stopped) setError(e.message); });
    return () => { stopped = true; };
  }, [ac, revision, historyPage, planPage]);

  const running = audit && ["queued", "running"].includes(audit.status);
  useEffect(() => {
    if (!running) return undefined;
    let stopped = false;
    const timer = setInterval(async () => {
      try {
        const r = await api.getIntegrityAudit(audit.audit_id);
        if (!stopped) {
          setAudit(r);
          if (!["queued", "running"].includes(r.status)) setRevision((v) => v + 1);
        }
      } catch (e) { if (!stopped) setError(e.message); }
    }, 1500);
    return () => { stopped = true; clearInterval(timer); };
  }, [audit?.audit_id, running]);

  useEffect(() => {
    if (audit?.status !== "completed") return undefined;
    let stopped = false;
    const eligibleParam = eligibilityFilter === "eligible" ? true : eligibilityFilter === "manual_review" ? false : undefined;
    api.getIntegrityIssues(audit.audit_id, {
      page,
      page_size: pageSize,
      category,
      classification,
      severity,
      status,
      eligible: eligibleParam,
      cluster_id: clusterFilter || undefined,
      q: search,
    })
      .then((r) => { if (!stopped) { setIssues(r); setLoading(false); } })
      .catch((e) => { if (!stopped) { setError(e.message); setLoading(false); } });
    return () => { stopped = true; };
  }, [audit?.audit_id, audit?.status, page, pageSize, category, classification, severity, status, eligibilityFilter, clusterFilter, search, revision]);

  // Manual-review queue (server-filtered open issues not auto-eligible)
  useEffect(() => {
    if (audit?.status !== "completed" || activeTab !== "manual_review") return undefined;
    let stopped = false;
    api.getIntegrityIssues(audit.audit_id, { page: manualPage, page_size: 20, eligible: false, status: "open" })
      .then((r) => { if (!stopped) setManualIssues(r); })
      .catch(() => {});
    return () => { stopped = true; };
  }, [audit?.audit_id, audit?.status, activeTab, manualPage, revision]);

  // Clusters for completed audit
  useEffect(() => {
    if (audit?.status !== "completed" || !ac) return undefined;
    let stopped = false;
    api.listIntegrityClusters({
      audit_id: audit.audit_id,
      ac_no: ac,
      strategy: clusterStrategy || undefined,
      severity: clusterSeverity || undefined,
      page: clusterPage,
      page_size: 20,
    })
      .then((r) => {
        if (!stopped) {
          setClusters(r || { items: [], total: 0 });
          setClustersError("");
          setClustersLoading(false);
        }
      })
      .catch((e) => {
        if (!stopped) {
          setClustersError(e.message);
          setClustersLoading(false);
        }
      });
    return () => { stopped = true; };
  }, [audit?.audit_id, audit?.status, ac, clusterPage, clusterStrategy, clusterSeverity, revision]);

  // Investigations list
  useEffect(() => {
    if (!ac && !audit?.audit_id) return undefined;
    let stopped = false;
    api.listIntegrityInvestigations({
      audit_id: audit?.audit_id || undefined,
      ac_no: ac || undefined,
      status: invStatusFilter || undefined,
      page: invPage,
      page_size: 15,
    })
      .then((r) => { if (!stopped) { setInvestigations(r || { items: [], total: 0 }); setInvLoading(false); } })
      .catch(() => { if (!stopped) setInvLoading(false); });
    return () => { stopped = true; };
  }, [ac, audit?.audit_id, invStatusFilter, invPage, revision, activeTab]);

  // Village + AC boundary versions when Versions tab active
  useEffect(() => {
    if (!ac || activeTab !== "versions") return undefined;
    let stopped = false;
    api.listVillageBoundaryVersions({
      ac_no: ac,
      objectid: versionObjectId ? Number(versionObjectId) : undefined,
      page: villageVersionPage,
      page_size: 20,
    })
      .then((r) => { if (!stopped) setVillageVersions(r || { items: [], total: 0 }); })
      .catch((e) => { if (!stopped) setError(e.message); });

    api.listAcBoundaryVersions({ ac_no: ac, page: acVersionPage, page_size: 20 })
      .then((r) => { if (!stopped) setAcVersions({ ...(r || { items: [], total: 0 }), unavailable: false }); })
      .catch(() => { if (!stopped) setAcVersions({ items: [], total: 0, unavailable: true }); });
    return () => { stopped = true; };
  }, [ac, activeTab, versionObjectId, villageVersionPage, acVersionPage, revision]);

  useEffect(() => {
    if (!dialog || dialog.type !== "manual" || !ac) return undefined;
    let stopped = false;
    const timer = setTimeout(() => {
      listVillages({ ac_no: ac, q: villageSearch, page_size: 100, page: 1 })
        .then((r) => { if (!stopped) setVillages(r.items); })
        .catch((e) => { if (!stopped) setError(e.message); });
    }, 250);
    return () => { stopped = true; clearTimeout(timer); };
  }, [dialog, ac, villageSearch]);

  async function act(fn) {
    if (busy) return;
    setBusy(true); setError(""); setNotice("");
    try { await fn(); } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  function changeAc(value) {
    setAc(value); setAudit(null); setBoundaryAudit(null);
    setIssues({ items: [], total: 0, categories: [], classifications: [], severities: [], status_counts: null });
    setManualIssues({ items: [], total: 0 });
    setClusters({ items: [], total: 0 });
    setInvestigations({ items: [], total: 0 });
    setVillageVersions({ items: [], total: 0 });
    setAcVersions({ items: [], total: 0, unavailable: false });
    setCompareResult(null); setCompareError("");
    setClassification(""); setCategory(""); setSeverity(""); setStatus(""); setEligibilityFilter(""); setClusterFilter("");
    setSelected(new Set());
    setPlan(null); setDetail(null); setPlanEvidence(null); setActiveInvestigation(null);
    setPage(1); setClusterPage(1); setInvPage(1); setManualPage(1);
    setError(""); setNotice(""); setHistoryPage(1); setPlanPage(1);
  }

  function filter(setter, value) { setter(value); setPage(1); setLoading(true); setSelected(new Set()); }

  const openIssue = (row) => act(async () => {
    const r = await api.getIntegrityIssue(audit.audit_id, row.issue_id);
    setDetail(r); setPlan(null); setPlanEvidence(null); setActiveInvestigation(null);
  });

  const openPlan = (p) => act(async () => {
    const [fullPlan, evidence, pHist] = await Promise.all([
      api.getIntegrityPlan(p.plan_id).catch(() => p),
      api.getIntegrityPlanEvidence(p.plan_id),
      api.getIntegrityPlanHistory(p.plan_id).catch(() => ({ items: [] })),
    ]);
    setPlan(fullPlan || p); setPlanEvidence(evidence); setPlanHistoryDetail(pHist.items || []);
    setDetail(null); setActiveInvestigation(null);
  });

  const openInvestigation = (inv) => act(async () => {
    const full = await api.getIntegrityInvestigation(inv.investigation_id);
    setActiveInvestigation(full);
    setDetail(null); setPlan(null); setPlanEvidence(null);
  });

  const launchInvestigation = ({ issueIds = [], clusterId = null }) => act(async () => {
    if (!audit?.audit_id || !ac) throw new Error("Load a completed AC audit before starting an investigation.");
    const job = await api.startIntegrityInvestigation({
      audit_id: audit.audit_id,
      ac_no: Number(ac),
      issue_ids: issueIds,
      cluster_id: clusterId,
      path_hint: pathHint || undefined,
      ai_mode: aiMode,
      ai_provider: aiProvider,
    });
    setNotice(
      clusterId
        ? `Queued cluster investigation job ${job.job_id} for ${clusterId}.`
        : `Queued investigation job ${job.job_id} for ${issueIds.length} issue(s).`
    );
    setActiveTab("investigations");
    setRevision((v) => v + 1);
  });

  const runVersionCompare = () => act(async () => {
    if (!ac) throw new Error("Select an AC before comparing boundary versions.");
    const fromV = Number(compareFromVer);
    const toV = Number(compareToVer);
    if (!Number.isInteger(fromV) || fromV < 1 || !Number.isInteger(toV) || toV < 1) {
      throw new Error("Enter valid positive version numbers to compare.");
    }
    if (compareEntityType === "village_boundary" && (!Number.isInteger(Number(compareObjectId)) || Number(compareObjectId) < 1)) {
      throw new Error("Enter a valid village boundary objectid.");
    }
    setCompareBusy(true);
    setCompareError("");
    try {
      const res = await api.compareBoundaryVersions({
        entity_type: compareEntityType,
        ac_no: Number(ac),
        objectid: compareEntityType === "village_boundary" ? Number(compareObjectId) : undefined,
        from_version: fromV,
        to_version: toV,
      });
      setCompareResult(res);
    } catch (e) {
      setCompareError(e.message);
      setCompareResult(null);
    } finally {
      setCompareBusy(false);
    }
  });

  function ask(type, target, issueOverride = null) {
    const selectedRows = issueOverride ? [issueOverride] : issues.items.filter((i) => selected.has(i.issue_id));
    const kind = type === "preview" ? inferPreviewKind(selectedRows, target) : null;
    setReason(type === "preview" ? defaultPreviewReason(kind) : "");
    setConfirmation("");
    setAllowConflictResolution(false);
    setConflictResolutionNote("");
    if (type === "exception") setNewExType("valid_cross_district_boundary");
    setDialog({ type, target, kind, issueOverride });
  }

  async function submitDialog() {
    await act(async () => {
      if (reason.trim().length < (dialog.type === "preview" || dialog.type === "manual" || dialog.type === "review" || dialog.type === "exception" ? 20 : 10)) {
        throw new Error("Provide a specific reason and supporting evidence.");
      }
      const acNo = Number(ac);
      if (!Number.isInteger(acNo) || acNo < 1) throw new Error("Select an assembly constituency before continuing.");
      if (!["exception", "revoke_exception", "approve", "apply", "reject", "rollback"].includes(dialog.type) && !audit?.audit_id) {
        throw new Error("Run or reload a completed AC audit before creating a preview.");
      }
      const scope = { ac_no: acNo };
      if (dialog.type === "preview" || dialog.type === "manual") {
        const previewKind = dialog.type === "manual" ? manualKind : (dialog.kind || "duplicate_cleanup");
        const ids = dialog.type === "manual" ? [detail.issue_id]
          : (dialog.target === "all" || dialog.target === "all_repairs") ? []
          : dialog.issueOverride ? [dialog.issueOverride.issue_id] : [...selected];
        const body = {
          ...scope,
          audit_id: audit.audit_id,
          reason: reason.trim(),
          kind: previewKind,
          issue_ids: ids,
          all_verified: dialog.type === "preview" && (dialog.target === "all" || dialog.target === "all_repairs"),
          retire_transfer_duplicates: true,
        };
        if (dialog.type === "manual") {
          const eid = Number(entityId);
          const vid = Number(villageId);
          if (!Number.isInteger(eid) || eid < 1) throw new Error("Enter an existing boundary/booth ID greater than 0.");
          if (!Number.isInteger(vid) || vid < 1) throw new Error("Select an existing village in this AC.");
          body.entity_id = eid;
          body.village_id = vid;
        }
        const p = await api.previewIntegrityPlan(body);
        setPlan(p); setPlanEvidence(await api.getIntegrityPlanEvidence(p.plan_id)); setPlanHistoryDetail([]); setDetail(null);
      } else if (dialog.type === "exception") {
        await api.createVerifiedException({
          ac_no: Number(ac),
          district_code: Number(district),
          exception_type: newExType,
          reason: reason.trim(),
          evidence_refs: [`ac:${ac}`, `district:${district}`, ...(audit?.audit_id ? [`audit:${audit.audit_id}`] : [])],
        });
        setNotice(`Verified exception (${text(newExType)}) registered cleanly against current geometry fingerprints.`);
      } else if (dialog.type === "revoke_exception") {
        await api.revokeVerifiedException(dialog.target.exception_id, { reason: reason.trim() });
        setNotice("Verified exception revoked.");
      } else if (dialog.type === "reject") {
        const p = await api.rejectIntegrityPlan(plan.plan_id, { ...scope, expected_version: plan.version, reason: reason.trim() });
        setPlan(p); setNotice("Correction plan rejected cleanly.");
      } else if (dialog.type === "review") {
        await api.reviewIntegrityIssue(audit.audit_id, detail.issue_id, { ...scope, disposition: reviewDisposition, evidence: reason.trim() });
        setDetail(null); setNotice("Review recorded. No source relationship, polygon or election result was changed.");
      } else {
        const body = { ...scope, expected_version: plan.version, reason: reason.trim(), confirmation };
        let p;
        if (dialog.type === "approve") {
          if (confirmation !== `APPLY AC ${ac}`) throw new Error(`Type APPLY AC ${ac} exactly.`);
          p = await api.approveIntegrityPlan(plan.plan_id, { ...body, digest: plan.digest });
        } else if (dialog.type === "apply") {
          p = await api.applyIntegrityPlan(plan.plan_id, body);
        } else {
          if (confirmation !== `ROLLBACK AC ${ac}`) throw new Error(`Type ROLLBACK AC ${ac} exactly.`);
          if (allowConflictResolution) {
            if (conflictResolutionNote.trim().length < 10) {
              throw new Error("Provide a conflict resolution justification (at least 10 characters).");
            }
            body.allow_conflict_resolution = true;
            body.conflict_resolution_note = conflictResolutionNote.trim();
          }
          p = await api.rollbackIntegrityPlan(plan.plan_id, body);
        }
        setPlan(p);
        setNotice(
          dialog.type === "apply"
            ? "Correction committed. Historical preservation checks passed."
            : dialog.type === "rollback"
              ? "Original rows and relationships restored; historical preservation checks passed."
              : "Plan explicitly approved."
        );
      }
      setDialog(null); setSelected(new Set()); setRevision((v) => v + 1);
    });
  }

  const closeDrawer = useCallback(() => {
    setDetail(null); setPlan(null); setPlanEvidence(null); setPlanHistoryDetail([]); setActiveInvestigation(null);
  }, []);

  const selectedAiModel = aiConfig?.providers?.[aiProvider]?.model || (aiProvider === "gemini" ? "gemini-2.5-flash" : "gpt-4o-mini");
  const selectedAiConfigured = Boolean(aiConfig?.providers?.[aiProvider]?.configured);
  const summary = audit?.summary || {};
  const failedChecks = Array.isArray(summary.failed_checks) ? summary.failed_checks : [];
  const checkMetricsEntries = Object.entries(summary.check_metrics || {});
  const checksHealthy = summary.anomaly_checks_healthy !== false && failedChecks.length === 0;
  const unresolvedCount = summary.unresolved_issues ?? issues.status_counts?.open ?? summary.issues ?? "—";
  const onlineWorkers = workerStatus?.workers?.filter((w) => w.healthy) || [];

  const columns = [
    {
      key: "select",
      label: "Select",
      render: (r) => (
        <input
          type="checkbox"
          aria-label={`Select verified item ${r.entity_id}`}
          disabled={
            r.status !== "open" || busy || (!r.eligible && r.category !== "blank_name_boundary")
          }
          checked={selected.has(r.issue_id)}
          onChange={() =>
            setSelected((old) => {
              const n = new Set(old);
              if (n.has(r.issue_id)) n.delete(r.issue_id);
              else n.add(r.issue_id);
              return n;
            })
          }
        />
      ),
    },
    {
      key: "label",
      label: "Record",
      render: (r) => (
        <>
          <strong>{r.label}</strong>
          <small className="gi-sub">{r.entity_type} #{r.entity_id}</small>
        </>
      ),
    },
    { key: "category", label: "Discrepancy", render: (r) => text(r.category) },
    {
      key: "classification",
      label: "Classification",
      render: (r) => (
        <StatusBadge tone={classificationTone(r.classification)}>
          {text(r.classification || "requires_manual_verification")}
        </StatusBadge>
      ),
    },
    {
      key: "severity",
      label: "Severity",
      render: (r) => (
        <StatusBadge tone={r.severity === "error" ? "danger" : r.severity === "warning" ? "warning" : "neutral"}>
          {text(r.severity || "warning")}
        </StatusBadge>
      ),
    },
    {
      key: "overlap",
      label: "Area / overlap",
      render: (r) =>
        r.transfer_area_km2 != null
          ? `${Number(r.transfer_area_km2).toFixed(2)} km²`
          : typeof r.overlap_pct === "number"
            ? `${r.overlap_pct.toFixed(2)}%`
            : "—",
    },
    {
      key: "eligibility",
      label: "Resolution",
      render: (r) => (
        <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
          <StatusBadge tone={r.eligible ? "success" : "warning"}>
            {r.eligible ? "Verified repair" : "Manual review"}
          </StatusBadge>
          {r.investigation_status && <StatusBadge tone={tone(r.investigation_status)}>{text(r.investigation_status)}</StatusBadge>}
        </div>
      ),
    },
    { key: "status", label: "Status", render: (r) => <StatusBadge tone={tone(r.status)}>{text(r.status)}</StatusBadge> },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <div className="gi-job-actions">
          <button className="ra-btn ra-btn-sm" onClick={() => openIssue(r)} disabled={busy}>Inspect</button>
          <button
            className="ra-btn ra-btn-sm"
            onClick={() => launchInvestigation({ issueIds: [r.issue_id] })}
            disabled={busy || audit?.status !== "completed"}
            title="Run investigation on this issue"
          >
            Investigate
          </button>
        </div>
      ),
    },
  ];

  const manualSelectColumn = {
    key: "select",
    label: "Select",
    render: (r) => (
      <input
        type="checkbox"
        aria-label={`Select manual-review item ${r.entity_id}`}
        disabled={r.status !== "open" || busy || r.category !== "blank_name_boundary"}
        checked={selected.has(r.issue_id)}
        onChange={() =>
          setSelected((old) => {
            const n = new Set(old);
            if (n.has(r.issue_id)) n.delete(r.issue_id);
            else n.add(r.issue_id);
            return n;
          })
        }
      />
    ),
  };
  const manualColumns = [manualSelectColumn, ...columns.filter((c) => c.key !== "select")];

  return (
    <div className="gi-page">
      <PageHeader
        title="GIS Integrity"
        description="Audit constituencies, cluster anomalies, run evidence-grounded investigations, preview topology-safe corrections, and inspect boundary versions. Historical election results remain protected."
      />
      {error && <div className="ra-alert ra-alert-error" role="alert">{error}</div>}
      {notice && <div className="ra-alert ra-alert-success" role="status">{notice}</div>}

      {/* Scope Bar */}
      <div className="gi-scope ra-card">
        <label>
          District
          <select
            aria-label="District"
            value={district}
            disabled={busy || Boolean(dialog)}
            onChange={(e) => { setDistrict(e.target.value); setAcs([]); changeAc(""); }}
          >
            <option value="">Select district</option>
            {districts.map((d) => <option key={d.district_code} value={d.district_code}>{d.name}</option>)}
          </select>
        </label>
        <label>
          Assembly constituency
          <select
            aria-label="Assembly constituency"
            value={ac}
            disabled={!district || busy || Boolean(dialog)}
            onChange={(e) => changeAc(e.target.value)}
          >
            <option value="">Select AC</option>
            {acs.map((a) => <option key={a.ac_no} value={a.ac_no}>AC {a.ac_no} · {a.name}</option>)}
          </select>
        </label>
        <button
          className="ra-btn ra-btn-primary"
          disabled={!ac || busy || running}
          onClick={() => act(async () => {
            const audit = await api.startIntegrityAudit(ac);
            setAudit(audit);
            setIssues({ items: [], total: 0, categories: [], classifications: [], severities: [], status_counts: null });
            setPage(1);
            setSelected(new Set());
            const label = audit.deduplicated ? "Reused active GIS job" : "Queued AC audit";
            setNotice(
              audit.job_id
                ? `${label} · job ${audit.job_id}${audit.deduplicated ? " (deduplicated)" : ""}`
                : label,
            );
            setRevision((v) => v + 1);
          })}
        >
          {running ? "Audit running…" : "Run AC audit"}
        </button>
        <button
          className="ra-btn"
          disabled={!district || busy}
          onClick={() => act(async () => {
            const j = await api.submitGisJob({ scope_type: "district", district_code: Number(district), ai_mode: aiMode, ai_provider: aiProvider });
            setNotice(`Submitted district job ${j.job_id}`);
            setRevision((v) => v + 1);
          })}
        >
          District Job
        </button>
        <button
          className="ra-btn"
          disabled={busy}
          onClick={() => act(async () => {
            const j = await api.submitGisJob({ scope_type: "bulk_flagged", ai_mode: aiMode, ai_provider: aiProvider });
            setNotice(`Submitted bulk flagged ACs job ${j.job_id}`);
            setRevision((v) => v + 1);
          })}
        >
          Bulk Audit Flagged ACs
        </button>
        <button
          className="ra-btn"
          disabled={busy}
          onClick={() => act(async () => {
            const j = await api.submitGisJob({ scope_type: "bulk_all", ai_mode: aiMode, ai_provider: aiProvider });
            setNotice(`Submitted bulk all-ACs job ${j.job_id}`);
            setRevision((v) => v + 1);
          })}
        >
          Bulk Audit All ACs
        </button>
        {ac && (
          <button
            className="ra-btn"
            disabled={busy || running}
            onClick={() => act(async () => {
              const j = await api.submitGisJob({ scope_type: "post_correction", ac_no: Number(ac), ai_mode: aiMode, ai_provider: aiProvider });
              setNotice(`Submitted post-correction re-audit job ${j.job_id} for AC ${ac}`);
              setRevision((v) => v + 1);
            })}
          >
            Post-Correction Re-Audit
          </button>
        )}
      </div>

      {/* AI Config & Worker Availability */}
      <div className="gi-control-grid">
        <section className="ra-card gi-panel" aria-label="AI Investigation Configuration">
          <div className="gi-panel-header">
            <h2>AI Reasoning Configuration</h2>
            <StatusBadge tone={selectedAiConfigured ? "success" : "warning"}>
              {selectedAiConfigured ? `Configured · ${selectedAiModel}` : `Key unset · ${selectedAiModel}`}
            </StatusBadge>
          </div>
          <div className="gi-inline-row">
            <label>
              AI provider
              <select aria-label="AI provider" value={aiProvider} onChange={(e) => { setAiProvider(e.target.value); setAiTestResult(null); }}>
                <option value="gemini">Google Gemini</option>
                <option value="openai">OpenAI</option>
              </select>
            </label>
            <label>
              Investigation mode
              <select aria-label="Investigation mode" value={aiMode} onChange={(e) => setAiMode(e.target.value)}>
                <option value="hybrid">Hybrid (ambiguous only)</option>
                <option value="deterministic">Deterministic only (no AI)</option>
                <option value="full_ai">Full AI-assisted</option>
              </select>
            </label>
            <label>
              Path hint
              <select aria-label="Investigation path hint" value={pathHint} onChange={(e) => setPathHint(e.target.value)}>
                <option value="">Auto-route</option>
                <option value="deterministic">Deterministic</option>
                <option value="ai_assisted">AI-assisted</option>
                <option value="manual_review">Manual review</option>
              </select>
            </label>
            <button className="ra-btn" disabled={busy} onClick={() => act(async () => { const res = await api.testAiConnection({ provider: aiProvider }); setAiTestResult(res); })}>
              Test AI connection
            </button>
          </div>
          {aiTestResult && (
            <div className={`ra-alert ${aiTestResult.ok ? "ra-alert-success" : "ra-alert-error"}`} role="status">
              {aiTestResult.provider} ({aiTestResult.model}): {aiTestResult.ok ? `Connected in ${aiTestResult.latency_ms} ms` : aiTestResult.error}
            </div>
          )}
        </section>

        <section className="ra-card gi-panel" aria-label="Dedicated GIS Worker Status">
          <div className="gi-panel-header">
            <h2>GIS Worker & Queue</h2>
            <StatusBadge tone={onlineWorkers.length ? "success" : "warning"}>
              {onlineWorkers.length
                ? `${onlineWorkers.length} online · ${workerStatus?.worker_mode === "external" ? "Dedicated Worker" : "Embedded Worker"}`
                : "No online workers"}
            </StatusBadge>
          </div>
          <div className="gi-boundary-metrics">
            <span>Online workers: <strong>{onlineWorkers.length}</strong></span>
            <span>Queued: <strong>{workerStatus?.queue_counts?.queued ?? 0}</strong></span>
            <span>Running: <strong>{workerStatus?.queue_counts?.running ?? 0}</strong></span>
            <span>Completed: <strong>{workerStatus?.queue_counts?.completed ?? 0}</strong></span>
            <span>Failed: <strong>{workerStatus?.queue_counts?.failed ?? 0}</strong></span>
          </div>
          {workerStatus?.workers?.length > 0 && (
            <div className="gi-worker-list">
              {workerStatus.workers.slice(0, 4).map((w) => (
                <span key={w.worker_id} className="gi-worker-row">
                  <StatusBadge tone={w.healthy ? "success" : "danger"}>{w.healthy ? "online" : w.status}</StatusBadge>
                  <strong>{w.worker_id}</strong>
                  <span>{w.rss_mb != null ? `${w.rss_mb} MB` : "—"} · {w.queue_backend}</span>
                </span>
              ))}
            </div>
          )}
        </section>
      </div>

      {!ac && (
        <div className="ra-card gi-empty">
          Select a district and constituency to inspect AC integrity, clusters, investigations, plans, and boundary versions. Source records are never changed by an audit.
        </div>
      )}

      {boundaryAudit && (
        <section className="ra-card gi-boundary-banner" aria-label="AC district boundary comparison">
          <div>
            <strong>AC {boundaryAudit.ac_no} · {boundaryAudit.ac_name} vs Assigned District {boundaryAudit.district_name}</strong>{" "}
            <StatusBadge tone={boundaryAudit.mismatch_flagged ? "warning" : "success"}>
              {boundaryAudit.mismatch_flagged ? "Mismatch flagged" : "Within threshold"}
            </StatusBadge>
          </div>
          <div className="gi-boundary-metrics">
            <span>Total AC: <strong>{fmtNum(boundaryAudit.ac_total_km2)} km²</strong></span>
            <span>Inside district: <strong>{fmtNum(boundaryAudit.intersection_km2)} km²</strong></span>
            <span>Outside district: <strong>{fmtNum(boundaryAudit.outside_km2)} km² ({fmtNum(boundaryAudit.outside_pct)}%)</strong></span>
            {boundaryAudit.outside_by_district?.length > 0 && (
              <span>
                External districts:{" "}
                {boundaryAudit.outside_by_district.map((d) => `${d.district_name} (${fmtNum(d.outside_km2)} km²)`).join(", ")}
              </span>
            )}
          </div>
          <small className="gi-muted">Exceeding {boundaryAudit.threshold_pct ?? 5}% threshold flags audit review only. Automated district clipping is disabled.</small>
        </section>
      )}

      {audit && (
        <section className="gi-progress ra-card" aria-label="Audit progress">
          <div>
            <StatusBadge tone={tone(audit.status)}>{audit.status}</StatusBadge> <strong>{audit.phase}</strong>
            <small className="gi-sub">Audit {audit.audit_id} · AC {audit.ac_no} · {when(audit.created_at)}</small>
          </div>
          <progress max="100" value={audit.progress} aria-label="Audit progress" />
          <span>{audit.progress}%</span>
          {audit.error && <div className="ra-alert ra-alert-error" role="alert">{audit.error}</div>}
        </section>
      )}

      {/* Completed Audit Overview: Separate Execution Health vs Geographic Integrity */}
      {audit?.status === "completed" && (
        <>
          <div className="gi-health-grid">
            <section className={`ra-card gi-health-card ${checksHealthy ? "" : "is-degraded"}`} aria-label="Execution health">
              <div className="gi-panel-header">
                <h2>Execution Health</h2>
                <StatusBadge tone={checksHealthy ? "success" : "danger"}>
                  {checksHealthy ? "All checks executed cleanly" : `${failedChecks.length} check(s) failed`}
                </StatusBadge>
              </div>
              <p className="gi-muted">
                Execution health tracks whether all spatial/historical checks ran without database or geometry errors. It is separate from geographic integrity.
              </p>
              {failedChecks.length > 0 && (
                <div className="ra-alert ra-alert-error" role="alert">
                  <strong>Failed checks:</strong>{" "}
                  {failedChecks.map((fc) => (typeof fc === "string" ? fc : `${fc.check || fc.name}: ${fc.error || "failed"}`)).join("; ")}
                </div>
              )}
              {checkMetricsEntries.length > 0 && (
                <div className="gi-check-grid">
                  {checkMetricsEntries.map(([name, m]) => (
                    <span key={name} className={`gi-check-chip ${m.ok === false ? "is-failed" : ""}`} title={m.error || `${m.elapsed_ms ?? 0} ms`}>
                      <strong>{text(name)}</strong>
                      <span>{m.ok === false ? "FAILED" : `${m.findings ?? 0} · ${m.elapsed_ms ?? 0}ms`}</span>
                    </span>
                  ))}
                </div>
              )}
            </section>

            <section className="ra-card gi-health-card" aria-label="Geographic integrity indicators">
              <div className="gi-panel-header">
                <h2>Geographic & Historical Integrity</h2>
                <StatusBadge tone={(summary.issues ?? 0) > 0 ? "warning" : "success"}>
                  {(summary.issues ?? 0) > 0 ? `${summary.issues} findings (${unresolvedCount} unresolved)` : "No findings"}
                </StatusBadge>
              </div>
              <div className="gi-boundary-metrics">
                <span>Boundaries: <strong>{summary.boundaries ?? 0}</strong></span>
                <span>AC overlaps: <strong>{summary.overlapping_acs ?? 0}</strong></span>
                <span>Unresolved: <strong>{unresolvedCount}</strong></span>
                <span>Verified eligible repairs: <strong>{summary.eligible_repairs ?? summary.verified_redundant_copies ?? 0}</strong></span>
                <span>Missing village links: <strong>{summary.missing_village_links ?? 0}</strong></span>
                <span>Unlinked booths: <strong>{summary.missing_booth_villages ?? 0}</strong></span>
              </div>
              <div className="gi-chip-row">
                <span className="gi-muted">Severity filters:</span>
                {["", "error", "warning", "info"].map((sev) => {
                  const sevCount = sev && Array.isArray(issues.severities)
                    ? issues.severities.find((s) => s.severity === sev)?.count
                    : sev && summary.severity_counts
                      ? summary.severity_counts[sev]
                      : null;
                  return (
                    <button
                      key={sev || "all"}
                      type="button"
                      className={`gi-chip ${severity === sev ? "is-active" : ""}`}
                      onClick={() => { filter(setSeverity, sev); setActiveTab("issues"); }}
                    >
                      {sev ? text(sev) : "All severities"}
                      {sevCount != null ? ` (${sevCount})` : ""}
                    </button>
                  );
                })}
              </div>
            </section>
          </div>

          <div className="gi-summary">
            <SummaryCard
              label="Boundary records"
              value={summary.boundaries ?? 0}
              meta={`AC ${ac} source polygons · ${summary.overlapping_acs ?? 0} AC overlaps`}
            />
            <SummaryCard
              label="Discrepancies"
              value={summary.issues ?? 0}
              meta={`${summary.eligible_repairs ?? summary.verified_redundant_copies ?? 0} verified eligible · ${unresolvedCount} unresolved`}
            />
            <SummaryCard
              label="Verified redundant copies"
              value={summary.verified_redundant_copies ?? 0}
              meta="Safe duplicate cleanups ready for preview"
            />
            <SummaryCard
              label="Outside district area"
              value={`${fmtNum(summary.outside_km2 ?? boundaryAudit?.outside_km2 ?? 0)} km²`}
              meta={`${fmtNum(summary.outside_pct ?? boundaryAudit?.outside_pct ?? 0)}% of ${fmtNum(summary.ac_total_km2 ?? boundaryAudit?.ac_total_km2 ?? 0)} km²`}
            />
            <SummaryCard
              label="Village overlaps"
              value={categoryCount(issues.categories, "village_geometry_overlap")}
              meta="Same-AC / cross-AC polygon overlaps"
            />
            <SummaryCard
              label="Slivers / gaps / PS"
              value={`${categoryCount(issues.categories, "sliver_polygon")} / ${categoryCount(issues.categories, "boundary_gaps")} / ${categoryCount(issues.categories, "polling_station_spatial")}`}
              meta={checksHealthy ? "Sliver · gap · polling-station spatial flags" : "Spatial checks incomplete — inspect execution health"}
            />
          </div>
        </>
      )}

      {/* Main P2–P7 Tabbed Workspace */}
      {ac && (
        <section className="ra-card gi-workspace-panel" aria-label="GIS Integrity Workspace">
          <div className="gi-tab-bar">
            <div className="ra-tabs" role="tablist" aria-label="GIS Integrity workspaces">
              {[
                { id: "issues", label: "Issues", count: issues.total },
                { id: "manual_review", label: "Manual Review Queue", count: manualIssues.total || null },
                { id: "clusters", label: "Clusters", count: clusters.total },
                { id: "investigations", label: "Investigations", count: investigations.total },
                { id: "plans", label: "Correction Plans", count: planHistory.total },
                { id: "versions", label: "Versions & Compare", count: villageVersions.total || null },
                { id: "exceptions", label: "Verified Exceptions", count: exceptions.length },
              ].map((t) => (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === t.id}
                  className={`ra-tab ${activeTab === t.id ? "is-active" : ""}`}
                  onClick={() => setActiveTab(t.id)}
                >
                  {t.label}
                  {t.count != null && <span className="gi-tab-count">{t.count}</span>}
                </button>
              ))}
            </div>
            {boundaryAudit && (
              <button className="ra-btn ra-btn-sm" disabled={busy || !district} onClick={() => ask("exception")}>
                Register Exception (AC {ac})
              </button>
            )}
          </div>

          {/* TAB: Issues Explorer */}
          {activeTab === "issues" && (
            <>
              {audit?.status !== "completed" ? (
                <p className="gi-empty">Run or select a completed audit from Audit History below to explore paginated anomalies.</p>
              ) : (
                <>
                  <div className="gi-toolbar">
                    <label>
                      Search
                      <input aria-label="Search issues" value={search} onChange={(e) => filter(setSearch, e.target.value)} placeholder="Village, boundary or booth" />
                    </label>
                    <label>
                      Category
                      <select aria-label="Issue category" value={category} onChange={(e) => filter(setCategory, e.target.value)}>
                        <option value="">All categories</option>
                        {issues.categories.map((c) => <option key={c.category} value={c.category}>{text(c.category)} ({c.count})</option>)}
                      </select>
                    </label>
                    <label>
                      Classification
                      <select aria-label="Classification" value={classification} onChange={(e) => filter(setClassification, e.target.value)}>
                        <option value="">All classifications</option>
                        {(issues.classifications || []).map((c) => <option key={c.classification} value={c.classification}>{text(c.classification)} ({c.count})</option>)}
                      </select>
                    </label>
                    <label>
                      Severity
                      <select aria-label="Severity" value={severity} onChange={(e) => filter(setSeverity, e.target.value)}>
                        <option value="">All severities</option>
                        {["error", "warning", "info"].map((s) => <option key={s} value={s}>{s}</option>)}
                      </select>
                    </label>
                    <label>
                      Status
                      <select aria-label="Issue status" value={status} onChange={(e) => filter(setStatus, e.target.value)}>
                        <option value="">All statuses</option>
                        <option value="open">Open</option>
                        <option value="resolved">Resolved</option>
                      </select>
                    </label>
                    <label>
                      Queue
                      <select aria-label="Resolution queue" value={eligibilityFilter} onChange={(e) => filter(setEligibilityFilter, e.target.value)}>
                        <option value="">All items</option>
                        <option value="eligible">Verified repair eligible</option>
                        <option value="manual_review">Manual review only</option>
                      </select>
                    </label>
                  </div>

                  {clusterFilter && (
                    <div className="gi-chip-row">
                      <span className="gi-tag">Filtered to cluster: {clusterFilter}</span>
                      <button type="button" className="ra-btn ra-btn-sm" onClick={() => filter(setClusterFilter, "")}>Clear cluster filter</button>
                    </div>
                  )}

                  <div className="gi-bulk">
                    <button
                      className="ra-btn"
                      disabled={busy}
                      onClick={() => setSelected(new Set(issues.items.filter((i) => i.eligible && i.status === "open").map((i) => i.issue_id)))}
                    >
                      Select verified items on this page
                    </button>
                    <button className="ra-btn" disabled={!selected.size || busy} onClick={() => ask("preview", "selected")}>
                      Preview selected ({selected.size})
                    </button>
                    <button
                      className="ra-btn"
                      disabled={!selected.size || busy}
                      onClick={() => launchInvestigation({ issueIds: [...selected] })}
                    >
                      Investigate selected ({selected.size})
                    </button>
                    {(summary.eligible_repairs ?? 0) > (summary.verified_redundant_copies ?? 0) && (
                      <button className="ra-btn ra-btn-primary" disabled={!summary.eligible_repairs || busy} onClick={() => ask("preview", "all_repairs")}>
                        Preview all verified AC repairs ({summary.eligible_repairs})
                      </button>
                    )}
                    {(summary.verified_redundant_copies ?? 0) > 0 && (
                      <button className="ra-btn ra-btn-primary" disabled={!summary.verified_redundant_copies || busy} onClick={() => ask("preview", "all")}>
                        Preview all verified copies ({summary.verified_redundant_copies})
                      </button>
                    )}
                    {selected.size > 0 && <button className="ra-btn" onClick={() => setSelected(new Set())}>Clear selection</button>}
                  </div>

                  <DataTable
                    columns={columns}
                    rows={issues.items}
                    getRowId={(r) => r.issue_id}
                    loading={loading}
                    emptyTitle="No matching discrepancies"
                    emptyDescription="The completed audit has no findings matching these filters."
                    page={page}
                    totalItems={issues.total}
                    pageSize={pageSize}
                    onPageChange={setPage}
                    onPageSizeChange={(size) => { setPageSize(size); setPage(1); }}
                  />
                </>
              )}
            </>
          )}

          {/* TAB: Manual-Review Queue */}
          {activeTab === "manual_review" && (
            <>
              {audit?.status !== "completed" ? (
                <p className="gi-empty">Load a completed audit to inspect items queued for manual review.</p>
              ) : (
                <>
                  <div className="gi-bulk">
                    <button
                      className="ra-btn"
                      disabled={busy}
                      onClick={() =>
                        setSelected(
                          new Set(
                            manualIssues.items
                              .filter((i) => i.category === "blank_name_boundary" && i.status === "open")
                              .map((i) => i.issue_id),
                          ),
                        )
                      }
                    >
                      Select blank boundaries on this page
                    </button>
                    <button className="ra-btn ra-btn-primary" disabled={!selected.size || busy} onClick={() => ask("preview", "selected")}>
                      Retire selected blanks ({selected.size})
                    </button>
                    {selected.size > 0 && <button className="ra-btn" onClick={() => setSelected(new Set())}>Clear selection</button>}
                  </div>
                  <DataTable
                  columns={manualColumns}
                  rows={manualIssues.items}
                  getRowId={(r) => r.issue_id}
                  loading={false}
                  emptyTitle="Manual-review queue is empty"
                  emptyDescription="All open findings either qualify for verified repair or have been resolved."
                  page={manualPage}
                  totalItems={manualIssues.total}
                  pageSize={20}
                  onPageChange={setManualPage}
                />
                </>
              )}
            </>
          )}

          {/* TAB: Clustered Anomalies */}
          {activeTab === "clusters" && (
            <>
              {audit?.status !== "completed" ? (
                <p className="gi-empty">Complete an AC audit to inspect anomaly clusters grouped by shared entities, geometry, provenance, or root cause.</p>
              ) : (
                <>
                  <div className="gi-toolbar">
                    <label>
                      Cluster strategy
                      <select aria-label="Cluster strategy" value={clusterStrategy} onChange={(e) => { setClusterStrategy(e.target.value); setClusterPage(1); }}>
                        <option value="">All strategies</option>
                        {CLUSTER_STRATEGIES.map((s) => <option key={s} value={s}>{text(s)}</option>)}
                      </select>
                    </label>
                    <label>
                      Severity
                      <select aria-label="Cluster severity" value={clusterSeverity} onChange={(e) => { setClusterSeverity(e.target.value); setClusterPage(1); }}>
                        <option value="">All severities</option>
                        {["error", "warning", "info"].map((s) => <option key={s} value={s}>{s}</option>)}
                      </select>
                    </label>
                  </div>
                  {clustersError && <div className="ra-alert ra-alert-error" role="alert">{clustersError}</div>}
                  {clustersLoading ? (
                    <div className="gi-empty">Loading anomaly clusters…</div>
                  ) : !clusters.items.length ? (
                    <div className="gi-empty">No anomaly clusters persisted for this audit yet.</div>
                  ) : (
                    <>
                      <div className="gi-evidence-list">
                        {clusters.items.map((cl) => (
                          <div key={cl.cluster_id} className="gi-evidence-item">
                            <div className="gi-panel-header">
                              <div>
                                <StatusBadge tone={cl.severity === "error" ? "danger" : cl.severity === "warning" ? "warning" : "neutral"}>{text(cl.severity)}</StatusBadge>{" "}
                                {cl.classification && <StatusBadge tone={classificationTone(cl.classification)}>{text(cl.classification)}</StatusBadge>}{" "}
                                <strong>{text(cl.strategy)}</strong> · <code>{cl.cluster_id}</code>
                              </div>
                              <div className="gi-job-actions">
                                <button
                                  className="ra-btn ra-btn-sm"
                                  onClick={() => { setClusterFilter(cl.cluster_id); setPage(1); setActiveTab("issues"); }}
                                >
                                  Filter Issues ({cl.issue_ids?.length ?? 0})
                                </button>
                                <button
                                  className="ra-btn ra-btn-sm ra-btn-primary"
                                  disabled={busy}
                                  onClick={() => launchInvestigation({ clusterId: cl.cluster_id })}
                                >
                                  Investigate Cluster
                                </button>
                              </div>
                            </div>
                            <p className="gi-muted">{cl.summary}</p>
                            <div className="gi-boundary-metrics">
                              <span>Issues: <strong>{cl.issue_ids?.length ?? 0}</strong></span>
                              <span>Entities: <strong>{cl.entity_ids?.length ?? 0}</strong></span>
                              <span>Evidence fingerprint: <code>{cl.evidence_fingerprint}</code></span>
                            </div>
                            {cl.probable_root_causes?.length > 0 && (
                              <div className="gi-tag-list">
                                {cl.probable_root_causes.map((rc) => <span key={rc} className="gi-tag">{text(rc)}</span>)}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                      <Pagination page={clusterPage} pageSize={20} totalItems={clusters.total} onPageChange={setClusterPage} />
                    </>
                  )}
                </>
              )}
            </>
          )}

          {/* TAB: AI & Deterministic Investigations */}
          {activeTab === "investigations" && (
            <>
              <div className="gi-toolbar">
                <label>
                  Investigation status
                  <select aria-label="Investigation status" value={invStatusFilter} onChange={(e) => { setInvStatusFilter(e.target.value); setInvPage(1); }}>
                    <option value="">All statuses</option>
                    {["queued", "running", "completed", "cached", "failed", "cancelled"].map((s) => (
                      <option key={s} value={s}>{text(s)}</option>
                    ))}
                  </select>
                </label>
              </div>
              {invLoading && !investigations.items.length ? (
                <div className="gi-empty">Loading investigations…</div>
              ) : !investigations.items.length ? (
                <div className="gi-empty">
                  No investigations started for AC {ac} yet. Start an investigation from an Issue or Cluster.
                </div>
              ) : (
                <>
                  <div className="gi-evidence-list">
                    {investigations.items.map((inv) => (
                      <div key={inv.investigation_id} className="gi-evidence-item">
                        <div className="gi-panel-header">
                          <div>
                            <StatusBadge tone={tone(inv.status)}>{text(inv.status)}</StatusBadge>{" "}
                            <StatusBadge tone="neutral">{text(inv.path)}</StatusBadge>{" "}
                            <strong>{inv.cluster_id ? `Cluster ${inv.cluster_id}` : `${inv.issue_ids?.length ?? 0} issue(s)`}</strong>
                            <small className="gi-sub">
                              ID {inv.investigation_id} · Created {when(inv.created_at)}
                              {inv.proposal?.proposal_kind ? ` · Proposed: ${text(inv.proposal.proposal_kind)}` : ""}
                            </small>
                          </div>
                          <div className="gi-job-actions">
                            {inv.proposal?.eligibility && (
                              <StatusBadge tone={eligibilityTone(inv.proposal.eligibility)}>
                                {text(inv.proposal.eligibility)}
                              </StatusBadge>
                            )}
                            <button className="ra-btn ra-btn-sm" onClick={() => openInvestigation(inv)} disabled={busy}>
                              Inspect Investigation
                            </button>
                          </div>
                        </div>
                        {inv.error && <div className="ra-alert ra-alert-error" role="alert">{inv.error}</div>}
                        {Array.isArray(inv.missing_evidence) && inv.missing_evidence.length > 0 && (
                          <small className="gi-muted">Missing evidence: {inv.missing_evidence.join("; ")}</small>
                        )}
                      </div>
                    ))}
                  </div>
                  <Pagination page={invPage} pageSize={15} totalItems={investigations.total} onPageChange={setInvPage} />
                </>
              )}
            </>
          )}

          {/* TAB: Correction Plans */}
          {activeTab === "plans" && (
            <>
              {!planHistory.items.length ? (
                <p className="gi-empty">No correction plans generated for AC {ac} yet. Preview a repair from verified issues or an investigation proposal.</p>
              ) : (
                <>
                  <div className="gi-evidence-list">
                    {planHistory.items.map((p) => (
                      <div key={p.plan_id} className="gi-evidence-item">
                        <div className="gi-panel-header">
                          <div>
                            <StatusBadge tone={tone(p.status)}>{text(p.status)}</StatusBadge>{" "}
                            <strong>{text(p.kind)}</strong> · {p.preview?.affected_records ?? 0} records
                            {p.risk && <> · <StatusBadge tone={p.risk === "high" || p.risk === "blocked" ? "danger" : p.risk === "medium" ? "warning" : "success"}>Risk: {p.risk}</StatusBadge></>}
                            {p.eligibility && <> · <StatusBadge tone={eligibilityTone(p.eligibility)}>{text(p.eligibility)}</StatusBadge></>}
                            <small className="gi-sub">Plan {p.plan_id} · v{p.version} · {when(p.created_at)}</small>
                          </div>
                          <button className="ra-btn ra-btn-sm ra-btn-primary" onClick={() => openPlan(p)} disabled={busy}>
                            Open Workspace
                          </button>
                        </div>
                        {p.impact?.area_delta_m2 != null && (
                          <div className="gi-boundary-metrics">
                            <span>Area delta: <strong>{fmtNum(p.impact.area_delta_m2, 2)} m²</strong></span>
                            <span>Topology OK: <strong>{p.impact.topology_ok == null ? "—" : p.impact.topology_ok ? "Yes" : "No"}</strong></span>
                            <span>Elections preserved: <strong>{p.impact.election_totals_preserved == null ? "—" : p.impact.election_totals_preserved ? "Yes" : "Review"}</strong></span>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                  <Pagination page={planPage} pageSize={10} totalItems={planHistory.total} onPageChange={setPlanPage} />
                </>
              )}
            </>
          )}

          {/* TAB: Versions & Geometry Compare */}
          {activeTab === "versions" && (
            <div className="gi-details">
              <div className="gi-compare-bar">
                <label>
                  Entity type
                  <select aria-label="Compare entity type" value={compareEntityType} onChange={(e) => { setCompareEntityType(e.target.value); setCompareResult(null); }}>
                    <option value="village_boundary">Village boundary</option>
                    <option value="ac">AC boundary</option>
                  </select>
                </label>
                {compareEntityType === "village_boundary" && (
                  <label>
                    Village boundary objectid
                    <input type="number" min="1" aria-label="Compare objectid" value={compareObjectId} onChange={(e) => setCompareObjectId(e.target.value)} placeholder="e.g. 509935" />
                  </label>
                )}
                <label>
                  From version
                  <input type="number" min="1" aria-label="From version" value={compareFromVer} onChange={(e) => setCompareFromVer(e.target.value)} placeholder="e.g. 1" />
                </label>
                <label>
                  To version
                  <input type="number" min="1" aria-label="To version" value={compareToVer} onChange={(e) => setCompareToVer(e.target.value)} placeholder="e.g. 2" />
                </label>
                <button className="ra-btn ra-btn-primary" disabled={busy || compareBusy} onClick={runVersionCompare}>
                  {compareBusy ? "Comparing…" : "Compare Versions"}
                </button>
              </div>

              {compareError && <div className="ra-alert ra-alert-error" role="alert">{compareError}</div>}

              {compareResult && (
                <div className="gi-details">
                  {compareResult.has_conflicts && (
                    <div className="gi-conflict-banner" role="status">
                      <strong>Version conflict detected:</strong>{" "}
                      {compareResult.conflict_reason || "Intervening versions or live geometry divergence detected since this version."}
                    </div>
                  )}
                  <div className="gi-metrics-diff">
                    <div className="gi-metric-tile">
                      <small>Area delta</small>
                      <strong>{compareResult.area_delta_m2 != null ? `${fmtNum(compareResult.area_delta_m2, 2)} m²` : "—"}</strong>
                    </div>
                    <div className="gi-metric-tile">
                      <small>Perimeter delta</small>
                      <strong>{compareResult.perimeter_delta_m != null ? `${fmtNum(compareResult.perimeter_delta_m, 2)} m` : "—"}</strong>
                    </div>
                    <div className="gi-metric-tile">
                      <small>Geometry identical</small>
                      <strong>{compareResult.geometries_equal == null ? "—" : compareResult.geometries_equal ? "Yes" : "Changed"}</strong>
                    </div>
                    <div className="gi-metric-tile">
                      <small>Fingerprints</small>
                      <strong>{compareResult.from_fingerprint === compareResult.to_fingerprint ? "Match" : "Differ"}</strong>
                    </div>
                  </div>
                  <div className="gi-evidence-pair">
                    <IntegrityMap
                      label={`Version v${compareFromVer} vs v${compareToVer} (overlay)`}
                      data={compareResult.from_geojson}
                      compareData={compareResult.to_geojson}
                      reference={compareResult.ac_geojson}
                    />
                    <IntegrityMap
                      label={`Target version v${compareToVer}`}
                      data={compareResult.to_geojson}
                      reference={compareResult.ac_geojson}
                    />
                  </div>
                </div>
              )}

              <div className="gi-history-grid">
                <section className="ra-card">
                  <div className="gi-section-heading">
                    <h2>Village Boundary Versions</h2>
                    <input
                      aria-label="Filter by boundary objectid"
                      type="number"
                      min="1"
                      placeholder="Filter objectid…"
                      value={versionObjectId}
                      onChange={(e) => { setVersionObjectId(e.target.value); setVillageVersionPage(1); }}
                      style={{ maxWidth: 160 }}
                    />
                  </div>
                  {!villageVersions.items.length ? (
                    <p className="gi-empty">No village boundary versions recorded for AC {ac}.</p>
                  ) : (
                    <>
                      <div className="ra-table-scroll">
                        <table className="gi-mini-table">
                          <thead>
                            <tr>
                              <th>ObjectID</th>
                              <th>Ver</th>
                              <th>Change</th>
                              <th>Actor</th>
                              <th>When</th>
                              <th>Actions</th>
                            </tr>
                          </thead>
                          <tbody>
                            {villageVersions.items.map((v) => (
                              <tr key={v.version_id || `${v.objectid}-${v.version_no}`}>
                                <td>#{v.objectid}</td>
                                <td>v{v.version_no}</td>
                                <td><StatusBadge tone="neutral">{text(v.change_type)}</StatusBadge></td>
                                <td>{v.acting_username || v.acting_root_admin_id || "—"}</td>
                                <td>{when(v.created_at)}</td>
                                <td>
                                  <button
                                    className="ra-btn ra-btn-sm"
                                    onClick={() => {
                                      setCompareEntityType("village_boundary");
                                      setCompareObjectId(String(v.objectid));
                                      setCompareToVer(String(v.version_no));
                                      setCompareFromVer(String(Math.max(1, v.version_no - 1)));
                                    }}
                                  >
                                    Stage compare
                                  </button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <Pagination page={villageVersionPage} pageSize={20} totalItems={villageVersions.total} onPageChange={setVillageVersionPage} />
                    </>
                  )}
                </section>

                <section className="ra-card">
                  <div className="gi-section-heading"><h2>AC Boundary Versions</h2></div>
                  {acVersions.unavailable ? (
                    <p className="gi-empty">
                      AC boundary version listing endpoint (<code>/ac-boundary-versions</code>) is awaiting lead wiring. Village boundary versions are active on the left.
                    </p>
                  ) : !acVersions.items.length ? (
                    <p className="gi-empty">No AC boundary versions recorded for AC {ac}.</p>
                  ) : (
                    <>
                      <div className="ra-table-scroll">
                        <table className="gi-mini-table">
                          <thead>
                            <tr>
                              <th>Ver</th>
                              <th>Change</th>
                              <th>Actor</th>
                              <th>When</th>
                              <th>Actions</th>
                            </tr>
                          </thead>
                          <tbody>
                            {acVersions.items.map((v) => (
                              <tr key={v.version_id || `${v.ac_no}-${v.version_no}`}>
                                <td>v{v.version_no}</td>
                                <td><StatusBadge tone="neutral">{text(v.change_type)}</StatusBadge></td>
                                <td>{v.actor || v.acting_username || "—"}</td>
                                <td>{when(v.created_at)}</td>
                                <td>
                                  <button
                                    className="ra-btn ra-btn-sm"
                                    onClick={() => {
                                      setCompareEntityType("ac");
                                      setCompareToVer(String(v.version_no));
                                      setCompareFromVer(String(Math.max(1, v.version_no - 1)));
                                    }}
                                  >
                                    Stage compare
                                  </button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <Pagination page={acVersionPage} pageSize={20} totalItems={acVersions.total} onPageChange={setAcVersionPage} />
                    </>
                  )}
                </section>
              </div>
            </div>
          )}

          {/* TAB: Verified Exceptions */}
          {activeTab === "exceptions" && (
            <>
              <div className="gi-toolbar">
                <label>
                  Search exceptions
                  <input aria-label="Search exceptions" value={exSearch} onChange={(e) => setExSearch(e.target.value)} placeholder="AC, district, or reason" />
                </label>
                <label>
                  Exception type
                  <select aria-label="Exception type filter" value={exTypeFilter} onChange={(e) => setExTypeFilter(e.target.value)}>
                    <option value="">All types</option>
                    {EXCEPTION_TYPES.map((t) => <option key={t} value={t}>{text(t)}</option>)}
                  </select>
                </label>
                <label>
                  Scope
                  <select aria-label="Exception scope" value={exScopeAll ? "all" : "ac"} onChange={(e) => setExScopeAll(e.target.value === "all")}>
                    <option value="ac">Selected AC ({ac})</option>
                    <option value="all">All ACs</option>
                  </select>
                </label>
                <label>
                  Status
                  <select aria-label="Exception active filter" value={exActiveOnly ? "active" : "all"} onChange={(e) => setExActiveOnly(e.target.value === "active")}>
                    <option value="active">Active only</option>
                    <option value="all">Active &amp; revoked</option>
                  </select>
                </label>
              </div>
              {!exceptions.length ? (
                <p className="gi-empty">No verified exceptions match these filters.</p>
              ) : (
                <div className="gi-evidence-list">
                  {exceptions.map((ex) => (
                    <div key={ex.exception_id} className="gi-evidence-item">
                      <div className="gi-panel-header">
                        <div>
                          <StatusBadge tone={ex.active === false ? "neutral" : "success"}>
                            {ex.active === false ? "Revoked" : text(ex.exception_type || "verified_exception")}
                          </StatusBadge>{" "}
                          <strong>AC {ex.ac_no} ({ex.ac_name}) ↔ {ex.district_name}</strong> · {fmtNum(ex.area_km2)} km²
                          <small className="gi-sub">{ex.reason} · by {ex.approved_username || ex.approved_by} · {when(ex.created_at)}</small>
                        </div>
                        {ex.active !== false && (
                          <button className="ra-btn ra-btn-sm" disabled={busy} onClick={() => ask("revoke_exception", ex)}>Revoke</button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </section>
      )}

      {/* Audit History & Repair Ledger */}
      {ac && (
        <div className="gi-history-grid">
          <section className="ra-card">
            <div className="gi-section-heading"><h2>Audit history</h2></div>
            {!history.items.length && <p className="gi-empty">No audit history for the selected AC.</p>}
            {history.items.map((h) => (
              <button
                key={h.audit_id}
                className="gi-history-item"
                onClick={() => act(async () => { setAudit(await api.getIntegrityAudit(h.audit_id)); setSelected(new Set()); setPage(1); })}
                disabled={busy}
              >
                <span><StatusBadge tone={tone(h.status)}>{h.status}</StatusBadge> {h.summary?.issues ?? "—"} findings</span>
                <small>{when(h.created_at)}</small>
              </button>
            ))}
            <Pagination page={historyPage} pageSize={10} totalItems={history.total} onPageChange={setHistoryPage} />
          </section>

          <section className="ra-card">
            <div className="gi-section-heading"><h2>Repair Ledger</h2></div>
            {!repairHistory.items.length && <p className="gi-empty">No repair ledger entries recorded yet.</p>}
            {repairHistory.items.map((h) => (
              <div key={h.history_id} className="gi-job-item">
                <div>
                  <StatusBadge tone={tone(h.action)}>{text(h.action)}</StatusBadge>{" "}
                  <strong>AC {h.ac_no}</strong> · v{h.plan_version}
                  {h.plan_kind && <span> · {text(h.plan_kind)}</span>}
                  <small className="gi-sub">{h.reason} · {h.actor_username || h.actor_id} · {when(h.created_at)}</small>
                </div>
              </div>
            ))}
            <Pagination page={repairPage} pageSize={10} totalItems={repairHistory.total} onPageChange={setRepairPage} />
          </section>
        </div>
      )}

      {/* Durable GIS Worker Jobs */}
      <section className="ra-card">
        <div className="gi-section-heading">
          <h2>Durable GIS Worker Jobs</h2>
          <div className="gi-job-actions">
            <select aria-label="Filter jobs by scope" value={jobScopeFilter} onChange={(e) => { setJobScopeFilter(e.target.value); setJobsPage(1); }}>
              <option value="">All scopes</option>
              {["ac", "district", "bulk_flagged", "bulk_all", "post_correction", "investigation", "cluster_investigation"].map((s) => (
                <option key={s} value={s}>{text(s)}</option>
              ))}
            </select>
            <select aria-label="Filter jobs by status" value={jobStatusFilter} onChange={(e) => { setJobStatusFilter(e.target.value); setJobsPage(1); }}>
              <option value="">All statuses</option>
              {["queued", "running", "completed", "failed", "cancelled"].map((s) => (
                <option key={s} value={s}>{text(s)}</option>
              ))}
            </select>
            <small className="gi-muted">PostgreSQL FOR UPDATE SKIP LOCKED</small>
          </div>
        </div>
        {!jobs.items.length && <p className="gi-empty">No worker jobs matching filters.</p>}
        {jobs.items.map((j) => (
          <div key={j.job_id} className="gi-job-item">
            <div>
              <StatusBadge tone={tone(j.status)}>{text(j.status)}</StatusBadge>{" "}
              <strong>{text(j.scope_type)}</strong>{" "}
              {j.ac_no ? `· AC ${j.ac_no}` : j.district_code ? `· District ${j.district_code}` : ""} ({j.ai_mode}{j.ai_provider ? `/${j.ai_provider}` : ""})
              <small className="gi-sub">
                {j.phase} · {j.progress}% · attempt {j.attempt}/{j.max_attempts} {j.worker_id ? `· ${j.worker_id}` : ""}
              </small>
              {j.error && <small className="gi-sub" style={{ color: "#991B1B" }}>{j.error}</small>}
            </div>
            <div className="gi-job-actions">
              {j.audit_id && j.status === "completed" && !["investigation", "cluster_investigation"].includes(j.scope_type) && (
                <button
                  className="ra-btn ra-btn-sm"
                  onClick={() => act(async () => {
                    if (j.ac_no && String(j.ac_no) !== String(ac)) setAc(String(j.ac_no));
                    setAudit(await api.getIntegrityAudit(j.audit_id));
                    setPage(1);
                  })}
                >
                  Inspect Audit
                </button>
              )}
              {j.result?.investigation_id && (
                <button className="ra-btn ra-btn-sm" onClick={() => openInvestigation({ investigation_id: j.result.investigation_id })}>
                  Inspect Investigation
                </button>
              )}
              {["queued", "running"].includes(j.status) && (
                <button className="ra-btn ra-btn-sm" disabled={busy} onClick={() => act(async () => { await api.cancelGisJob(j.job_id); setRevision((v) => v + 1); })}>
                  Cancel
                </button>
              )}
              {["failed", "cancelled"].includes(j.status) && (
                <button className="ra-btn ra-btn-sm" disabled={busy} onClick={() => act(async () => { await api.retryGisJob(j.job_id); setRevision((v) => v + 1); })}>
                  Retry
                </button>
              )}
            </div>
          </div>
        ))}
        <Pagination page={jobsPage} pageSize={10} totalItems={jobs.total} onPageChange={setJobsPage} />
      </section>

      {/* Inspector Drawer: Issue Detail, Investigation Detail, or Correction Plan Workspace */}
      <FormDrawer
        open={Boolean((detail || plan || activeInvestigation) && !dialog)}
        title={
          detail
            ? detail.label
            : activeInvestigation
              ? `Investigation · ${activeInvestigation.cluster_id || `AC ${activeInvestigation.ac_no}`}`
              : `Correction plan · AC ${plan?.ac_no}`
        }
        subtitle={
          detail
            ? `${text(detail.category)} · ${detail.entity_type} #${detail.entity_id}`
            : activeInvestigation
              ? `${text(activeInvestigation.path)} · ${text(activeInvestigation.status)}`
              : `${text(plan?.kind)} · ${text(plan?.status)}`
        }
        size="lg"
        onClose={closeDrawer}
      >
        {/* Issue Detail Drawer */}
        {detail && (
          <div className="gi-details">
            <div className="gi-evidence-pair">
              <IntegrityMap label="Original polygon" data={detail.evidence.original} reference={detail.evidence.ac} />
              <IntegrityMap label="Canonical / target comparison" data={detail.evidence.canonical} reference={detail.evidence.ac} />
            </div>
            <p className="gi-muted">{detail.evidence.note}</p>
            {detail.details?.reconciliation_note && <div className="gi-reconcile"><strong>Reconciliation:</strong> {detail.details.reconciliation_note}</div>}
            <dl className="gi-facts">
              <dt>Classification</dt><dd><StatusBadge tone={classificationTone(detail.classification)}>{text(detail.classification)}</StatusBadge></dd>
              <dt>Fingerprint</dt><dd><code className="gi-digest">{detail.fingerprint || detail.details?.fingerprint || "—"}</code></dd>
              <dt>Severity</dt><dd><StatusBadge tone={detail.severity === "error" ? "danger" : detail.severity === "warning" ? "warning" : "neutral"}>{text(detail.severity)}</StatusBadge></dd>
              <dt>Correction eligibility</dt><dd>{detail.eligible ? "Eligible for reviewed plan" : "Investigation only — no auto-correction"}</dd>
              <dt>AC overlap</dt><dd>{detail.details.overlap_pct == null ? "Unassessed" : `${Number(detail.details.overlap_pct).toFixed(4)}%`}</dd>
              <dt>Geometry validity</dt><dd>{detail.details.valid == null ? "No geometry on this record" : detail.details.valid ? "Valid" : detail.details.validity_reason}</dd>
              <dt>Canonical / Target</dt><dd>{detail.details.canonical_id ? `#${detail.details.canonical_id} · AC ${detail.details.canonical_ac}` : detail.details.target_ac_no ? `Target AC ${detail.details.target_ac_no}` : detail.details.target_district_code ? `Target district ${detail.details.target_district_code}` : "Not independently established"}</dd>
              {detail.details.transfer_area_km2 != null && <><dt>Transfer vs external</dt><dd>{Number(detail.details.transfer_area_km2).toFixed(4)} km² transfer vs {Number(detail.details.outside_dist_km2 || 0).toFixed(4)} km² outside district (diff {Number(detail.details.outside_discrepancy_km2 || 0).toFixed(4)} km²)</dd></>}
              {detail.details.overlap_area_km2 != null && <><dt>Overlap / gap area</dt><dd>{Number(detail.details.overlap_area_km2).toFixed(4)} km²</dd></>}
              {detail.details.gap_area_km2 != null && <><dt>Uncovered AC area</dt><dd>{Number(detail.details.gap_area_km2).toFixed(4)} km²</dd></>}
              {detail.details.relation != null && <><dt>Overlap relation</dt><dd>{text(detail.details.relation)} · scope {text(detail.details.overlap_scope || "—")}</dd></>}
              {detail.details.intersection_m2 != null && <><dt>Intersection</dt><dd>{Number(detail.details.intersection_m2).toFixed(1)} m² · IoU {detail.details.iou != null ? Number(detail.details.iou).toFixed(4) : "—"} · pct A/B {detail.details.pct_of_a != null ? Number(detail.details.pct_of_a).toFixed(2) : "—"}% / {detail.details.pct_of_b != null ? Number(detail.details.pct_of_b).toFixed(2) : "—"}%</dd></>}
              {detail.details.area_km2 != null && detail.category === "sliver_polygon" && <><dt>Sliver metrics</dt><dd>{Number(detail.details.area_km2).toFixed(6)} km² · compactness {detail.details.compactness != null ? Number(detail.details.compactness).toFixed(4) : "—"} · perimeter {detail.details.perimeter_m != null ? `${Number(detail.details.perimeter_m).toFixed(1)} m` : "—"}</dd></>}
              {(detail.details.preliminary_classification != null || detail.details.uncovered_km2 != null) && <><dt>Gap classification</dt><dd>{text(detail.details.preliminary_classification || detail.classification)} · uncovered {detail.details.uncovered_km2 != null ? `${Number(detail.details.uncovered_km2).toFixed(4)} km²` : "—"} · adjacent {Array.isArray(detail.details.adjacent_boundaries) ? detail.details.adjacent_boundaries.length : 0}</dd></>}
              {Array.isArray(detail.details.problems) && detail.details.problems.length > 0 && <><dt>PS spatial finding</dt><dd>{detail.details.problems.map(text).join(", ")}{detail.details.lon != null ? ` · (${Number(detail.details.lon).toFixed(5)}, ${Number(detail.details.lat).toFixed(5)})` : ""}</dd></>}
              {detail.details.recommended_investigation_action != null && <><dt>Recommended investigation</dt><dd>{text(detail.details.recommended_investigation_action)}</dd></>}
              {detail.details.manual_review_required != null && <><dt>Manual review</dt><dd>{detail.details.manual_review_required ? "Required" : "Not required"}</dd></>}
              {detail.details.verification_status != null && <><dt>Verification status</dt><dd>{text(detail.details.verification_status)}</dd></>}
              <dt>Recorded dependencies</dt><dd>{detail.details.dependencies?.length ? JSON.stringify(detail.details.dependencies) : "No blocking dependencies recorded; rechecked before any cleanup"}</dd>
            </dl>
            {detail.details.boundary?.source_properties && <details><summary>Original source metadata</summary><pre>{JSON.stringify(detail.details.boundary.source_properties, null, 2)}</pre></details>}
            {detail.normalized_evidence?.length > 0 && (
              <details open>
                <summary>Normalized Evidence Provenance ({detail.normalized_evidence.length})</summary>
                <div className="gi-evidence-list" style={{ marginTop: 10 }}>
                  {detail.normalized_evidence.map((ev) => (
                    <div key={ev.evidence_id} className="gi-evidence-item">
                      <div>
                        <StatusBadge tone={trustTone(ev.trust_level)}>{text(ev.trust_level)}</StatusBadge>{" "}
                        <strong>{text(ev.source_type)}</strong> · <code>{ev.source_ref}</code>
                      </div>
                      <small className="gi-muted">Checksum: <code>{ev.checksum || "—"}</code></small>
                    </div>
                  ))}
                </div>
              </details>
            )}
            {detail.ai_runs?.length > 0 && <details open><summary>AI Reasoning Runs ({detail.ai_runs.length})</summary><pre>{JSON.stringify(detail.ai_runs, null, 2)}</pre></details>}
            {detail.details.manual_review && <div className="ra-alert">Review: {text(detail.details.manual_review.disposition)}<p>{detail.details.manual_review.evidence}</p></div>}
            <div className="gi-bulk">
              <button className="ra-btn ra-btn-primary" disabled={busy} onClick={() => launchInvestigation({ issueIds: [detail.issue_id] })}>
                Run Investigation
              </button>
              {detail.eligible && detail.status === "open" && (
                <button className="ra-btn ra-btn-primary" disabled={busy} onClick={() => { setSelected(new Set([detail.issue_id])); ask("preview", "selected", detail); }}>
                  Preview verified repair
                </button>
              )}
              {["village_without_boundary", "boundary_without_village", "booth_without_village"].includes(detail.category) && detail.status === "open" && (
                <button
                  className="ra-btn"
                  onClick={() => {
                    setManualKind(detail.entity_type === "booth" ? "booth_village_link" : "boundary_village_link");
                    setEntityId(detail.entity_type === "village" ? "" : String(detail.entity_id));
                    setVillageId(detail.entity_type === "village" ? String(detail.entity_id) : "");
                    setVillageSearch("");
                    ask("manual");
                  }}
                >
                  Review existing village mapping
                </button>
              )}
              {detail.status === "open" && <button className="ra-btn" onClick={() => ask("review")}>Record manual review</button>}
              {detail.category === "blank_name_boundary" && !detail.eligible && detail.status === "open" && (
                <button
                  className="ra-btn ra-btn-primary"
                  disabled={busy}
                  onClick={() => {
                    setSelected(new Set([detail.issue_id]));
                    ask("preview", "selected", detail);
                  }}
                >
                  Retire blank boundary
                </button>
              )}
              {detail.entity_type === "boundary" && !detail.eligible && (
                <Link className="ra-btn" to={`/root-admin/geography/boundaries/${detail.entity_id}/edit`}>Open GIS Editor</Link>
              )}
            </div>
          </div>
        )}

        {/* Investigation Detail Drawer */}
        {activeInvestigation && (
          <div className="gi-details">
            <dl className="gi-facts">
              <dt>Status / Path</dt>
              <dd>
                <StatusBadge tone={tone(activeInvestigation.status)}>{text(activeInvestigation.status)}</StatusBadge>{" "}
                <StatusBadge tone="neutral">{text(activeInvestigation.path)}</StatusBadge>
              </dd>
              <dt>Scope</dt>
              <dd>AC {activeInvestigation.ac_no}{activeInvestigation.cluster_id ? ` · Cluster ${activeInvestigation.cluster_id}` : ` · ${activeInvestigation.issue_ids?.length ?? 0} issue(s)`}</dd>
              <dt>Evidence fingerprint</dt>
              <dd><code className="gi-digest">{activeInvestigation.evidence_fingerprint}</code></dd>
              <dt>Timing</dt>
              <dd>Created {when(activeInvestigation.created_at)} · Finished {when(activeInvestigation.finished_at)}</dd>
            </dl>

            {activeInvestigation.error && <div className="ra-alert ra-alert-error" role="alert">{activeInvestigation.error}</div>}

            {activeInvestigation.result && Object.keys(activeInvestigation.result).length > 0 && (() => {
              const res = activeInvestigation.result;
              const ai = res.ai_analysis || {};
              const synthesisText = res.reasoning_summary || ai.reasoning_summary;
              const proposedClass = res.proposed_classification || ai.proposed_classification;
              const proposedAction = res.proposed_action_type || ai.proposed_action_type;
              return (
                <div className="gi-evidence-item">
                  <strong>Root Causes &amp; Synthesis</strong>
                  {res.summary && <p className="gi-muted">{res.summary}</p>}
                  {synthesisText && <p className="gi-muted">{synthesisText}</p>}
                  {(proposedClass || proposedAction) && (
                    <div className="gi-tag-list">
                      {proposedClass && <span className="gi-tag">Classification: {text(proposedClass)}</span>}
                      {proposedAction && <span className="gi-tag">Action: {text(proposedAction)}</span>}
                      {res.cost_metrics?.total_tokens != null && (
                        <span className="gi-tag">AI tokens: {res.cost_metrics.total_tokens} ({res.cost_metrics.latency_ms} ms)</span>
                      )}
                    </div>
                  )}
                  {Array.isArray(res.root_causes) && res.root_causes.length > 0 && (
                    <div className="gi-tag-list">
                      {res.root_causes.map((rc) => <span key={rc} className="gi-tag">{text(rc)}</span>)}
                    </div>
                  )}
                </div>
              );
            })()}

            {(() => {
              const evRefs = Array.isArray(activeInvestigation.result?.evidence_refs) && activeInvestigation.result.evidence_refs.length > 0
                ? activeInvestigation.result.evidence_refs
                : (activeInvestigation.result?.ai_analysis?.referenced_evidence_ids || []).map((id) => ({
                    evidence_id: id,
                    trust_level: "verified_internal",
                    source_type: "referenced_evidence",
                  }));
              if (!evRefs.length) return null;
              return (
                <div>
                  <h3 style={{ margin: "0 0 8px", fontSize: 13, color: "#234E4B" }}>
                    Grounded Evidence ({evRefs.length})
                  </h3>
                  <div className="gi-evidence-list">
                    {evRefs.map((ev) => (
                      <div key={ev.evidence_id} className="gi-evidence-item">
                        <div>
                          <StatusBadge tone={trustTone(ev.trust_level)}>{text(ev.trust_level)}</StatusBadge>{" "}
                          <strong>{text(ev.source_type)}</strong> · <code>{ev.evidence_id}</code>
                        </div>
                        {ev.checksum && <small className="gi-muted">Checksum: <code>{ev.checksum}</code></small>}
                      </div>
                    ))}
                  </div>
                </div>
              );
            })()}

            {((Array.isArray(activeInvestigation.missing_evidence) && activeInvestigation.missing_evidence.length > 0) ||
              (Array.isArray(activeInvestigation.result?.unresolved_evidence) && activeInvestigation.result.unresolved_evidence.length > 0)) && (
              <div className="gi-uncertainty-box">
                <strong>Uncertainty &amp; Missing Evidence</strong>
                <ul style={{ margin: 0, paddingLeft: 18 }}>
                  {[...(activeInvestigation.missing_evidence || []), ...(activeInvestigation.result?.unresolved_evidence || [])].map((m, idx) => (
                    <li key={idx}>{typeof m === "string" ? m : JSON.stringify(m)}</li>
                  ))}
                </ul>
              </div>
            )}

            {activeInvestigation.proposal && activeInvestigation.proposal.proposal_kind && (
              <div className="gi-proposal-box">
                <div className="gi-panel-header">
                  <strong>Supported Proposal: {text(activeInvestigation.proposal.proposal_kind)}</strong>
                  <div className="gi-job-actions">
                    <StatusBadge tone={eligibilityTone(activeInvestigation.proposal.eligibility)}>
                      {text(activeInvestigation.proposal.eligibility)}
                    </StatusBadge>
                    <StatusBadge tone={activeInvestigation.proposal.risk === "high" || activeInvestigation.proposal.risk === "blocked" ? "danger" : "neutral"}>
                      Risk: {activeInvestigation.proposal.risk}
                    </StatusBadge>
                  </div>
                </div>
                <div className="gi-boundary-metrics">
                  <span>Issues: <strong>{activeInvestigation.proposal.affected_issue_ids?.length ?? 0}</strong></span>
                  <span>Entities: <strong>{activeInvestigation.proposal.affected_entity_ids?.length ?? 0}</strong></span>
                  <span>Rollback capable: <strong>{activeInvestigation.proposal.rollback_capable ? "Yes" : "No"}</strong></span>
                </div>
                {activeInvestigation.proposal.confidence_note && (
                  <p className="gi-muted">{activeInvestigation.proposal.confidence_note}</p>
                )}
                <small className="gi-muted">
                  AI confidence never authorizes apply. Generating a proposal creates a dry-run preview plan subject to Root Admin validation and approval.
                </small>
                {activeInvestigation.proposal.validation_requirements?.length > 0 && (
                  <div className="gi-tag-list">
                    {activeInvestigation.proposal.validation_requirements.map((vr) => <span key={vr} className="gi-tag">Validate: {text(vr)}</span>)}
                  </div>
                )}
                {activeInvestigation.proposal.manual_review_requirements?.length > 0 && (
                  <div className="gi-tag-list">
                    {activeInvestigation.proposal.manual_review_requirements.map((mr) => <span key={mr} className="gi-tag">Manual: {text(mr)}</span>)}
                  </div>
                )}
                <div className="gi-bulk">
                  <button
                    className="ra-btn ra-btn-primary"
                    disabled={busy || activeInvestigation.proposal.eligibility === "blocked" || activeInvestigation.proposal.eligibility === "insufficient_evidence"}
                    onClick={() => act(async () => {
                      const p = await api.generateProposalFromInvestigation(activeInvestigation.investigation_id, { ac_no: Number(ac) });
                      setActiveInvestigation(null);
                      await openPlan(p);
                      setNotice(`Generated correction plan ${p.plan_id} from investigation.`);
                      setRevision((v) => v + 1);
                    })}
                  >
                    Generate Correction Plan Preview
                  </button>
                </div>
              </div>
            )}

            <details>
              <summary>Raw Investigation Record</summary>
              <pre>{JSON.stringify(activeInvestigation, null, 2)}</pre>
            </details>
          </div>
        )}

        {/* Correction Workspace Drawer */}
        {plan && (
          <div className="gi-details">
            <div className="gi-plan-banner">
              <div className="gi-panel-header">
                <strong>{plan.preview?.affected_records ?? 0} affected records</strong>
                <div className="gi-job-actions">
                  {plan.eligibility && <StatusBadge tone={eligibilityTone(plan.eligibility)}>{text(plan.eligibility)}</StatusBadge>}
                  {plan.risk && <StatusBadge tone={plan.risk === "high" || plan.risk === "blocked" ? "danger" : "neutral"}>Risk: {plan.risk}</StatusBadge>}
                </div>
              </div>
              <p>Boundaries: {plan.preview?.boundaries_before ?? "—"} → {plan.preview?.boundaries_after ?? "—"}. Canonical polygons and historical result totals are protected.</p>
              {plan.preview?.ac_area_before_km2 != null && (
                <p>
                  AC {plan.ac_no} area: {plan.preview.ac_area_before_km2.toFixed(4)} → {plan.preview.ac_area_after_km2.toFixed(4)} km²
                  {plan.preview.transfer_ac_no ? ` · AC ${plan.preview.transfer_ac_no}: ${plan.preview.target_ac_area_before_km2.toFixed(4)} → ${plan.preview.target_ac_area_after_km2.toFixed(4)} km²` : ""}.
                </p>
              )}
              {plan.preview?.transfer_area_km2 > 0 && (
                <p>
                  Outside district area: {plan.preview.outside_before_km2?.toFixed(4)} → {plan.preview.outside_after_km2?.toFixed(4)} km² (transferred {plan.preview.transfer_area_km2.toFixed(4)} km²; border sliver inside district {plan.preview.border_sliver_km2?.toFixed(4)} km²).
                </p>
              )}
              {(plan.preview?.blank_rows_repaired > 0 || plan.preview?.links_migrated > 0 || plan.preview?.district_codes_fixed > 0) && (
                <p>
                  Blank-name rows repaired: {plan.preview.blank_rows_repaired ?? 0} · Booth/village links migrated: {plan.preview.links_migrated ?? 0} · District codes fixed: {plan.preview.district_codes_fixed ?? 0}.
                </p>
              )}
              <small>Plan {plan.plan_id} · Version {plan.version}</small>
            </div>

            <div className="gi-evidence-pair">
              <IntegrityMap label="Before · affected polygons" data={planEvidence?.before} reference={planEvidence?.ac} />
              <IntegrityMap label="After · updated / retained" data={planEvidence?.after} reference={planEvidence?.ac} />
            </div>
            <p className="gi-muted">{planEvidence?.note}</p>

            {/* Area, Topology & Dependency Impact Report (P2-P7) */}
            {plan.impact && Object.keys(plan.impact).length > 0 && (
              <div className="gi-evidence-item">
                <strong>Correction Impact &amp; Topology Report</strong>
                <div className="gi-metrics-diff">
                  <div className="gi-metric-tile">
                    <small>Area delta</small>
                    <strong>{plan.impact.area_delta_m2 != null ? `${fmtNum(plan.impact.area_delta_m2, 2)} m²` : "—"}</strong>
                  </div>
                  <div className="gi-metric-tile">
                    <small>Topology check</small>
                    <strong>{plan.impact.topology_ok == null ? "—" : plan.impact.topology_ok ? "Valid / OK" : "Review required"}</strong>
                  </div>
                  <div className="gi-metric-tile">
                    <small>Election totals preserved</small>
                    <strong>{plan.impact.election_totals_preserved == null ? "—" : plan.impact.election_totals_preserved ? "Preserved" : "Blocked"}</strong>
                  </div>
                </div>
                {plan.impact.rejection_reasons?.length > 0 && (
                  <div className="ra-alert ra-alert-error" role="alert">
                    <strong>Rejection / Guardrail reasons:</strong> {plan.impact.rejection_reasons.join("; ")}
                  </div>
                )}
                {plan.impact.dependency_impact && Object.keys(plan.impact.dependency_impact).length > 0 && (
                  <details>
                    <summary>Dependency impact</summary>
                    <pre>{JSON.stringify(plan.impact.dependency_impact, null, 2)}</pre>
                  </details>
                )}
              </div>
            )}

            {plan.proposal && Object.keys(plan.proposal).length > 0 && (
              <details>
                <summary>Proposed Changes &amp; Source Versions</summary>
                <pre>{JSON.stringify(plan.proposal, null, 2)}</pre>
              </details>
            )}

            {plan.preview?.village_id && (
              <p>Reviewed relationship: {plan.preview.entity_id} → existing village #{plan.preview.village_id}. Existing relationships are retained.</p>
            )}

            <div className="gi-elections">
              <h3>Protected historical baseline</h3>
              {plan.preview?.historical_elections?.length ? (
                <table>
                  <thead><tr><th>Year</th><th>Booths</th><th>Results</th><th>Votes polled</th></tr></thead>
                  <tbody>
                    {plan.preview.historical_elections.map((e) => (
                      <tr key={e.election_id}>
                        <td>{e.election_year}</td>
                        <td>{e.booths}</td>
                        <td>{e.results}</td>
                        <td>{Number(e.votes_polled).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <p className="gi-muted">No historical election records attached to this scope.</p>
              )}
            </div>

            <p><strong>Reason / evidence:</strong> {plan.reason}</p>
            <details><summary>Snapshot verification digest</summary><code className="gi-digest">{plan.digest}</code></details>

            <div className="gi-bulk">
              <button
                className="ra-btn"
                disabled={busy}
                onClick={() => act(async () => {
                  const snapshot = await api.getIntegritySnapshot(plan.plan_id);
                  const url = URL.createObjectURL(new Blob([JSON.stringify(snapshot, null, 2)], { type: "application/json" }));
                  const a = document.createElement("a");
                  a.href = url;
                  a.download = `gis-integrity-ac${ac}-${plan.plan_id}.json`;
                  a.click();
                  URL.revokeObjectURL(url);
                })}
              >
                Download recoverable snapshot
              </button>
              {["draft", "previewed", "validated", "awaiting_approval", "approved"].includes(plan.status) && (
                <button
                  className="ra-btn"
                  disabled={busy}
                  onClick={() => act(async () => {
                    const r = await api.validateIntegrityPlan(plan.plan_id, ac);
                    setPlan({ ...plan, validation: { ...plan.validation, pre_approval: r, last_check: r } });
                    setNotice(r.pre_approval_valid ? "Pre-approval checks passed." : "Validation issues detected; inspect report.");
                  })}
                >
                  Validate before approval
                </button>
              )}
              {["draft", "previewed", "validated", "awaiting_approval"].includes(plan.status) && (
                <button className="ra-btn ra-btn-primary" disabled={busy} onClick={() => ask("approve")}>Approve reviewed plan</button>
              )}
              {["draft", "previewed", "validated", "awaiting_approval", "approved"].includes(plan.status) && (
                <button className="ra-btn" disabled={busy} onClick={() => ask("reject")}>Reject plan</button>
              )}
              {plan.status === "approved" && (
                <button className="ra-btn ra-btn-primary" disabled={busy} onClick={() => ask("apply")}>Apply approved correction</button>
              )}
              {["applied", "resolved", "rolled_back"].includes(plan.status) && (
                <button
                  className="ra-btn"
                  disabled={busy}
                  onClick={() => act(async () => {
                    const r = await api.validateIntegrityPlan(plan.plan_id, ac);
                    setPlan({ ...plan, validation: { ...plan.validation, last_check: r } });
                    setNotice(r.matches_committed_state ? "Committed source state and historical totals verified." : "Source state has changed since this correction. Inspect validation details.");
                  })}
                >
                  Validate committed state
                </button>
              )}
              {["applied", "resolved"].includes(plan.status) && (
                <button
                  className="ra-btn"
                  disabled={busy}
                  onClick={() => act(async () => {
                    const j = await api.submitGisJob({
                      scope_type: "post_correction",
                      ac_no: Number(ac),
                      ai_mode: aiMode,
                      ai_provider: aiProvider,
                      idempotency_key: `post_correction:${plan.plan_id}`,
                    });
                    setNotice(
                      j.deduplicated
                        ? `Post-correction re-audit job ${j.job_id} is already ${j.status} for AC ${ac}`
                        : `Triggered post-correction re-audit job ${j.job_id} for AC ${ac}`
                    );
                    setRevision((v) => v + 1);
                  })}
                >
                  Trigger Post-Correction Re-Audit
                </button>
              )}
              {["applied", "resolved"].includes(plan.status) && (
                <button className="ra-btn ra-btn-danger" disabled={busy} onClick={() => ask("rollback")}>Roll back correction</button>
              )}
            </div>

            {planHistoryDetail.length > 0 && <details><summary>Plan audit ledger ({planHistoryDetail.length})</summary><pre>{JSON.stringify(planHistoryDetail, null, 2)}</pre></details>}
            {plan.validation?.historical_results_unchanged != null && (
              <div className="ra-alert" role="status">
                Historical results unchanged: <strong>{plan.validation.historical_results_unchanged ? "Yes" : "No"}</strong>. Protected rows preserved: <strong>{plan.validation.protected_rows_unchanged ? "Yes" : "Review required"}</strong>.
              </div>
            )}
            {plan.validation?.last_check && <pre>{JSON.stringify(plan.validation.last_check, null, 2)}</pre>}
          </div>
        )}
      </FormDrawer>

      {/* Confirmation Dialogs */}
      <ConfirmDialog
        open={Boolean(dialog)}
        title={dialog ? `${text(dialog.type)} · AC ${ac}` : "Review"}
        message={
          dialog?.type === "rollback"
            ? "Restore only the exact original rows or relationships from this plan. Intervening boundary versions or live geometry divergence will block rollback unless conflict resolution is explicitly authorized."
            : dialog?.type === "apply"
              ? "Execute the approved snapshot in one transaction. Any stale row, new dependency or preservation failure aborts the complete correction."
              : "Review the selected AC, evidence and protected election baseline. No assignment is inferred from spatial overlap."
        }
        confirmLabel={
          dialog?.type === "preview" || dialog?.type === "manual"
            ? "Create dry-run preview"
            : dialog?.type === "approve"
              ? "Approve plan"
              : dialog?.type === "reject"
                ? "Reject plan"
                : dialog?.type === "exception"
                  ? "Register exception"
                  : dialog?.type === "revoke_exception"
                    ? "Revoke exception"
                    : dialog?.type === "apply"
                      ? "Apply correction"
                      : dialog?.type === "review"
                        ? "Save review only"
                        : "Restore original records"
        }
        tone={["rollback", "reject", "revoke_exception"].includes(dialog?.type) ? "danger" : "primary"}
        busy={busy}
        onCancel={() => setDialog(null)}
        onConfirm={submitDialog}
      >
        {dialog?.type === "manual" && (
          <div className="gi-manual-fields">
            <label>
              {manualKind === "booth_village_link" ? "Existing booth ID" : "Existing boundary ID"}
              <input type="number" min="1" aria-label="Existing entity ID" value={entityId} onChange={(e) => setEntityId(e.target.value)} />
            </label>
            <label>
              Search existing villages
              <input aria-label="Search existing villages" value={villageSearch} onChange={(e) => setVillageSearch(e.target.value)} />
            </label>
            <label>
              Existing village in AC {ac}
              <select aria-label="Existing village" value={villageId} onChange={(e) => setVillageId(e.target.value)}>
                <option value="">Select a verified existing village</option>
                {villages.map((v) => <option key={v.village_id} value={v.village_id}>#{v.village_id} · {v.name}</option>)}
              </select>
            </label>
            <p className="gi-muted">Provide an authoritative reference or field-verification evidence. This creates no village, station, polygon or coordinate.</p>
          </div>
        )}
        {dialog?.type === "exception" && (
          <label className="gi-dialog-field">
            Exception classification
            <select aria-label="Exception type" value={newExType} onChange={(e) => setNewExType(e.target.value)}>
              {EXCEPTION_TYPES.map((t) => <option key={t} value={t}>{text(t)}</option>)}
            </select>
          </label>
        )}
        {dialog?.type === "review" && (
          <label className="gi-dialog-field">
            Review disposition
            <select aria-label="Review disposition" value={reviewDisposition} onChange={(e) => setReviewDisposition(e.target.value)}>
              <option value="needs_evidence">Needs more evidence</option>
              <option value="valid_cross_district_boundary">Valid cross-district boundary (retain AC territory)</option>
              <option value="legitimate_shared">Legitimate shared boundary</option>
              <option value="verified_identity">Identity reviewed; retain source</option>
            </select>
          </label>
        )}
        <label className="gi-dialog-field">
          Reason and supporting evidence
          <textarea aria-label="Reason and supporting evidence" value={reason} onChange={(e) => setReason(e.target.value)} rows={4} />
        </label>
        {dialog?.type === "rollback" && (
          <div className="gi-dialog-field">
            <label className="ra-checkbox-card">
              <input
                type="checkbox"
                checked={allowConflictResolution}
                onChange={(e) => setAllowConflictResolution(e.target.checked)}
              />
              <span>Explicitly authorize conflict resolution if newer boundary versions exist</span>
            </label>
            {allowConflictResolution && (
              <label className="gi-dialog-field">
                Conflict resolution justification
                <textarea
                  aria-label="Conflict resolution justification"
                  value={conflictResolutionNote}
                  onChange={(e) => setConflictResolutionNote(e.target.value)}
                  rows={2}
                />
              </label>
            )}
          </div>
        )}
        {["approve", "rollback"].includes(dialog?.type) && (
          <label className="gi-dialog-field">
            Type {dialog.type === "rollback" ? "ROLLBACK" : "APPLY"} AC {ac}
            <input aria-label="AC confirmation" value={confirmation} onChange={(e) => setConfirmation(e.target.value)} autoComplete="off" />
          </label>
        )}
        {error && <p className="ra-alert ra-alert-error" role="alert">{error}</p>}
      </ConfirmDialog>
    </div>
  );
}
