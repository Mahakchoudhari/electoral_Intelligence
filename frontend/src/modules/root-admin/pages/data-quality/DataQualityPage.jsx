import { useCallback, useEffect, useEffectEvent, useState } from "react";
import { Link } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportRowsAsCsv } from "../../hooks/exportUtils.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import {
  exportDataQualityIssues,
  getDataQualitySummary,
  listDataQualityFilterOptions,
  listDataQualityIssues,
} from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];
const EMPTY_OPTIONS = {
  severities: ["ERROR", "WARNING", "INFO"],
  check_ids: [],
  entity_types: [],
  unsupported_checks: [],
};

export default function DataQualityPage() {
  const { pushToast } = useRootAdminToast();
  const [rows, setRows] = useState(EMPTY_ROWS);
  const [total, setTotal] = useState(0);
  const [summary, setSummary] = useState(null);
  const [schemaNotes, setSchemaNotes] = useState(null);
  const [filterOptions, setFilterOptions] = useState(EMPTY_OPTIONS);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [severityFilter, setSeverityFilter] = useState("ALL");
  const [checkIdFilter, setCheckIdFilter] = useState("ALL");
  const [entityTypeFilter, setEntityTypeFilter] = useState("ALL");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [reloadKey, setReloadKey] = useState(0);
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);

  const loadFilterOptions = useEffectEvent(async () => {
    try {
      const data = await listDataQualityFilterOptions();
      setFilterOptions({
        severities: data?.severities || EMPTY_OPTIONS.severities,
        check_ids: data?.check_ids || [],
        entity_types: data?.entity_types || [],
        unsupported_checks: data?.unsupported_checks || [],
      });
      if (data?.schema_notes) setSchemaNotes(data.schema_notes);
    } catch {
      // Filter dropdowns are secondary; list error surfaces separately.
    }
  });

  const loadSummary = useEffectEvent(async () => {
    try {
      const data = await getDataQualitySummary();
      setSummary(data);
    } catch {
      setSummary(null);
    }
  });

  const loadIssues = useEffectEvent(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await listDataQualityIssues({
        q: debouncedSearch || undefined,
        severity: severityFilter !== "ALL" ? severityFilter : undefined,
        check_id: checkIdFilter !== "ALL" ? checkIdFilter : undefined,
        entity_type: entityTypeFilter !== "ALL" ? entityTypeFilter : undefined,
        page,
        page_size: pageSize,
      });
      setRows(data?.items || []);
      setTotal(Number(data?.total || 0));
      setSchemaNotes(data?.schema_notes || null);
    } catch (err) {
      setRows([]);
      setTotal(0);
      setError(err?.message || "Failed to load data quality issues.");
    } finally {
      setLoading(false);
    }
  });

  useEffect(() => {
    loadFilterOptions();
    loadSummary();
  }, []);

  useEffect(() => {
    loadIssues();
  }, [
    debouncedSearch,
    severityFilter,
    checkIdFilter,
    entityTypeFilter,
    page,
    pageSize,
    reloadKey,
  ]);

  const reload = useCallback(() => {
    setReloadKey((k) => k + 1);
    loadSummary();
  }, []);

  const totalPages = Math.max(1, Math.ceil(total / pageSize) || 1);
  const metrics = summary?.metrics || {};
  const openCount = Number(metrics.open_quality_issues || total || 0);
  const errorCount = Number(metrics.error_quality_issues || 0);

  const handleExport = async () => {
    setExporting(true);
    try {
      const data = await exportDataQualityIssues({
        q: debouncedSearch || undefined,
        severity: severityFilter !== "ALL" ? severityFilter : undefined,
        check_id: checkIdFilter !== "ALL" ? checkIdFilter : undefined,
        entity_type: entityTypeFilter !== "ALL" ? entityTypeFilter : undefined,
        max_rows: 5000,
      });
      const items = data?.items || [];
      exportRowsAsCsv(
        items,
        [
          { key: "id", label: "issue_id" },
          { key: "check_id", label: "check_id" },
          { key: "severity", label: "severity" },
          { key: "category", label: "category" },
          { key: "entity_type", label: "entity_type" },
          { key: "entity_id", label: "entity_id" },
          { key: "entity_label", label: "entity_label" },
          { key: "description", label: "description" },
          { key: "recommendation", label: "recommendation" },
        ],
        "root_admin_data_quality_report.csv"
      );
      const truncated = data?.truncated ? ` (truncated at ${data.max_rows} of ${data.total})` : "";
      pushToast(`Exported ${items.length} finding(s)${truncated}.`);
    } catch (err) {
      pushToast(err?.message || "Export failed.", { type: "error" });
    } finally {
      setExporting(false);
    }
  };

  const resetFilters = () => {
    setSearch("");
    setDebouncedSearch("");
    setSeverityFilter("ALL");
    setCheckIdFilter("ALL");
    setEntityTypeFilter("ALL");
    setPage(1);
  };

  const columns = [
    {
      key: "severity",
      label: "Severity",
      sortable: false,
      render: (r) => (
        <StatusBadge tone={r.severity === "ERROR" ? "danger" : r.severity === "WARNING" ? "warning" : "info"}>
          {r.severity}
        </StatusBadge>
      ),
    },
    {
      key: "category",
      label: "Category",
      sortable: false,
      render: (r) => <strong>{r.category}</strong>,
    },
    {
      key: "entity_label",
      label: "Affected Record",
      sortable: false,
      render: (r) => (
        <div>
          <div>{r.entity_label}</div>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            {r.entity_type} · {r.id}
          </div>
        </div>
      ),
    },
    {
      key: "description",
      label: "Diagnostic Finding",
      sortable: false,
      render: (r) => (
        <div>
          <div>{r.description}</div>
          {r.recommendation ? (
            <div style={{ fontSize: "11px", color: "var(--ra-text-muted)", marginTop: 4 }}>
              {r.recommendation}
            </div>
          ) : null}
        </div>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <Link to={r.target_route || "/root-admin"} className="ra-btn ra-btn-sm">
          Go to Entity
        </Link>
      ),
    },
  ];

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Data Quality & Integrity</h1>
          <p>
            Live schema-backed checks computed from the electoral database.{" "}
            <strong>{openCount}</strong> open findings ({errorCount} errors). Findings cannot be
            marked resolved — fix the underlying entity.
          </p>
          {schemaNotes?.unsupported_checks?.length ? (
            <p style={{ fontSize: "12px", color: "var(--ra-text-muted)", marginTop: 6 }}>
              Unsupported without schema changes:{" "}
              {schemaNotes.unsupported_checks.map((c) => c.check_id).join(", ")}.
            </p>
          ) : filterOptions.unsupported_checks?.length ? (
            <p style={{ fontSize: "12px", color: "var(--ra-text-muted)", marginTop: 6 }}>
              Unsupported without schema changes:{" "}
              {filterOptions.unsupported_checks.map((c) => c.check_id).join(", ")}.
            </p>
          ) : null}
        </div>
        <div className="ra-page-actions">
          <button
            type="button"
            disabled={loading || Boolean(error) || exporting}
            className="ra-btn"
            onClick={handleExport}
          >
            {exporting ? "Exporting…" : "Export Report CSV"}
          </button>
        </div>
      </div>

      <FilterBar
        search={search}
        onSearchChange={(v) => {
          setSearch(v);
          setPage(1);
        }}
        searchPlaceholder="Search issue category, entity, or diagnostic..."
        onReset={resetFilters}
        filters={[
          {
            key: "severity",
            label: "Filter by severity",
            value: severityFilter,
            onChange: (v) => {
              setSeverityFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Severities" },
              ...filterOptions.severities.map((s) => ({ value: s, label: s })),
            ],
          },
          {
            key: "check_id",
            label: "Filter by check",
            value: checkIdFilter,
            onChange: (v) => {
              setCheckIdFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Checks" },
              ...filterOptions.check_ids.map((id) => ({ value: id, label: id })),
            ],
          },
          {
            key: "entity_type",
            label: "Filter by entity",
            value: entityTypeFilter,
            onChange: (v) => {
              setEntityTypeFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Entity Types" },
              ...filterOptions.entity_types.map((t) => ({ value: t, label: t })),
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={rows}
        getRowId={(r) => r.id}
        loading={loading}
        error={error}
        onRetry={reload}
        page={page}
        totalPages={totalPages}
        pageSize={pageSize}
        totalItems={total}
        onPageChange={setPage}
        onPageSizeChange={(size) => {
          setPageSize(size);
          setPage(1);
        }}
      />
    </div>
  );
}
