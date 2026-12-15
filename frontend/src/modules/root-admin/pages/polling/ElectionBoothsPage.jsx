import { useCallback, useEffect, useMemo, useState } from "react";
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
  listElectionBooths,
  listElectionOptions,
  listVillages,
  listPollingStations,
  saveElectionBooth,
} from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function ElectionBoothsPage() {
  const { pushToast } = useRootAdminToast();
  const [acs, setAcs] = useState(EMPTY_ROWS);
  const [elections, setElections] = useState(EMPTY_ROWS);
  const [search, setSearch] = useState("");
  const [electionFilter, setElectionFilter] = useState("ALL");
  const [acFilter, setAcFilter] = useState("ALL");
  const [activeFilter, setActiveFilter] = useState("ALL");

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [form, setForm] = useState({
    booth_id: "",
    election_id: "",
    ac_no: "",
    ps_id: "",
    booth_no: "",
    booth_name: "",
    village_id: "",
    is_active: true,
  });
  const [formStations, setFormStations] = useState(EMPTY_ROWS);
  const [formVillages, setFormVillages] = useState(EMPTY_ROWS);
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchCatalogPages(listConstituencies, {}),
      listElectionOptions(),
    ])
      .then(([acsData, electionsData]) => {
        if (!active) return;
        setAcs(acsData.items || []);
        setElections(electionsData?.items || []);
      })
      .catch(() => {
        if (!active) return;
        setAcs([]);
        setElections([]);
      });
    return () => {
      active = false;
    };
  }, []);

  const filterKey = `${search}|${electionFilter}|${acFilter}|${activeFilter}`;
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
    extra,
  } = useServerPagination({
    filterKey,
    fetcher: ({ page: p, page_size }) =>
      listElectionBooths({
        q: search || undefined,
        election_id: electionFilter !== "ALL" ? electionFilter : undefined,
        ac_no: acFilter !== "ALL" ? acFilter : undefined,
        is_active: activeFilter !== "ALL" ? activeFilter : undefined,
        page: p,
        page_size,
      }),
  });

  const schemaNotes = extra?.schema_notes ?? null;

  const loadFormLookups = useCallback(async (acNo) => {
    if (!acNo) {
      setFormStations([]);
      setFormVillages([]);
      return;
    }
    try {
      const [stations, villages] = await Promise.all([
        fetchCatalogPages(
          listPollingStations,
          { ac_no: acNo, is_active: "true" },
          { maxItems: 500, maxPages: 5 }
        ),
        fetchCatalogPages(
          listVillages,
          {  ac_no: acNo },
          { maxItems: 500, maxPages: 5 }
        ),
      ]);
      setFormStations(stations.items || []);
      setFormVillages(villages.items || []);
    } catch {
      setFormStations([]);
      setFormVillages([]);
    }
  }, []);

  const openCreate = async () => {
    const defaultAc = String(acs[0]?.ac_no || "");
    const defaultElection = String(elections[0]?.election_id || "");
    setIsEdit(false);
    setForm({
      booth_id: "",
      election_id: defaultElection,
      ac_no: defaultAc,
      ps_id: "",
      booth_no: "",
      booth_name: "",
      village_id: "",
      is_active: true,
    });
    setFormError("");
    setDrawerOpen(true);
    await loadFormLookups(defaultAc);
  };

  const openEdit = async (row) => {
    setIsEdit(true);
    setForm({
      booth_id: String(row.booth_id),
      election_id: String(row.election_id),
      ac_no: String(row.ac_no),
      ps_id: row.ps_id != null ? String(row.ps_id) : "",
      booth_no: String(row.booth_no),
      booth_name: row.booth_name != null ? String(row.booth_name) : "",
      village_id: row.village_id != null ? String(row.village_id) : "",
      is_active: row.is_active !== false,
    });
    setFormError("");
    setDrawerOpen(true);
    await loadFormLookups(row.ac_no);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveElectionBooth(form, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} election booth #${form.booth_no}.`);
      setDrawerOpen(false);
      reload();
    } catch (err) {
      setFormError(err?.message || "Failed to save election booth.");
    } finally {
      setSaving(false);
    }
  };

  const unavailableBanner = useMemo(() => {
    const notes = [];
    if (schemaNotes?.booth_history_unavailable_reason) {
      notes.push(schemaNotes.booth_history_unavailable_reason);
    }
    return notes;
  }, [schemaNotes]);

  const columns = [
    {
      key: "booth_no",
      label: "booth_no",
      render: (r) => <span className="ra-code">{r.booth_no}</span>,
    },
    {
      key: "booth_name",
      label: "booth_name",
      render: (r) =>
        r.booth_name ? (
          <span>{r.booth_name}</span>
        ) : (
          <span className="ra-code" style={{ color: "var(--ra-text-muted)" }}>
            —
          </span>
        ),
    },
    {
      key: "election_year",
      label: "Election",
      render: (r) => (
        <StatusBadge tone="info">
          {r.election_year} · {r.election_type || "—"}
        </StatusBadge>
      ),
    },
    {
      key: "station_name",
      label: "Physical Building",
      render: (r) => (
        <div>
          <strong>{r.station_name || (r.ps_id ? `Station #${r.ps_id}` : "Unmapped station")}</strong>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            booth_id=#{r.booth_id}
            {r.ps_id != null ? ` · ps_id=${r.ps_id}` : " · ps_id unset"}
          </div>
        </div>
      ),
    },
    {
      key: "ac_name",
      label: "AC",
      render: (r) => r.ac_name || `AC ${r.ac_no}`,
    },
    {
      key: "village_name",
      label: "Locality",
      render: (r) =>
        r.village_id != null ? (
          <span>
            {r.village_name || "Unmapped locality"}{" "}
            <span className="ra-code">#{r.village_id}</span>
          </span>
        ) : (
          <StatusBadge tone="warning">Unmapped</StatusBadge>
        ),
    },
    {
      key: "coords",
      label: "Station coords",
      render: (r) =>
        r.has_station_coords ? (
          <span className="ra-code">
            {Number(r.lat).toFixed(4)}, {Number(r.lng).toFixed(4)}
          </span>
        ) : (
          <span className="ra-code">None</span>
        ),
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
          Edit mapping
        </button>
      ),
    },
  ];

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Election Booths</h1>
          <p>
            Election-specific booth numbers (<span className="ra-code">election_booths</span>) linked
            to elections, polling stations, and localities. <span className="ra-code">booth_no</span> is
            TEXT. Booth lineage is unavailable in the active schema.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Add Election Booth
          </button>
        </div>
      </div>

      {unavailableBanner.length > 0 ? (
        <div className="ra-card" style={{ padding: "12px 16px" }}>
          <StatusBadge tone="warning">Schema limitations</StatusBadge>
          <ul style={{ margin: "8px 0 0", paddingLeft: "18px", color: "var(--ra-text-muted)" }}>
            {unavailableBanner.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <FilterBar
        search={search}
        onSearchChange={(v) => {
          setSearch(v);
          setPage(1);
        }}
        searchPlaceholder="Search booth_no, station, locality, or AC..."
        onReset={() => {
          setSearch("");
          setElectionFilter("ALL");
          setAcFilter("ALL");
          setActiveFilter("ALL");
          setPage(1);
        }}
        filters={[
          {
            key: "election_id",
            label: "Filter by election",
            value: electionFilter,
            onChange: (v) => {
              setElectionFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Elections" },
              ...elections.map((e) => ({
                value: String(e.election_id),
                label: `${e.election_year} · ${e.election_type}`,
              })),
            ],
          },
          {
            key: "ac_no",
            label: "Filter by AC",
            value: acFilter,
            onChange: (v) => {
              setAcFilter(v);
              setPage(1);
            },
            options: [
              { value: "ALL", label: "All Constituencies" },
              ...acs.map((a) => ({ value: String(a.ac_no), label: `AC ${a.ac_no} · ${a.name}` })),
            ],
          },
          {
            key: "is_active",
            label: "Catalog status",
            value: activeFilter,
            onChange: (v) => {
              setActiveFilter(v);
              setPage(1);
            },
            options: CATALOG_ACTIVE_FILTER_OPTIONS,
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={rows}
        getRowId={(r) => r.booth_id}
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
        title={isEdit ? `Edit Election Booth #${form.booth_id}` : "Create Election Booth"}
        subtitle={
          isEdit
            ? "Safe mapping corrections: ps_id, village_id, booth_name. election_id, ac_no, booth_no are immutable."
            : "Creates a booth mapping. booth_no accepts alphanumeric TEXT values; booth_name is the room/subunit label."
        }
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-grid-2">
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-eb-el">
              election_id
            </label>
            <select
              id="ra-eb-el"
              className="ra-select"
              value={form.election_id}
              onChange={(e) => setForm((p) => ({ ...p, election_id: e.target.value }))}
              required
              disabled={isEdit}
            >
              {elections.map((e) => (
                <option key={e.election_id} value={e.election_id}>
                  {e.election_year} · {e.election_name}
                </option>
              ))}
            </select>
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-eb-no">
              booth_no (TEXT)
            </label>
            <input
              id="ra-eb-no"
              className="ra-input"
              value={form.booth_no}
              onChange={(e) => setForm((p) => ({ ...p, booth_no: e.target.value }))}
              required
              disabled={isEdit}
              placeholder="e.g. 12 or 12A"
            />
          </div>
        </div>

        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-eb-name">
            booth_name (room / subunit label)
          </label>
          <input
            id="ra-eb-name"
            className="ra-input"
            value={form.booth_name}
            onChange={(e) => setForm((p) => ({ ...p, booth_name: e.target.value }))}
            placeholder="e.g. ROOM NO 1"
          />
        </div>

        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-eb-ac">
            ac_no (FK → ac)
          </label>
          <select
            id="ra-eb-ac"
            className="ra-select"
            value={form.ac_no}
            onChange={async (e) => {
              const nextAc = e.target.value;
              setForm((p) => ({
                ...p,
                ac_no: nextAc,
                ps_id: "",
                village_id: "",
              }));
              await loadFormLookups(nextAc);
            }}
            required
            disabled={isEdit}
          >
            {acs.map((a) => (
              <option key={a.ac_no} value={a.ac_no}>
                AC {a.ac_no} · {a.name}
              </option>
            ))}
          </select>
        </div>

        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-eb-ps">
            Physical Polling Station (ps_id)
          </label>
          <select
            id="ra-eb-ps"
            className="ra-select"
            value={form.ps_id}
            onChange={(e) => setForm((p) => ({ ...p, ps_id: e.target.value }))}
          >
            <option value="">— Unmapped —</option>
            {formStations.map((s) => (
              <option key={s.ps_id} value={s.ps_id}>
                #{s.ps_id} · {s.name}
              </option>
            ))}
          </select>
        </div>

        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-eb-vil">
            village_id (FK → localities / villages)
          </label>
          <select
            id="ra-eb-vil"
            className="ra-select"
            value={form.village_id}
            onChange={(e) => setForm((p) => ({ ...p, village_id: e.target.value }))}
          >
            <option value="">— Unmapped —</option>
            {formVillages.map((v) => (
              <option key={v.village_id} value={v.village_id}>
                #{v.village_id} · {v.name}
              </option>
            ))}
          </select>
        </div>

        <CatalogActiveField
          id="ra-eb-active"
          checked={form.is_active}
          onChange={(is_active) => setForm((p) => ({ ...p, is_active }))}
        />
        <p style={{ fontSize: "12px", color: "var(--ra-text-muted)", margin: 0 }}>
          Locality mappings are scoped to the booth’s constituency.
        </p>
      </FormDrawer>
    </div>
  );
}
