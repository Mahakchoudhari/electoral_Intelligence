import { useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportJsonFile } from "../../hooks/exportUtils.js";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listOperationsData } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function AuditLogsPage() {
  const { data, loading, error, reload } = useRootAdminResource(listOperationsData);
  const { pushToast } = useRootAdminToast();
  const [selectedEntry, setSelectedEntry] = useState(null);

  const logs = data?.auditLogs ?? EMPTY_ROWS;
  const uniqueEntityTypes = useMemo(
    () => Array.from(new Set(logs.map((l) => l.entity_type))).sort(),
    [logs]
  );

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.entity_type && filters.entity_type !== "ALL" && row.entity_type !== filters.entity_type) return false;
      if (filters.status && filters.status !== "ALL" && row.status !== filters.status) return false;
      return true;
    },
    []
  );

  const table = useTableState(logs, {
    initialSortKey: "timestamp",
    initialSortDir: "desc",
    searchFields: ["audit_id", "acting_admin", "action", "entity_type", "entity_label", "notes"],
    getRowId: (r) => r.audit_id,
    filterPredicate,
  });

  const columns = [
    {
      key: "timestamp",
      label: "Timestamp",
      sortable: true,
      render: (r) => <span style={{ whiteSpace: "nowrap" }}>{new Date(r.timestamp).toLocaleString()}</span>,
    },
    {
      key: "acting_admin",
      label: "Acting Admin",
      sortable: true,
      render: (r) => <span className="ra-code">{r.acting_admin}</span>,
    },
    { key: "action", label: "Action", sortable: true, render: (r) => <strong>{r.action}</strong> },
    {
      key: "entity_label",
      label: "Affected Entity",
      sortable: true,
      render: (r) => (
        <div>
          <div>{r.entity_label}</div>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            {r.entity_type} · #{r.entity_id}
          </div>
        </div>
      ),
    },
    {
      key: "status",
      label: "Status",
      sortable: true,
      render: (r) => (
        <StatusBadge tone={r.status === "SUCCESS" ? "success" : r.status === "WARNING" ? "warning" : "danger"}>
          {r.status}
        </StatusBadge>
      ),
    },
    {
      key: "diff",
      label: "Value Diff",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => setSelectedEntry(r)}>
          View Diff
        </button>
      ),
    },
  ];

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Simulated Audit Logs</h1>
          <p>
            Every mock CRUD, GIS edit, user block, password reset, and import confirmation appends an audit record here.
          </p>
        </div>
        <div className="ra-page-actions">
          <button
            type="button" disabled={loading || Boolean(error)}
            className="ra-btn"
            onClick={() => {
              exportJsonFile(table.filteredRows, "demo_root_admin_audit_logs.json");
              pushToast("Exported simulated audit logs JSON.");
            }}
          >
            Export Audit JSON
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search action, admin, entity, or notes..."
        onReset={table.resetFilters}
        filters={[
          {
            key: "entity_type",
            label: "Filter by entity type",
            value: table.filters.entity_type || "ALL",
            onChange: (v) => table.setFilter("entity_type", v),
            options: [
              { value: "ALL", label: "All Entity Types" },
              ...uniqueEntityTypes.map((t) => ({ value: t, label: t })),
            ],
          },
          {
            key: "status",
            label: "Filter by status",
            value: table.filters.status || "ALL",
            onChange: (v) => table.setFilter("status", v),
            options: [
              { value: "ALL", label: "All Statuses" },
              { value: "SUCCESS", label: "SUCCESS" },
              { value: "WARNING", label: "WARNING" },
              { value: "REJECTED", label: "REJECTED" },
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.audit_id}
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

      <FormDrawer
        open={Boolean(selectedEntry)}
        title={`Audit Entry · ${selectedEntry?.audit_id ?? ""}`}
        subtitle={`${selectedEntry?.action ?? ""} by ${selectedEntry?.acting_admin ?? ""}`}
        size="lg"
        onClose={() => setSelectedEntry(null)}
      >
        {selectedEntry && (
          <>
            <div>
              <strong>Affected Entity:</strong> {selectedEntry.entity_label} ({selectedEntry.entity_type} #{selectedEntry.entity_id})
            </div>
            <div>
              <strong>Timestamp:</strong> {new Date(selectedEntry.timestamp).toLocaleString()}
            </div>
            {selectedEntry.notes && (
              <div className="ra-alert ra-alert-info">{selectedEntry.notes}</div>
            )}
            <div className="ra-form-field">
              <span className="ra-form-label">Previous Value</span>
              <pre className="ra-json-box">
                {JSON.stringify(selectedEntry.previous_value, null, 2)}
              </pre>
            </div>
            <div className="ra-form-field">
              <span className="ra-form-label">Updated Value</span>
              <pre className="ra-json-box">
                {JSON.stringify(selectedEntry.updated_value, null, 2)}
              </pre>
            </div>
          </>
        )}
      </FormDrawer>
    </div>
  );
}
