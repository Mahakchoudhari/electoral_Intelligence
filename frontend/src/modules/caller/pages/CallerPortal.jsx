import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ROUTES } from "../../../app/router/routes.js";
import { useAuth } from "../../../shared/auth/authContextStore.js";
import PortalSwitcher from "../../../shared/components/PortalSwitcher.jsx";
import { getLocalIsoDate as localDate } from "../../../shared/utils/formatters.js";
import { callerRequest as request } from "../services/callerApi.js";
import "../styles/CallerApp.css";
import "../styles/CallerAuth.css";
import "../styles/CallerAdmin.css";

function ActionIcon({ name, size = 15 }) {
  const paths = {
    phone: <><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.8 19.8 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.12 4.2 2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.12.9.33 1.78.62 2.63a2 2 0 0 1-.45 2.11L8 9.74a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.85.29 1.73.5 2.63.62A2 2 0 0 1 22 16.92Z" /></>,
    plus: <><path d="M12 5v14M5 12h14" /></>,
    check: <><path d="m5 12 4 4L19 6" /></>,
    download: <><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /><path d="m7 10 5 5 5-5M12 15V3" /></>,
    file: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6M8 13h8M8 17h8" /></>,
    refresh: <><path d="M20 7v5h-5M4 17v-5h5" /><path d="M5.6 9A7 7 0 0 1 17.3 6.4L20 12M4 12l2.7 5.6A7 7 0 0 0 18.4 15" /></>,
    clipboard: <><rect x="5" y="4" width="14" height="18" rx="2" /><path d="M9 4.5h6a1.5 1.5 0 0 0-3-1.5h0a1.5 1.5 0 0 0-3 1.5ZM9 12h6M9 16h6" /></>,
    logout: <><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" /><path d="M16 17l5-5-5-5M21 12H9" /></>,
    chart: <><path d="M3 3v18h18" /><path d="m19 9-5 5-4-4-5 5" /></>,
  };
  return <svg aria-hidden="true" focusable="false" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{paths[name]}</svg>;
}

