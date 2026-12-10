import { useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listPollingData, saveElectionBooth } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function ElectionBoothsPage() {
  const { data, loading, error, reload } = useRootAdminResource(listPollingData);
  const { pushToast } = useRootAdminToast();

  const booths = data?.electionBooths ?? EMPTY_ROWS;
  const stations = data?.pollingStations ?? EMPTY_ROWS;
  const elections = data?.elections ?? EMPTY_ROWS;
  const acs = data?.acs ?? EMPTY_ROWS;
  const villages = data?.villages ?? EMPTY_ROWS;
  const wards = data?.urbanWards ?? EMPTY_ROWS;
  const boothHistory = data?.boothHistory || [];

  const enriched = useMemo(() => {
    const electionMap = new Map(elections.map((e) => [e.election_id, e]));
    const stationMap = new Map(stations.map((s) => [s.ps_id, s]));
    const acMap = new Map(acs.map((a) => [a.ac_no, a.name]));
    const villageMap = new Map(villages.map((v) => [v.village_id, v.name]));
    const wardMap = new Map(wards.map((w) => [w.ward_id, w.ward_name]));

    return booths.map((b) => {
      const el = electionMap.get(b.election_id);
      const ps = stationMap.get(b.ps_id);
      const locality =
        b.area_type === "RURAL"
          ? villageMap.get(b.village_id) || "Unmapped Village"
          : b.area_type === "URBAN"
            ? wardMap.get(b.ward_id) || "Unmapped Ward"
            : "Unmapped Locality";
      const coords = ps?.location?.coordinates;
      return {
        ...b,
        election_year: el?.election_year || "—",
        election_name: el?.election_name || `Election #${b.election_id}`,
        station_name: ps?.name || `Station #${b.ps_id}`,
        booth_display_name: b.station_name_override || ps?.name || `Booth #${b.booth_no}`,
        ac_name: acMap.get(b.ac_no) || `AC ${b.ac_no}`,
        locality_name: locality,
        coords_text: coords ? `${coords[1].toFixed(4)}, ${coords[0].toFixed(4)}` : "None",
      };
    });
  }, [booths, stations, elections, acs, villages, wards]);

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.election_id && filters.election_id !== "ALL" && String(row.election_id) !== filters.election_id) {
        return false;
      }
      if (filters.ac_no && filters.ac_no !== "ALL" && String(row.ac_no) !== filters.ac_no) {
        return false;
      }
      if (filters.area_type && filters.area_type !== "ALL" && row.area_type !== filters.area_type) {
        return false;
      }
      return true;
    },
    []
  );

  const table = useTableState(enriched, {
    initialSortKey: "booth_no",
    initialSortDir: "asc",
    searchFields: ["booth_no", "booth_display_name", "station_name", "locality_name", "ac_name", "election_year"],
    getRowId: (r) => r.booth_id,
    filterPredicate,
  });

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({
    booth_id: "",
    election_id: "",
    ac_no: "",
    ps_id: "",
    booth_no: "",
    area_type: "RURAL",
    village_id: "",
    ward_id: "",
    station_name_override: "",
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  const acStations = stations.filter((s) => String(s.ac_no) === String(form.ac_no));
  const acVillages = villages.filter((v) => String(v.ac_no) === String(form.ac_no));
  const acWards = wards.filter((w) => String(w.ac_no) === String(form.ac_no));

  const openCreate = () => {
    const defaultAc = String(acs[0]?.ac_no || "");
    const firstPs = stations.find((s) => String(s.ac_no) === defaultAc);
    setIsEdit(false);
    setForm({
      booth_id: "",
      election_id: String(elections[1]?.election_id || elections[0]?.election_id || ""),
      ac_no: defaultAc,
      ps_id: String(firstPs?.ps_id || ""),
      booth_no: "",
      area_type: "RURAL",
      village_id: "",
      ward_id: "",
      station_name_override: "",
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (row) => {
    setIsEdit(true);
    setForm({
      booth_id: String(row.booth_id),
      election_id: String(row.election_id),
      ac_no: String(row.ac_no),
      ps_id: String(row.ps_id),
      booth_no: String(row.booth_no),
      area_type: row.area_type || "UNKNOWN",
      village_id: row.village_id ? String(row.village_id) : "",
      ward_id: row.ward_id ? String(row.ward_id) : "",
      station_name_override: row.station_name_override || "",
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveElectionBooth(form, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} election booth #${form.booth_no}.`);
      setDrawerOpen(false);
    } catch (err) {
      setFormError(err?.message || "Failed to save election booth.");
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    { key: "booth_no", label: "booth_no", sortable: true, render: (r) => <span className="ra-code">#{r.booth_no}</span> },
    {
      key: "election_year",
      label: "Election Year",
      sortable: true,
      render: (r) => <StatusBadge tone="info">{r.election_year}</StatusBadge>,
    },
    {
      key: "booth_display_name",
      label: "Booth Name & Physical Building",
      sortable: true,
      render: (r) => (
        <div>
          <strong>{r.booth_display_name}</strong>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            Physical building: {r.station_name} (ps_id={r.ps_id})
          </div>
        </div>
      ),
    },
    { key: "ac_name", label: "AC", sortable: true },
    {
      key: "area_type",
      label: "Area & Locality",
      render: (r) => (
        <div>
          <StatusBadge
            tone={r.area_type === "RURAL" ? "success" : r.area_type === "URBAN" ? "info" : "warning"}
          >
            {r.area_type}
          </StatusBadge>{" "}
          <span style={{ fontSize: "12px" }}>{r.locality_name}</span>
        </div>
      ),
    },
    {
      key: "coords_text",
      label: "Coordinates",
      render: (r) => <span className="ra-code">{r.coords_text}</span>,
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
          <h1>Election Booths</h1>
          <p>
            Election-specific booth numbers (<span className="ra-code">election_booths</span>) linked to <span className="ra-code">elections</span>, <span className="ra-code">polling_stations</span>, and rural/urban localities.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Add Election Booth
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search booth_no, booth name, physical station, or locality..."
        onReset={table.resetFilters}
        filters={[
          {
            key: "election_id",
            label: "Filter by election",
            value: table.filters.election_id || "ALL",
            onChange: (v) => table.setFilter("election_id", v),
            options: [
              { value: "ALL", label: "All Elections" },
              ...elections.map((e) => ({ value: String(e.election_id), label: `${e.election_year} · ${e.election_type}` })),
            ],
          },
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
            key: "area_type",
            label: "Filter by area type",
            value: table.filters.area_type || "ALL",
            onChange: (v) => table.setFilter("area_type", v),
            options: [
              { value: "ALL", label: "All Area Types" },
              { value: "RURAL", label: "RURAL" },
              { value: "URBAN", label: "URBAN" },
              { value: "UNKNOWN", label: "UNKNOWN" },
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.booth_id}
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

      {boothHistory.length > 0 && (
        <section className="ra-card">
          <div className="ra-card-header">
            <h2>Cross-Election Booth Lineage (<span className="ra-code">booth_history</span>)</h2>
            <StatusBadge tone="neutral">{boothHistory.length} link(s)</StatusBadge>
          </div>
          <div className="ra-table-scroll">
            <table className="ra-table">
              <thead>
                <tr>
                  <th>old_booth_id</th>
                  <th>new_booth_id</th>
                  <th>change_type</th>
                  <th>match_confidence</th>
                  <th>remarks</th>
                </tr>
              </thead>
              <tbody>
                {boothHistory.map((h) => (
                  <tr key={h.history_id}>
                    <td><span className="ra-code">#{h.old_booth_id}</span></td>
                    <td><span className="ra-code">#{h.new_booth_id}</span></td>
                    <td><StatusBadge tone="info">{h.change_type}</StatusBadge></td>
                    <td>{h.match_confidence}</td>
                    <td>{h.remarks}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <FormDrawer
        open={drawerOpen}
        title={isEdit ? `Edit Election Booth #${form.booth_id}` : "Create Election Booth"}
        subtitle="Preserves composite FK alignment across election_id, ac_no, ps_id, and locality."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-eb-el">election_id</label>
            <select
              id="ra-eb-el"
              className="ra-select"
              value={form.election_id}
              onChange={(e) => setForm((p) => ({ ...p, election_id: e.target.value }))}
              required
            >
              {elections.map((e) => (
                <option key={e.election_id} value={e.election_id}>
                  {e.election_year} · {e.election_name}
                </option>
              ))}
            </select>
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-eb-no">booth_no (&gt; 0)</label>
            <input
              id="ra-eb-no"
              type="number"
              min="1"
              className="ra-input"
              value={form.booth_no}
              onChange={(e) => setForm((p) => ({ ...p, booth_no: e.target.value }))}
              required
            />
          </div>
        </div>

        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-eb-ac">ac_no (FK → ac)</label>
          <select
            id="ra-eb-ac"
            className="ra-select"
            value={form.ac_no}
            onChange={(e) => {
              const nextAc = e.target.value;
              const firstPs = stations.find((s) => String(s.ac_no) === nextAc);
              setForm((p) => ({
                ...p,
                ac_no: nextAc,
                ps_id: firstPs ? String(firstPs.ps_id) : "",
                village_id: "",
                ward_id: "",
              }));
            }}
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
          <label className="ra-form-label" htmlFor="ra-eb-ps">Physical Polling Station (ps_id)</label>
          <select
            id="ra-eb-ps"
            className="ra-select"
            value={form.ps_id}
            onChange={(e) => setForm((p) => ({ ...p, ps_id: e.target.value }))}
            required
          >
            <option value="">Select building in AC {form.ac_no}...</option>
            {acStations.map((s) => (
              <option key={s.ps_id} value={s.ps_id}>
                #{s.ps_id} · {s.name}
              </option>
            ))}
          </select>
        </div>

        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-eb-name">station_name_override (Election-specific Booth Name)</label>
          <input
            id="ra-eb-name"
            className="ra-input"
            value={form.station_name_override}
            onChange={(e) => setForm((p) => ({ ...p, station_name_override: e.target.value }))}
            placeholder="Optional booth-specific room/wing label"
          />
        </div>

        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-eb-area">area_type (Constraint check)</label>
          <select
            id="ra-eb-area"
            className="ra-select"
            value={form.area_type}
            onChange={(e) =>
              setForm((p) => ({
                ...p,
                area_type: e.target.value,
                village_id: e.target.value === "URBAN" ? "" : p.village_id,
                ward_id: e.target.value === "RURAL" ? "" : p.ward_id,
              }))
            }
          >
            <option value="RURAL">RURAL (maps to villages)</option>
            <option value="URBAN">URBAN (maps to urban_wards)</option>
            <option value="UNKNOWN">UNKNOWN</option>
          </select>
        </div>

        {form.area_type === "RURAL" && (
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-eb-vil">village_id (FK → villages)</label>
            <select
              id="ra-eb-vil"
              className="ra-select"
              value={form.village_id}
              onChange={(e) => setForm((p) => ({ ...p, village_id: e.target.value }))}
            >
              <option value="">— Unmapped —</option>
              {acVillages.map((v) => (
                <option key={v.village_id} value={v.village_id}>
                  #{v.village_id} · {v.name}
                </option>
              ))}
            </select>
          </div>
        )}

        {form.area_type === "URBAN" && (
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-eb-ward">ward_id (FK → urban_wards)</label>
            <select
              id="ra-eb-ward"
              className="ra-select"
              value={form.ward_id}
              onChange={(e) => setForm((p) => ({ ...p, ward_id: e.target.value }))}
            >
              <option value="">— Unmapped —</option>
              {acWards.map((w) => (
                <option key={w.ward_id} value={w.ward_id}>
                  #{w.ward_id} · {w.ward_name} ({w.ward_no})
                </option>
              ))}
            </select>
          </div>
        )}
      </FormDrawer>
    </div>
  );
}
