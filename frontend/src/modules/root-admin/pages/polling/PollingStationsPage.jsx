import { useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listPollingData, savePollingStation } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function PollingStationsPage() {
  const { data, loading, error, reload } = useRootAdminResource(listPollingData);
  const { pushToast } = useRootAdminToast();

  const stations = data?.pollingStations ?? EMPTY_ROWS;
  const booths = data?.electionBooths ?? EMPTY_ROWS;
  const acs = data?.acs ?? EMPTY_ROWS;

  const enriched = useMemo(() => {
    const acMap = new Map(acs.map((a) => [a.ac_no, a.name]));
    return stations.map((ps) => {
      const coords = ps.location?.coordinates;
      return {
        ...ps,
        ac_name: acMap.get(ps.ac_no) || `AC ${ps.ac_no}`,
        linked_booths: booths.filter((b) => b.ps_id === ps.ps_id).length,
        has_coords: Array.isArray(coords) && coords.length >= 2,
        lat: coords?.[1] ?? null,
        lng: coords?.[0] ?? null,
      };
    });
  }, [stations, booths, acs]);

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.ac_no && filters.ac_no !== "ALL" && String(row.ac_no) !== filters.ac_no) {
        return false;
      }
      if (filters.coords === "MISSING" && row.has_coords) return false;
      if (filters.coords === "MAPPED" && !row.has_coords) return false;
      return true;
    },
    []
  );

  const table = useTableState(enriched, {
    initialSortKey: "ps_id",
    initialSortDir: "asc",
    searchFields: ["name", "station_code", "address", "ac_name", "identity_disambiguator", "ps_id"],
    getRowId: (r) => r.ps_id,
    filterPredicate,
  });

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({
    ps_id: "",
    ac_no: "",
    name: "",
    address: "",
    station_code: "",
    identity_disambiguator: "",
    lat: "",
    lng: "",
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  const openCreate = () => {
    setIsEdit(false);
    setForm({
      ps_id: "",
      ac_no: String(acs[0]?.ac_no || ""),
      name: "",
      address: "",
      station_code: "",
      identity_disambiguator: "",
      lat: "",
      lng: "",
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (row) => {
    setIsEdit(true);
    setForm({
      ps_id: String(row.ps_id),
      ac_no: String(row.ac_no),
      name: row.name,
      address: row.address || "",
      station_code: row.station_code || "",
      identity_disambiguator: row.identity_disambiguator || "",
      lat: row.lat !== null ? String(row.lat) : "",
      lng: row.lng !== null ? String(row.lng) : "",
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await savePollingStation(form, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} physical polling station "${form.name}".`);
      setDrawerOpen(false);
    } catch (err) {
      setFormError(err?.message || "Failed to save polling station.");
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    { key: "ps_id", label: "ps_id", sortable: true, render: (r) => <span className="ra-code">#{r.ps_id}</span> },
    {
      key: "name",
      label: "Physical Station Building",
      sortable: true,
      render: (r) => (
        <div>
          <strong>{r.name}</strong>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            {r.address || "No address"}
            {r.identity_disambiguator ? ` · disambig: ${r.identity_disambiguator}` : ""}
          </div>
        </div>
      ),
    },
    { key: "station_code", label: "station_code", render: (r) => (r.station_code ? <span className="ra-code">{r.station_code}</span> : <StatusBadge tone="warning">Missing</StatusBadge>) },
    { key: "ac_name", label: "AC", sortable: true },
    {
      key: "has_coords",
      label: "Coordinates (location)",
      render: (r) =>
        r.has_coords ? (
          <span className="ra-code">
            {r.lat.toFixed(4)}, {r.lng.toFixed(4)}
          </span>
        ) : (
          <StatusBadge tone="warning">Unmapped</StatusBadge>
        ),
    },
    {
      key: "linked_booths",
      label: "Election Booths",
      sortable: true,
      render: (r) => <StatusBadge tone="info">{r.linked_booths} booth(s)</StatusBadge>,
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEdit(r)}>
          Edit
        </button>
      ),
    },
  ];

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Physical Polling Stations</h1>
          <p>
            Manage physical polling station buildings (<span className="ra-code">polling_stations</span>) shared across election cycles.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Add Polling Station
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search station name, station_code, address, or AC..."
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
            key: "coords",
            label: "Filter by coordinates",
            value: table.filters.coords || "ALL",
            onChange: (v) => table.setFilter("coords", v),
            options: [
              { value: "ALL", label: "All Coordinates" },
              { value: "MAPPED", label: "Mapped Coordinates" },
              { value: "MISSING", label: "Missing Coordinates" },
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.ps_id}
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
        open={drawerOpen}
        title={isEdit ? `Edit Polling Station #${form.ps_id}` : "Create Physical Polling Station"}
        subtitle="Physical building entity separate from election-year booth numbers."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ps-ac">ac_no (FK → ac)</label>
          <select
            id="ra-ps-ac"
            className="ra-select"
            value={form.ac_no}
            onChange={(e) => setForm((p) => ({ ...p, ac_no: e.target.value }))}
            required
          >
            {acs.map((a) => (
              <option key={a.ac_no} value={a.ac_no}>
                AC {a.ac_no} · {a.name}
              </option>
            ))}
          </select>
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ps-name">name (Building Name)</label>
          <input
            id="ra-ps-name"
            className="ra-input"
            value={form.name}
            onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ps-addr">address</label>
          <input
            id="ra-ps-addr"
            className="ra-input"
            value={form.address}
            onChange={(e) => setForm((p) => ({ ...p, address: e.target.value }))}
          />
        </div>
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-ps-code">station_code (Unique)</label>
            <input
              id="ra-ps-code"
              className="ra-input"
              value={form.station_code}
              onChange={(e) => setForm((p) => ({ ...p, station_code: e.target.value }))}
              placeholder="e.g. PS-50-003"
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-ps-disamb">identity_disambiguator</label>
            <input
              id="ra-ps-disamb"
              className="ra-input"
              value={form.identity_disambiguator}
              onChange={(e) => setForm((p) => ({ ...p, identity_disambiguator: e.target.value }))}
            />
          </div>
        </div>
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-ps-lat">Latitude (WGS84)</label>
            <input
              id="ra-ps-lat"
              type="number"
              step="0.0001"
              className="ra-input"
              value={form.lat}
              onChange={(e) => setForm((p) => ({ ...p, lat: e.target.value }))}
              placeholder="29.044"
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-ps-lng">Longitude (WGS84)</label>
            <input
              id="ra-ps-lng"
              type="number"
              step="0.0001"
              className="ra-input"
              value={form.lng}
              onChange={(e) => setForm((p) => ({ ...p, lng: e.target.value }))}
              placeholder="77.196"
            />
          </div>
        </div>
      </FormDrawer>
    </div>
  );
}
