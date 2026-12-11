import { useCallback, useEffect, useEffectEvent, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { exportJsonFile } from "../../hooks/exportUtils.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import {
  exportAuditLogs,
  getAuditLog,
  listAuditFilterOptions,
  listAuditLogs,
} from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];
const EMPTY_OPTIONS = { actors: [], actions: [], outcomes: ["SUCCESS", "REJECTED"] };

export default function AuditLogsPage() {
  const { pushToast } = useRootAdminToast();
  const [rows, setRows] = useState(EMPTY_ROWS);
  const [total, setTotal] = useState(0);
  const [schemaNotes, setSchemaNotes] = useState(null);
  const [filterOptions, setFilterOptions] = useState(EMPTY_OPTIONS);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [actorFilter, setActorFilter] = useState("ALL");
  const [actionFilter, setActionFilter] = useState("ALL");
  const [outcomeFilter, setOutcomeFilter] = useState("ALL");
  const [entityTypeFilter, setEntityTypeFilter] = useState("ALL");
  const [entityIdFilter, setEntityIdFilter] = useState("");
  const [debouncedEntityId, setDebouncedEntityId] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [reloadKey, setReloadKey] = useState(0);
  const [exporting, setExporting] = useState(false);

  const [inspectOpen, setInspectOpen] = useState(false);
  const [inspectLoading, setInspectLoading] = useState(false);
  const [inspectError, setInspectError] = useState("");
  const [inspectDetail, setInspectDetail] = useState(null);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedEntityId(entityIdFilter.trim()), 300);
    return () => clearTimeout(timer);
  }, [entityIdFilter]);

  const loadFilterOptions = useEffectEvent(async () => {
    try {
      const data = await listAuditFilterOptions();
      setFilterOptions({
        actors: data?.actors || [],
        actions: data?.actions || [],
        outcomes: data?.outcomes || ["SUCCESS", "REJECTED"],
      });
      if (data?.schema_notes) setSchemaNotes(data.schema_notes);
    } catch {
      // Filter dropdowns are secondary; list error surfaces separately.
    }
  });

  const loadLogs = useEffectEvent(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await listAuditLogs({
        q: debouncedSearch || undefined,
        acting_username: actorFilter !== "ALL" ? actorFilter : undefined,
        action: actionFilter !== "ALL" ? actionFilter : undefined,
        outcome: outcomeFilter !== "ALL" ? outcomeFilter : undefined,
        entity_type: entityTypeFilter !== "ALL" ? entityTypeFilter : undefined,
        entity_id: debouncedEntityId || undefined,
        page,
        page_size: pageSize,
      });
      setRows(data?.items || []);
      setTotal(Number(data?.total || 0));
      setSchemaNotes(data?.schema_notes || null);
    } catch (err) {
      setRows([]);
      setTotal(0);
      setError(err?.message || "Failed to load audit logs.");
    } finally {
      setLoading(false);
    }
  });

  useEffect(() => {
    loadFilterOptions();
  }, []);

  useEffect(() => {
    loadLogs();
  }, [
    debouncedSearch,
    actorFilter,
    actionFilter,
    outcomeFilter,
    entityTypeFilter,
    debouncedEntityId,
    page,
    pageSize,
    reloadKey,
  ]);

  const reload = useCallback(() => setReloadKey((k) => k + 1), []);
  const totalPages = Math.max(1, Math.ceil(total / pageSize) || 1);

  const openInspect = async (row) => {
    setInspectOpen(true);
    setInspectLoading(true);
    setInspectError("");
    setInspectDetail(null);
    try {
      const detail = await getAuditLog(row.audit_id);
      setInspectDetail(detail);
    } catch (err) {
      setInspectError(err?.message || "Failed to load audit entry.");
    } finally {
      setInspectLoading(false);
    }
  };

  const handleExport = async () => {
    setExporting(true);
    try {
      const data = await exportAuditLogs({
        q: debouncedSearch || undefined,
        acting_username: actorFilter !== "ALL" ? actorFilter : undefined,
        action: actionFilter !== "ALL" ? actionFilter : undefined,
        outcome: outcomeFilter !== "ALL" ? outcomeFilter : undefined,
        entity_type: entityTypeFilter !== "ALL" ? entityTypeFilter : undefined,
        entity_id: debouncedEntityId || undefined,
        max_rows: 5000,
      });
      const items = data?.items || [];
      exportJsonFile(items, "root_admin_audit_logs.json");
      const truncated = data?.truncated ? ` (truncated at ${data.max_rows} of ${data.total})` : "";
      pushToast(`Exported ${items.length} audit log(s)${truncated}.`);
    } catch (err) {
      pushToast(err?.message || "Export failed.");
    } finally {
      setExporting(false);
    }
  };

  const resetFilters = () => {
    setSearch("");
    setDebouncedSearch("");
    setActorFilter("ALL");
    setActionFilter("ALL");
    setOutcomeFilter("ALL");
    setEntityTypeFilter("ALL");
    setEntityIdFilter("");
    setDebouncedEntityId("");
    setPage(1);
  };

  const entityTypesFromRows = Array.from(
    new Set(rows.map((r) => r.entity_type).filter(Boolean))
  ).sort();

  const columns = [
    {
      key: "timestamp",
      label: "Timestamp",
      sortable: false,
      render: (r) => (
        <span style={{ whiteSpace: "nowrap" }}>
          {r.timestamp ? new Date(r.timestamp).toLocaleString() : "—"}
        </span>
      ),
    },
    {
      key: "acting_admin",
      label: "Acting Admin",
      sortable: false,
      render: (r) => <span className="ra-code">{r.acting_admin || r.acting_username}</span>,
    },
    {
      key: "action",
      label: "Action",
      sortable: false,
      render: (r) => <strong>{r.action}</strong>,
    },
    {
      key: "entity_label",
      label: "Affected Entity",
      sortable: false,
      render: (r) => (
        <div>
          <div>{r.entity_label || "—"}</div>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            {r.entity_type || "—"}
            {r.entity_id != null ? ` · #${r.entity_id}` : ""}
            {r.target_user_pid != null ? ` · pid ${r.target_user_pid}` : ""}
          </div>
        </div>
      ),
    },
    {
      key: "status",
      label: "Outcome",
      sortable: false,
      render: (r) => (
        <StatusBadge tone={r.outcome === "SUCCESS" || r.status === "SUCCESS" ? "success" : "danger"}>
          {r.outcome || r.status}
        </StatusBadge>
      ),
    },
    {
      key: "diff",
      label: "Details",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => openInspect(r)}>
          View
        </button>
      ),
    },
  ];

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Audit Logs</h1>
          <p>
            Read-only administrative audit trail from{" "}
            <span className="ra-code">root_admin_audit_logs</span>. Records are immutable through
            ordinary Root Admin APIs.
          </p>
        </div>
        <div className="ra-page-actions">
          <button
            type="button"
            className="ra-btn"
            disabled={loading || Boolean(error) || exporting}
            onClick={handleExport}
          >
            {exporting ? "Exporting…" : "Export Audit JSON"}
          </button>
        </div>
      </div>

      {schemaNotes?.mutations_allowed === false && (
        <div className="ra-alert ra-alert-info">
          {schemaNotes.mutations_disabled_reason ||
            "Audit log records cannot be edited or deleted through this console."}
        </div>
      )}

      <FilterBar
        search={search}
        onSearchChange={(v) => {
          setSearch(v);
          setPage(1);
        }}
        searchPlaceholder="Search action, admin, reason, or entity…"
        onReset={resetFilters}
        filters={[
          {
            key: "acting_username",
            label: "Acting admin",
            value: actorFilter,
            onChange: (v) => {
              setActorFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Admins" },
              ...filterOptions.actors.map((a) => ({ value: a, label: a })),
            ],
          },
          {
            key: "action",
            label: "Action",
            value: actionFilter,
            onChange: (v) => {
              setActionFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Actions" },
              ...filterOptions.actions.map((a) => ({ value: a, label: a })),
            ],
          },
          {
            key: "outcome",
            label: "Outcome",
            value: outcomeFilter,
            onChange: (v) => {
              setOutcomeFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Outcomes" },
              ...filterOptions.outcomes.map((o) => ({ value: o, label: o })),
            ],
          },
          {
            key: "entity_type",
            label: "Entity type",
            value: entityTypeFilter,
            onChange: (v) => {
              setEntityTypeFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Entity Types" },
              { value: "user", label: "user" },
              ...entityTypesFromRows
                .filter((t) => t !== "user")
                .map((t) => ({ value: t, label: t })),
            ],
          },
        ]}
        actions={(
          <div className="ra-search-wrap" style={{ minWidth: 160 }}>
            <input
              type="search"
              className="ra-input"
              value={entityIdFilter}
              onChange={(e) => {
                setEntityIdFilter(e.target.value);
                setPage(1);
              }}
              placeholder="Entity ID…"
              aria-label="Filter by entity_id"
            />
          </div>
        )}
      />

      <DataTable
        columns={columns}
        rows={rows}
        getRowId={(r) => r.audit_id}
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
        emptyTitle="No audit events"
        emptyDescription="No administrative audit events match the current filters."
      />

      <FormDrawer
        open={inspectOpen}
        title={`Audit Entry · ${inspectDetail?.audit_id ?? ""}`}
        subtitle={
          inspectDetail
            ? `${inspectDetail.action} by ${inspectDetail.acting_admin || inspectDetail.acting_username}`
            : ""
        }
        size="lg"
        onClose={() => {
          setInspectOpen(false);
          setInspectDetail(null);
          setInspectError("");
        }}
      >
        {inspectLoading && <div className="ra-alert ra-alert-info">Loading audit detail…</div>}
        {inspectError && <div className="ra-alert ra-alert-danger">{inspectError}</div>}
        {inspectDetail && (
          <>
            <div>
              <strong>Affected Entity:</strong>{" "}
              {inspectDetail.entity_label || "—"}{" "}
              ({inspectDetail.entity_type || "—"}
              {inspectDetail.entity_id != null ? ` #${inspectDetail.entity_id}` : ""})
            </div>
            <div>
              <strong>Timestamp:</strong>{" "}
              {inspectDetail.timestamp
                ? new Date(inspectDetail.timestamp).toLocaleString()
                : "—"}
            </div>
            <div>
              <strong>Outcome:</strong> {inspectDetail.outcome || inspectDetail.status}
            </div>
            {inspectDetail.target_user_pid != null && (
              <div>
                <strong>Target user pid:</strong> {inspectDetail.target_user_pid}
              </div>
            )}
            {(inspectDetail.reason || inspectDetail.notes) && (
              <div className="ra-alert ra-alert-info">
                {inspectDetail.reason || inspectDetail.notes}
              </div>
            )}
            <div className="ra-form-field">
              <span className="ra-form-label">Previous Value</span>
              <pre className="ra-json-box">
                {JSON.stringify(inspectDetail.previous_value, null, 2)}
              </pre>
            </div>
            <div className="ra-form-field">
              <span className="ra-form-label">Updated Value</span>
              <pre className="ra-json-box">
                {JSON.stringify(inspectDetail.updated_value, null, 2)}
              </pre>
            </div>
          </>
        )}
      </FormDrawer>
    </div>
  );
}
