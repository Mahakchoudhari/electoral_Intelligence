import { useEffect, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import {
  CatalogActiveField,
  CatalogActiveStatus,
  CATALOG_ACTIVE_FILTER_OPTIONS,
} from "../../components/CatalogActiveStatus.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { useServerPagination } from "../../hooks/useServerPagination.js";
import { fetchCatalogPages } from "../../services/api/pagination.js";
import {
  listConstituencies,
  listPollingStations,
  listVillages,
  savePollingStation,
} from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function PollingStationsPage() {
  const { pushToast } = useRootAdminToast();
  const [acs, setAcs] = useState(EMPTY_ROWS);
  const [formLocalities, setFormLocalities] = useState(EMPTY_ROWS);
  const [search, setSearch] = useState("");
  const [acFilter, setAcFilter] = useState("ALL");
  const [coordsFilter, setCoordsFilter] = useState("ALL");
  const [activeFilter, setActiveFilter] = useState("ALL");

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({
    ps_id: "",
    ac_no: "",
    name: "",
    lat: "",
    lng: "",
    village_id: "",
    is_active: true,
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    fetchCatalogPages(listConstituencies, {})
      .then((data) => {
        if (active) setAcs(data.items || []);
      })
      .catch(() => {
        if (active) setAcs([]);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!drawerOpen || !form.ac_no) {
      setFormLocalities([]);
      return undefined;
    }
    let active = true;
    fetchCatalogPages(listVillages, { ac_no: form.ac_no })
      .then((data) => {
        if (active) setFormLocalities(data.items || []);
      })
      .catch(() => {
        if (active) setFormLocalities([]);
      });
    return () => {
      active = false;
    };
  }, [drawerOpen, form.ac_no]);

  const filterKey = `${search}|${acFilter}|${coordsFilter}|${activeFilter}`;
  const {
    rows,
    total,
    page,
    setPage,
    pageSize,
    setPageSize,
    totalPages,
    loading,
    error,
    reload,
  } = useServerPagination({
    filterKey,
    fetcher: ({ page: p, page_size }) =>
      listPollingStations({
        q: search || undefined,
        ac_no: acFilter !== "ALL" ? acFilter : undefined,
        has_coords: coordsFilter,
        is_active: activeFilter !== "ALL" ? activeFilter : undefined,
        page: p,
        page_size,
      }),
  });

  const openCreate = () => {
    setIsEdit(false);
    setForm({
      ps_id: "",
      ac_no: String(acs[0]?.ac_no || ""),
      name: "",
      lat: "",
      lng: "",
      village_id: "",
      is_active: true,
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
      lat: row.lat != null ? String(row.lat) : "",
      lng: row.lng != null ? String(row.lng) : "",
      had_coords: Boolean(row.has_coords),
      village_id: row.village_id != null ? String(row.village_id) : "",
      is_active: row.is_active !== false,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await savePollingStation(
        {
          ...form,
          clear_location: isEdit && form.had_coords && form.lat === "" && form.lng === "",
          clear_village_id: isEdit && form.village_id === "",
        },
        isEdit
      );
      pushToast(`${isEdit ? "Updated" : "Created"} physical polling station "${form.name}".`);
      setDrawerOpen(false);
      reload();
    } catch (err) {
      setFormError(err?.message || "Failed to save polling station.");
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    {
      key: "ps_id",
      label: "ps_id",
      sortable: false,
      render: (r) => <span className="ra-code">#{r.ps_id}</span>,
    },
    {
      key: "name",
      label: "Physical Station Building",
      sortable: false,
      render: (r) => (
        <div>
          <strong>{r.name}</strong>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            station_code / address unavailable in active schema
          </div>
        </div>
      ),
    },
    {
      key: "ac_name",
      label: "AC",
      sortable: false,
      render: (r) => r.ac_name || `AC ${r.ac_no}`,
    },
    {
      key: "village_name",
      label: "Locality",
      sortable: false,
      render: (r) =>
        r.village_id != null ? (
          <span>
            {r.village_name || "Locality"} <span className="ra-code">#{r.village_id}</span>
          </span>
        ) : (
          <StatusBadge tone="warning">Unlinked</StatusBadge>
        ),
    },
    {
      key: "has_coords",
      label: "Coordinates (location)",
      render: (r) =>
        r.has_coords ? (
          <span className="ra-code">
            {Number(r.lat).toFixed(4)}, {Number(r.lng).toFixed(4)}
          </span>
        ) : (
          <StatusBadge tone="warning">Unmapped</StatusBadge>
        ),
    },
    {
      key: "booth_count",
      label: "Election Booths",
      render: (r) => <StatusBadge tone="info">{r.booth_count} booth(s)</StatusBadge>,
    },
    {
      key: "is_active",
      label: "Status",
      render: (r) => <CatalogActiveStatus isActive={r.is_active} />,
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
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Physical Polling Stations</h1>
          <p>
            Manage physical polling station buildings (<span className="ra-code">polling_stations</span>
            ) linked to localities. Schema:{" "}
            <span className="ra-code">ps_id, ac_no, name, location, village_id</span>.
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
        search={search}
        onSearchChange={setSearch}
        searchPlaceholder="Search station name, ps_id, or AC..."
        onReset={() => {
          setSearch("");
          setAcFilter("ALL");
          setCoordsFilter("ALL");
          setActiveFilter("ALL");
        }}
        filters={[
          {
            key: "ac_no",
            label: "Filter by AC",
            value: acFilter,
            onChange: setAcFilter,
            options: [
              { value: "ALL", label: "All Constituencies" },
              ...acs.map((a) => ({ value: String(a.ac_no), label: `AC ${a.ac_no} · ${a.name}` })),
            ],
          },
          {
            key: "coords",
            label: "Filter by coordinates",
            value: coordsFilter,
            onChange: setCoordsFilter,
            options: [
              { value: "ALL", label: "All Coordinates" },
              { value: "MAPPED", label: "Mapped Coordinates" },
              { value: "MISSING", label: "Missing Coordinates" },
            ],
          },
          {
            key: "is_active",
            label: "Catalog status",
            value: activeFilter,
            onChange: setActiveFilter,
            options: CATALOG_ACTIVE_FILTER_OPTIONS,
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={rows}
        getRowId={(r) => r.ps_id}
        loading={loading}
        error={error}
        onRetry={reload}
        page={page}
        totalPages={totalPages}
        pageSize={pageSize}
        totalItems={total}
        onPageChange={setPage}
        onPageSizeChange={setPageSize}
      />

      <FormDrawer
        open={drawerOpen}
        title={isEdit ? `Edit Polling Station #${form.ps_id}` : "Create Physical Polling Station"}
        subtitle="Physical building entity. Unique per (ac_no, name). Optional locality link via village_id."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ps-ac">
            ac_no (FK → ac)
          </label>
          <select
            id="ra-ps-ac"
            className="ra-select"
            value={form.ac_no}
            onChange={(e) => setForm((p) => ({ ...p, ac_no: e.target.value, village_id: "" }))}
            required
            disabled={isEdit}
          >
            {acs.map((a) => (
              <option key={a.ac_no} value={a.ac_no}>
                AC {a.ac_no} · {a.name}
              </option>
            ))}
          </select>
          {isEdit ? (
            <div style={{ fontSize: "11px", color: "var(--ra-text-muted)", marginTop: 4 }}>
              Constituency reassignment is disabled to protect booth relationships.
            </div>
          ) : null}
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ps-name">
            name (Building Name)
          </label>
          <input
            id="ra-ps-name"
            className="ra-input"
            value={form.name}
            onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-ps-locality">
            village_id (FK → locality)
          </label>
          <select
            id="ra-ps-locality"
            className="ra-select"
            value={form.village_id}
            onChange={(e) => setForm((p) => ({ ...p, village_id: e.target.value }))}
          >
            <option value="">No locality linked</option>
            {formLocalities.map((v) => (
              <option key={v.village_id} value={v.village_id}>
                #{v.village_id} · {v.name}
                {v.locality_type ? ` (${v.locality_type})` : ""}
              </option>
            ))}
          </select>
        </div>
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-ps-lat">
              Latitude (WGS84)
            </label>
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
            <label className="ra-form-label" htmlFor="ra-ps-lng">
              Longitude (WGS84)
            </label>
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
        <CatalogActiveField
          id="ra-ps-active"
          checked={form.is_active}
          onChange={(is_active) => setForm((p) => ({ ...p, is_active }))}
        />
        <p style={{ fontSize: "12px", color: "var(--ra-text-muted)", margin: 0 }}>
          Clear both coordinates to remove location on save. Clear locality to unlink village_id.
        </p>
      </FormDrawer>
    </div>
  );
}
