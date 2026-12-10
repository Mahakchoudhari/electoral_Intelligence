import { useMemo } from "react";
import { Link } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportRowsAsCsv } from "../../hooks/exportUtils.js";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listOperationsData, resolveQualityIssue } from "../../services/rootAdminApi.js";

export default function DataQualityPage() {
  const { data, loading, error, reload } = useRootAdminResource(listOperationsData);
  const { pushToast } = useRootAdminToast();

  const issues = data?.qualityIssues || [];

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.severity && filters.severity !== "ALL" && row.severity !== filters.severity) return false;
      if (filters.state === "OPEN" && row.resolved) return false;
      if (filters.state === "RESOLVED" && !row.resolved) return false;
      return true;
    },
    []
  );

  const table = useTableState(issues, {
    initialSortKey: "severity",
    initialSortDir: "asc",
    searchFields: ["id", "category", "entity_label", "description", "entity_type"],
    getRowId: (r) => r.id,
    filterPredicate,
  });

  const handleResolve = async (issue) => {
    try {
      await resolveQualityIssue(issue.id);
      pushToast(`Marked ${issue.id} as reviewed in demonstration state.`);
    } catch (err) {
      pushToast(err?.message || "Failed to update issue.", { type: "error" });
    }
  };

  const handleExport = () => {
    exportRowsAsCsv(
      table.filteredRows,
      [
        { key: "id", label: "issue_id" },
        { key: "severity", label: "severity" },
        { key: "category", label: "category" },
        { key: "entity_type", label: "entity_type" },
        { key: "entity_label", label: "entity_label" },
        { key: "description", label: "description" },
        { key: "resolved", label: "resolved" },
      ],
      "demo_data_quality_report.csv"
    );
    pushToast("Exported synthetic Data Quality report CSV.");
  };

  const openCount = issues.filter((i) => !i.resolved).length;
  const errorCount = issues.filter((i) => !i.resolved && i.severity === "ERROR").length;

  const columns = [
    {
      key: "severity",
      label: "Severity",
      sortable: true,
      render: (r) => (
        <StatusBadge tone={r.severity === "ERROR" ? "danger" : r.severity === "WARNING" ? "warning" : "info"}>
          {r.severity}
        </StatusBadge>
      ),
    },
    { key: "category", label: "Category", sortable: true, render: (r) => <strong>{r.category}</strong> },
    {
      key: "entity_label",
      label: "Affected Record",
      sortable: true,
      render: (r) => (
        <div>
          <div>{r.entity_label}</div>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>{r.entity_type} · {r.id}</div>
        </div>
      ),
    },
    { key: "description", label: "Diagnostic Finding" },
    {
      key: "resolved",
      label: "Status",
      render: (r) => (
        <StatusBadge tone={r.resolved ? "success" : "warning"}>
          {r.resolved ? "Reviewed" : "Open"}
        </StatusBadge>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <div style={{ display: "flex", gap: "6px" }}>
          <Link to={r.target_route} className="ra-btn ra-btn-sm">
            Go to Entity
          </Link>
          {!r.resolved && (
            <button type="button" className="ra-btn ra-btn-sm ra-btn-primary" onClick={() => handleResolve(r)}>
              Mark Reviewed
            </button>
          )}
        </div>
      ),
    },
  ];

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Data Quality & Integrity</h1>
          <p>
            Live checks computed across mock relationships, geometries, booth numbers, and staging rows.{" "}
            <strong>{openCount}</strong> open ({errorCount} errors).
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" disabled={loading || Boolean(error)} className="ra-btn" onClick={handleExport}>
            Export Report CSV
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search issue category, entity, or diagnostic..."
        onReset={table.resetFilters}
        filters={[
          {
            key: "severity",
            label: "Filter by severity",
            value: table.filters.severity || "ALL",
            onChange: (v) => table.setFilter("severity", v),
            options: [
              { value: "ALL", label: "All Severities" },
              { value: "ERROR", label: "ERROR" },
              { value: "WARNING", label: "WARNING" },
              { value: "INFO", label: "INFO" },
            ],
          },
          {
            key: "state",
            label: "Filter by status",
            value: table.filters.state || "ALL",
            onChange: (v) => table.setFilter("state", v),
            options: [
              { value: "ALL", label: "All Statuses" },
              { value: "OPEN", label: "Open Only" },
              { value: "RESOLVED", label: "Reviewed Only" },
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.id}
        loading={loading && !data}
        error={error}
        onRetry={reload}
        sortKey={table.sortKey}
        sortDir={table.sortDir}
        onSort={table.toggleSort}
        page={table.page}
        totalPages={table.totalPages}
        pageSize={table.pageSize}
        totalItems={table.sortedRows.length}
        onPageChange={table.setPage}
        onPageSizeChange={table.setPageSize}
      />
    </div>
  );
}
