import { useMemo } from "react";
import { Link } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listBoundaries, listConstituencies } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

async function fetchBoundariesPage() {
  const [boundaries, acs] = await Promise.all([
    listBoundaries({ page: 1, page_size: 100 }),
    listConstituencies({ page: 1, page_size: 100 }),
  ]);
  return { boundaries, acs };
}

export default function BoundariesPage() {
  const { data, loading, error, reload } = useRootAdminResource(fetchBoundariesPage, "boundaries", {
    subscribeMock: false,
  });
  const { pushToast } = useRootAdminToast();

  const boundaries = data?.boundaries?.items ?? EMPTY_ROWS;
  const acs = data?.acs?.items ?? EMPTY_ROWS;

  const enriched = useMemo(
    () =>
      boundaries.map((b) => ({
        ...b,
        village_name: b.village_name || (b.village_id ? `Village #${b.village_id}` : null),
        ac_name: b.ac_name || (b.ac_no ? `AC ${b.ac_no}` : "Unassigned"),
        geom_type: b.geom_type || "Unknown",
        vertex_count: b.vertex_count ?? "—",
        area_sq_km:
          b.area_sq_km != null && Number.isFinite(Number(b.area_sq_km))
            ? Number(b.area_sq_km).toFixed(3)
            : "—",
        is_valid: b.is_valid,
      })),
    [boundaries]
  );

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.ac_no && filters.ac_no !== "ALL" && String(row.ac_no) !== filters.ac_no) {
        return false;
      }
      if (filters.link === "UNLINKED" && row.village_id) return false;
      if (filters.link === "LINKED" && !row.village_id) return false;
      return true;
    },
    []
  );

  const table = useTableState(enriched, {
    initialSortKey: "objectid",
    initialSortDir: "asc",
    searchFields: ["name", "alternate_name", "objectid", "v_lgd", "village_name", "ac_name"],
    getRowId: (r) => r.objectid,
    filterPredicate,
  });

  const columns = [
    { key: "objectid", label: "objectid", sortable: true, render: (r) => <span className="ra-code">#{r.objectid}</span> },
    {
      key: "name",
      label: "Boundary Parcel",
      sortable: true,
      render: (r) => (
        <div>
          <strong>{r.name}</strong>
          {r.alternate_name && (
            <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>alt: {r.alternate_name}</div>
          )}
        </div>
      ),
    },
    { key: "ac_name", label: "AC", sortable: true },
    {
      key: "village_name",
      label: "Linked Village (village_id)",
      render: (r) =>
        r.village_name ? (
          <StatusBadge tone="success">{r.village_name}</StatusBadge>
        ) : (
          <StatusBadge tone="danger">Unlinked (NULL)</StatusBadge>
        ),
    },
    {
      key: "geom_type",
      label: "Geometry",
      render: (r) => (
        <div>
          <StatusBadge tone="info">{r.geom_type}</StatusBadge>
          <span style={{ marginLeft: "6px", fontSize: "11px", color: "var(--ra-text-muted)" }}>
            {r.vertex_count} pts · {r.area_sq_km} km²
          </span>
        </div>
      ),
    },
    {
      key: "is_valid",
      label: "SRID 4326 Check",
      render: (r) => (
        <StatusBadge tone={r.is_valid ? "success" : r.is_valid === false ? "danger" : "warning"}>
          {r.is_valid ? "Valid" : r.is_valid === false ? "Invalid" : "Unknown"}
        </StatusBadge>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <Link to={`/root-admin/geography/boundaries/${r.objectid}/edit`} className="ra-btn ra-btn-sm ra-btn-primary">
          Open GIS Viewer
        </Link>
      ),
    },
  ];

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>GIS Boundaries</h1>
          <p>
            Read-only Phase 1 inspection of <span className="ra-code">village_boundaries</span> metadata
            (SRID 4326). List responses never include full GeoJSON payloads.
          </p>
        </div>
        <div className="ra-page-actions">
          <button
            type="button"
            className="ra-btn"
            disabled
            title="Full GeoJSON export is disabled in Phase 1 list views (no geometry blobs)."
            onClick={() =>
              pushToast("GeoJSON export disabled in Phase 1 — open a boundary for preview geometry.", {
                type: "warning",
              })
            }
          >
            Export GeoJSON
          </button>
          <button
            type="button"
            className="ra-btn ra-btn-primary"
            disabled
            title="GIS boundary create is disabled in Phase 1 (read-only)."
          >
            New Boundary Parcel
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search boundary name, objectid, v_lgd, or village..."
        onReset={table.resetFilters}
        filters={[
          {
            key: "ac_no",
            label: "Filter by AC",
            value: table.filters.ac_no || "ALL",
            onChange: (v) => table.setFilter("ac_no", v),
            options: [
              { value: "ALL", label: "All Constituencies" },
              ...acs.map((a) => ({ value: String(a.ac_no), label: `AC ${a.ac_no} · ${a.name}` })),
            ],
          },
          {
            key: "link",
            label: "Filter by village link",
            value: table.filters.link || "ALL",
            onChange: (v) => table.setFilter("link", v),
            options: [
              { value: "ALL", label: "All Link States" },
              { value: "LINKED", label: "Linked to Village" },
              { value: "UNLINKED", label: "Unlinked (Missing FK)" },
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.objectid}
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