function downloadCallsCSV(calls, filename) {
  const headers = [
    "Call ID",
    "Work Date",
    "Call Time (IST)",
    "Created At",
    "Caller Username",
    "District",
    "Assembly Constituency",
    "AC No",
    "Village",
    "Sampark Sutra Name",
    "Contact Phone",
    "Call Outcome",
    "Response Status",
    "Category",
    "Call Summary",
    "Feedback / Notes",
  ];
  const escapeCSV = (val) => {
    if (val === null || val === undefined) return '""';
    const s = String(val).replace(/"/g, '""');
    return `"${s}"`;
  };
  const rows = calls.map((c) =>
    [
      c.report_id,
      c.work_date || "",
      c.call_time || "",
      c.created_at_formatted || c.created_at || "",
      c.caller_username || "",
      c.district_name || "",
      c.assembly_name || "",
      c.ac_no || "",
      c.village_name || "",
      c.sampark_sutra_name || "",
      c.sampark_sutra_phone || "",
      c.has_problem ? "Issue Reported" : "No Issue / Clear",
      c.response_status || "",
      c.category || "",
      c.summary || "",
      c.feedback || "",
    ]
      .map(escapeCSV)
      .join(",")
  );
  const csvContent = "\uFEFF" + [headers.map(escapeCSV).join(","), ...rows].join("\r\n");
  const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function downloadVerificationExceptionsCSV(checks, filename) {
  const headers = ["Result", "Conflict Detail", "Database Call ID", "Sampark Sutra", "Phone", "Caller", "Database Remark", "Database Time (IST)", "Caller Software Status", "Caller Software Time", "CSV Row"];
  const escapeCSV = (value) => `"${String(value ?? "").replace(/"/g, '""')}"`;
  const rows = checks.map((item) => [
    item.result === "status_conflict" ? "Status conflict" : "No dialer match",
    item.conflict_reason,
    item.call_id,
    item.contact_name,
    item.phone,
    item.caller,
    item.response_status,
    item.database_time,
    item.csv_status,
    item.csv_time,
    item.csv_line,
  ].map(escapeCSV).join(","));
  const blob = new Blob(["\uFEFF", [headers.map(escapeCSV).join(","), ...rows].join("\r\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function ReportDonutChart({ data, size = 150, strokeWidth = 24, centerText, subText }) {
  const total = data.reduce((acc, d) => acc + (d.value || 0), 0);
  const radius = (size - strokeWidth) / 2;
  const center = size / 2;
  const circumference = 2 * Math.PI * radius;

  let accumulatedPercent = 0;

  return (
    <div className="report-donut-wrap">
      <div className="report-donut-svg-box" style={{ width: size, height: size, position: "relative" }}>
        <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} style={{ transform: "rotate(-90deg)" }}>
          {total === 0 ? (
            <circle
              cx={center}
              cy={center}
              r={radius}
              fill="none"
              stroke="#e2e8f0"
              strokeWidth={strokeWidth}
            />
          ) : (
            data.map((item, idx) => {
              if (!item.value) return null;
              const pct = (item.value / total) * 100;
              const dashLength = (pct / 100) * circumference;
              const dashOffset = -(accumulatedPercent / 100) * circumference;
              accumulatedPercent += pct;
              return (
                <circle
                  key={idx}
                  cx={center}
                  cy={center}
                  r={radius}
                  fill="none"
                  stroke={item.color}
                  strokeWidth={strokeWidth}
                  strokeDasharray={`${dashLength} ${circumference}`}
                  strokeDashoffset={dashOffset}
                />
              );
            })
          )}
        </svg>
        <div className="report-donut-center">
          <strong>{centerText ?? total}</strong>
          {subText && <small>{subText}</small>}
        </div>
      </div>
      <div className="report-donut-legend">
        {data.map((item, idx) => {
          const pct = total > 0 ? Math.round((item.value / total) * 1000) / 10 : 0;
          return (
            <div key={idx} className="report-legend-item">
              <div className="report-legend-color-name">
                <span className="report-legend-dot" style={{ background: item.color }} />
                <span className="report-legend-label">{item.name}</span>
              </div>
              <div className="report-legend-val-box">
                <strong className="report-legend-val">{item.value}</strong>
                <span className="report-legend-pct">({pct}%)</span>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function ReportBarChart({ data, maxVal = null, valueLabel = "calls" }) {
  const max = maxVal || Math.max(1, ...data.map((d) => d.total || d.value || 1));
  return (
    <div className="report-barchart-list">
      {data.map((item, idx) => {
        const val = item.total ?? item.value ?? 0;
        const sub = item.issues ?? item.subValue ?? 0;
        const pct = Math.round((val / max) * 100);
        return (
          <div key={idx} className="report-bar-row">
            <div className="report-bar-meta">
              <span className="report-bar-label">{item.name || item.label}</span>
              <span className="report-bar-stats">
                <strong>{val}</strong> {valueLabel}
                {sub > 0 && <span className="report-bar-sub">({sub} issues)</span>}
              </span>
            </div>
            <div className="report-bar-track">
              <div
                className="report-bar-fill"
                style={{
                  width: `${Math.max(2, pct)}%`,
                  background: item.color || "#2563eb",
                }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}

const CALL_RESPONSE_OPTIONS = [
  { value: "NOT RECEIVE", label: "Not Receive", short: "Not Receive", tone: "slate" },
  { value: "CALL BACK", label: "Call Back", short: "Call Back", tone: "blue" },
  { value: "DETAIL NOT SHARE", label: "Detail Not Share", short: "Detail Not Share", tone: "amber" },
  { value: "EPIC ID NEEDED", label: "EPIC ID Needed", short: "EPIC ID Needed", tone: "orange" },
  { value: "INVALID NUMBER", label: "Invalid Number", short: "Invalid Number", tone: "red" },
  { value: "WRONG NUMBER", label: "Wrong Number", short: "Wrong Number", tone: "red" },
  { value: "VERIFIED", label: "Verified", short: "Verified", tone: "green" },
  { value: "NOT INTERESTED", label: "Not Interested", short: "Not Interested", tone: "purple" },
];

function getResponseBadgeMeta(status) {
  if (!status) return null;
  const upper = String(status).trim().toUpperCase();
  return CALL_RESPONSE_OPTIONS.find((opt) => opt.value === upper) || {
    value: upper,
    label: upper,
    short: upper,
    tone: "slate",
  };
}

const ADMIN_CALLS_PAGE_SIZE = 50;
const ADMIN_DAILY_PAGE_SIZE = 20;
const CALLER_CONTACTS_PAGE_SIZE = 100;

function PaginationBar({ page, totalPages, totalItems, pageSize, itemLabel, onPageChange }) {
  if (totalItems <= pageSize) return null;
  const safePage = Math.min(Math.max(1, page), totalPages);
  const start = (safePage - 1) * pageSize + 1;
  const end = Math.min(totalItems, safePage * pageSize);
  return (
    <div className="caller-pagination-bar" role="navigation" aria-label={`${itemLabel} pagination`}>
      <span className="caller-pagination-info">
        Showing {start.toLocaleString("en-IN")}–{end.toLocaleString("en-IN")} of {totalItems.toLocaleString("en-IN")} {itemLabel}
      </span>
      <div className="caller-pagination-controls">
        <button
          type="button"
          className="caller-pagination-btn"
          disabled={safePage <= 1}
          onClick={() => onPageChange(1)}
        >
          « First
        </button>
        <button
          type="button"
          className="caller-pagination-btn"
          disabled={safePage <= 1}
          onClick={() => onPageChange(safePage - 1)}
        >
          ‹ Prev
        </button>
        <span className="caller-pagination-page">
          Page {safePage} of {totalPages}
        </span>
        <button
          type="button"
          className="caller-pagination-btn"
          disabled={safePage >= totalPages}
          onClick={() => onPageChange(safePage + 1)}
        >
          Next ›
        </button>
        <button
          type="button"
          className="caller-pagination-btn"
          disabled={safePage >= totalPages}
          onClick={() => onPageChange(totalPages)}
        >
          Last »
        </button>
      </div>
    </div>
  );
}

const blankCall = { has_problem: false, response_status: "", summary: "", category: "", feedback: "" };
const blankSutraForm = {
  name: "",
  phone: "",
  fathers_name: "",
  age: "",
  epic_id: "",
  social_media: "",
  flag: "",
};
const blankNewContact = {
  name: "",
  phone: "",
  ac_no: "",
  village_id: "",
  fathers_name: "",
  age: "",
  epic_id: "",
  social_media: "",
  flag: "Reliable",
};

export default function CallerPortal() {
  const location = useLocation();
  const navigate = useNavigate();
  const { regularSession, logoutRegular } = useAuth();
  const token = regularSession?.token || "";
  const username = regularSession?.user?.username || "";
  const callerPortalRoles = regularSession?.user?.portal_roles?.caller || [];
  const role = callerPortalRoles.includes("admin")
    ? "admin"
    : callerPortalRoles.includes("caller")
      ? "caller"
      : "";
  const currentPath = location.pathname.replace(/\/+$/, "") || "/";
  const navigateTo = useCallback(
    (path, replace = false) => {
      navigate(path, { replace });
    },
    [navigate]
  );
  const isAdminRoute =
    currentPath === ROUTES.callerAdmin || currentPath.startsWith(`${ROUTES.callerAdmin}/`);
  const pathView = isAdminRoute ? "admin" : "caller";
  const currentView = pathView;
  useEffect(() => {
    document.title =
      currentView === "admin"
        ? "Admin Console | Electoral Intelligence"
        : "Caller Workspace | Electoral Intelligence";
  }, [currentView]);
  const [districts, setDistricts] = useState([]);
  const [assemblies, setAssemblies] = useState([]);
  const [villages, setVillages] = useState([]);
  const [contacts, setContacts] = useState([]);
  const [districtCode, setDistrictCode] = useState("");
  const [acNo, setAcNo] = useState("");
  const [villageId, setVillageId] = useState("");
  const [searchTerm, setSearchTerm] = useState("");
  const [neverCalledOnly, setNeverCalledOnly] = useState(false);
  const [responseFilters, setResponseFilters] = useState([]);
  const [adminResponseFilter, setAdminResponseFilter] = useState("");
  const [activeContact, setActiveContact] = useState(null);
  const [activeContactCalls, setActiveContactCalls] = useState([]);
  const [loadingCalls, setLoadingCalls] = useState(false);
  const [showCallsHistory, setShowCallsHistory] = useState(true);
  const [call, setCall] = useState(blankCall);
  const [sutraForm, setSutraForm] = useState(blankSutraForm);
  const [updateSutra, setUpdateSutra] = useState(true);
  const [showPrimaryDetails, setShowPrimaryDetails] = useState(false);
  const [showCustomFlag, setShowCustomFlag] = useState(false);
  const [showChangeVillage, setShowChangeVillage] = useState(false);
  const [editVillageId, setEditVillageId] = useState("");
  const [modalVillages, setModalVillages] = useState([]);
  const [showAddVillage, setShowAddVillage] = useState(false);
  const [newVillageName, setNewVillageName] = useState("");
  const [addingVillage, setAddingVillage] = useState(false);
  const [loadingModalVillages, setLoadingModalVillages] = useState(false);
  const [showAddModal, setShowAddModal] = useState(false);
  const [newContact, setNewContact] = useState(blankNewContact);
  const [addModalVillages, setAddModalVillages] = useState([]);
  const [contactToDelete, setContactToDelete] = useState(null);
  const [deleteReason, setDeleteReason] = useState("");
  const [showAuditModal, setShowAuditModal] = useState(false);
  const [auditLogs, setAuditLogs] = useState([]);
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditError, setAuditError] = useState("");
  const [auditActionFilter, setAuditActionFilter] = useState("");
  const [loadingContacts, setLoadingContacts] = useState(false);
  const [callerContactsPage, setCallerContactsPage] = useState(1);
  const [pageError, setPageError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [adminActivity, setAdminActivity] = useState({ callers: [], summary: {}, daily_activity: [], all_calls: [], caller_stats: [] });
  const [adminLoading, setAdminLoading] = useState(false);
  const [adminError, setAdminError] = useState("");
  const [adminCallsPage, setAdminCallsPage] = useState(1);
  const [adminDailyPage, setAdminDailyPage] = useState(1);
  const [dateFrom, setDateFrom] = useState(() => localDate(-13));
  const [dateTo, setDateTo] = useState(() => localDate());
  const [callerFilter, setCallerFilter] = useState("");
  const [adminDistrictFilter, setAdminDistrictFilter] = useState("");
  const [adminAcFilter, setAdminAcFilter] = useState("");
  const [selectedAdminAcs, setSelectedAdminAcs] = useState([]);
  const [acPickerSearch, setAcPickerSearch] = useState("");
  const [acPickerOpen, setAcPickerOpen] = useState(false);
  const [acPickerDistrict, setAcPickerDistrict] = useState("all");
  const acPickerRef = useRef(null);
  const [adminProblemFilter, setAdminProblemFilter] = useState("all");
  const [adminSearchQuery, setAdminSearchQuery] = useState("");
  const [debouncedAdminSearch, setDebouncedAdminSearch] = useState("");
  const [adminActiveTab, setAdminActiveTab] = useState("feed");
  const [adminSelectedCall, setAdminSelectedCall] = useState(null);
  const [showSamparkSutraDetails, setShowSamparkSutraDetails] = useState(false);
  const [samparkSutraDetails, setSamparkSutraDetails] = useState(null);
  const [samparkSutraCalls, setSamparkSutraCalls] = useState([]);
  const [samparkSutraDetailsLoading, setSamparkSutraDetailsLoading] = useState(false);
  const [samparkSutraDetailsError, setSamparkSutraDetailsError] = useState("");
  const [adminAssemblies, setAdminAssemblies] = useState([]);
  const [adminNotice, setAdminNotice] = useState("");
  const [dialerVerification, setDialerVerification] = useState(null);
  const [dialerVerificationLoading, setDialerVerificationLoading] = useState(false);
  const [dialerVerificationError, setDialerVerificationError] = useState("");
  const [dialerExceptionFilters, setDialerExceptionFilters] = useState({ type: "all", response: "all", dialerStatus: "all", search: "" });
  const dialerReportInputRef = useRef(null);
  const [showCreateUserModal, setShowCreateUserModal] = useState(false);
  const [newUserData, setNewUserData] = useState({ username: "", password: "", role: "caller" });
  const [createUserError, setCreateUserError] = useState("");
  const [createUserLoading, setCreateUserLoading] = useState(false);
  const [showPdfReportModal, setShowPdfReportModal] = useState(false);
  const [pdfGenerating, setPdfGenerating] = useState(false);
  const reportPrintRef = useRef(null);

  const signOut = useCallback(async () => {
    setDistricts([]); setAssemblies([]); setVillages([]); setContacts([]);
    setDistrictCode(""); setAcNo(""); setVillageId(""); setActiveContact(null);
    await logoutRegular();
    navigateTo(ROUTES.login, true);
  }, [logoutRegular, navigateTo]);

  async function openSamparkSutraDetails(sid) {
    if (!sid) return;
    setShowSamparkSutraDetails(true);
    setSamparkSutraDetails(null);
    setSamparkSutraCalls([]);
    setSamparkSutraDetailsLoading(true);
    setSamparkSutraDetailsError("");
    try {
      const [details, calls] = await Promise.all([
        request(`/api/caller/sampark-sutras/${sid}`, token),
        request(`/api/caller/sampark-sutras/${sid}/calls`, token),
      ]);
      setSamparkSutraDetails(details);
      setSamparkSutraCalls(calls);
    } catch (error) {
      setSamparkSutraDetailsError(error.message);
    } finally {
      setSamparkSutraDetailsLoading(false);
    }
  }

  useEffect(() => {
    if (!token) return;
    request("/api/caller/districts", token).then(setDistricts).catch((error) => {
      if (error.message.includes("session") || error.message.includes("Sign in")) signOut();
      else setPageError(error.message);
    });
  }, [token, signOut]);

  useEffect(() => {
    if (!token || !districtCode) return;
    let cancelled = false;
    request(`/api/caller/assemblies?district_code=${encodeURIComponent(districtCode)}`, token)
      .then((data) => { if (!cancelled) setAssemblies(data); })
      .catch((error) => { if (!cancelled) setPageError(error.message); });
    return () => { cancelled = true; };
  }, [token, districtCode]);

  useEffect(() => {
    if (!token || !acNo) return;
    let cancelled = false;
    request(`/api/caller/villages?ac_no=${encodeURIComponent(acNo)}&has_contacts=false`, token)
      .then((data) => { if (!cancelled) setVillages(data); })
      .catch((error) => { if (!cancelled) setPageError(error.message); });
    return () => { cancelled = true; };
  }, [token, acNo]);

  // Load contacts across levels (District, AC, or Village)
  useEffect(() => {
    if (!token || (!districtCode && !acNo && !villageId)) {
      return;
    }
    let cancelled = false;
    let url = "/api/caller/sampark-sutras?";
    if (villageId) {
      url += `village_id=${encodeURIComponent(villageId)}`;
    } else if (acNo) {
      url += `ac_no=${encodeURIComponent(acNo)}`;
    } else if (districtCode) {
      url += `district_code=${encodeURIComponent(districtCode)}`;
    }
    if (neverCalledOnly) {
      url += "&never_called=true";
    }
    Promise.resolve().then(() => {
      if (!cancelled) {
        setLoadingContacts(true);
        setCallerContactsPage(1);
      }
    });
    request(url, token)
      .then((data) => {
        if (!cancelled) setContacts(data);
      })
      .catch((error) => {
        if (!cancelled) setPageError(error.message);
      })
      .finally(() => {
        if (!cancelled) setLoadingContacts(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token, districtCode, acNo, villageId, neverCalledOnly]);

  // Load villages for Add Modal when an AC is selected
  useEffect(() => {
    if (!token || !newContact.ac_no) return;
    let cancelled = false;
    request(`/api/caller/villages?ac_no=${encodeURIComponent(newContact.ac_no)}&has_contacts=false`, token)
      .then((data) => { if (!cancelled) setAddModalVillages(data); })
      .catch(() => { if (!cancelled) setAddModalVillages([]); });
    return () => { cancelled = true; };
  }, [token, newContact.ac_no]);

  async function createVillageForAc(targetAcNo, rawName) {
    const trimmed = (rawName || "").trim();
    if (!targetAcNo || !trimmed) return null;
    setAddingVillage(true);
    setPageError("");
    try {
      const created = await request("/api/caller/villages", token, {
        method: "POST",
        body: JSON.stringify({ ac_no: Number(targetAcNo), name: trimmed }),
      });
      const freshList = await request(
        `/api/caller/villages?ac_no=${encodeURIComponent(targetAcNo)}&has_contacts=false`,
        token
      );
      if (String(newContact.ac_no) === String(targetAcNo)) {
        setAddModalVillages(freshList);
      }
      if (String(acNo) === String(targetAcNo)) {
        setVillages(freshList);
      }
      if (activeContact && String(activeContact.ac_no || acNo) === String(targetAcNo)) {
        setModalVillages(freshList);
      }
      setNotice(
        created.created
          ? `Added village "${created.name}".`
          : `Village "${created.name}" already exists and was selected.`
      );
      return created;
    } catch (err) {
      setPageError(err.message || "Failed to add village");
      return null;
    } finally {
      setAddingVillage(false);
    }
  }

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedAdminSearch(adminSearchQuery), 350);
    return () => clearTimeout(timer);
  }, [adminSearchQuery]);

  useEffect(() => {
    if (!token || currentView !== "admin" || role !== "admin") return;
    // Always load all assemblies across districts for cross-district AC comparison
    request("/api/caller/assemblies", token)
      .then(setAdminAssemblies)
      .catch(() => setAdminAssemblies([]));
  }, [token, currentView, role]);

  useEffect(() => {
    const handleClickOutside = (event) => {
      if (acPickerRef.current && !acPickerRef.current.contains(event.target)) {
        setAcPickerOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const uniqueDistricts = useMemo(() => {
    const dSet = new Set();
    adminAssemblies.forEach((a) => {
      if (a.district_name) dSet.add(a.district_name);
    });
    return Array.from(dSet).sort();
  }, [adminAssemblies]);

  const filteredPickerAssemblies = useMemo(() => {
    let list = adminAssemblies;
    if (adminDistrictFilter) {
      list = list.filter((a) => String(a.district_code) === String(adminDistrictFilter));
    } else if (acPickerDistrict !== "all") {
      list = list.filter((a) => a.district_name === acPickerDistrict);
    }
    if (acPickerSearch.trim()) {
      const terms = acPickerSearch.trim().toLowerCase().split(/[, ]+/).filter(Boolean);
      list = list.filter((a) => {
        const acNoStr = String(a.ac_no).toLowerCase();
        const nameStr = String(a.name || "").toLowerCase();
        const distStr = String(a.district_name || "").toLowerCase();
        return terms.some(
          (term) => acNoStr.includes(term) || nameStr.includes(term) || distStr.includes(term)
        );
      });
    }
    return list;
  }, [adminAssemblies, adminDistrictFilter, acPickerDistrict, acPickerSearch]);

  const loadAdminActivity = useCallback((showLoading = false) => {
    if (!token || currentView !== "admin" || role !== "admin") return;
    let cancelled = false;
    const params = new URLSearchParams();
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    if (callerFilter) params.set("caller_pid", callerFilter);
    if (adminDistrictFilter) params.set("district_code", adminDistrictFilter);
    if (selectedAdminAcs.length > 0) {
      params.set("ac_nos", selectedAdminAcs.join(","));
    } else if (adminAcFilter) {
      params.set("ac_no", adminAcFilter);
    }
    if (adminProblemFilter === "issues") params.set("has_problem", "true");
    else if (adminProblemFilter === "clear") params.set("has_problem", "false");
    if (adminResponseFilter) params.set("response_status", adminResponseFilter);
    if (debouncedAdminSearch.trim()) params.set("search", debouncedAdminSearch.trim());

    if (showLoading) setAdminLoading(true);
    setAdminError("");
    request(`/api/caller/admin/activity?${params}`, token)
      .then((data) => {
        if (!cancelled) {
          setAdminActivity(data);
          setAdminCallsPage(1);
          setAdminDailyPage(1);
        }
      })
      .catch((error) => {
        if (cancelled) return;
        if (error.message.includes("session") || error.message.includes("Sign in")) signOut();
        else setAdminError(error.message);
      })
      .finally(() => { if (!cancelled && showLoading) setAdminLoading(false); });
    return () => { cancelled = true; };
  }, [token, currentView, role, dateFrom, dateTo, callerFilter, adminDistrictFilter, adminAcFilter, selectedAdminAcs, adminProblemFilter, adminResponseFilter, debouncedAdminSearch, signOut]);

  useEffect(() => {
    if (!token || currentView !== "admin" || role !== "admin") return;
    let active = true;
    let cancelRequest = null;
    Promise.resolve().then(() => {
      if (active) cancelRequest = loadAdminActivity(true);
    });
    const refreshTimer = window.setInterval(() => {
      if (active) cancelRequest = loadAdminActivity(false);
    }, 30000);
    return () => {
      active = false;
      if (typeof cancelRequest === "function") cancelRequest();
      window.clearInterval(refreshTimer);
    };
  }, [loadAdminActivity, token, currentView, role]);

  function countMissingFields(contact) {
    if (!contact) return 0;
    let count = 0;
    if (!contact.flag) count++;
    if (!contact.fathers_name) count++;
    if (contact.age == null) count++;
    if (!contact.epic_id) count++;
    if (!contact.social_media) count++;
    return count;
  }

  function getFlagClass(flag) {
    if (!flag) return "flag-default";
    const lower = flag.toLowerCase();
    if (lower.includes("unreliable")) return "flag-unreliable";
    if (lower.includes("doubt")) return "flag-doubtful";
    if (lower.includes("reliable")) return "flag-reliable";
    return "flag-default";
  }

  function openCall(contact) {
    setActiveContact(contact);
    setCall({ has_problem: false, response_status: "", summary: "", category: "", feedback: "" });
    setSutraForm({
      name: contact.name || "",
      phone: contact.phone || "",
      fathers_name: contact.fathers_name || "",
      age: contact.age != null ? String(contact.age) : "",
      epic_id: contact.epic_id || "",
      social_media: contact.social_media || "",
      flag: contact.flag || "",
    });
    setUpdateSutra(true);
    setShowPrimaryDetails(false);
    setShowCustomFlag(!["Reliable", "Doubtful", "Unreliable", ""].includes(contact.flag || ""));
    setShowChangeVillage(false);
    setEditVillageId(contact.village_id ? String(contact.village_id) : "");
    setModalVillages([]);
    setNotice("");
    setPageError("");
    setLoadingCalls(true);
    setShowCallsHistory(true);
    request(`/api/caller/sampark-sutras/${contact.sid}/calls`, token)
      .then(setActiveContactCalls)
      .catch(() => setActiveContactCalls([]))
      .finally(() => setLoadingCalls(false));
  }

  async function toggleChangeVillage() {
    if (showChangeVillage) {
      setShowChangeVillage(false);
      return;
    }
    setShowChangeVillage(true);
    const targetAcNo = activeContact?.ac_no || acNo;
    if (!targetAcNo || !token) return;
    setLoadingModalVillages(true);
    try {
      const list = await request(`/api/caller/villages?ac_no=${encodeURIComponent(targetAcNo)}&has_contacts=false`, token);
      setModalVillages(list);
    } catch (error) {
      setPageError(error.message);
    } finally {
      setLoadingModalVillages(false);
    }
  }

  async function saveContactVillage() {
    if (!activeContact || !editVillageId) return;
    if (Number(editVillageId) === activeContact.village_id) {
      setShowChangeVillage(false);
      return;
    }
    setBusy(true); setPageError("");
    try {
      const updated = await request(`/api/caller/sampark-sutras/${activeContact.sid}`, token, {
        method: "PATCH",
        body: JSON.stringify({ village_id: Number(editVillageId) }),
      });
      setContacts((prev) => prev.map((c) => (c.sid === updated.sid ? { ...c, ...updated } : c)));
      setActiveContact((prev) => ({ ...prev, ...updated }));
      setShowChangeVillage(false);
      setNotice(`Updated ${updated.name}'s village to ${updated.village_name || "selected village"}.`);
      if (acNo) {
        request(`/api/caller/villages?ac_no=${encodeURIComponent(acNo)}&has_contacts=false`, token)
          .then(setVillages)
          .catch(() => {});
      }
    } catch (error) { setPageError(error.message); }
    finally { setBusy(false); }
  }

  async function directUpdateSutra() {
    if (!activeContact) return;
    setBusy(true); setPageError("");
    try {
      const sutraData = {
        name: sutraForm.name.trim() || undefined,
        phone: sutraForm.phone.trim() || undefined,
        fathers_name: sutraForm.fathers_name.trim() || null,
        age: sutraForm.age ? parseInt(sutraForm.age, 10) : null,
        epic_id: sutraForm.epic_id.trim() || null,
        social_media: sutraForm.social_media.trim() || null,
        flag: sutraForm.flag.trim() || null,
        village_id: editVillageId && Number(editVillageId) !== activeContact.village_id ? Number(editVillageId) : undefined,
      };
      const updated = await request(`/api/caller/sampark-sutras/${activeContact.sid}`, token, {
        method: "PATCH",
        body: JSON.stringify(sutraData),
      });
      setContacts((prev) => prev.map((c) => (c.sid === updated.sid ? { ...c, ...updated } : c)));
      setActiveContact((prev) => ({ ...prev, ...updated }));
      setNotice(`Updated ${updated.name}'s details successfully.`);
    } catch (error) { setPageError(error.message); }
    finally { setBusy(false); }
  }

  async function submitCall(event) {
    event.preventDefault();
    if (!activeContact) return;
    setBusy(true); setPageError("");
    try {
      const normStr = (v) => (v == null ? "" : String(v).trim());
      const normAge = (v) => (v == null || v === "" ? null : parseInt(String(v), 10));
      const hasSutraChanges =
        normStr(sutraForm.name) !== normStr(activeContact.name) ||
        normStr(sutraForm.phone) !== normStr(activeContact.phone) ||
        normStr(sutraForm.fathers_name) !== normStr(activeContact.fathers_name) ||
        normAge(sutraForm.age) !== normAge(activeContact.age) ||
        normStr(sutraForm.epic_id) !== normStr(activeContact.epic_id) ||
        normStr(sutraForm.social_media) !== normStr(activeContact.social_media) ||
        normStr(sutraForm.flag) !== normStr(activeContact.flag) ||
        (Boolean(editVillageId) && Number(editVillageId) !== (activeContact.village_id ?? null));

      const shouldUpdateSutra = Boolean(updateSutra && hasSutraChanges);
      const sutraData = shouldUpdateSutra
        ? {
            name: sutraForm.name.trim() || undefined,
            phone: sutraForm.phone.trim() || undefined,
            fathers_name: sutraForm.fathers_name.trim() || null,
            age: sutraForm.age ? parseInt(sutraForm.age, 10) : null,
            epic_id: sutraForm.epic_id.trim() || null,
            social_media: sutraForm.social_media.trim() || null,
            flag: sutraForm.flag.trim() || null,
            village_id: editVillageId && Number(editVillageId) !== (activeContact.village_id ?? null) ? Number(editVillageId) : undefined,
          }
        : null;
      const targetAcNo = activeContact.ac_no || (acNo ? Number(acNo) : 0);
      const targetVillageId = activeContact.village_id ?? (villageId ? Number(villageId) : null);
      const result = await request("/api/caller/calls", token, {
        method: "POST",
        body: JSON.stringify({
          ...call,
          sid: activeContact.sid,
          ac_no: targetAcNo,
          village_id: targetVillageId,
          update_sutra: shouldUpdateSutra,
          sutra_data: sutraData,
        }),
      });
      setContacts((prev) =>
        prev.map((c) => {
          if (c.sid === activeContact.sid) {
            return {
              ...(result.updated_sutra || c),
              call_count: (c.call_count || 0) + 1,
              last_response_status: result.response_status ?? null,
              last_call_feedback: call.feedback.trim() || null,
              last_call_at: result.created_at || c.last_call_at || null,
              village_name: result.updated_sutra?.village_name || c.village_name,
              ac_name: result.updated_sutra?.ac_name || c.ac_name,
              district_name: result.updated_sutra?.district_name || c.district_name,
            };
          }
          return c;
        })
      );
      setActiveContact(null); setCall(blankCall);
      setNotice(`Call saved successfully #${result.report_id}`);
    } catch (error) { setPageError(error.message); }
    finally { setBusy(false); }
  }

  function openAddModal() {
    const defaultAc = acNo || (assemblies[0]?.ac_no ? String(assemblies[0].ac_no) : "");
    const defaultVillage = villageId || "";
    setNewContact({
      ...blankNewContact,
      ac_no: defaultAc,
      village_id: defaultVillage,
    });
    setShowAddModal(true);
    setPageError("");
  }

  async function handleCreateContact(event) {
    event.preventDefault();
    setBusy(true); setPageError("");
    try {
      const payload = {
        name: newContact.name.trim(),
        phone: newContact.phone.trim(),
        ac_no: Number(newContact.ac_no),
        village_id: Number(newContact.village_id),
        fathers_name: newContact.fathers_name.trim() || null,
        age: newContact.age ? parseInt(newContact.age, 10) : null,
        epic_id: newContact.epic_id.trim() || null,
        social_media: newContact.social_media.trim() || null,
        flag: newContact.flag.trim() || null,
      };
      const created = await request("/api/caller/sampark-sutras", token, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setContacts((prev) => [created, ...prev]);
      setShowAddModal(false);
      setNotice(`Added new contact '${created.name}' (${created.phone})`);
      setNewContact(blankNewContact);
    } catch (error) { setPageError(error.message); }
    finally { setBusy(false); }
  }

  function openDeleteModal(contact, event) {
    if (event) event.stopPropagation();
    setContactToDelete(contact);
    setDeleteReason("");
    setPageError("");
  }

  async function handleDeleteContact() {
    if (!contactToDelete) return;
    setBusy(true); setPageError("");
    try {
      const q = deleteReason.trim() ? `?reason=${encodeURIComponent(deleteReason.trim())}` : "";
      await request(`/api/caller/sampark-sutras/${contactToDelete.sid}${q}`, token, {
        method: "DELETE",
      });
      setContacts((prev) => prev.filter((c) => c.sid !== contactToDelete.sid));
      setNotice(`Sampark Sutra '${contactToDelete.name}' removed from roster · Recorded in audit log.`);
      setContactToDelete(null);
      setDeleteReason("");
    } catch (error) { setPageError(error.message); }
    finally { setBusy(false); }
  }

  async function openAuditTrail(action = "") {
    setAuditLoading(true);
    setAuditError("");
    setAuditActionFilter(action);
    setShowAuditModal(true);
    try {
      const q = action ? `?action=${encodeURIComponent(action)}` : "";
      const logs = await request(`/api/caller/sampark-sutras/audit-logs${q}`, token);
      setAuditLogs(logs);
    } catch (error) {
      setAuditLogs([]);
      setAuditError(error.message);
    }
    finally { setAuditLoading(false); }
  }

  const toggleResponseFilter = (statusVal) => {
    setCallerContactsPage(1);
    setResponseFilters((prev) =>
      prev.includes(statusVal) ? prev.filter((item) => item !== statusVal) : [...prev, statusVal]
    );
  };

  const callerResponseCounts = useMemo(() => {
    const counts = {};
    for (const opt of CALL_RESPONSE_OPTIONS) counts[opt.value] = 0;
    for (const c of contacts) {
      if (neverCalledOnly && (c.call_count || 0) > 0) continue;
      if (c.last_response_status && counts[c.last_response_status] !== undefined) {
        counts[c.last_response_status] += 1;
      }
    }
    return counts;
  }, [contacts, neverCalledOnly]);

  // Filtered contacts based on search input, never called filter, and response status filters
  const filteredContacts = contacts.filter((c) => {
    if (neverCalledOnly && (c.call_count || 0) > 0) return false;
    if (responseFilters.length > 0) {
      if (!c.last_response_status || !responseFilters.includes(c.last_response_status)) {
        return false;
      }
    }
    if (!searchTerm.trim()) return true;
    const term = searchTerm.trim().toLowerCase();
    return (
      (c.name && c.name.toLowerCase().includes(term)) ||
      (c.phone && c.phone.toLowerCase().includes(term)) ||
      (c.fathers_name && c.fathers_name.toLowerCase().includes(term)) ||
      (c.village_name && c.village_name.toLowerCase().includes(term)) ||
      (c.ac_name && c.ac_name.toLowerCase().includes(term)) ||
      (c.epic_id && c.epic_id.toLowerCase().includes(term)) ||
      (c.flag && c.flag.toLowerCase().includes(term)) ||
      (c.last_response_status && c.last_response_status.toLowerCase().includes(term)) ||
      (c.last_call_feedback && c.last_call_feedback.toLowerCase().includes(term))
    );
  });

  const filteredDialerExceptions = useMemo(() => {
    const checks = dialerVerification?.checks || [];
    const term = dialerExceptionFilters.search.trim().toLowerCase();
    const notConnectedStatuses = new Set(["not connected", "failed", "busy", "no answer", "no answer/reject"]);
    return checks.filter((item) => {
      if (dialerExceptionFilters.type !== "all" && item.result !== dialerExceptionFilters.type) return false;
      if (dialerExceptionFilters.response !== "all" && item.response_status !== dialerExceptionFilters.response) return false;
      if (dialerExceptionFilters.dialerStatus === "no_match" && item.result !== "no_dialer_match") return false;
      if (dialerExceptionFilters.dialerStatus === "answered" && item.csv_status?.trim().toLowerCase() !== "answered") return false;
      if (dialerExceptionFilters.dialerStatus === "not_connected" && !notConnectedStatuses.has(item.csv_status?.trim().toLowerCase())) return false;
      if (dialerExceptionFilters.dialerStatus === "other" && (item.result === "no_dialer_match" || item.csv_status?.trim().toLowerCase() === "answered" || notConnectedStatuses.has(item.csv_status?.trim().toLowerCase()))) return false;
      if (term && ![item.contact_name, item.phone, item.caller, item.conflict_reason, item.response_status, item.csv_status].some((value) => String(value || "").toLowerCase().includes(term))) return false;
      return true;
    });
  }, [dialerVerification, dialerExceptionFilters]);

  // Calculate active level title
  const activeLevelInfo = villageId
    ? { level: "VILLAGE ROSTER", name: villages.find((v) => String(v.village_id) === String(villageId))?.name || "Village" }
    : acNo
    ? { level: "ASSEMBLY ROSTER", name: assemblies.find((a) => String(a.ac_no) === String(acNo))?.name || `AC #${acNo}` }
    : districtCode
    ? { level: "DISTRICT ROSTER", name: districts.find((d) => String(d.district_code) === String(districtCode))?.name || "District" }
    : null;

  const callsList = useMemo(
    () =>
      adminActivity.all_calls && adminActivity.all_calls.length
        ? adminActivity.all_calls
        : (adminActivity.daily_activity || []).flatMap((d) => d.calls || []),
    [adminActivity]
  );

  const reportStats = useMemo(() => {
      const total = callsList.length;
      let issues = 0;
      let clear = 0;
      const catCounts = {};
      const acCounts = {};
      const callerCounts = {};
      const villageSet = new Set();
      const acSet = new Set();

      for (const c of callsList) {
        if (c.has_problem) issues += 1;
        else clear += 1;

        const cat = c.category?.trim() || "General";
        catCounts[cat] = (catCounts[cat] || 0) + 1;

        const acName = c.assembly_name ? `AC ${c.ac_no || ""} ${c.assembly_name}`.trim() : `AC ${c.ac_no || "General"}`;
        if (!acCounts[acName]) acCounts[acName] = { name: acName, total: 0, issues: 0 };
        acCounts[acName].total += 1;
        if (c.has_problem) acCounts[acName].issues += 1;
        if (c.ac_no) acSet.add(c.ac_no);

        const callerName = c.caller_username || "Caller";
        if (!callerCounts[callerName]) callerCounts[callerName] = { name: callerName, total: 0, issues: 0 };
        callerCounts[callerName].total += 1;
        if (c.has_problem) callerCounts[callerName].issues += 1;

        if (c.village_id != null || c.village_name) {
          villageSet.add(c.village_id != null ? `id:${c.village_id}` : `name:${c.village_name}`);
        }
      }

      const outcomeData = [
        { name: "Clear / No Issue", value: clear, color: "#10b981" },
        { name: "Issue Reported", value: issues, color: "#ef4444" },
      ];

      const catPalette = ["#2563eb", "#f59e0b", "#8b5cf6", "#ec4899", "#06b6d4", "#10b981", "#64748b", "#6366f1"];
      const categoryData = Object.entries(catCounts)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 6)
        .map(([name, value], i) => ({
          name,
          value,
          color: catPalette[i % catPalette.length],
        }));

      const topAcs = Object.values(acCounts)
        .sort((a, b) => b.total - a.total)
        .slice(0, 7)
        .map((a) => ({
          ...a,
          color: "#2563eb",
        }));

      const topCallers = Object.values(callerCounts)
        .sort((a, b) => b.total - a.total)
        .slice(0, 7)
        .map((c) => ({
          ...c,
          color: "#7c3aed",
        }));

      return {
        total,
        issues,
        clear,
        issuePct: total > 0 ? Math.round((issues / total) * 1000) / 10 : 0,
        clearPct: total > 0 ? Math.round((clear / total) * 1000) / 10 : 0,
        outcomeData,
        categoryData,
        topAcs,
        topCallers,
        distinctAcs: acSet.size,
        distinctVillages: villageSet.size,
        distinctCallers: Object.keys(callerCounts).length,
      };
    }, [callsList]);

  const adminCallsTotalPages = Math.max(1, Math.ceil(callsList.length / ADMIN_CALLS_PAGE_SIZE));
  const safeAdminCallsPage = Math.min(adminCallsPage, adminCallsTotalPages);
  const paginatedAdminCalls = useMemo(
    () =>
      callsList.slice(
        (safeAdminCallsPage - 1) * ADMIN_CALLS_PAGE_SIZE,
        safeAdminCallsPage * ADMIN_CALLS_PAGE_SIZE
      ),
    [callsList, safeAdminCallsPage]
  );

  const dailyActivityList = useMemo(() => adminActivity.daily_activity || [], [adminActivity]);
  const adminDailyTotalPages = Math.max(1, Math.ceil(dailyActivityList.length / ADMIN_DAILY_PAGE_SIZE));
  const safeAdminDailyPage = Math.min(adminDailyPage, adminDailyTotalPages);
  const paginatedDailyActivity = useMemo(
    () =>
      dailyActivityList.slice(
        (safeAdminDailyPage - 1) * ADMIN_DAILY_PAGE_SIZE,
        safeAdminDailyPage * ADMIN_DAILY_PAGE_SIZE
      ),
    [dailyActivityList, safeAdminDailyPage]
  );

  const callerContactsTotalPages = Math.max(1, Math.ceil(filteredContacts.length / CALLER_CONTACTS_PAGE_SIZE));
  const safeCallerContactsPage = Math.min(callerContactsPage, callerContactsTotalPages);
  const paginatedCallerContacts = useMemo(
    () =>
      filteredContacts.slice(
        (safeCallerContactsPage - 1) * CALLER_CONTACTS_PAGE_SIZE,
        safeCallerContactsPage * CALLER_CONTACTS_PAGE_SIZE
      ),
    [filteredContacts, safeCallerContactsPage]
  );

  if (!token) return null;

  if (currentView === "admin" && role !== "admin") {
    return (
      <main className="caller-app">
        <header className="caller-header">
          <Link to={ROUTES.caller} className="caller-logo">
            <span className="caller-logo-mark">EI</span>
            <span>Electoral Intelligence<small>FIELD CALLING</small></span>
          </Link>
          <div className="caller-header-right">
            <PortalSwitcher compact />
            <button type="button" onClick={signOut}><ActionIcon name="logout" /> Sign out</button>
          </div>
        </header>
        <section className="caller-main">
          <div className="caller-area-card" style={{ maxWidth: "560px", margin: "40px auto", textAlign: "center" }}>
            <div className="caller-kicker">ACCESS RESTRICTED</div>
            <h1 style={{ fontSize: "24px", margin: "10px 0 8px", color: "#18334b" }}>Administrator access required</h1>
            <p style={{ color: "#52697b", fontSize: "13px", marginBottom: "20px" }}>
              Your current session does not have administrator permissions for the Caller Admin Console.
            </p>
            <div style={{ display: "flex", gap: "10px", justifyContent: "center", flexWrap: "wrap" }}>
              <button type="button" className="caller-primary" onClick={() => navigateTo(ROUTES.caller)}>
                Return to Caller Workspace <span>→</span>
              </button>
              <button type="button" className="caller-cancel" onClick={signOut}>
                Sign out
              </button>
            </div>
          </div>
        </section>
      </main>
    );
  }

  if (currentView === "admin") {


    const selectedCallerObj = callerFilter
      ? adminActivity.callers?.find((c) => String(c.pid) === String(callerFilter))
      : null;
    const selectedDistrictObj = adminDistrictFilter
      ? districts.find((d) => String(d.district_code) === String(adminDistrictFilter))
      : null;
    const selectedAcObj = adminAcFilter
      ? adminAssemblies.find((a) => String(a.ac_no) === String(adminAcFilter))
      : null;

    const toggleSelectAc = (acVal) => {
      const num = Number(acVal);
      if (!num) return;
      setSelectedAdminAcs((prev) =>
        prev.includes(num) ? prev.filter((id) => id !== num) : [...prev, num]
      );
    };

    const hasActiveFilters = Boolean(
      callerFilter ||
      adminDistrictFilter ||
      adminAcFilter ||
      selectedAdminAcs.length > 0 ||
      adminProblemFilter !== "all" ||
      Boolean(adminResponseFilter) ||
      adminSearchQuery.trim() ||
      dateFrom !== localDate(-13) ||
      dateTo !== localDate(0)
    );

    const handleDownloadReport = (specificCaller = null) => {
      const callsToExport = specificCaller
        ? callsList.filter((c) => String(c.caller_pid) === String(specificCaller.caller_pid))
        : callsList;

      if (!callsToExport.length) {
        setAdminNotice("No calls found to export with the current filters.");
        setTimeout(() => setAdminNotice(""), 4000);
        return;
      }

      const filenameParts = ["call_report"];
      if (specificCaller) {
        filenameParts.push(specificCaller.username.replace(/[^a-zA-Z0-9]/g, "_"));
      } else if (selectedCallerObj) {
        filenameParts.push(selectedCallerObj.username.replace(/[^a-zA-Z0-9]/g, "_"));
      }
      if (selectedDistrictObj) {
        filenameParts.push(selectedDistrictObj.name.replace(/[^a-zA-Z0-9]/g, "_"));
      }
      if (selectedAdminAcs.length > 0) {
        filenameParts.push(`ACs_${selectedAdminAcs.join("-")}`);
      } else if (selectedAcObj) {
        filenameParts.push(`AC${selectedAcObj.ac_no}_${selectedAcObj.name.replace(/[^a-zA-Z0-9]/g, "_")}`);
      }
      if (dateFrom && dateTo) {
        filenameParts.push(`${dateFrom}_to_${dateTo}`);
      } else if (dateFrom) {
        filenameParts.push(`from_${dateFrom}`);
      } else if (dateTo) {
        filenameParts.push(`to_${dateTo}`);
      } else {
        filenameParts.push("all_time");
      }
      const filename = `${filenameParts.join("_")}.csv`;

      downloadCallsCSV(callsToExport, filename);
      setAdminNotice(`Downloaded report: ${callsToExport.length} calls saved as "${filename}".`);
      setTimeout(() => setAdminNotice(""), 5000);
    };



    const handleExportPdfFile = async () => {
      if (!reportPrintRef.current) return;
      setPdfGenerating(true);
      try {
        const html2pdf = (await import("html2pdf.js")).default;
        const filenameScope = selectedAdminAcs.length
          ? `ACs_${selectedAdminAcs.join("-")}`
          : selectedAcObj
          ? `AC${selectedAcObj.ac_no}`
          : selectedDistrictObj
          ? selectedDistrictObj.name.replace(/\s+/g, "_")
          : "Full";

        const opt = {
          margin: [8, 8, 8, 8],
          filename: `EI_Executive_Report_${filenameScope}_${new Date().toISOString().slice(0, 10)}.pdf`,
          image: { type: "jpeg", quality: 0.98 },
          html2canvas: { scale: 2, useCORS: true, logging: false },
          jsPDF: { unit: "mm", format: "a4", orientation: "portrait" },
          pagebreak: { mode: ["avoid-all", "css", "legacy"] },
        };
        await html2pdf().set(opt).from(reportPrintRef.current).save();
        setAdminNotice("Executive PDF report generated and downloaded successfully.");
        setTimeout(() => setAdminNotice(""), 5000);
      } catch (err) {
        console.error("PDF export error:", err);
        setAdminNotice("Opening system print dialog as fallback...");
        window.print();
      } finally {
        setPdfGenerating(false);
      }
    };

    const handleCreateUser = async (e) => {
      e.preventDefault();
      setCreateUserLoading(true);
      setCreateUserError("");
      try {
        const res = await request("/api/caller/admin/users", token, {
          method: "POST",
          body: JSON.stringify(newUserData),
        });
        setAdminNotice(`Created new user ID: "${res.username}" (${res.role})`);
        setShowCreateUserModal(false);
        setNewUserData({ username: "", password: "", role: "caller" });
        loadAdminActivity(false);
        setTimeout(() => setAdminNotice(""), 6000);
      } catch (err) {
        setCreateUserError(err.message);
      } finally {
        setCreateUserLoading(false);
      }
    };

    const handleDialerReportUpload = async (event) => {
      const file = event.target.files?.[0];
      event.target.value = "";
      if (!file) return;
      setDialerVerificationLoading(true);
      setDialerVerificationError("");
      setDialerVerification(null);
      setDialerExceptionFilters({ type: "all", response: "all", dialerStatus: "all", search: "" });
      try {
        const result = await request(`/api/caller/admin/verify-dialer-report?filename=${encodeURIComponent(file.name)}`, token, {
          method: "POST",
          body: file,
          headers: { "Content-Type": "text/csv" },
        });
        setDialerVerification(result);
      } catch (error) {
        setDialerVerificationError(error.message);
      } finally {
        setDialerVerificationLoading(false);
      }
    };

    const resetAdminFilters = () => {
      setDateFrom(localDate(-13));
      setDateTo(localDate(0));
      setCallerFilter("");
      setAdminDistrictFilter("");
      setAdminAcFilter("");
      setSelectedAdminAcs([]);
      setAdminProblemFilter("all");
      setAdminResponseFilter("");
      setAdminSearchQuery("");
    };

    const isToday = dateFrom === localDate(0) && dateTo === localDate(0);
    const isYesterday = dateFrom === localDate(-1) && dateTo === localDate(-1);
    const isLast7 = dateFrom === localDate(-6) && dateTo === localDate(0);
    const isLast30 = dateFrom === localDate(-29) && dateTo === localDate(0);
    const isAllTime = dateFrom === "" && dateTo === "";

    return (
      <main className="caller-app admin-app">
        <header className="caller-header">
          <a href={ROUTES.callerAdmin} onClick={(event) => { event.preventDefault(); navigateTo(ROUTES.callerAdmin); }} className="caller-logo">
            <span className="caller-logo-mark">EI</span>
            <span>Electoral Intelligence<small>ADMIN CONSOLE</small></span>
          </a>
          <div className="caller-header-right">
            {callerPortalRoles.includes("caller") && (
              <a
                href={ROUTES.caller}
                onClick={(event) => { event.preventDefault(); navigateTo(ROUTES.caller); }}
                className="admin-action-btn-secondary portal-switch-link"
                title="Open Caller Workspace as caller"
                style={{ background: "#f0fdf4", color: "#166534", borderColor: "#bbf7d0", fontWeight: 650 }}
              >
                <ActionIcon name="phone" /> Open Caller Workspace
              </a>
            )}
            <button
              onClick={() => { setShowCreateUserModal(true); setCreateUserError(""); }}
              className="admin-action-btn-primary"
              title="Create a new caller or admin ID"
              style={{ background: "#2563eb", borderColor: "#2563eb" }}
            >
              <ActionIcon name="plus" /> Add New User
            </button>
            <button
              onClick={() => dialerReportInputRef.current?.click()}
              className="admin-action-btn-primary"
              title="Compare missed and call-back outcomes with a caller-software CSV"
              disabled={dialerVerificationLoading}
              style={{ background: "#0f766e", borderColor: "#0f766e" }}
            >
              <ActionIcon name="check" /> {dialerVerificationLoading ? "Checking report…" : "Verify Caller CSV"}
            </button>
            <input
              ref={dialerReportInputRef}
              type="file"
              accept=".csv,text/csv"
              onChange={handleDialerReportUpload}
              style={{ display: "none" }}
            />
            <button
              onClick={() => handleDownloadReport()}
              className="admin-action-btn-primary"
              title="Download filtered calls report as CSV"
              disabled={adminLoading || callsList.length === 0}
            >
              <ActionIcon name="download" /> Download CSV ({callsList.length})
            </button>
            <button
              onClick={() => setShowPdfReportModal(true)}
              className="admin-action-btn-primary"
              title="Generate Executive PDF Report with Pie Charts & Bar Graphs"
              disabled={adminLoading || callsList.length === 0}
              style={{ background: "#047857", borderColor: "#047857" }}
            >
              <ActionIcon name="file" /> Export PDF Report
            </button>
            <button
              onClick={() => loadAdminActivity(true)}
              className="admin-action-btn-secondary"
              title="Refresh database records"
            >
              <ActionIcon name="refresh" /> Refresh
            </button>
            <button onClick={() => openAuditTrail()} className="caller-action-btn">
              <ActionIcon name="clipboard" /> Audit Trail
            </button>
            <PortalSwitcher compact />
            <span className="admin-role-pill">ADMIN</span>
            <button onClick={signOut}><ActionIcon name="logout" /> Sign out</button>
          </div>
        </header>

        <section className="caller-main admin-main">
          <div className="caller-page-title">
            <div>
              <div className="caller-kicker">CALL MANAGEMENT <span>•</span> FIELD INTELLIGENCE <span>•</span> ADMINISTRATION</div>
              <h1>Caller Activity & Reports</h1>
              <p>Monitor live calls made by callers, inspect field issues, and export custom reports filtered by geography and dates.</p>
            </div>
            <div className="caller-time">
              <span className="caller-live-dot" /> LIVE DATABASE <span>•</span> 30s Auto-refresh
            </div>
          </div>

          {adminNotice && (
            <div className="admin-toast-banner" role="status">
              <span>✓ {adminNotice}</span>
              <button className="admin-toast-close" onClick={() => setAdminNotice("")}>×</button>
            </div>
          )}

          {dialerVerificationError && (
            <div className="caller-error dialer-verification-error" role="alert">{dialerVerificationError}</div>
          )}
          {dialerVerification && (
            <section className="dialer-verification-card" aria-live="polite">
              <div className="dialer-verification-heading">
                <div>
                  <span className="caller-kicker">DAILY CALL CHECK</span>
                  <h2>Accountability exceptions</h2>
                  <p>{dialerVerification.filename} · {dialerVerification.report_rows.toLocaleString()} outgoing rows · {dialerVerification.report_start_date} to {dialerVerification.report_end_date} · compared by phone and nearest time within {dialerVerification.matching_window_minutes} minutes</p>
                  <p>Expected: NOT RECEIVE ↔ Not Connected; CALL BACK ↔ Answered. Only outcome conflicts and calls with no matching dialer attempt are listed. Consistent calls are excluded; no database records are changed.</p>
                </div>
                <div className="dialer-verification-actions">
                  <button
                    type="button"
                    className="admin-action-btn-primary"
                    disabled={filteredDialerExceptions.length === 0}
                    onClick={() => downloadVerificationExceptionsCSV(filteredDialerExceptions, `caller-accountability-exceptions-${dialerVerification.report_start_date}-to-${dialerVerification.report_end_date}.csv`)}
                  >
                    <ActionIcon name="download" /> Download filtered CSV ({filteredDialerExceptions.length})
                  </button>
                  <button type="button" className="caller-action-btn" onClick={() => setDialerVerification(null)}>Close</button>
                </div>
              </div>
              <div className="dialer-verification-metrics">
                <div><strong>{dialerVerification.eligible_database_calls.toLocaleString()}</strong><span>Eligible database calls</span></div>
                <div className={dialerVerification.counts.conflict ? "is-alert" : "is-good"}><strong>{dialerVerification.counts.conflict.toLocaleString()}</strong><span>Outcome conflicts</span></div>
                <div className={dialerVerification.counts.missing ? "is-alert" : "is-good"}><strong>{dialerVerification.counts.missing.toLocaleString()}</strong><span>No dialer match</span></div>
                <div><strong>{dialerVerification.counts.consistent.toLocaleString()}</strong><span>Consistent, excluded</span></div>
                <div><strong>{dialerVerification.counts.matched.toLocaleString()}</strong><span>Matched to CSV</span></div>
              </div>
              {dialerVerification.rejected_rows > 0 && <p className="dialer-verification-note">{dialerVerification.rejected_rows} outgoing rows were skipped because the phone or date was invalid.</p>}
              {dialerVerification.checks.length > 0 && (
                <div className="dialer-verification-filters">
                  <label>
                    Search
                    <input
                      type="search"
                      value={dialerExceptionFilters.search}
                      onChange={(event) => setDialerExceptionFilters((current) => ({ ...current, search: event.target.value }))}
                      placeholder="Sampark Sutra, phone, caller, or conflict…"
                    />
                  </label>
                  <label>
                    Exception type
                    <select value={dialerExceptionFilters.type} onChange={(event) => setDialerExceptionFilters((current) => ({ ...current, type: event.target.value }))}>
                      <option value="all">All exceptions</option>
                      <option value="status_conflict">Outcome conflicts</option>
                      <option value="no_dialer_match">No dialer match</option>
                    </select>
                  </label>
                  <label>
                    Database remark
                    <select value={dialerExceptionFilters.response} onChange={(event) => setDialerExceptionFilters((current) => ({ ...current, response: event.target.value }))}>
                      <option value="all">All remarks</option>
                      <option value="NOT RECEIVE">NOT RECEIVE</option>
                      <option value="CALL BACK">CALL BACK</option>
                    </select>
                  </label>
                  <label>
                    Caller software status
                    <select value={dialerExceptionFilters.dialerStatus} onChange={(event) => setDialerExceptionFilters((current) => ({ ...current, dialerStatus: event.target.value }))}>
                      <option value="all">All statuses</option>
                      <option value="answered">Answered</option>
                      <option value="not_connected">Not Connected</option>
                      <option value="other">Other status</option>
                      <option value="no_match">No dialer attempt</option>
                    </select>
                  </label>
                  <button type="button" className="dialer-filter-reset" onClick={() => setDialerExceptionFilters({ type: "all", response: "all", dialerStatus: "all", search: "" })}>Reset filters</button>
                  <span className="dialer-filter-count">Showing {filteredDialerExceptions.length.toLocaleString()} of {dialerVerification.checks.length.toLocaleString()} exceptions</span>
                </div>
              )}
              {dialerVerification.checks.length > 0 ? (
                <div className="dialer-verification-table-wrap">
                  <table className="dialer-verification-table">
                    <thead><tr><th>Exception</th><th>Database call / Sampark Sutra</th><th>Phone</th><th>Caller</th><th>Database remark / time</th><th>Caller software / time</th><th>CSV row</th></tr></thead>
                    <tbody>{filteredDialerExceptions.slice(0, 100).map((item) => (
                      <tr key={item.call_id} className="row-alert">
                        <td><strong className={item.result === "status_conflict" ? "dialer-conflict-label" : "dialer-missing-label"}>{item.result === "status_conflict" ? "Outcome conflict" : "No dialer match"}<small className="dialer-conflict-reason">{item.conflict_reason}</small></strong></td>
                        <td>#{item.call_id} · {item.sid ? <button type="button" className="dialer-contact-link" onClick={() => openSamparkSutraDetails(item.sid)}>{item.contact_name}</button> : item.contact_name}</td><td>{item.phone || "—"}</td><td>{item.caller}</td>
                        <td>{item.response_status}<br /><small>{item.database_time}</small></td>
                        <td>{item.csv_status || "—"}<br /><small>{item.csv_time || "—"}</small></td><td>{item.csv_line ?? "—"}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                  {filteredDialerExceptions.length > 100 && <p className="dialer-verification-note">Showing first 100 of {filteredDialerExceptions.length.toLocaleString()} filtered exceptions. Download the filtered CSV for the complete selection.</p>}
                  {filteredDialerExceptions.length === 0 && <p className="dialer-verification-note">No exceptions match these filters.</p>}
                </div>
              ) : <p className="dialer-verification-note">{dialerVerification.eligible_database_calls ? "No accountability exceptions found. All eligible calls matched the caller report with consistent outcomes." : "No eligible database calls were found for the report dates and phone numbers."}</p>}
            </section>
          )}

          {adminError && <div className="caller-error" role="alert">{adminError}</div>}

          {/* Dynamic Filter Card */}
          <section className="admin-filter-container">
            <div className="admin-presets-row">
              <span className="admin-presets-label">Date Presets:</span>
              <button
                type="button"
                className={`admin-preset-btn ${isToday ? "active" : ""}`}
                onClick={() => { setDateFrom(localDate(0)); setDateTo(localDate(0)); }}
              >
                Today
              </button>
              <button
                type="button"
                className={`admin-preset-btn ${isYesterday ? "active" : ""}`}
                onClick={() => { setDateFrom(localDate(-1)); setDateTo(localDate(-1)); }}
              >
                Yesterday
              </button>
              <button
                type="button"
                className={`admin-preset-btn ${isLast7 ? "active" : ""}`}
                onClick={() => { setDateFrom(localDate(-6)); setDateTo(localDate(0)); }}
              >
                Last 7 Days
              </button>
              <button
                type="button"
                className={`admin-preset-btn ${isLast30 ? "active" : ""}`}
                onClick={() => { setDateFrom(localDate(-29)); setDateTo(localDate(0)); }}
              >
                Last 30 Days
              </button>
              <button
                type="button"
                className={`admin-preset-btn ${isAllTime ? "active" : ""}`}
                onClick={() => { setDateFrom(""); setDateTo(""); }}
              >
                All Time
              </button>
            </div>

            <div className="admin-filter-grid">
              <label>
                From date
                <input
                  type="date"
                  value={dateFrom}
                  max={dateTo || undefined}
                  onChange={(event) => setDateFrom(event.target.value)}
                />
              </label>

              <label>
                To date
                <input
                  type="date"
                  value={dateTo}
                  min={dateFrom || undefined}
                  onChange={(event) => setDateTo(event.target.value)}
                />
              </label>

              <label>
                Caller
                <select
                  value={callerFilter}
                  onChange={(event) => setCallerFilter(event.target.value)}
                >
                  <option value="">All callers ({adminActivity.callers?.length || 0})</option>
                  {(adminActivity.callers || []).map((caller) => {
                    const stat = (adminActivity.caller_stats || []).find((s) => s.caller_pid === caller.pid);
                    const countTxt = stat ? ` (${stat.total_calls} calls)` : "";
                    return (
                      <option key={caller.pid} value={caller.pid}>
                        {caller.username}{countTxt}
                      </option>
                    );
                  })}
                </select>
              </label>

              <label>
                District
                <select
                  value={adminDistrictFilter}
                  onChange={(event) => {
                    setAdminDistrictFilter(event.target.value);
                    setAdminAcFilter("");
                  }}
                >
                  <option value="">All districts ({districts.length})</option>
                  {districts.map((d) => (
                    <option key={d.district_code} value={d.district_code}>
                      {d.name}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                Call outcome
                <select
                  value={adminProblemFilter}
                  onChange={(event) => setAdminProblemFilter(event.target.value)}
                >
                  <option value="all">All outcomes</option>
                  <option value="issues">⚠️ Issues reported only</option>
                  <option value="clear">✓ No issue / clear only</option>
                </select>
              </label>

              <label>
                Response category
                <select
                  value={adminResponseFilter}
                  onChange={(event) => setAdminResponseFilter(event.target.value)}
                >
                  <option value="">All responses</option>
                  {CALL_RESPONSE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.value}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {/* Dedicated Fast AC Search & Multi-Select Picker */}
            <div className="admin-ac-picker-section" ref={acPickerRef}>
              <div className="admin-ac-picker-top">
                <div className="admin-ac-picker-input-wrap">
                  <span className="admin-ac-picker-icon">🔍</span>
                  <input
                    type="text"
                    className="admin-ac-picker-input"
                    placeholder="Search ACs by name or number (e.g. '50', 'Chhaprauli', '57', 'Loni', 'Sardhana')..."
                    value={acPickerSearch}
                    onFocus={() => setAcPickerOpen(true)}
                    onChange={(e) => {
                      setAcPickerSearch(e.target.value);
                      setAcPickerOpen(true);
                    }}
                  />
                  {acPickerSearch && (
                    <button
                      type="button"
                      className="admin-search-clear"
                      onClick={() => setAcPickerSearch("")}
                      title="Clear AC search"
                    >
                      ×
                    </button>
                  )}
                  <button
                    type="button"
                    className="admin-ac-browse-toggle"
                    onClick={() => setAcPickerOpen((prev) => !prev)}
                  >
                    {acPickerOpen
                      ? "▲ Hide AC List"
                      : `▼ Pick ACs (${selectedAdminAcs.length ? `${selectedAdminAcs.length} selected` : `all ${adminAssemblies.length}`})`}
                  </button>
                </div>

                {selectedAdminAcs.length > 0 && (
                  <button
                    type="button"
                    className="admin-ac-clear-btn"
                    onClick={() => setSelectedAdminAcs([])}
                  >
                    Clear ACs ({selectedAdminAcs.length}) ✕
                  </button>
                )}
              </div>

              {/* Quick Select Key AC Chips */}
              <div className="admin-ac-quick-chips">
                <span className="admin-ac-quick-label">⚡ Quick Add ACs:</span>
                {[50, 51, 52, 53, 57, 43, 44, 10, 11].map((acNo) => {
                  const a = adminAssemblies.find((x) => x.ac_no === acNo);
                  if (!a) return null;
                  const isSelected = selectedAdminAcs.includes(acNo);
                  return (
                    <button
                      key={acNo}
                      type="button"
                      className={`admin-ac-quick-chip ${isSelected ? "active" : ""}`}
                      onClick={() => toggleSelectAc(acNo)}
                      title={`${isSelected ? "Remove" : "Add"} AC ${acNo} (${a.name})`}
                    >
                      {isSelected ? "✓ " : "+ "}
                      <span className="quick-chip-dist">{a.district_name}</span> AC {acNo} {a.name}
                    </button>
                  );
                })}
              </div>

              {/* Popover Dropdown when open */}
              {acPickerOpen && (
                <div className="admin-ac-popover">
                  <div className="admin-ac-popover-header">
                    <div className="admin-ac-popover-title">
                      <strong>Select Assemblies (ACs) to View Call Records</strong>
                      <small>Click any AC to toggle. Multiple ACs can be selected across any district.</small>
                    </div>
                    <button
                      type="button"
                      className="admin-ac-done-btn"
                      onClick={() => setAcPickerOpen(false)}
                    >
                      Done ✓
                    </button>
                  </div>

                  {/* District pills in popover */}
                  {!adminDistrictFilter && uniqueDistricts.length > 0 && (
                    <div className="admin-ac-district-tabs">
                      <button
                        type="button"
                        className={`admin-ac-dtab ${acPickerDistrict === "all" ? "active" : ""}`}
                        onClick={() => setAcPickerDistrict("all")}
                      >
                        All Districts ({adminAssemblies.length})
                      </button>
                      {uniqueDistricts.map((dName) => {
                        const countInD = adminAssemblies.filter((a) => a.district_name === dName).length;
                        return (
                          <button
                            key={dName}
                            type="button"
                            className={`admin-ac-dtab ${acPickerDistrict === dName ? "active" : ""}`}
                            onClick={() => setAcPickerDistrict(dName)}
                          >
                            {dName} ({countInD})
                          </button>
                        );
                      })}
                    </div>
                  )}

                  {/* Scrollable AC items list */}
                  <div className="admin-ac-items-list">
                    {filteredPickerAssemblies.length === 0 ? (
                      <div className="admin-ac-empty">
                        No assemblies match "{acPickerSearch}". Try searching by AC number (e.g. 50) or name.
                      </div>
                    ) : (
                      filteredPickerAssemblies.map((a) => {
                        const isSelected = selectedAdminAcs.includes(a.ac_no);
                        return (
                          <div
                            key={a.ac_no}
                            className={`admin-ac-item-row ${isSelected ? "selected" : ""}`}
                            onClick={() => toggleSelectAc(a.ac_no)}
                          >
                            <input
                              type="checkbox"
                              checked={isSelected}
                              readOnly
                              className="admin-ac-checkbox"
                            />
                            <span className="admin-ac-item-badge">AC {a.ac_no}</span>
                            <span className="admin-ac-item-name">{a.name}</span>
                            {a.district_name && (
                              <span className="admin-ac-item-dist">{a.district_name}</span>
                            )}
                          </div>
                        );
                      })
                    )}
                  </div>

                  <div className="admin-ac-popover-footer">
                    <span>
                      {selectedAdminAcs.length === 0
                        ? "No ACs filtered (showing all calls)"
                        : `Filtering calls for ${selectedAdminAcs.length} AC${selectedAdminAcs.length > 1 ? "s" : ""}`}
                    </span>
                    <button
                      type="button"
                      className="admin-action-btn-primary"
                      onClick={() => setAcPickerOpen(false)}
                      style={{ height: "30px", padding: "0 16px" }}
                    >
                      Done ({selectedAdminAcs.length} selected)
                    </button>
                  </div>
                </div>
              )}

              {/* Active Selected AC Pills */}
              {selectedAdminAcs.length > 0 && (
                <div className="admin-ac-selected-pills">
                  <span className="admin-ac-pills-label">Filtering calls for:</span>
                  {selectedAdminAcs.map((acNo) => {
                    const acObj = adminAssemblies.find((a) => a.ac_no === acNo);
                    return (
                      <span key={acNo} className="admin-ac-pill">
                        {acObj?.district_name && (
                          <span className="admin-ac-pill-district">{acObj.district_name}</span>
                        )}
                        <span className="admin-ac-pill-name">AC {acNo} {acObj?.name || ""}</span>
                        <button
                          type="button"
                          className="admin-ac-pill-remove"
                          onClick={() => toggleSelectAc(acNo)}
                          title={`Remove AC ${acNo}`}
                        >
                          ×
                        </button>
                      </span>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="admin-search-row">
              <div className="admin-search-box">
                <span className="admin-search-icon">🔍</span>
                <input
                  type="text"
                  className="admin-search-input"
                  placeholder="Search caller, contact name, phone number, village, issue keyword, or feedback notes…"
                  value={adminSearchQuery}
                  onChange={(e) => setAdminSearchQuery(e.target.value)}
                />
                {adminSearchQuery && (
                  <button
                    type="button"
                    className="admin-search-clear"
                    onClick={() => setAdminSearchQuery("")}
                    title="Clear search"
                  >
                    ×
                  </button>
                )}
              </div>
            </div>

            {hasActiveFilters && (
              <div className="admin-filter-chips">
                <span className="admin-presets-label">Active filters:</span>
                {selectedCallerObj && (
                  <span className="admin-chip">
                    Caller: <b>{selectedCallerObj.username}</b>
                    <button type="button" className="admin-chip-remove" onClick={() => setCallerFilter("")}>×</button>
                  </span>
                )}
                {selectedDistrictObj && (
                  <span className="admin-chip">
                    District: <b>{selectedDistrictObj.name}</b>
                    <button type="button" className="admin-chip-remove" onClick={() => { setAdminDistrictFilter(""); setAdminAcFilter(""); }}>×</button>
                  </span>
                )}
                {selectedAdminAcs.length > 0 && (
                  <span className="admin-chip">
                    Comparing ACs: <b>{selectedAdminAcs.map((num) => {
                      const a = adminAssemblies.find((x) => x.ac_no === num);
                      return a ? `${a.name} (${num})` : `AC ${num}`;
                    }).join(", ")}</b>
                    <button type="button" className="admin-chip-remove" onClick={() => setSelectedAdminAcs([])}>×</button>
                  </span>
                )}
                {selectedAcObj && selectedAdminAcs.length === 0 && (
                  <span className="admin-chip">
                    AC: <b>{selectedAcObj.name}</b>
                    <button type="button" className="admin-chip-remove" onClick={() => setAdminAcFilter("")}>×</button>
                  </span>
                )}
                {adminProblemFilter !== "all" && (
                  <span className="admin-chip">
                    Status: <b>{adminProblemFilter === "issues" ? "Issues Only" : "Clear Only"}</b>
                    <button type="button" className="admin-chip-remove" onClick={() => setAdminProblemFilter("all")}>×</button>
                  </span>
                )}
                {adminResponseFilter && (
                  <span className="admin-chip">
                    Response: <b>{adminResponseFilter}</b>
                    <button type="button" className="admin-chip-remove" onClick={() => setAdminResponseFilter("")}>×</button>
                  </span>
                )}
                {adminSearchQuery.trim() && (
                  <span className="admin-chip">
                    Search: <b>"{adminSearchQuery.trim()}"</b>
                    <button type="button" className="admin-chip-remove" onClick={() => setAdminSearchQuery("")}>×</button>
                  </span>
                )}
                {(dateFrom || dateTo) && (
                  <span className="admin-chip">
                    Date: <b>{[dateFrom, dateTo].filter(Boolean).join(" to ")}</b>
                  </span>
                )}
                <button
                  type="button"
                  className="admin-reset-all-btn"
                  onClick={resetAdminFilters}
                >
                  Reset all filters ✕
                </button>
              </div>
            )}
          </section>

          {/* Dynamic KPI Metrics */}
          <section className="admin-metrics">
            <article className="metric-calls">
              <span>CALLS LOGGED</span>
              <strong>{adminActivity.summary?.calls_logged || 0}</strong>
              <div className="admin-metric-sub">Across filtered range</div>
            </article>

            <article className="metric-issues">
              <span>ISSUES IDENTIFIED</span>
              <strong>{adminActivity.summary?.issues_reported || 0}</strong>
              <div className="admin-metric-sub">
                <span className="admin-rate-badge issue-rate">
                  {adminActivity.summary?.issue_rate_pct || 0}% rate
                </span>
              </div>
            </article>

            <article className="metric-clear">
              <span>NO ISSUE / CLEAR</span>
              <strong>
                {adminActivity.summary?.clear_calls ??
                  Math.max(0, (adminActivity.summary?.calls_logged || 0) - (adminActivity.summary?.issues_reported || 0))}
              </strong>
              <div className="admin-metric-sub">
                <span className="admin-rate-badge clear-rate">
                  {adminActivity.summary?.calls_logged
                    ? Math.round(
                        ((adminActivity.summary?.calls_logged - (adminActivity.summary?.issues_reported || 0)) /
                          adminActivity.summary?.calls_logged) *
                          100
                      )
                    : 0}% clean
                </span>
              </div>
            </article>

            <article className="metric-callers">
              <span>ACTIVE CALLERS</span>
              <strong>{adminActivity.summary?.active_callers || 0}</strong>
              <div className="admin-metric-sub">
                of {adminActivity.summary?.total_callers || adminActivity.callers?.length || 0} registered
              </div>
            </article>

            <article className="metric-geography">
              <span>DISTRICTS COVERED</span>
              <strong>{adminActivity.summary?.districts_covered || 0}</strong>
              <div className="admin-metric-sub">Unique districts</div>
            </article>

            <article className="metric-geography">
              <span>CONSTITUENCIES (ACS)</span>
              <strong>{adminActivity.summary?.assemblies_covered || 0}</strong>
              <div className="admin-metric-sub">Unique ACs reached</div>
            </article>

            <article className="metric-geography">
              <span>VILLAGES REACHED</span>
              <strong>{adminActivity.summary?.villages_covered || 0}</strong>
              <div className="admin-metric-sub">Local village areas</div>
            </article>
          </section>

          {/* Cross-District Assembly Comparison Section */}
          {selectedAdminAcs.length > 0 && (adminActivity.assembly_comparison || []).length > 0 && (
            <section className="admin-ac-comparison-section">
              <div className="admin-comparison-header">
                <div>
                  <div className="caller-kicker">CROSS-DISTRICT BENCHMARKING</div>
                  <h2 style={{ margin: "4px 0", fontSize: "1.2rem", fontWeight: 700, color: "#0f172a" }}>
                    Assembly Constituency Comparative Analysis
                  </h2>
                  <p style={{ margin: 0, fontSize: "0.85rem", color: "#64748b" }}>
                    Side-by-side call intelligence and issue benchmarking across {adminActivity.assembly_comparison.length} selected constituencies.
                  </p>
                </div>
                <button
                  type="button"
                  className="admin-clear-filter-btn"
                  onClick={() => setSelectedAdminAcs([])}
                >
                  Clear Comparison ✕
                </button>
              </div>

              <div className="admin-ac-comparison-grid">
                {adminActivity.assembly_comparison.map((ac) => (
                  <div key={ac.ac_no} className="admin-ac-compare-card">
                    <div className="admin-ac-card-header">
                      <div>
                        <span className="admin-ac-district-badge">{ac.district_name || "District"}</span>
                        <h3 className="admin-ac-title">AC {ac.ac_no} - {ac.name}</h3>
                      </div>
                      <button
                        type="button"
                        className="admin-ac-remove-btn"
                        onClick={() => toggleSelectAc(ac.ac_no)}
                        title="Remove AC from comparison"
                      >
                        ×
                      </button>
                    </div>

                    <div className="admin-ac-stat-row">
                      <div className="admin-ac-stat-item">
                        <span className="stat-label">Calls Logged</span>
                        <strong className="stat-value">{ac.total_calls}</strong>
                      </div>
                      <div className="admin-ac-stat-item">
                        <span className="stat-label">Issues Flagged</span>
                        <strong className="stat-value text-amber">{ac.issues_reported}</strong>
                      </div>
                      <div className="admin-ac-stat-item">
                        <span className="stat-label">Clear Calls</span>
                        <strong className="stat-value text-green">{ac.clear_calls}</strong>
                      </div>
                      <div className="admin-ac-stat-item">
                        <span className="stat-label">Issue Rate</span>
                        <strong className="stat-value">{ac.issue_rate_pct}%</strong>
                      </div>
                    </div>

                    <div className="admin-ac-progress-bar">
                      <div
                        className="admin-ac-progress-fill"
                        style={{
                          width: `${Math.min(100, ac.issue_rate_pct)}%`,
                          background: ac.issue_rate_pct > 25 ? "#ef4444" : ac.issue_rate_pct > 10 ? "#f59e0b" : "#10b981",
                        }}
                      />
                    </div>

                    <div className="admin-ac-footer-info">
                      <span>🏘️ <b>{ac.villages_count}</b> villages covered</span>
                      <span>📞 <b>{ac.callers?.length || 0}</b> callers active</span>
                    </div>
                    {ac.callers?.length > 0 && (
                      <div className="admin-ac-callers-list">
                        Callers: {ac.callers.join(", ")}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Banner when viewing calls by a single caller */}
          {selectedCallerObj && (
            <div className="admin-filtered-caller-banner">
              <div>
                Currently showing all calls made by caller <strong>{selectedCallerObj.username}</strong> ({callsList.length} calls found).
              </div>
              <button
                type="button"
                className="admin-clear-filter-btn"
                onClick={() => setCallerFilter("")}
              >
                Show all callers ✕
              </button>
            </div>
          )}

          {/* Navigation Tabs */}
          <nav className="admin-tabs-nav" aria-label="Admin views">
            <button
              type="button"
              className={`admin-tab-btn ${adminActiveTab === "feed" ? "active" : ""}`}
              onClick={() => setAdminActiveTab("feed")}
            >
              <span>📞</span> All Calls Log
              <span className="admin-tab-count">{callsList.length}</span>
            </button>
            <button
              type="button"
              className={`admin-tab-btn ${adminActiveTab === "callers" ? "active" : ""}`}
              onClick={() => setAdminActiveTab("callers")}
            >
              <span>👥</span> Caller Directory & Performance
              <span className="admin-tab-count">
                {(adminActivity.caller_stats || []).length || adminActivity.callers?.length || 0}
              </span>
            </button>
            <button
              type="button"
              className={`admin-tab-btn ${adminActiveTab === "daily" ? "active" : ""}`}
              onClick={() => setAdminActiveTab("daily")}
            >
              <span>📅</span> Daily Work Log
              <span className="admin-tab-count">{(adminActivity.daily_activity || []).length}</span>
            </button>
            <button
              type="button"
              className={`admin-tab-btn ${adminActiveTab === "analytics" ? "active" : ""}`}
              onClick={() => setAdminActiveTab("analytics")}
            >
              <span>📊</span> Analytics & Insights
            </button>
          </nav>

          {/* Tab 1: All Calls Log Feed */}
          {adminActiveTab === "feed" && (
            <div className="admin-calls-view">
              <div className="admin-list-heading">
                <div>
                  <div className="caller-kicker">INDIVIDUAL CALL LEDGER</div>
                  <h2>Filtered Call Records</h2>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                  <span>{adminLoading ? "Refreshing…" : `${callsList.length} calls logged`}</span>
                  <button
                    type="button"
                    className="admin-action-btn-secondary"
                    onClick={() => handleDownloadReport()}
                    disabled={callsList.length === 0}
                  >
                    📥 Export CSV
                  </button>
                  <button
                    type="button"
                    className="admin-action-btn-primary"
                    onClick={() => setShowPdfReportModal(true)}
                    disabled={callsList.length === 0}
                    style={{ background: "#059669", borderColor: "#059669" }}
                  >
                    📄 Export PDF Report
                  </button>
                </div>
              </div>

              {selectedAdminAcs.length > 0 && (
                <div className="admin-active-ac-feed-banner">
                  <div className="admin-active-ac-feed-text">
                    <span className="admin-active-ac-icon">🎯</span>
                    <span>
                      Filtered to <b>{selectedAdminAcs.length} AC{selectedAdminAcs.length > 1 ? "s" : ""}:</b>{" "}
                      {selectedAdminAcs.map((acNo) => {
                        const a = adminAssemblies.find((x) => x.ac_no === acNo);
                        return a ? `${a.name} (AC ${acNo})` : `AC ${acNo}`;
                      }).join(", ")}
                    </span>
                    <span className="admin-active-ac-record-count">({callsList.length} calls found)</span>
                  </div>
                  <button
                    type="button"
                    className="admin-clear-filter-btn"
                    onClick={() => setSelectedAdminAcs([])}
                  >
                    Clear AC filter ✕
                  </button>
                </div>
              )}

              {callsList.length ? (
                <>
                  <section className="admin-calls-feed">
                    {paginatedAdminCalls.map((item) => (
                    <article
                      className="admin-feed-card"
                      key={item.report_id}
                      onClick={() => setAdminSelectedCall(item)}
                    >
                      <div className="admin-feed-card-header">
                        <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                          <span
                            className="admin-feed-caller-badge"
                            onClick={(e) => {
                              e.stopPropagation();
                              setCallerFilter(String(item.caller_pid));
                            }}
                            title={`Filter strictly to ${item.caller_username}`}
                          >
                            👤 {item.caller_username}
                          </span>
                          <span className="admin-feed-time">
                            🕒 {item.work_date} <b>·</b> {item.call_time}
                          </span>
                        </div>
                        <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                          {item.response_status && (
                            <span className={`response-badge tone-${getResponseBadgeMeta(item.response_status)?.tone || "slate"}`}>
                              {item.response_status}
                            </span>
                          )}
                          <span
                            className={`admin-outcome ${item.has_problem ? "outcome-issue" : "outcome-clear"}`}
                          >
                            {item.has_problem ? "⚠️ Issue Reported" : "✓ No Issue / Clear"}
                          </span>
                        </div>
                      </div>

                      <div className="admin-feed-meta-row">
                        <div className="admin-feed-contact-info">
                          <button
                            type="button"
                            className="admin-feed-contact-name admin-contact-profile-button"
                            onClick={(event) => { event.stopPropagation(); openSamparkSutraDetails(item.sid); }}
                            disabled={!item.sid}
                            title="View Sampark Sutra profile and call history"
                          >
                            {item.sampark_sutra_name || "Unknown Sampark Sutra"}
                          </button>
                          {item.sampark_sutra_phone && (
                            <a
                              href={`tel:${item.sampark_sutra_phone}`}
                              className="admin-feed-phone-link"
                              onClick={(e) => e.stopPropagation()}
                            >
                              📞 {item.sampark_sutra_phone}
                            </a>
                          )}
                        </div>
                        <div className="admin-feed-location">
                          📍 {[item.district_name, item.assembly_name, item.village_name].filter(Boolean).join(" › ")}
                        </div>
                      </div>

                      <div className={`admin-feed-body ${item.has_problem ? "has-issue" : ""}`}>
                        <p>{item.summary || "No specific problem reported (contact profile review)"}</p>
                        {item.feedback && (
                          <div className="admin-feed-feedback-note">
                            Follow-up / Feedback: {item.feedback}
                          </div>
                        )}
                      </div>

                      <div className="admin-feed-footer">
                        <span className="admin-feed-category-pill">
                          {item.category || "General"}
                        </span>
                        <button
                          type="button"
                          className="admin-inspect-link"
                          onClick={(e) => {
                            e.stopPropagation();
                            setAdminSelectedCall(item);
                          }}
                        >
                          Inspect Details ➔
                        </button>
                      </div>
                    </article>
                  ))}
                  </section>
                  <PaginationBar
                    page={safeAdminCallsPage}
                    totalPages={adminCallsTotalPages}
                    totalItems={callsList.length}
                    pageSize={ADMIN_CALLS_PAGE_SIZE}
                    itemLabel="calls"
                    onPageChange={setAdminCallsPage}
                  />
                </>
              ) : (
                <div className="admin-empty">
                  <span>⌕</span>
                  <strong>{adminLoading ? "Loading call records…" : "No calls match your active filter"}</strong>
                  <p>Try clearing filters or selecting a wider date range.</p>
                  {hasActiveFilters && (
                    <button
                      type="button"
                      className="admin-action-btn-secondary"
                      onClick={resetAdminFilters}
                      style={{ marginTop: "12px" }}
                    >
                      Reset All Filters
                    </button>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Tab 2: Caller Directory & Performance */}
          {adminActiveTab === "callers" && (
            <div className="admin-callers-view">
              <div className="admin-list-heading">
                <div>
                  <div className="caller-kicker">CALLER DIRECTORY & LEADERBOARD</div>
                  <h2>Caller Performance & Activity</h2>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                  <span>
                    {adminActivity.summary?.active_callers ?? 0} active of {(adminActivity.caller_stats || []).length} callers in this period
                  </span>
                  <button
                    type="button"
                    onClick={() => { setShowCreateUserModal(true); setCreateUserError(""); }}
                    className="caller-action-btn primary"
                  >
                    + Add New User
                  </button>
                </div>
              </div>

              {(adminActivity.caller_stats || []).length ? (
                <section className="admin-caller-grid">
                  {(adminActivity.caller_stats || []).map((stat) => (
                    <article className="admin-caller-card" key={stat.caller_pid}>
                      <div className="admin-caller-card-top">
                        <span className="admin-caller-avatar-lg">
                          {stat.username.slice(0, 2).toUpperCase()}
                        </span>
                        <div className="admin-caller-title">
                          <div className="admin-caller-name">
                            {stat.username}
                            <span className="admin-caller-id-pill">PID #{stat.caller_pid}</span>
                          </div>
                          <div className="admin-caller-last-active">
                            {stat.last_call_time
                              ? `Last call: ${stat.last_call_time}`
                              : "No calls in selected range"}
                          </div>
                        </div>
                      </div>

                      <div className="admin-caller-stats-row">
                        <div className="admin-caller-stat-col">
                          <span>TOTAL CALLS</span>
                          <strong>{stat.total_calls}</strong>
                        </div>
                        <div className="admin-caller-stat-col issue-stat">
                          <span>ISSUES</span>
                          <strong>{stat.issues_reported}</strong>
                        </div>
                        <div className="admin-caller-stat-col">
                          <span>CLEAR</span>
                          <strong>{stat.clear_calls}</strong>
                        </div>
                      </div>

                      <div className="admin-caller-coverage">
                        <span className="admin-caller-coverage-title">
                          Geographic Footprint:
                        </span>
                        <div>
                          <b>{stat.villages_count}</b> villages across{" "}
                          <b>{stat.assemblies.length}</b> constituencies
                        </div>
                        {stat.assemblies.length > 0 && (
                          <div className="admin-caller-chips">
                            {stat.assemblies.slice(0, 4).map((ac) => (
                              <span key={ac} className="admin-geo-tag">{ac}</span>
                            ))}
                            {stat.assemblies.length > 4 && (
                              <span className="admin-geo-tag">+{stat.assemblies.length - 4} more</span>
                            )}
                          </div>
                        )}
                      </div>

                      <div className="admin-caller-actions">
                        <button
                          type="button"
                          className="admin-view-calls-btn"
                          onClick={() => {
                            setCallerFilter(String(stat.caller_pid));
                            setAdminActiveTab("feed");
                          }}
                        >
                          See Calls ({stat.total_calls}) ➔
                        </button>
                        <button
                          type="button"
                          className="admin-export-caller-btn"
                          onClick={() => handleDownloadReport(stat)}
                          title="Export CSV report for this caller only"
                          disabled={stat.total_calls === 0}
                        >
                          📥 Export
                        </button>
                      </div>
                    </article>
                  ))}
                </section>
              ) : (
                <div className="admin-empty">
                  <span>👥</span>
                  <strong>No caller activity found for this period</strong>
                  <p>Choose a different date range or clear the filters.</p>
                </div>
              )}
            </div>
          )}

          {/* Tab 3: Daily Work Log */}
          {adminActiveTab === "daily" && (
            <div className="admin-daily-view">
              <div className="admin-list-heading">
                <div>
                  <div className="caller-kicker">DAILY WORK LOG</div>
                  <h2>Caller Activity by Day</h2>
                </div>
                <span>
                  {adminLoading ? "Refreshing…" : `${(adminActivity.daily_activity || []).length} caller-days`}
                </span>
              </div>

              <section className="admin-activity-list">
                {dailyActivityList.length ? (
                  paginatedDailyActivity.map((day) => (
                    <details
                      className="admin-day-card"
                      key={`${day.caller_pid}-${day.work_date}`}
                    >
                      <summary>
                        <span className="admin-avatar">
                          {day.username.slice(0, 2).toUpperCase()}
                        </span>
                        <span className="admin-day-title">
                          <strong>{day.username}</strong>
                          <small>
                            {new Date(`${day.work_date}T12:00:00`).toLocaleDateString("en-IN", {
                              weekday: "long",
                              day: "numeric",
                              month: "short",
                              year: "numeric",
                            })}
                          </small>
                        </span>
                        <span className="admin-day-stat">
                          <b>{day.calls_logged}</b> calls
                        </span>
                        <span className="admin-day-stat issue-stat">
                          <b>{day.issues_reported}</b> issues
                        </span>
                        <span className="admin-expand">⌄</span>
                      </summary>
                      <div className="admin-call-list">
                        {day.calls.map((item) => (
                          <article
                            className="admin-call-row"
                            key={item.report_id}
                            onClick={() => setAdminSelectedCall(item)}
                            style={{ cursor: "pointer" }}
                          >
                            <time>{item.call_time}</time>
                            <div className="admin-call-main">
                              <div className="admin-call-contact">
                                <button
                                  type="button"
                                  className="admin-contact-profile-button"
                                  onClick={(event) => { event.stopPropagation(); openSamparkSutraDetails(item.sid); }}
                                  disabled={!item.sid}
                                  title="View Sampark Sutra profile and call history"
                                >
                                  {item.sampark_sutra_name || "Unknown Sampark Sutra"}
                                </button>
                                {item.sampark_sutra_phone && (
                                  <a
                                    href={`tel:${item.sampark_sutra_phone}`}
                                    onClick={(e) => e.stopPropagation()}
                                  >
                                    {item.sampark_sutra_phone}
                                  </a>
                                )}
                              </div>
                              <div className="admin-call-location">
                                {[item.village_name, item.assembly_name, item.district_name].filter(Boolean).join(" · ")}
                              </div>
                              <p>{item.summary || "No issue reported"}</p>
                              {item.response_status && (
                                <span
                                  className={`response-badge tone-${getResponseBadgeMeta(item.response_status)?.tone || "slate"}`}
                                  style={{ marginRight: "6px" }}
                                >
                                  {item.response_status}
                                </span>
                              )}
                              {item.category && <span className="admin-category">{item.category}</span>}
                              {item.feedback && <div className="admin-feedback">Follow-up: {item.feedback}</div>}
                            </div>
                            <span
                              className={`admin-outcome ${item.has_problem ? "outcome-issue" : "outcome-clear"}`}
                            >
                              {item.has_problem ? "Issue" : "No issue"}
                            </span>
                          </article>
                        ))}
                      </div>
                    </details>
                  ))
                ) : (
                  <div className="caller-empty admin-empty">
                    <span>⌕</span>
                    <strong>{adminLoading ? "Loading caller activity…" : "No calls found for this period"}</strong>
                    <p>Choose a different date range or caller.</p>
                  </div>
                )}
              </section>
              <PaginationBar
                page={safeAdminDailyPage}
                totalPages={adminDailyTotalPages}
                totalItems={dailyActivityList.length}
                pageSize={ADMIN_DAILY_PAGE_SIZE}
                itemLabel="caller-days"
                onPageChange={setAdminDailyPage}
              />
            </div>
          )}

          {/* Tab 4: Analytics & Insights */}
          {adminActiveTab === "analytics" && (
            <div className="admin-analytics-view">
              <div className="admin-list-heading">
                <div>
                  <div className="caller-kicker">AGGREGATED FIELD INTELLIGENCE</div>
                  <h2>Top Categories & Geographic Insights</h2>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                  <span>Calculated over {callsList.length} filtered calls</span>
                  <button
                    type="button"
                    className="admin-action-btn-primary"
                    onClick={() => setShowPdfReportModal(true)}
                    disabled={callsList.length === 0}
                    style={{ background: "#059669", borderColor: "#059669" }}
                  >
                    📄 Export PDF Report
                  </button>
                </div>
              </div>

              <section className="admin-analytics-grid">
                {/* Categories Card */}
                <article className="admin-analytics-card">
                  <div className="admin-analytics-card-header">
                    <h3>Top Issue Categories</h3>
                    <span>{adminActivity.summary?.top_categories?.length || 0} categories</span>
                  </div>
                  <div className="admin-bar-list">
                    {(adminActivity.summary?.top_categories || []).map((cat) => {
                      const maxCount = adminActivity.summary.top_categories[0]?.count || 1;
                      const pct = Math.round((cat.count / maxCount) * 100);
                      return (
                        <div className="admin-bar-row" key={cat.category}>
                          <div className="admin-bar-label-row">
                            <span className="admin-bar-name">{cat.category}</span>
                            <span className="admin-bar-count">
                              {cat.count} calls {cat.issues > 0 ? `(${cat.issues} issues)` : ""}
                            </span>
                          </div>
                          <div className="admin-bar-track">
                            <div
                              className="admin-bar-fill category-fill"
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </div>
                      );
                    })}
                    {!adminActivity.summary?.top_categories?.length && (
                      <p style={{ fontSize: "12px", color: "#829ab1" }}>No categorized calls in current view.</p>
                    )}
                  </div>
                </article>

                {/* Assemblies Card */}
                <article className="admin-analytics-card">
                  <div className="admin-analytics-card-header">
                    <h3>Top Assembly Constituencies</h3>
                    <span>{adminActivity.summary?.top_assemblies?.length || 0} ACs</span>
                  </div>
                  <div className="admin-bar-list">
                    {(adminActivity.summary?.top_assemblies || []).map((ac) => {
                      const maxCount = adminActivity.summary.top_assemblies[0]?.count || 1;
                      const pct = Math.round((ac.count / maxCount) * 100);
                      return (
                        <div className="admin-bar-row" key={ac.name}>
                          <div className="admin-bar-label-row">
                            <span className="admin-bar-name">{ac.name}</span>
                            <span className="admin-bar-count">{ac.count} calls</span>
                          </div>
                          <div className="admin-bar-track">
                            <div
                              className="admin-bar-fill ac-fill"
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </div>
                      );
                    })}
                    {!adminActivity.summary?.top_assemblies?.length && (
                      <p style={{ fontSize: "12px", color: "#829ab1" }}>No assembly data in current view.</p>
                    )}
                  </div>
                </article>

                {/* Districts Card */}
                <article className="admin-analytics-card">
                  <div className="admin-analytics-card-header">
                    <h3>Top Districts</h3>
                    <span>{adminActivity.summary?.top_districts?.length || 0} districts</span>
                  </div>
                  <div className="admin-bar-list">
                    {(adminActivity.summary?.top_districts || []).map((dist) => {
                      const maxCount = adminActivity.summary.top_districts[0]?.count || 1;
                      const pct = Math.round((dist.count / maxCount) * 100);
                      return (
                        <div className="admin-bar-row" key={dist.name}>
                          <div className="admin-bar-label-row">
                            <span className="admin-bar-name">{dist.name}</span>
                            <span className="admin-bar-count">{dist.count} calls</span>
                          </div>
                          <div className="admin-bar-track">
                            <div
                              className="admin-bar-fill district-fill"
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </div>
                      );
                    })}
                    {!adminActivity.summary?.top_districts?.length && (
                      <p style={{ fontSize: "12px", color: "#829ab1" }}>No district data in current view.</p>
                    )}
                  </div>
                </article>

                {/* Resolution Summary */}
                <article className="admin-analytics-card">
                  <div className="admin-analytics-card-header">
                    <h3>Call Evaluation Ratios</h3>
                    <span>Total {callsList.length} records</span>
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: "12px", fontSize: "12px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span>Issue Discovery Rate:</span>
                      <strong style={{ color: "#c53030", fontSize: "15px" }}>
                        {adminActivity.summary?.issue_rate_pct || 0}%
                      </strong>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span>Clean / Informative Rate:</span>
                      <strong style={{ color: "#276749", fontSize: "15px" }}>
                        {adminActivity.summary?.calls_logged
                          ? Math.round(
                              ((adminActivity.summary?.calls_logged - (adminActivity.summary?.issues_reported || 0)) /
                                adminActivity.summary?.calls_logged) *
                                100
                            )
                          : 0}%
                      </strong>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span>Average Calls per Active Caller:</span>
                      <strong style={{ color: "#102a43", fontSize: "15px" }}>
                        {adminActivity.summary?.active_callers
                          ? Math.round((callsList.length / adminActivity.summary.active_callers) * 10) / 10
                          : 0}
                      </strong>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span>Total Registered Callers:</span>
                      <strong style={{ color: "#486581" }}>
                        {adminActivity.summary?.total_callers || adminActivity.callers?.length || 0}
                      </strong>
                    </div>
                  </div>
                </article>
              </section>
            </div>
          )}

          <footer className="caller-footer">
            <span>Electoral Intelligence <b>·</b> Admin Console & Reporting</span>
            <span>Daily totals calculated in Asia/Kolkata (IST).</span>
          </footer>
        </section>

        {/* Detailed Call Inspection Modal */}
        {adminSelectedCall && (
          <div
            className="caller-modal-scrim"
            role="presentation"
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) setAdminSelectedCall(null);
            }}
          >
            <section className="caller-modal" role="dialog" aria-modal="true" style={{ width: "min(100%, 640px)" }}>
              <header className="caller-modal-header">
                <div>
                  <div className="caller-kicker">CALL INSPECTION <span>•</span> RECORD #{adminSelectedCall.report_id}</div>
                  <h2>Call Discussion Details</h2>
                </div>
                <button className="modal-close" onClick={() => setAdminSelectedCall(null)}>×</button>
              </header>

              <div className="admin-call-modal-body">
                <div className="admin-detail-section">
                  <span className="admin-detail-title">Caller & Timing</span>
                  <div className="admin-detail-row">
                    <div className="admin-detail-field">
                      <span className="admin-detail-label">Caller</span>
                      <span className="admin-detail-value">👤 {adminSelectedCall.caller_username}</span>
                    </div>
                    <div className="admin-detail-field">
                      <span className="admin-detail-label">Date & Time (IST)</span>
                      <span className="admin-detail-value">
                        {adminSelectedCall.work_date} at {adminSelectedCall.call_time}
                      </span>
                    </div>
                    <div className="admin-detail-field">
                      <span className="admin-detail-label">Call Outcome</span>
                      <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                        <span className={`admin-outcome ${adminSelectedCall.has_problem ? "outcome-issue" : "outcome-clear"}`}>
                          {adminSelectedCall.has_problem ? "⚠️ Issue Reported" : "✓ No Issue / Clear"}
                        </span>
                        {adminSelectedCall.response_status && (
                          <span className={`response-badge tone-${getResponseBadgeMeta(adminSelectedCall.response_status)?.tone || "slate"}`}>
                            {adminSelectedCall.response_status}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                </div>

                <div className="admin-detail-section">
                  <span className="admin-detail-title">Sampark Sutra Contact</span>
                  <div className="admin-detail-row">
                    <div className="admin-detail-field">
                      <span className="admin-detail-label">Contact Name</span>
                      <span className="admin-detail-value">
                        <button type="button" className="dialer-contact-link" onClick={() => openSamparkSutraDetails(adminSelectedCall.sid)} disabled={!adminSelectedCall.sid}>
                          {adminSelectedCall.sampark_sutra_name || "Unknown"}
                        </button>
                      </span>
                    </div>
                    <div className="admin-detail-field">
                      <span className="admin-detail-label">Phone</span>
                      <span className="admin-detail-value">
                        {adminSelectedCall.sampark_sutra_phone ? (
                          <a href={`tel:${adminSelectedCall.sampark_sutra_phone}`} className="admin-feed-phone-link">
                            📞 {adminSelectedCall.sampark_sutra_phone}
                          </a>
                        ) : "N/A"}
                      </span>
                    </div>
                    <div className="admin-detail-field">
                      <span className="admin-detail-label">Category</span>
                      <span className="admin-detail-value">{adminSelectedCall.category || "General"}</span>
                    </div>
                  </div>
                </div>

                <div className="admin-detail-section">
                  <span className="admin-detail-title">Location Hierarchy</span>
                  <div className="admin-detail-row">
                    <div className="admin-detail-field">
                      <span className="admin-detail-label">District</span>
                      <span className="admin-detail-value">{adminSelectedCall.district_name || "N/A"}</span>
                    </div>
                    <div className="admin-detail-field">
                      <span className="admin-detail-label">Assembly Constituency</span>
                      <span className="admin-detail-value">
                        {adminSelectedCall.assembly_name || "N/A"} {adminSelectedCall.ac_no ? `(AC ${adminSelectedCall.ac_no})` : ""}
                      </span>
                    </div>
                    <div className="admin-detail-field">
                      <span className="admin-detail-label">Village</span>
                      <span className="admin-detail-value">{adminSelectedCall.village_name || "N/A"}</span>
                    </div>
                  </div>
                </div>

                <div className="admin-detail-section">
                  <span className="admin-detail-title">Discussion Summary</span>
                  <div className="admin-detail-text-box">
                    {adminSelectedCall.summary || "No discussion summary was recorded for this call."}
                  </div>
                </div>

                {adminSelectedCall.feedback && (
                  <div className="admin-detail-section">
                    <span className="admin-detail-title">Follow-up & Notes</span>
                    <div className="admin-detail-text-box">
                      {adminSelectedCall.feedback}
                    </div>
                  </div>
                )}
              </div>

              <div className="caller-form-actions" style={{ marginTop: "16px", justifyContent: "space-between" }}>
                <button
                  type="button"
                  className="admin-action-btn-secondary"
                  onClick={() => {
                    const text = `Caller: ${adminSelectedCall.caller_username}\nDate: ${adminSelectedCall.work_date} ${adminSelectedCall.call_time}\nContact: ${adminSelectedCall.sampark_sutra_name} (${adminSelectedCall.sampark_sutra_phone})\nLocation: ${[adminSelectedCall.district_name, adminSelectedCall.assembly_name, adminSelectedCall.village_name].filter(Boolean).join(" - ")}\nSummary: ${adminSelectedCall.summary}\nNotes: ${adminSelectedCall.feedback || "None"}`;
                    navigator.clipboard.writeText(text);
                    setAdminNotice("Call summary copied to clipboard.");
                    setTimeout(() => setAdminNotice(""), 3000);
                  }}
                >
                  📋 Copy Summary
                </button>
                <div style={{ display: "flex", gap: "8px" }}>
                  <button
                    type="button"
                    className="admin-action-btn-primary"
                    onClick={() => {
                      setCallerFilter(String(adminSelectedCall.caller_pid));
                      setAdminActiveTab("feed");
                      setAdminSelectedCall(null);
                    }}
                  >
                    Filter to this Caller ➔
                  </button>
                  <button
                    type="button"
                    className="caller-cancel"
                    onClick={() => setAdminSelectedCall(null)}
                  >
                    Close
                  </button>
                </div>
              </div>
            </section>
          </div>
        )}

        {showSamparkSutraDetails && (
          <div
            className="caller-modal-scrim sampark-sutra-profile-scrim"
            role="presentation"
            onMouseDown={(event) => {
              if (event.target === event.currentTarget) setShowSamparkSutraDetails(false);
            }}
          >
            <section className="caller-modal sampark-sutra-profile-modal" role="dialog" aria-modal="true" aria-labelledby="sampark-profile-title">
              <header className="caller-modal-header">
                <div>
                  <div className="caller-kicker">SAMPARK SUTRA PROFILE</div>
                  <h2 id="sampark-profile-title">{samparkSutraDetails?.name || "Contact details"}</h2>
                </div>
                <button className="modal-close" onClick={() => setShowSamparkSutraDetails(false)} aria-label="Close contact details">×</button>
              </header>
              {samparkSutraDetailsLoading ? <div className="caller-empty">Loading contact profile and call history…</div> : null}
              {samparkSutraDetailsError ? <div className="caller-error" role="alert">{samparkSutraDetailsError}</div> : null}
              {samparkSutraDetails && (
                <>
                  <section className="sampark-profile-grid">
                    <div><span>Phone</span><strong>{samparkSutraDetails.phone || "—"}</strong></div>
                    <div><span>Father's name</span><strong>{samparkSutraDetails.fathers_name || "—"}</strong></div>
                    <div><span>Age</span><strong>{samparkSutraDetails.age ?? "—"}</strong></div>
                    <div><span>Caste</span><strong>{samparkSutraDetails.caste || "—"}</strong></div>
                    <div><span>EPIC ID</span><strong>{samparkSutraDetails.epic_id || "—"}</strong></div>
                    <div><span>Social media</span><strong>{samparkSutraDetails.social_media || "—"}</strong></div>
                    <div><span>Flag</span><strong>{samparkSutraDetails.flag || "—"}</strong></div>
                    <div><span>District</span><strong>{samparkSutraDetails.district_name || "—"}</strong></div>
                    <div><span>Assembly</span><strong>{samparkSutraDetails.ac_name || "—"}{samparkSutraDetails.ac_no ? ` (${samparkSutraDetails.ac_no})` : ""}</strong></div>
                    <div><span>Village / town</span><strong>{samparkSutraDetails.village_name || "—"}</strong></div>
                    <div><span>Total calls</span><strong>{samparkSutraDetails.call_count ?? samparkSutraCalls.length}</strong></div>
                  </section>
                  <section className="sampark-profile-history">
                    <div className="sampark-profile-history-heading">
                      <h3>Call history</h3><span>{samparkSutraCalls.length} records</span>
                    </div>
                    {samparkSutraCalls.length ? samparkSutraCalls.map((entry) => (
                      <article className="sampark-history-entry" key={entry.cid}>
                        <header>
                          <strong>{entry.call_time} · {entry.caller_username}</strong>
                          {entry.response_status && <span className={`response-badge tone-${getResponseBadgeMeta(entry.response_status)?.tone || "slate"}`}>{entry.response_status}</span>}
                          <span className={`admin-outcome ${entry.has_problem ? "outcome-issue" : "outcome-clear"}`}>{entry.has_problem ? "Issue reported" : "Clear"}</span>
                        </header>
                        <p>{entry.summary || "No call summary recorded."}</p>
                        <div className="sampark-history-meta">{entry.category || "Uncategorized"}{entry.provider ? ` · ${entry.provider}` : ""}</div>
                        {entry.feedback && <div className="sampark-history-feedback"><b>Notes:</b> {entry.feedback}</div>}
                      </article>
                    )) : <div className="past-calls-empty">No call history has been recorded for this contact.</div>}
                  </section>
                </>
              )}
            </section>
          </div>
        )}

      {/* Audit Log Modal for Admin */}
      {showAuditModal && (
        <div className="caller-modal-scrim" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setShowAuditModal(false); }}>
          <section className="caller-modal" role="dialog" aria-modal="true" style={{ width: "min(100%, 720px)" }}>
            <header className="caller-modal-header">
              <div><div className="caller-kicker">CHANGE LOG & AUDIT TRAIL</div><h2>Sampark Sutra Activity History</h2></div>
              <button className="modal-close" onClick={() => setShowAuditModal(false)}>×</button>
            </header>
            <div className="audit-filter-pills">
              {["", "CREATED", "UPDATED", "DELETED"].map((action) => (
                <button key={action} className={`audit-filter-pill ${auditActionFilter === action ? "active" : ""}`} onClick={() => openAuditTrail(action)}>
                  {action === "" ? "All actions" : action === "CREATED" ? "+ Added" : action === "UPDATED" ? "✎ Updated" : "✕ Removed"}
                </button>
              ))}
            </div>
            {auditError && (
              <div className="caller-error" role="alert" style={{ marginBottom: "10px" }}>
                {auditError}
              </div>
            )}
            {auditLoading ? <div className="past-calls-loading">Loading audit records…</div> : (
              <div className="audit-list">
                {auditLogs.length ? auditLogs.map((log) => (
                  <article className="audit-item" key={log.log_id}>
                    <div className="audit-item-top">
                      <span className={`audit-item-badge ${log.action.toLowerCase()}`}>{log.action === "CREATED" ? "+ ADDED" : log.action === "UPDATED" ? "✎ UPDATED" : "✕ REMOVED"}</span>
                      <span className="audit-user-time">By <b>{log.username}</b> · <time>{log.time_formatted}</time></span>
                    </div>
                    <div className="audit-item-title">{log.contact_name} {log.contact_phone && `(${log.contact_phone})`}</div>
                    {log.details && (
                      <div className="audit-item-detail">
                        {log.action === "UPDATED" && log.details.changes ? (
                          <div>{Object.entries(log.details.changes).map(([k, v]) => <span key={k} style={{ display: "inline-block", marginRight: "8px" }}><b>{k}</b>: {String(v.before || "none")} → <b>{String(v.after)}</b></span>)}</div>
                        ) : log.action === "DELETED" ? (
                          <div>{log.details.reason ? `Reason: ${log.details.reason}` : "Contact removed from database"}</div>
                        ) : (
                          <div>New contact profile created in database</div>
                        )}
                      </div>
                    )}
                  </article>
                )) : !auditError ? <div className="past-calls-empty"><span>ℹ</span><span>No audit log records found for this filter.</span></div> : null}
              </div>
            )}
            <div className="caller-form-actions" style={{ marginTop: "14px" }}>
              <button type="button" className="caller-cancel" onClick={() => setShowAuditModal(false)}>Close</button>
            </div>
          </section>
        </div>
      )}

      {/* Admin Add New User Modal */}
      {showCreateUserModal && (
        <div className="caller-modal-scrim" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setShowCreateUserModal(false); }}>
          <section className="caller-modal" role="dialog" aria-modal="true" style={{ width: "min(100%, 460px)" }}>
            <header className="caller-modal-header">
              <div>
                <div className="caller-kicker">USER MANAGEMENT <span>•</span> ACCESS CONTROL</div>
                <h2>Create New Account</h2>
              </div>
              <button className="modal-close" onClick={() => setShowCreateUserModal(false)}>×</button>
            </header>

            <form onSubmit={handleCreateUser} className="caller-call-form" style={{ marginTop: "14px" }}>
              <label>
                Username <em>Required (Letters, numbers, . _ -)</em>
                <input
                  type="text"
                  autoComplete="off"
                  minLength={3}
                  maxLength={100}
                  pattern="[A-Za-z0-9_.\-]+"
                  placeholder="e.g. caller_meerut_1"
                  value={newUserData.username}
                  onChange={(e) => setNewUserData({ ...newUserData, username: e.target.value })}
                  required
                />
              </label>

              <label>
                Password <em>Required (minimum 4 characters)</em>
                <input
                  type="password"
                  autoComplete="new-password"
                  minLength={4}
                  placeholder="••••••••"
                  value={newUserData.password}
                  onChange={(e) => setNewUserData({ ...newUserData, password: e.target.value })}
                  required
                />
              </label>

              <label>
                Account Role <em>Required</em>
                <select
                  value={newUserData.role}
                  onChange={(e) => setNewUserData({ ...newUserData, role: e.target.value })}
                  required
                >
                  <option value="caller">Caller (Field caller / call center operator)</option>
                  <option value="admin">Administrator (Full supervisor & reporting access)</option>
                </select>
              </label>

              {createUserError && (
                <div className="caller-error" role="alert" style={{ marginTop: "4px" }}>
                  {createUserError}
                </div>
              )}

              <div className="caller-form-actions" style={{ marginTop: "12px" }}>
                <button type="button" className="caller-cancel" onClick={() => setShowCreateUserModal(false)}>
                  Cancel
                </button>
                <button className="caller-primary" disabled={createUserLoading} style={{ minWidth: "120px" }}>
                  {createUserLoading ? "Creating…" : "Create User"}
                  <span>→</span>
                </button>
              </div>
            </form>
          </section>
        </div>
      )}

      {/* Executive PDF Report Modal with Live Pie Charts & Bar Graphs */}
      {showPdfReportModal && (
        <div
          className="admin-pdf-modal-scrim"
          role="presentation"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setShowPdfReportModal(false);
          }}
        >
          <div className="admin-pdf-modal-container">
            {/* Modal Sticky Toolbar */}
            <header className="admin-pdf-toolbar">
              <div className="admin-pdf-toolbar-info">
                <span className="admin-pdf-toolbar-badge">PDF GENERATOR</span>
                <h3>Executive Intelligence Report</h3>
                <span className="admin-pdf-stage-pill">
                  {hasActiveFilters ? "Custom Filtered Scope" : "Full Scope"} ({callsList.length} calls)
                </span>
              </div>
              <div className="admin-pdf-toolbar-actions">
                <button
                  type="button"
                  className="admin-pdf-btn-download"
                  onClick={handleExportPdfFile}
                  disabled={pdfGenerating || callsList.length === 0}
                >
                  {pdfGenerating ? (
                    <>
                      <span className="pdf-spin">⏳</span> Generating PDF…
                    </>
                  ) : (
                    <>
                      <span>📥</span> Download PDF
                    </>
                  )}
                </button>
                <button
                  type="button"
                  className="admin-pdf-btn-print"
                  onClick={() => window.print()}
                  title="Print or Save via Browser Print Preview"
                >
                  <span>🖨️</span> Print via Browser
                </button>
                <button
                  type="button"
                  className="admin-pdf-btn-close"
                  onClick={() => setShowPdfReportModal(false)}
                >
                  ✕ Close
                </button>
              </div>
            </header>

            {/* Printable Document Preview Area */}
            <div className="admin-pdf-scroll-area">
              <div className="admin-pdf-doc" ref={reportPrintRef}>
                {/* Official Report Document Header */}
                <header className="report-doc-header">
                  <div className="report-doc-brand">
                    <div className="report-logo-badge">EI</div>
                    <div>
                      <div className="report-kicker">ELECTORAL INTELLIGENCE SYSTEM</div>
                      <h1 className="report-title">Executive Field Operations Report</h1>
                      <div className="report-subtitle">
                        Ground Outreach & Sampark Sutra Feedback Analysis
                      </div>
                    </div>
                  </div>
                  <div className="report-meta-box">
                    <span className="report-confidential-tag">STRICTLY CONFIDENTIAL</span>
                    <div className="report-meta-row">
                      <span>Generated:</span>
                      <strong>{new Date().toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" })}</strong>
                    </div>
                    <div className="report-meta-row">
                      <span>Generated By:</span>
                      <strong>{username || "Admin"}</strong>
                    </div>
                    <div className="report-meta-row">
                      <span>Call Records:</span>
                      <strong>{callsList.length} Calls</strong>
                    </div>
                  </div>
                </header>

                {/* Filter Scope Summary Card */}
                <section className="report-section report-scope-section">
                  <div className="report-section-header">
                    <h4>Filter Criteria & Report Scope</h4>
                    <span className="report-scope-type">
                      {hasActiveFilters ? "Custom Filtered View" : "Full Unfiltered View"}
                    </span>
                  </div>
                  <div className="report-scope-grid">
                    <div className="report-scope-cell">
                      <span className="scope-label">Date Window</span>
                      <strong className="scope-value">
                        {dateFrom && dateTo
                          ? `${dateFrom} to ${dateTo}`
                          : dateFrom
                          ? `From ${dateFrom}`
                          : dateTo
                          ? `Up to ${dateTo}`
                          : "All Available Dates"}
                      </strong>
                    </div>
                    <div className="report-scope-cell">
                      <span className="scope-label">District Filter</span>
                      <strong className="scope-value">
                        {selectedDistrictObj ? selectedDistrictObj.name : "All Districts"}
                      </strong>
                    </div>
                    <div className="report-scope-cell">
                      <span className="scope-label">Assembly Constituencies (AC)</span>
                      <strong className="scope-value">
                        {selectedAdminAcs.length > 0
                          ? `${selectedAdminAcs.length} ACs: ${selectedAdminAcs
                              .map((id) => {
                                const a = adminAssemblies.find((x) => x.ac_no === id);
                                return a ? `${a.name} (${id})` : `AC ${id}`;
                              })
                              .join(", ")}`
                          : selectedAcObj
                          ? `${selectedAcObj.name} (AC ${selectedAcObj.ac_no})`
                          : "All Assembly Constituencies"}
                      </strong>
                    </div>
                    <div className="report-scope-cell">
                      <span className="scope-label">Caller Outreach</span>
                      <strong className="scope-value">
                        {selectedCallerObj ? selectedCallerObj.username : "All Active Callers"}
                      </strong>
                    </div>
                    <div className="report-scope-cell">
                      <span className="scope-label">Call Outcome Scope</span>
                      <strong className="scope-value">
                        {adminProblemFilter === "issues"
                          ? "Issues Flagged Only"
                          : adminProblemFilter === "clear"
                          ? "Clear / No Issues Only"
                          : "All Outcomes (Clear & Issues)"}
                      </strong>
                    </div>
                    <div className="report-scope-cell">
                      <span className="scope-label">Search Query</span>
                      <strong className="scope-value">
                        {debouncedAdminSearch ? `"${debouncedAdminSearch}"` : "None"}
                      </strong>
                    </div>
                  </div>
                </section>

                {/* KPI Metrics Summary Grid */}
                <section className="report-section">
                  <div className="report-kpi-grid">
                    <div className="report-kpi-card">
                      <span className="kpi-label">TOTAL CALLS</span>
                      <span className="kpi-value">{reportStats.total}</span>
                      <span className="kpi-note">100% of filtered scope</span>
                    </div>
                    <div className="report-kpi-card issue-kpi">
                      <span className="kpi-label">ISSUES REPORTED</span>
                      <span className="kpi-value text-red">{reportStats.issues}</span>
                      <span className="kpi-note">{reportStats.issuePct}% of calls flagged</span>
                    </div>
                    <div className="report-kpi-card clear-kpi">
                      <span className="kpi-label">CLEAR / NO ISSUES</span>
                      <span className="kpi-value text-green">{reportStats.clear}</span>
                      <span className="kpi-note">{reportStats.clearPct}% verified clean</span>
                    </div>
                    <div className="report-kpi-card">
                      <span className="kpi-label">ACS COVERED</span>
                      <span className="kpi-value">{reportStats.distinctAcs}</span>
                      <span className="kpi-note">Constituencies in scope</span>
                    </div>
                    <div className="report-kpi-card">
                      <span className="kpi-label">VILLAGES CONTACTED</span>
                      <span className="kpi-value">{reportStats.distinctVillages}</span>
                      <span className="kpi-note">Grassroots footprints</span>
                    </div>
                    <div className="report-kpi-card">
                      <span className="kpi-label">CALLERS ACTIVE</span>
                      <span className="kpi-value">{reportStats.distinctCallers}</span>
                      <span className="kpi-note">Field operators</span>
                    </div>
                  </div>
                </section>

                {/* Visual Analytics: Pie Charts & Bar Graphs */}
                <section className="report-section report-charts-section">
                  <div className="report-section-header">
                    <h4>Visual Analytics & Performance Breakdown</h4>
                    <span className="report-note">Charts adapt automatically to any custom stage</span>
                  </div>

                  <div className="report-charts-grid">
                    {/* Pie Chart 1: Outcome Breakdown */}
                    <div className="report-chart-card">
                      <div className="report-chart-header">
                        <h5>Call Outcome Ratio (Pie Chart)</h5>
                        <span>Clear vs Issues</span>
                      </div>
                      <ReportDonutChart
                        data={reportStats.outcomeData}
                        size={140}
                        strokeWidth={22}
                        centerText={reportStats.total}
                        subText="calls"
                      />
                    </div>

                    {/* Pie Chart 2: Feedback Categories Breakdown */}
                    <div className="report-chart-card">
                      <div className="report-chart-header">
                        <h5>Feedback & Issue Categories (Pie Chart)</h5>
                        <span>Top focus topics</span>
                      </div>
                      {reportStats.categoryData.length > 0 ? (
                        <ReportDonutChart
                          data={reportStats.categoryData}
                          size={140}
                          strokeWidth={22}
                          centerText={reportStats.categoryData.length}
                          subText="categories"
                        />
                      ) : (
                        <div className="report-empty-chart">No category data recorded</div>
                      )}
                    </div>

                    {/* Bar Graph 1: Assembly Constituency Breakdown */}
                    <div className="report-chart-card">
                      <div className="report-chart-header">
                        <h5>Constituency Call Volume (Bar Graph)</h5>
                        <span>Top ACs by calls logged</span>
                      </div>
                      {reportStats.topAcs.length > 0 ? (
                        <ReportBarChart
                          data={reportStats.topAcs}
                          valueLabel="calls"
                        />
                      ) : (
                        <div className="report-empty-chart">No AC data in current view</div>
                      )}
                    </div>

                    {/* Bar Graph 2: Caller Performance Breakdown */}
                    <div className="report-chart-card">
                      <div className="report-chart-header">
                        <h5>Caller Outreach Activity (Bar Graph)</h5>
                        <span>Top operators by volume</span>
                      </div>
                      {reportStats.topCallers.length > 0 ? (
                        <ReportBarChart
                          data={reportStats.topCallers}
                          valueLabel="calls"
                        />
                      ) : (
                        <div className="report-empty-chart">No caller data in current view</div>
                      )}
                    </div>
                  </div>
                </section>

                {/* Filtered Calls Ledger Table */}
                <section className="report-section report-table-section">
                  <div className="report-section-header">
                    <h4>Detailed Call Records Ledger</h4>
                    <span className="report-table-count">
                      {callsList.length > 100
                        ? `Displaying first 100 of ${callsList.length} records (Export CSV for complete ledger)`
                        : `${callsList.length} records`}
                    </span>
                  </div>

                  {callsList.length > 0 ? (
                    <div className="report-table-wrapper">
                      <table className="report-table">
                        <thead>
                          <tr>
                            <th>#</th>
                            <th>Date & Time</th>
                            <th>Caller</th>
                            <th>Location (AC / Village)</th>
                            <th>Sampark Sutra</th>
                            <th>Status</th>
                            <th>Category</th>
                            <th>Summary / Notes</th>
                          </tr>
                        </thead>
                        <tbody>
                          {callsList.slice(0, 100).map((call, idx) => (
                            <tr key={call.report_id || idx}>
                              <td className="col-idx">{idx + 1}</td>
                              <td className="col-date">
                                <div><b>{call.work_date}</b></div>
                                <small>{call.call_time}</small>
                              </td>
                              <td className="col-caller">
                                <strong>{call.caller_username || "—"}</strong>
                              </td>
                              <td className="col-loc">
                                <div>{call.assembly_name ? `AC ${call.ac_no || ""} ${call.assembly_name}` : "—"}</div>
                                <small>{[call.village_name, call.district_name].filter(Boolean).join(" · ")}</small>
                              </td>
                              <td className="col-contact">
                                <div><b>{call.sampark_sutra_name || "Unknown"}</b></div>
                                {call.sampark_sutra_phone && (
                                  <small>{call.sampark_sutra_phone}</small>
                                )}
                              </td>
                              <td className="col-status">
                                <span
                                  className={`report-status-badge ${
                                    call.has_problem ? "badge-issue" : "badge-clear"
                                  }`}
                                >
                                  {call.has_problem ? "Issue" : "Clear"}
                                </span>
                              </td>
                              <td className="col-cat">
                                {call.category || "General"}
                              </td>
                              <td className="col-feedback">
                                {call.summary && <div className="report-summary-text">{call.summary}</div>}
                                {call.feedback && (
                                  <div className="report-feedback-text">
                                    <em>Note:</em> {call.feedback}
                                  </div>
                                )}
                                {!call.summary && !call.feedback && <span className="report-empty-text">—</span>}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <div className="report-empty-chart">No calls recorded matching this filter.</div>
                  )}
                </section>

                {/* Report Sign-off & Verification Footer */}
                <footer className="report-doc-footer">
                  <div className="report-doc-footer-left">
                    <p><b>Electoral Intelligence Command Platform</b></p>
                    <small>Official executive briefing document. Confidential and privileged.</small>
                  </div>
                  <div className="report-doc-footer-right">
                    <span>Generated on {new Date().toISOString().slice(0, 10)}</span>
                    <small>Digital Executive Copy</small>
                  </div>
                </footer>
              </div>
            </div>
          </div>
        </div>
      )}
    </main>
  );
  }

  return (
    <main className="caller-app">
      <header className="caller-header">
        <a href={ROUTES.caller} onClick={(event) => { event.preventDefault(); navigateTo(ROUTES.caller); }} className="caller-logo"><span className="caller-logo-mark">EI</span><span>Electoral Intelligence<small>FIELD CALLING</small></span></a>
        <div className="caller-header-right">
          {role === "admin" && (
            <a
              href={ROUTES.callerAdmin}
              onClick={(event) => { event.preventDefault(); navigateTo(ROUTES.callerAdmin); }}
              className="caller-action-btn portal-switch-link"
              style={{ background: "#4f46e5", color: "#ffffff", borderColor: "#6366f1", fontWeight: 650 }}
              title="Return to Admin Console"
            >
              <ActionIcon name="chart" /> Admin Dashboard
            </a>
          )}
          {role === "admin" && (
            <span className="admin-role-pill" style={{ margin: "0 4px" }}>ADMIN (CALLER MODE)</span>
          )}
          <button onClick={() => openAuditTrail()} className="caller-action-btn"><ActionIcon name="clipboard" /> Audit Trail</button>
          <PortalSwitcher compact />
          <span className="caller-live-dot"/> Secure workspace
          <button onClick={signOut}><ActionIcon name="logout" /> Sign out</button>
        </div>
      </header>

      <section className="caller-main">
        <div className="caller-page-title">
          <div>
            <div className="caller-kicker">CALL CENTER <span>•</span> CALL CALLER PANEL</div>
            <h1>Call Center Dashboard</h1>
            <p>Choose District, Assembly or Village to find and call contacts.</p>
          </div>
          <div className="caller-time"><span className="caller-live-dot"/> READY TO CALL</div>
        </div>

        <section className="caller-area-card">
          <div className="caller-card-heading">
            <div>
              <span className="caller-icon">⌖</span>
              <div>
                <h2>Select Location (स्थान चुनें)</h2>
                <p>Select District, Assembly or Village to see contact numbers.</p>
              </div>
            </div>
            <span className="required-label">EASY FILTER</span>
          </div>

          <div className="caller-select-grid">
            <label>
              District (ज़िला)
              <select
                value={districtCode}
                onChange={(e) => {
                  const nextDistrict = e.target.value;
                  setDistrictCode(nextDistrict);
                  setAcNo("");
                  setVillageId("");
                  setAssemblies([]);
                  setVillages([]);
                  setCallerContactsPage(1);
                  setPageError("");
                  if (!nextDistrict) {
                    setContacts([]);
                    setLoadingContacts(false);
                  }
                }}
              >
                <option value="">-- Select District (ज़िला चुनें) --</option>
                {districts.map((item) => <option key={item.district_code} value={item.district_code}>{item.name}</option>)}
              </select>
            </label>

            <label>
              Assembly (विधानसभा)
              <select
                value={acNo}
                disabled={!districtCode}
                onChange={(e) => {
                  const nextAc = e.target.value;
                  setAcNo(nextAc);
                  setVillageId("");
                  setVillages([]);
                  setCallerContactsPage(1);
                  setPageError("");
                }}
              >
                <option value="">{districtCode ? "All Assemblies in District (सभी विधानसभा)" : "Choose District first"}</option>
                {assemblies.map((item) => <option key={item.ac_no} value={item.ac_no}>{item.name}</option>)}
              </select>
            </label>

            <label>
              Village / Town (गाँव / कस्बा)
              <select
                value={villageId}
                disabled={!acNo}
                onChange={(e) => {
                  setVillageId(e.target.value);
                  setCallerContactsPage(1);
                  setPageError("");
                  setNotice("");
                }}
              >
                <option value="">{acNo ? (villages.length ? "All Villages in Assembly (सभी गाँव)" : "No contacts in villages") : "Choose Assembly first"}</option>
                {villages.map((item) => <option key={item.village_id} value={item.village_id}>{item.name}{item.contact_count != null ? ` (${item.contact_count})` : ""}</option>)}
              </select>
            </label>
          </div>

          {pageError && !activeContact && !showAddModal && !contactToDelete && (
            <div className="caller-error caller-page-error" role="alert">{pageError}</div>
          )}
        </section>

        {/* Contacts section rendered whenever District, AC or Village is selected */}
        {activeLevelInfo ? (
          <section className="caller-contacts-section">
            <div className="caller-list-heading">
              <div>
                <div className="caller-kicker">{activeLevelInfo.level}</div>
                <h2>{activeLevelInfo.name} <span>{filteredContacts.length} contacts</span></h2>
              </div>
              <div className="caller-list-controls">
                <button
                  type="button"
                  className={`caller-action-btn ${neverCalledOnly ? "filter-active" : ""}`}
                  onClick={() => setNeverCalledOnly((prev) => !prev)}
                  title="Show only contacts who have never been called before"
                >
                  {neverCalledOnly ? "✓ Never Called Only (सिर्फ नए संपर्क)" : "📞 Show Never Called Only"}
                </button>
                <div className="caller-search-box">
                  <span className="caller-search-icon">🔍</span>
                  <input
                    type="search"
                    className="caller-search-input"
                    placeholder="Search name, phone, EPIC ID, village, or response…"
                    value={searchTerm}
                    onChange={(e) => { setSearchTerm(e.target.value); setCallerContactsPage(1); }}
                  />
                </div>
                <button className="caller-action-btn primary" onClick={openAddModal}>
                  + Add New Contact
                </button>
              </div>
            </div>

            {/* Call Response Category Filter Bar */}
            <div className="caller-response-filter-bar" role="group" aria-label="Filter contacts by last call response">
              <span className="response-filter-label">Filter by Response:</span>
              <button
                type="button"
                className={`response-filter-pill ${responseFilters.length === 0 && !neverCalledOnly ? "active" : ""}`}
                onClick={() => { setResponseFilters([]); setNeverCalledOnly(false); }}
              >
                All ({contacts.length})
              </button>
              {CALL_RESPONSE_OPTIONS.map((opt) => {
                const active = responseFilters.includes(opt.value);
                const cnt = callerResponseCounts[opt.value] || 0;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    className={`response-filter-pill tone-${opt.tone} ${active ? "active" : ""}`}
                    onClick={() => {
                      if (neverCalledOnly) setNeverCalledOnly(false);
                      toggleResponseFilter(opt.value);
                    }}
                    title={`Filter contacts whose latest call was ${opt.value}`}
                  >
                    {opt.value} <span className="response-filter-count">{cnt}</span>
                  </button>
                );
              })}
              {(responseFilters.length > 0 || neverCalledOnly || searchTerm.trim()) && (
                <button
                  type="button"
                  className="response-filter-clear"
                  onClick={() => { setResponseFilters([]); setNeverCalledOnly(false); setSearchTerm(""); }}
                >
                  ✕ Clear
                </button>
              )}
            </div>

            {notice && <div className="caller-success" role="status"><span>✓</span>{notice}<button onClick={() => setNotice("")}>×</button></div>}

            <div className="caller-contact-list">
              {loadingContacts ? (
                <div className="caller-empty">
                  <span>⏳</span>
                  <strong>Loading contacts…</strong>
                  <p>Fetching Sampark Sutra records from the database.</p>
                </div>
              ) : filteredContacts.length ? paginatedCallerContacts.map((contact) => {
                const missingCount = countMissingFields(contact);
                const respMeta = getResponseBadgeMeta(contact.last_response_status);
                return (
                  <article className="caller-contact-row" key={contact.sid}>
                    <div className="contact-avatar">
                      {(contact.name || "?").split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase()}
                    </div>

                    <div className="contact-details">
                      <div>
                        <strong>{contact.name}</strong>
                        {contact.call_count > 0 ? (
                          <span className="contact-call-count-pill" style={{ marginLeft: "8px" }}>
                            {contact.call_count} call{contact.call_count === 1 ? "" : "s"} done
                          </span>
                        ) : null}
                        {respMeta && (
                          <span
                            className={`response-badge tone-${respMeta.tone}`}
                            style={{ marginLeft: "6px" }}
                            title={contact.last_call_feedback ? `Last note: ${contact.last_call_feedback}` : respMeta.value}
                          >
                            {respMeta.value}
                          </span>
                        )}
                      </div>

                      <span>
                        {[
                          contact.phone,
                          contact.fathers_name && `Father: ${contact.fathers_name}`,
                          contact.age && `Age: ${contact.age} yrs`,
                          contact.epic_id && `Voter ID: ${contact.epic_id}`,
                        ].filter(Boolean).join(" · ") || "No phone / details added"}
                      </span>

                      {/* Display Location tag when viewing across AC or District */}
                      {(contact.village_name || contact.ac_name) && (
                        <div style={{ marginTop: "2px" }}>
                          <span className="contact-location-pill">
                            {[contact.ac_name && `Assembly: ${contact.ac_name}`, contact.village_name && `Village: ${contact.village_name}`].filter(Boolean).join(" • ")}
                          </span>
                        </div>
                      )}
                    </div>

                    {contact.flag ? (
                      <span className={`contact-status ${getFlagClass(contact.flag)}`}>
                        {getFlagClass(contact.flag) === "flag-reliable" ? "✓ " : getFlagClass(contact.flag) === "flag-unreliable" ? "✕ " : getFlagClass(contact.flag) === "flag-doubtful" ? "? " : ""}
                        {contact.flag}
                      </span>
                    ) : (
                      <span className="contact-missing-tag">Not Checked</span>
                    )}

                    {missingCount > 0 && (
                      <span className="sutra-missing-pill" title="Details need to be collected">
                        {missingCount} details needed
                      </span>
                    )}

                    <div className="contact-actions-row">
                      <button className="caller-record-button" onClick={() => openCall(contact)}>
                        Call & Save Info <span>→</span>
                      </button>
                      <button className="contact-delete-btn" title="Delete contact" onClick={(e) => openDeleteModal(contact, e)}>
                        🗑
                      </button>
                    </div>
                  </article>
                );
              }) : (
                <div className="caller-empty">
                  <span>⌕</span>
                  <strong>
                    {searchTerm || responseFilters.length > 0 || neverCalledOnly
                      ? "No contacts match the active filters"
                      : "No contacts found here"}
                  </strong>
                  <p>
                    {searchTerm || responseFilters.length > 0 || neverCalledOnly
                      ? "Try clearing your response filter or search term."
                      : "Click '+ Add New Contact' to add a person to this list."}
                  </p>
                </div>
              )}
            </div>
            <PaginationBar
              page={safeCallerContactsPage}
              totalPages={callerContactsTotalPages}
              totalItems={filteredContacts.length}
              pageSize={CALLER_CONTACTS_PAGE_SIZE}
              itemLabel="contacts"
              onPageChange={setCallerContactsPage}
            />
          </section>
        ) : (
          <section className="caller-empty-area">
            <div className="empty-map-icon">⌖</div>
            <strong>Please select a District above to view contacts</strong>
            <p>Select your District and Assembly to see the list of people to call.</p>
          </section>
        )}

        <footer className="caller-footer">
          <span>Electoral Intelligence <b>·</b> Call Center Panel</span>
          <span>All call updates and notes are saved automatically.</span>
        </footer>
      </section>

      {/* Record Call / Update Contact Modal */}
      {activeContact && (
        <div className="caller-modal-scrim" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setActiveContact(null); }}>
          <section className="caller-modal" role="dialog" aria-modal="true" aria-labelledby="call-form-title">
            <header className="caller-modal-header">
              <div>
                <div className="caller-kicker">CALL ENTRY FORM</div>
                <h2 id="call-form-title">Record Call (कॉल की जानकारी भरें)</h2>
              </div>
              <button className="modal-close" onClick={() => setActiveContact(null)} aria-label="Close">×</button>
            </header>

            <div className="caller-modal-person">
              <span className="contact-avatar">{activeContact.name.split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase()}</span>
              <div>
                <strong>{activeContact.name}</strong>
                <span>{activeContact.phone || "No phone number"} · {[activeContact.ac_name, activeContact.village_name].filter(Boolean).join(" • ")}</span>
              </div>
            </div>

            {/* Past Discussions & Call History section */}
            <section className="contact-past-calls-card">
              <div className="past-calls-header" onClick={() => setShowCallsHistory(!showCallsHistory)}>
                <div>
                  <span className="past-calls-icon">💬</span>
                  <div>
                    <h4>Previous Calls & Notes (पिछली बात)</h4>
                    <p>{loadingCalls ? "Loading..." : `${activeContactCalls.length} previous call${activeContactCalls.length === 1 ? "" : "s"} on record`}</p>
                  </div>
                </div>
                <span className="past-calls-toggle">{showCallsHistory ? "▴ Hide" : "▾ Show"}</span>
              </div>

              {showCallsHistory && (
                <div className="past-calls-timeline">
                  {loadingCalls ? (
                    <div className="past-calls-loading">Loading call history…</div>
                  ) : activeContactCalls.length ? (
                    activeContactCalls.map((c) => {
                      const isCsvImport = c.provider === "roster-import" || (!c.provider && c.summary === "Roster remarks / past conversation");
                      if (isCsvImport) {
                        return (
                          <article className="past-call-entry" key={c.cid} style={{ padding: "8px 11px", background: "#f8fafc" }}>
                            <div style={{ fontSize: "11px", color: "#1e3c54", lineHeight: "1.45" }}>
                              <b>Previous Remark:</b> {c.feedback || c.summary || "No remark"}
                            </div>
                          </article>
                        );
                      }
                      const pastRespMeta = getResponseBadgeMeta(c.response_status);
                      return (
                        <article className="past-call-entry" key={c.cid}>
                          <div className="past-call-meta">
                            <time>{c.call_time}</time>
                            <span className="past-caller-name">Caller: <b>{c.caller_username}</b></span>
                            {pastRespMeta && (
                              <span className={`response-badge tone-${pastRespMeta.tone}`}>
                                {pastRespMeta.value}
                              </span>
                            )}
                            <span className={`admin-outcome ${c.has_problem ? "outcome-issue" : "outcome-clear"}`}>
                              {c.has_problem ? "Problem Reported" : "All Good / No Problem"}
                            </span>
                            {c.category && <span className="admin-category">{c.category}</span>}
                          </div>
                          {c.summary && <p className="past-call-summary">{c.summary}</p>}
                          {c.feedback && <div className="past-call-feedback"><b>Notes:</b> {c.feedback}</div>}
                        </article>
                      );
                    })
                  ) : (
                    <div className="past-calls-empty">
                      <span>ℹ</span>
                      <span>No previous calls yet. This is your first call to this person.</span>
                    </div>
                  )}
                </div>
              )}
            </section>

            <form onSubmit={submitCall} className="caller-call-form">
              <div className="call-response-section">
                <div className="call-response-header">
                  <span>Call Response Category (कॉल का परिणाम चुनें)</span>
                  {call.response_status ? (
                    <span className="badge-present">SELECTED: {call.response_status}</span>
                  ) : (
                    <span className="badge-missing">QUICK SELECT</span>
                  )}
                </div>
                <div className="call-response-grid">
                  {CALL_RESPONSE_OPTIONS.map((opt) => {
                    const isSelected = call.response_status === opt.value;
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        className={`response-cat-btn tone-${opt.tone} ${isSelected ? "active" : ""}`}
                        onClick={() =>
                          setCall((prev) => ({
                            ...prev,
                            response_status: prev.response_status === opt.value ? "" : opt.value,
                          }))
                        }
                      >
                        {isSelected ? "✓ " : ""}{opt.value}
                      </button>
                    );
                  })}
                </div>
              </div>

              <fieldset className="call-outcome">
                <legend>Did the person report any problem or complaint? (कोई समस्या है?)</legend>
                <label className={!call.has_problem ? "outcome-active" : ""}>
                  <input type="radio" name="outcome" checked={!call.has_problem} onChange={() => setCall({ ...call, has_problem: false })}/>
                  <span className="outcome-dot"/>No Problem / All Good (सब ठीक है)
                </label>
                <label className={call.has_problem ? "outcome-active" : ""}>
                  <input type="radio" name="outcome" checked={call.has_problem} onChange={() => setCall({ ...call, has_problem: true })}/>
                  <span className="outcome-dot"/>Problem Reported (समस्या बताई)
                </label>
              </fieldset>

              {call.has_problem ? (
                <>
                  <label>Problem details (समस्या का विवरण) <em>Required *</em><textarea autoFocus rows="3" placeholder="What problem did the person mention? (जैसे सड़क, बिजली, पानी की समस्या...)" value={call.summary} onChange={(e) => setCall({ ...call, summary: e.target.value })} required /></label>
                  <label>Problem Type (प्रकार) <em>Optional</em><select value={call.category} onChange={(e) => setCall({ ...call, category: e.target.value })}><option value="">-- Select Type (प्रकार चुनें) --</option><option>Roads & transport (सड़क एवं यातायात)</option><option>Water supply (पानी की समस्या)</option><option>Electricity (बिजली)</option><option>Sanitation & Cleanliness (सफाई व्यवस्था)</option><option>Public services (सरकारी काम / सेवाएं)</option><option>Employment / Jobs (रोज़गार)</option><option>Other (अन्य)</option></select></label>
                  <label>Extra Notes (अतिरिक्त टिप्पणी) <em>Optional</em><textarea rows="2" placeholder="Any extra remarks or notes..." value={call.feedback} onChange={(e) => setCall({ ...call, feedback: e.target.value })}/></label>

                  <button type="button" className="sutra-existing-toggle" onClick={() => setShowPrimaryDetails(!showPrimaryDetails)}>
                    <span>✎ Update person's details or reliability flag (व्यक्ति की जानकारी बदलें)</span>
                    <span>{showPrimaryDetails ? "▴ Hide" : "▾ Show"}</span>
                  </button>
                </>
              ) : (
                <>
                  <div className="sutra-profile-banner">
                    <div className="sutra-profile-banner-left">
                      <div className="sutra-profile-banner-icon">📋</div>
                      <div>
                        <h3>Complete Contact Information (जानकारी पूरी करें)</h3>
                        <p>No problem reported. Please fill in any missing details below.</p>
                      </div>
                    </div>
                    <span className={`sutra-missing-pill ${countMissingFields(activeContact) === 0 ? "complete" : ""}`}>
                      {countMissingFields(activeContact) === 0 ? "All Details Complete ✓" : `${countMissingFields(activeContact)} details needed`}
                    </span>
                  </div>
                </>
              )}

              {(!call.has_problem || showPrimaryDetails) && (
                <>
                  <div className="sutra-flag-section">
                    <div className="sutra-flag-header">
                      <span>How reliable is this contact? (व्यक्ति कैसा है?)</span>
                      {!activeContact.flag ? <span className="badge-missing">NOT CHECKED</span> : <span className="badge-present">SAVED: {activeContact.flag}</span>}
                    </div>
                    <div className="sutra-flag-pills">
                      <button type="button" className={`flag-btn ${sutraForm.flag === "Reliable" ? "active reliable" : ""}`} onClick={() => setSutraForm({ ...sutraForm, flag: sutraForm.flag === "Reliable" ? "" : "Reliable" })}>
                        ✓ Reliable (भरोसेमंद)
                      </button>
                      <button type="button" className={`flag-btn ${sutraForm.flag === "Doubtful" ? "active doubtful" : ""}`} onClick={() => setSutraForm({ ...sutraForm, flag: sutraForm.flag === "Doubtful" ? "" : "Doubtful" })}>
                        ? Doubtful (संदेहास्पद)
                      </button>
                      <button type="button" className={`flag-btn ${sutraForm.flag === "Unreliable" ? "active unreliable" : ""}`} onClick={() => setSutraForm({ ...sutraForm, flag: sutraForm.flag === "Unreliable" ? "" : "Unreliable" })}>
                        ✕ Unreliable (अविश्वसनीय)
                      </button>
                      <button type="button" className={`flag-btn ${showCustomFlag || (!["Reliable", "Doubtful", "Unreliable", ""].includes(sutraForm.flag)) ? "active neutral" : ""}`} onClick={() => setShowCustomFlag(!showCustomFlag)}>
                        ✎ Custom (अन्य)
                      </button>
                    </div>
                    {(showCustomFlag || (!["Reliable", "Doubtful", "Unreliable", ""].includes(sutraForm.flag))) && (
                      <input type="text" className="sutra-field-input" placeholder="Type custom status..." value={sutraForm.flag} onChange={(e) => setSutraForm({ ...sutraForm, flag: e.target.value })} />
                    )}
                  </div>

                  <div className="sutra-section-title">
                    <span>Contact Details (व्यक्ति की जानकारी)</span>
                    <small>Fill empty fields to save to records</small>
                  </div>

                  <div className="sutra-fields-grid">
                    <div className="sutra-field-box">
                      <div className="sutra-field-label-row"><span>Father's Name (पिता का नाम)</span>{!activeContact.fathers_name ? <span className="badge-missing">NOT FILLED</span> : <span className="badge-present">SAVED</span>}</div>
                      <input type="text" className={`sutra-field-input ${!activeContact.fathers_name ? "input-missing" : ""}`} placeholder="e.g. Ramesh Singh" value={sutraForm.fathers_name} onChange={(e) => setSutraForm({ ...sutraForm, fathers_name: e.target.value })} />
                    </div>
                    <div className="sutra-field-box">
                      <div className="sutra-field-label-row"><span>Age in Years (उम्र)</span>{activeContact.age == null ? <span className="badge-missing">NOT FILLED</span> : <span className="badge-present">SAVED</span>}</div>
                      <input type="number" min="18" max="120" className={`sutra-field-input ${activeContact.age == null ? "input-missing" : ""}`} placeholder="e.g. 38" value={sutraForm.age} onChange={(e) => setSutraForm({ ...sutraForm, age: e.target.value })} />
                    </div>
                    <div className="sutra-field-box">
                      <div className="sutra-field-label-row"><span>Voter ID Card No (वोटर कार्ड नंबर)</span>{!activeContact.epic_id ? <span className="badge-missing">NOT FILLED</span> : <span className="badge-present">SAVED</span>}</div>
                      <input type="text" className={`sutra-field-input ${!activeContact.epic_id ? "input-missing" : ""}`} placeholder="e.g. WDF1234567" value={sutraForm.epic_id} onChange={(e) => setSutraForm({ ...sutraForm, epic_id: e.target.value })} />
                    </div>
                    <div className="sutra-field-box">
                      <div className="sutra-field-label-row"><span>WhatsApp / Mobile (व्हाट्सएप नंबर)</span>{!activeContact.social_media ? <span className="badge-missing">NOT FILLED</span> : <span className="badge-present">SAVED</span>}</div>
                      <input type="text" className={`sutra-field-input ${!activeContact.social_media ? "input-missing" : ""}`} placeholder="WhatsApp number or Facebook" value={sutraForm.social_media} onChange={(e) => setSutraForm({ ...sutraForm, social_media: e.target.value })} />
                    </div>
                  </div>

                  {!call.has_problem && (
                    <>
                      <button type="button" className="sutra-existing-toggle" onClick={() => setShowPrimaryDetails(!showPrimaryDetails)}>
                        <span>✎ Edit Name or Phone (नाम या फ़ोन बदलें)</span>
                        <span>{showPrimaryDetails ? "▴ Hide" : "▾ Show"}</span>
                      </button>

                      {showPrimaryDetails && (
                        <div className="sutra-fields-grid">
                          <div className="sutra-field-box">
                            <div className="sutra-field-label-row"><span>Full Name (पूरा नाम)</span><span className="badge-present">SAVED</span></div>
                            <input type="text" className="sutra-field-input" value={sutraForm.name} onChange={(e) => setSutraForm({ ...sutraForm, name: e.target.value })} required />
                          </div>
                          <div className="sutra-field-box">
                            <div className="sutra-field-label-row"><span>Phone Number (फ़ोन नंबर)</span><span className="badge-present">SAVED</span></div>
                            <input type="text" className="sutra-field-input" value={sutraForm.phone} onChange={(e) => setSutraForm({ ...sutraForm, phone: e.target.value })} required />
                          </div>
                        </div>
                      )}

                      <div className="sutra-db-sync-row">
                        <label className="sutra-sync-label">
                          <input type="checkbox" checked={updateSutra} onChange={(e) => setUpdateSutra(e.target.checked)} />
                          <span>Save newly filled details to profile</span>
                        </label>
                        <button type="button" className="sutra-quick-update-btn" disabled={busy} onClick={directUpdateSutra}>
                          Save Profile Now ↗
                        </button>
                      </div>

                      <label>Call Remarks / Notes (बातचीत की मुख्य बातें) <em>Optional</em><textarea rows="2" placeholder="Any points from your conversation..." value={call.feedback} onChange={(e) => setCall({ ...call, feedback: e.target.value })} /></label>
                    </>
                  )}
                </>
              )}

              <div className="sutra-change-village-wrap">
                <button type="button" className="sutra-existing-toggle" onClick={toggleChangeVillage}>
                  <span>🏘️ Change Village (गाँव बदलें){activeContact.village_name ? ` — ${activeContact.village_name}` : ""}</span>
                  <span>{showChangeVillage ? "▴ Hide" : "▾ Change"}</span>
                </button>
                {showChangeVillage && (
                  <div className="sutra-change-village-box">
                    <select
                      className="sutra-field-input"
                      value={editVillageId}
                      disabled={loadingModalVillages || busy}
                      onChange={(e) => setEditVillageId(e.target.value)}
                    >
                      <option value="">
                        {loadingModalVillages ? "Loading villages…" : "-- Select Village --"}
                      </option>
                      {modalVillages.map((v) => (
                        <option key={v.village_id} value={v.village_id}>
                          {v.name}{v.contact_count != null ? ` (${v.contact_count})` : ""}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="sutra-quick-update-btn"
                      disabled={busy || loadingModalVillages || !editVillageId || Number(editVillageId) === activeContact.village_id}
                      onClick={saveContactVillage}
                    >
                      Save Village
                    </button>
                    <button
                      type="button"
                      className="sutra-quick-update-btn"
                      disabled={busy || addingVillage || !(activeContact.ac_no || acNo)}
                      onClick={() => {
                        setShowAddVillage((prev) => !prev);
                        setNewVillageName("");
                      }}
                    >
                      + Add Village
                    </button>
                  </div>
                )}
                {showChangeVillage && showAddVillage && (
                  <div className="sutra-change-village-box">
                    <input
                      type="text"
                      className="sutra-field-input"
                      placeholder="Enter new village name…"
                      value={newVillageName}
                      disabled={addingVillage}
                      onChange={(e) => setNewVillageName(e.target.value)}
                    />
                    <button
                      type="button"
                      className="sutra-quick-update-btn"
                      disabled={addingVillage || !newVillageName.trim()}
                      onClick={async () => {
                        const created = await createVillageForAc(activeContact.ac_no || acNo, newVillageName);
                        if (created) {
                          setEditVillageId(String(created.village_id));
                          setNewVillageName("");
                          setShowAddVillage(false);
                        }
                      }}
                    >
                      {addingVillage ? "Saving…" : "Save"}
                    </button>
                    <button
                      type="button"
                      className="caller-cancel"
                      disabled={addingVillage}
                      onClick={() => {
                        setShowAddVillage(false);
                        setNewVillageName("");
                      }}
                    >
                      Cancel
                    </button>
                  </div>
                )}
              </div>

              {pageError && <div className="caller-error" role="alert">{pageError}</div>}
              <div className="caller-form-actions">
                <button type="button" className="caller-cancel" onClick={() => setActiveContact(null)}>Cancel</button>
                <button className="caller-primary" disabled={busy}>
                  {busy ? "Saving…" : (!call.has_problem ? "Save Call & Info" : "Save Call Details")}
                  <span>→</span>
                </button>
              </div>
            </form>
          </section>
        </div>
      )}

      {/* Add New Sampark Sutra Modal */}
      {showAddModal && (
        <div className="caller-modal-scrim" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setShowAddModal(false); }}>
          <section className="caller-modal" role="dialog" aria-modal="true" style={{ width: "min(100%, 640px)" }}>
            <header className="caller-modal-header">
              <div>
                <div className="caller-kicker">NEW CONTACT</div>
                <h2>Add New Contact (नया संपर्क जोड़ें)</h2>
              </div>
              <button className="modal-close" onClick={() => setShowAddModal(false)}>×</button>
            </header>

            <form onSubmit={handleCreateContact} className="caller-call-form" style={{ marginTop: "12px" }}>
              <div className="sutra-fields-grid">
                <div className="sutra-field-box">
                  <div className="sutra-field-label-row"><span>Full Name (पूरा नाम) <em>Required *</em></span></div>
                  <input
                    type="text"
                    className="sutra-field-input"
                    placeholder="e.g. Ramesh Singh"
                    value={newContact.name}
                    onChange={(e) => setNewContact({ ...newContact, name: e.target.value })}
                    required
                  />
                </div>

                <div className="sutra-field-box">
                  <div className="sutra-field-label-row"><span>Mobile Number (मोबाइल नंबर) <em>Required *</em></span></div>
                  <input
                    type="tel"
                    className="sutra-field-input"
                    placeholder="10-digit mobile number"
                    value={newContact.phone}
                    onChange={(e) => setNewContact({ ...newContact, phone: e.target.value })}
                    pattern="[0-9]{10}"
                    title="Please enter a valid 10-digit mobile number"
                    required
                  />
                </div>

                <div className="sutra-field-box">
                  <div className="sutra-field-label-row"><span>Assembly (विधानसभा) <em>Required *</em></span></div>
                  <select
                    className="sutra-field-input"
                    value={newContact.ac_no}
                    onChange={(e) => {
                      const nextAc = e.target.value;
                      setNewContact({ ...newContact, ac_no: nextAc, village_id: "" });
                      if (!nextAc) setAddModalVillages([]);
                    }}
                    required
                  >
                    <option value="">-- Select Assembly --</option>
                    {assemblies.map((a) => (
                      <option key={a.ac_no} value={a.ac_no}>{a.name}</option>
                    ))}
                  </select>
                </div>

                <div className="sutra-field-box">
                  <div className="sutra-field-label-row">
                    <span>Village / Town (गाँव / कस्बा) <em>Required *</em></span>
                    <button
                      type="button"
                      className="sutra-quick-update-btn"
                      disabled={!newContact.ac_no || addingVillage}
                      onClick={() => {
                        setShowAddVillage((prev) => !prev);
                        setNewVillageName("");
                      }}
                    >
                      + Add Village
                    </button>
                  </div>
                  <select
                    className="sutra-field-input"
                    value={newContact.village_id}
                    disabled={!newContact.ac_no}
                    onChange={(e) => setNewContact({ ...newContact, village_id: e.target.value })}
                    required
                  >
                    <option value="">{newContact.ac_no ? "-- Select Village --" : "Select Assembly first"}</option>
                    {(addModalVillages.length ? addModalVillages : villages).map((v) => (
                      <option key={v.village_id} value={v.village_id}>{v.name}</option>
                    ))}
                  </select>
                  {showAddVillage && newContact.ac_no && (
                    <div className="sutra-change-village-box" style={{ marginTop: "8px" }}>
                      <input
                        type="text"
                        className="sutra-field-input"
                        placeholder="Enter new village name…"
                        value={newVillageName}
                        disabled={addingVillage}
                        onChange={(e) => setNewVillageName(e.target.value)}
                      />
                      <button
                        type="button"
                        className="sutra-quick-update-btn"
                        disabled={addingVillage || !newVillageName.trim()}
                        onClick={async () => {
                          const created = await createVillageForAc(newContact.ac_no, newVillageName);
                          if (created) {
                            setNewContact((prev) => ({ ...prev, village_id: String(created.village_id) }));
                            setNewVillageName("");
                            setShowAddVillage(false);
                          }
                        }}
                      >
                        {addingVillage ? "Saving…" : "Save"}
                      </button>
                      <button
                        type="button"
                        className="caller-cancel"
                        disabled={addingVillage}
                        onClick={() => {
                          setShowAddVillage(false);
                          setNewVillageName("");
                        }}
                      >
                        Cancel
                      </button>
                    </div>
                  )}
                </div>

                <div className="sutra-field-box">
                  <div className="sutra-field-label-row"><span>Father's Name (पिता का नाम)</span></div>
                  <input
                    type="text"
                    className="sutra-field-input"
                    placeholder="e.g. Sohan Lal"
                    value={newContact.fathers_name}
                    onChange={(e) => setNewContact({ ...newContact, fathers_name: e.target.value })}
                  />
                </div>

                <div className="sutra-field-box">
                  <div className="sutra-field-label-row"><span>Age in Years (उम्र)</span></div>
                  <input
                    type="number"
                    min="18"
                    max="120"
                    className="sutra-field-input"
                    placeholder="e.g. 42"
                    value={newContact.age}
                    onChange={(e) => setNewContact({ ...newContact, age: e.target.value })}
                  />
                </div>

                <div className="sutra-field-box">
                  <div className="sutra-field-label-row"><span>Voter ID Card No (वोटर कार्ड नंबर)</span></div>
                  <input
                    type="text"
                    className="sutra-field-input"
                    placeholder="e.g. WDF1234567"
                    value={newContact.epic_id}
                    onChange={(e) => setNewContact({ ...newContact, epic_id: e.target.value })}
                  />
                </div>

                <div className="sutra-field-box">
                  <div className="sutra-field-label-row"><span>WhatsApp / Social Media (व्हाट्सएप)</span></div>
                  <input
                    type="text"
                    className="sutra-field-input"
                    placeholder="WhatsApp number or handle"
                    value={newContact.social_media}
                    onChange={(e) => setNewContact({ ...newContact, social_media: e.target.value })}
                  />
                </div>
              </div>

              <div className="sutra-flag-section">
                <div className="sutra-flag-header">
                  <span>How reliable is this contact? (व्यक्ति कैसा है?)</span>
                </div>
                <div className="sutra-flag-pills">
                  {["Reliable", "Doubtful", "Unreliable"].map((fl) => (
                    <button
                      type="button"
                      key={fl}
                      className={`flag-btn ${newContact.flag === fl ? `active ${fl.toLowerCase()}` : ""}`}
                      onClick={() => setNewContact({ ...newContact, flag: newContact.flag === fl ? "" : fl })}
                    >
                      {fl === "Reliable" ? "✓ Reliable (भरोसेमंद)" : fl === "Doubtful" ? "? Doubtful (संदेहास्पद)" : "✕ Unreliable (अविश्वसनीय)"}
                    </button>
                  ))}
                  <button
                    type="button"
                    className={`flag-btn ${!["Reliable", "Doubtful", "Unreliable", ""].includes(newContact.flag) ? "active neutral" : ""}`}
                    onClick={() => { if (["Reliable", "Doubtful", "Unreliable"].includes(newContact.flag)) setNewContact({ ...newContact, flag: "Neutral" }); }}
                  >
                    ✎ Custom (अन्य)
                  </button>
                </div>
              </div>

              {pageError && <div className="caller-error" role="alert">{pageError}</div>}

              <div className="caller-form-actions">
                <button type="button" className="caller-cancel" onClick={() => setShowAddModal(false)}>Cancel</button>
                <button className="caller-primary" disabled={busy}>
                  {busy ? "Saving…" : "Save Contact"}
                  <span>→</span>
                </button>
              </div>
            </form>
          </section>
        </div>
      )}

      {/* Delete Contact Confirmation Modal */}
      {contactToDelete && (
        <div className="caller-modal-scrim" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setContactToDelete(null); }}>
          <section className="caller-modal" role="dialog" aria-modal="true" style={{ width: "min(100%, 480px)" }}>
            <header className="caller-modal-header">
              <div>
                <div className="caller-kicker" style={{ color: "#c53434" }}>DELETE CONTACT</div>
                <h2>Remove Contact (संपर्क हटाएं)</h2>
              </div>
              <button className="modal-close" onClick={() => setContactToDelete(null)}>×</button>
            </header>

            <div className="delete-confirm-box">
              <strong>Are you sure you want to remove this contact?</strong>
              <p style={{ margin: "4px 0 0" }}>
                <b>{contactToDelete.name}</b> ({contactToDelete.phone}) from {contactToDelete.village_name || "Village"} ({contactToDelete.ac_name || "Assembly"}).
              </p>
            </div>

            <label style={{ fontSize: "10.5px", fontWeight: "650", color: "#3e5264", display: "flex", flexDirection: "column", gap: "6px" }}>
              Reason for removing (हटाने का कारण) <em>Optional</em>
              <input
                type="text"
                className="sutra-field-input"
                placeholder="e.g. Wrong number / Number not working / Shifted"
                value={deleteReason}
                onChange={(e) => setDeleteReason(e.target.value)}
              />
            </label>

            {pageError && <div className="caller-error" role="alert" style={{ marginTop: "10px" }}>{pageError}</div>}

            <div className="caller-form-actions" style={{ marginTop: "16px" }}>
              <button type="button" className="caller-cancel" onClick={() => setContactToDelete(null)}>Cancel</button>
              <button className="caller-danger-btn" disabled={busy} onClick={handleDeleteContact}>
                {busy ? "Removing…" : "Yes, Remove Contact"}
              </button>
            </div>
          </section>
        </div>
      )}

      {/* Audit Trail Modal */}
      {showAuditModal && (
        <div className="caller-modal-scrim" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setShowAuditModal(false); }}>
          <section className="caller-modal" role="dialog" aria-modal="true" style={{ width: "min(100%, 720px)" }}>
            <header className="caller-modal-header">
              <div>
                <div className="caller-kicker">CHANGE LOG & AUDIT TRAIL</div>
                <h2>Sampark Sutra Activity History</h2>
              </div>
              <button className="modal-close" onClick={() => setShowAuditModal(false)}>×</button>
            </header>

            <div className="audit-filter-pills" style={{ marginTop: "10px" }}>
              {["", "CREATED", "UPDATED", "DELETED"].map((action) => (
                <button
                  key={action}
                  className={`audit-filter-pill ${auditActionFilter === action ? "active" : ""}`}
                  onClick={() => openAuditTrail(action)}
                >
                  {action === "" ? "All actions" : action === "CREATED" ? "+ Added" : action === "UPDATED" ? "✎ Updated" : "✕ Removed"}
                </button>
              ))}
            </div>

            {auditError && (
              <div className="caller-error" role="alert" style={{ marginBottom: "10px" }}>
                {auditError}
              </div>
            )}

            {auditLoading ? (
              <div className="past-calls-loading">Loading audit records…</div>
            ) : (
              <div className="audit-list">
                {auditLogs.length ? auditLogs.map((log) => (
                  <article className="audit-item" key={log.log_id}>
                    <div className="audit-item-top">
                      <span className={`audit-item-badge ${log.action.toLowerCase()}`}>
                        {log.action === "CREATED" ? "+ ADDED" : log.action === "UPDATED" ? "✎ UPDATED" : "✕ REMOVED"}
                      </span>
                      <span className="audit-user-time">By <b>{log.username}</b> · <time>{log.time_formatted}</time></span>
                    </div>

                    <div className="audit-item-title">{log.contact_name} {log.contact_phone && `(${log.contact_phone})`}</div>

                    {log.details && (
                      <div className="audit-item-detail">
                        {log.action === "UPDATED" && log.details.changes ? (
                          <div>
                            {Object.entries(log.details.changes).map(([k, v]) => (
                              <span key={k} style={{ display: "inline-block", marginRight: "10px" }}>
                                <b>{k}</b>: {String(v.before || "none")} → <b>{String(v.after)}</b>
                              </span>
                            ))}
                          </div>
                        ) : log.action === "DELETED" ? (
                          <div>{log.details.reason ? `Reason: ${log.details.reason}` : "Contact removed from roster"}</div>
                        ) : (
                          <div>New contact added to roster (AC #{log.ac_no})</div>
                        )}
                      </div>
                    )}
                  </article>
                )) : !auditError ? (
                  <div className="past-calls-empty">
                    <span>ℹ</span>
                    <span>No audit log records found for this filter.</span>
                  </div>
                ) : null}
              </div>
            )}

            <div className="caller-form-actions" style={{ marginTop: "14px" }}>
              <button type="button" className="caller-cancel" onClick={() => setShowAuditModal(false)}>Close</button>
            </div>
          </section>
        </div>
      )}
    </main>
  );
}
