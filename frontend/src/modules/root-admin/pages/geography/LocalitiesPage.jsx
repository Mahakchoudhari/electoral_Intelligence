import { useEffect, useEffectEvent, useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { useServerPagination } from "../../hooks/useServerPagination.js";
import { fetchCatalogPages } from "../../services/api/pagination.js";
import {
  listConstituencies,
  listDistricts,
  listLocalities,
  saveUrbanWard,
  saveVillage,
} from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

const emptyVillageForm = {
  village_id: "",
  ac_no: "",
  name: "",
  village_code: "",
  sentiment: "NEUTRAL",
};

const emptyWardForm = {
  ward_id: "",
  district_code: "",
  ac_no: "",
  ward_name: "",
  ward_code: "",
  ward_name_hi: "",
  is_active: true,
  gis_boundary: "",
};

export default function LocalitiesPage() {
  const { pushToast } = useRootAdminToast();
  const [activeTab, setActiveTab] = useState("villages");

  const [acs, setAcs] = useState(EMPTY_ROWS);
  const [districts, setDistricts] = useState(EMPTY_ROWS);

  const [villageTotal, setVillageTotal] = useState(0);
  const [wardTotal, setWardTotal] = useState(0);
  const [wardsAvailable, setWardsAvailable] = useState(true);

  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [acFilter, setAcFilter] = useState("ALL");
  const [includeInactive, setIncludeInactive] = useState(false);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [villageForm, setVillageForm] = useState(emptyVillageForm);
  const [wardForm, setWardForm] = useState(emptyWardForm);

  const acMap = useMemo(
    () => new Map(acs.map((a) => [a.ac_no, a.name || a.ac_name])),
    [acs]
  );

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    let active = true;
    Promise.all([fetchCatalogPages(listConstituencies, {}), fetchCatalogPages(listDistricts, {})])
      .then(([acsPayload, districtsPayload]) => {
        if (!active) return;
        setAcs(acsPayload.items || []);
        setDistricts(districtsPayload.items || []);
      })
      .catch(() => {
        if (!active) return;
        setAcs([]);
        setDistricts([]);
      });
    return () => {
      active = false;
    };
  }, []);

  const filterKey = `${activeTab}|${debouncedSearch}|${acFilter}|${includeInactive}`;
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
      listLocalities({
        type: activeTab === "wards" ? "ward" : "village",
        q: debouncedSearch || undefined,
        ac_no: acFilter !== "ALL" ? acFilter : undefined,
        include_inactive: activeTab === "wards" && includeInactive ? true : undefined,
        page: p,
        page_size,
      }),
  });

  // Keep opposite-tab totals fresh for tab badges without hydrating all rows.
  const loadTabTotals = useEffectEvent(async () => {
    try {
      const [villagesMeta, wardsMeta] = await Promise.all([
        listLocalities({ type: "village", page: 1, page_size: 1 }),
        listLocalities({ type: "ward", page: 1, page_size: 1, include_inactive: true }),
      ]);
      setVillageTotal(Number(villagesMeta?.total || 0));
      setWardTotal(Number(wardsMeta?.total || 0));
      setWardsAvailable(wardsMeta?.available !== false);
    } catch {
      // Non-fatal — active tab load still owns the error surface.
    }
  });

  useEffect(() => {
    loadTabTotals();
  }, []);

  useEffect(() => {
    if (activeTab === "wards") {
      setWardTotal(total);
      if (extra?.available !== undefined) setWardsAvailable(extra.available !== false);
    } else {
      setVillageTotal(total);
    }
  }, [activeTab, total, extra]);

  const villageRows = activeTab === "villages" ? rows : EMPTY_ROWS;
  const wardRows = activeTab === "wards" ? rows : EMPTY_ROWS;

  const resetFilters = () => {
    setSearch("");
    setDebouncedSearch("");
    setAcFilter("ALL");
    setIncludeInactive(false);
  };

  const openCreate = () => {
    setIsEdit(false);
    setFormError("");
    if (activeTab === "wards") {
      setWardForm({
        ...emptyWardForm,
        district_code: String(districts[0]?.district_code || ""),
        ac_no: String(acs[0]?.ac_no || ""),
      });
    } else {
      setVillageForm({
        ...emptyVillageForm,
        ac_no: String(acs[0]?.ac_no || ""),
      });
    }
    setDrawerOpen(true);
  };

  const openEditVillage = (row) => {
    setActiveTab("villages");
    setIsEdit(true);
    setFormError("");
    setVillageForm({
      village_id: String(row.village_id),
      ac_no: String(row.ac_no),
      name: row.name,
      village_code: row.village_code || "",
      sentiment: row.sentiment || "NEUTRAL",
    });
    setDrawerOpen(true);
  };

  const openEditWard = (row) => {
    setActiveTab("wards");
    setIsEdit(true);
    setFormError("");
    setWardForm({
      ward_id: String(row.ward_id),
      district_code: String(row.district_code),
      ac_no: row.ac_no != null ? String(row.ac_no) : "",
      ward_name: row.ward_name || row.name || "",
      ward_code: row.ward_code || "",
      ward_name_hi: row.ward_name_hi || "",
      is_active: row.is_active !== false,
      gis_boundary: "",
    });
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      if (activeTab === "wards") {
        await saveUrbanWard(wardForm, isEdit);
        pushToast(
          `${isEdit ? "Updated" : "Created"} urban ward "${wardForm.ward_name}".`
        );
      } else {
        await saveVillage(villageForm, isEdit);
        pushToast(`${isEdit ? "Updated" : "Created"} village "${villageForm.name}".`);
      }
      setDrawerOpen(false);
      reload();
    } catch (err) {
      setFormError(err?.message || "Failed to save locality.");
    } finally {
      setSaving(false);
    }
  };

  const handleDeactivateWard = async (row) => {
    if (!window.confirm(`Soft-deactivate urban ward "${row.ward_name || row.name}"?`)) {
      return;
    }
    try {
      await saveUrbanWard(
        {
          ward_id: row.ward_id,
          ward_name: row.ward_name || row.name,
          is_active: false,
        },
        true
      );
      pushToast(`Deactivated urban ward "${row.ward_name || row.name}".`);
      reload();
    } catch (err) {
      pushToast(err?.message || "Failed to deactivate ward.", { type: "error" });
    }
  };

  const villageColumns = [
    {
      key: "village_id",
      label: "village_id",
      sortable: false,
      render: (r) => <span className="ra-code">{r.village_id}</span>,
    },
    {
      key: "name",
      label: "Village Name",
      sortable: false,
      render: (r) => <strong>{r.name}</strong>,
    },
    {
      key: "ac_no",
      label: "AC",
      sortable: false,
      render: (r) => `AC ${r.ac_no} · ${r.ac_name || acMap.get(r.ac_no) || ""}`,
    },
    {
      key: "village_code",
      label: "village_code",
      render: (r) => (r.village_code ? <span className="ra-code">{r.village_code}</span> : "—"),
    },
    {
      key: "sentiment",
      label: "sentiment",
      render: (r) => r.sentiment || "—",
    },
    {
      key: "booth_count",
      label: "Booths",
      sortable: false,
      render: (r) => r.booth_count ?? 0,
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEditVillage(r)}>
          Edit
        </button>
      ),
    },
  ];

  const wardColumns = [
    {
      key: "ward_id",
      label: "ward_id",
      sortable: false,
      render: (r) => <span className="ra-code">{r.ward_id}</span>,
    },
    {
      key: "ward_name",
      label: "Ward Name",
      sortable: false,
      render: (r) => <strong>{r.ward_name || r.name}</strong>,
    },
    {
      key: "district_code",
      label: "District",
      sortable: false,
      render: (r) => r.district_name || `District ${r.district_code}`,
    },
    {
      key: "ac_no",
      label: "AC",
      sortable: false,
      render: (r) =>
        r.ac_no != null ? `AC ${r.ac_no} · ${r.ac_name || acMap.get(r.ac_no) || ""}` : "—",
    },
    {
      key: "ward_code",
      label: "ward_code",
      render: (r) => (r.ward_code ? <span className="ra-code">{r.ward_code}</span> : "—"),
    },
    {
      key: "is_active",
      label: "Status",
      render: (r) => (
        <StatusBadge tone={r.is_active !== false ? "success" : "warning"}>
          {r.is_active !== false ? "Active" : "Inactive"}
        </StatusBadge>
      ),
    },
    {
      key: "has_geometry",
      label: "gis_boundary",
      render: (r) => (
        <StatusBadge tone={r.has_geometry ? "success" : "neutral"}>
          {r.has_geometry ? "Present" : "None"}
        </StatusBadge>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <div style={{ display: "flex", gap: "6px" }}>
          <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEditWard(r)}>
            Edit
          </button>
          {r.is_active !== false && (
            <button
              type="button"
              className="ra-btn ra-btn-sm"
              onClick={() => handleDeactivateWard(r)}
            >
              Deactivate
            </button>
          )}
        </div>
      ),
    },
  ];

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Localities: Villages & Urban Wards</h1>
          <p>
            Manage <span className="ra-code">villages</span> and{" "}
            <span className="ra-code">urban_wards</span>. Wards soft-deactivate via{" "}
            <span className="ra-code">is_active</span>; inactive hidden by default. Village AC
            reassignment remains forbidden.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            {activeTab === "villages" ? "Add Village" : "Add Urban Ward"}
          </button>
        </div>
      </div>

      <div className="ra-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "villages"}
          className={`ra-tab ${activeTab === "villages" ? "is-active" : ""}`}
          onClick={() => setActiveTab("villages")}
        >
          Villages ({villageTotal})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "wards"}
          className={`ra-tab ${activeTab === "wards" ? "is-active" : ""}`}
          onClick={() => setActiveTab("wards")}
        >
          Urban Wards {wardsAvailable ? `(${wardTotal})` : "(unavailable)"}
        </button>
      </div>

      {!wardsAvailable && activeTab === "wards" ? (
        <div className="ra-alert ra-alert-warning" role="status">
          Urban wards are unavailable on this schema.
        </div>
      ) : (
        <FilterBar
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder={
            activeTab === "villages"
              ? "Search village name, village_code, or AC..."
              : "Search ward name, ward_code, or AC..."
          }
          onReset={resetFilters}
          filters={[
            {
              key: "ac_no",
              label: "Filter by AC",
              value: acFilter,
              onChange: setAcFilter,
              options: [
                { value: "ALL", label: "All Constituencies" },
                ...acs.map((a) => ({
                  value: String(a.ac_no),
                  label: `AC ${a.ac_no} · ${a.name}`,
                })),
              ],
            },
            ...(activeTab === "wards"
              ? [
                  {
                    key: "inactive",
                    label: "Inactive wards",
                    value: includeInactive ? "INCLUDE" : "HIDE",
                    onChange: (v) => setIncludeInactive(v === "INCLUDE"),
                    options: [
                      { value: "HIDE", label: "Hide inactive" },
                      { value: "INCLUDE", label: "Include inactive" },
                    ],
                  },
                ]
              : []),
          ]}
        />
      )}

      {activeTab === "villages" ? (
        <DataTable
          columns={villageColumns}
          rows={villageRows}
          getRowId={(r) => r.village_id}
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
      ) : (
        <DataTable
          columns={wardColumns}
          rows={wardRows}
          getRowId={(r) => r.ward_id}
          loading={loading}
          error={error}
          onRetry={reload}
          page={page}
          totalPages={totalPages}
          pageSize={pageSize}
          totalItems={total}
          onPageChange={setPage}
          onPageSizeChange={setPageSize}
          emptyTitle="No urban wards"
          emptyDescription="Create a ward or clear filters. Inactive wards are hidden unless include inactive is selected."
        />
      )}

      <FormDrawer
        open={drawerOpen}
        title={
          activeTab === "wards"
            ? isEdit
              ? `Edit Urban Ward #${wardForm.ward_id}`
              : "Create Urban Ward"
            : isEdit
              ? `Edit Village #${villageForm.village_id}`
              : "Create Village"
        }
        subtitle={
          activeTab === "wards"
            ? "Aligned to urban_wards. Soft-deactivate via is_active; optional gis_boundary."
            : "Aligned to SQLAlchemy Villages model. AC reassignment is not allowed on edit."
        }
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        {activeTab === "wards" ? (
          <>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-w-district">
                district_code
              </label>
              <select
                id="ra-w-district"
                className="ra-select"
                value={wardForm.district_code}
                disabled={isEdit}
                onChange={(e) => setWardForm((p) => ({ ...p, district_code: e.target.value }))}
                required
              >
                {districts.map((d) => (
                  <option key={d.district_code} value={d.district_code}>
                    {d.district_code} · {d.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-w-name">
                ward_name
              </label>
              <input
                id="ra-w-name"
                className="ra-input"
                value={wardForm.ward_name}
                onChange={(e) => setWardForm((p) => ({ ...p, ward_name: e.target.value }))}
                required
              />
            </div>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-w-code">
                ward_code
              </label>
              <input
                id="ra-w-code"
                className="ra-input"
                value={wardForm.ward_code}
                onChange={(e) => setWardForm((p) => ({ ...p, ward_code: e.target.value }))}
              />
            </div>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-w-hi">
                ward_name_hi
              </label>
              <input
                id="ra-w-hi"
                className="ra-input"
                value={wardForm.ward_name_hi}
                onChange={(e) => setWardForm((p) => ({ ...p, ward_name_hi: e.target.value }))}
              />
            </div>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-w-ac">
                ac_no (optional)
              </label>
              <select
                id="ra-w-ac"
                className="ra-select"
                value={wardForm.ac_no}
                onChange={(e) => setWardForm((p) => ({ ...p, ac_no: e.target.value }))}
              >
                <option value="">— None —</option>
                {acs.map((a) => (
                  <option key={a.ac_no} value={a.ac_no}>
                    AC {a.ac_no} · {a.name}
                  </option>
                ))}
              </select>
            </div>
            {isEdit && (
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-w-active">
                  is_active
                </label>
                <select
                  id="ra-w-active"
                  className="ra-select"
                  value={wardForm.is_active ? "true" : "false"}
                  onChange={(e) =>
                    setWardForm((p) => ({ ...p, is_active: e.target.value === "true" }))
                  }
                >
                  <option value="true">Active</option>
                  <option value="false">Inactive (soft-deactivate)</option>
                </select>
              </div>
            )}
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-w-geom">
                gis_boundary (optional GeoJSON)
              </label>
              <textarea
                id="ra-w-geom"
                className="ra-input"
                rows={6}
                value={wardForm.gis_boundary}
                onChange={(e) => setWardForm((p) => ({ ...p, gis_boundary: e.target.value }))}
                spellCheck={false}
                style={{ fontFamily: "ui-monospace, monospace", fontSize: "12px" }}
                placeholder="Optional MultiPolygon / Polygon GeoJSON"
              />
            </div>
          </>
        ) : (
          <>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-v-ac">
                ac_no (FK → ac)
              </label>
              <select
                id="ra-v-ac"
                className="ra-select"
                value={villageForm.ac_no}
                disabled={isEdit}
                onChange={(e) => setVillageForm((p) => ({ ...p, ac_no: e.target.value }))}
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
              <label className="ra-form-label" htmlFor="ra-v-name">
                name
              </label>
              <input
                id="ra-v-name"
                className="ra-input"
                value={villageForm.name}
                onChange={(e) => setVillageForm((p) => ({ ...p, name: e.target.value }))}
                required
              />
            </div>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-v-code">
                village_code
              </label>
              <input
                id="ra-v-code"
                className="ra-input"
                value={villageForm.village_code}
                onChange={(e) => setVillageForm((p) => ({ ...p, village_code: e.target.value }))}
              />
            </div>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-v-sent">
                sentiment
              </label>
              <select
                id="ra-v-sent"
                className="ra-select"
                value={villageForm.sentiment}
                onChange={(e) => setVillageForm((p) => ({ ...p, sentiment: e.target.value }))}
              >
                <option value="NEUTRAL">NEUTRAL</option>
                <option value="POSITIVE">POSITIVE</option>
                <option value="NEGATIVE">NEGATIVE</option>
              </select>
            </div>
          </>
        )}
      </FormDrawer>
    </div>
  );
}
