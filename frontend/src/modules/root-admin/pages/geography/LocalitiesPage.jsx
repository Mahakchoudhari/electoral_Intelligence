import { useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listGeographyData, saveUrbanWard, saveVillage } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

export default function LocalitiesPage() {
  const { data, loading, error, reload } = useRootAdminResource(listGeographyData);
  const { pushToast } = useRootAdminToast();
  const [activeTab, setActiveTab] = useState("villages");

  const acs = data?.acs ?? EMPTY_ROWS;
  const villages = data?.villages || [];
  const wards = data?.urbanWards || [];
  const acMap = useMemo(() => new Map(acs.map((a) => [a.ac_no, a.name])), [acs]);

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.ac_no && filters.ac_no !== "ALL" && String(row.ac_no) !== filters.ac_no) {
        return false;
      }
      return true;
    },
    []
  );

  const villageTable = useTableState(villages, {
    initialSortKey: "village_id",
    initialSortDir: "asc",
    searchFields: ["name", "village_code", "village_lgd", "identity_disambiguator", "ac_no"],
    getRowId: (r) => r.village_id,
    filterPredicate,
  });

  const wardTable = useTableState(wards, {
    initialSortKey: "ward_id",
    initialSortDir: "asc",
    searchFields: ["ward_name", "ward_no", "ward_code", "municipality", "ac_no"],
    getRowId: (r) => r.ward_id,
    filterPredicate,
  });

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [villageForm, setVillageForm] = useState({
    village_id: "",
    ac_no: "",
    name: "",
    village_code: "",
    village_lgd: "",
    habitation_status: "INHABITED",
    sentiment: "NEUTRAL",
    identity_disambiguator: "",
  });
  const [wardForm, setWardForm] = useState({
    ward_id: "",
    ac_no: "",
    ward_no: "",
    ward_name: "",
    ward_code: "",
    ward_lgd: "",
    municipality: "",
  });

  const openCreate = () => {
    setIsEdit(false);
    setFormError("");
    const defaultAc = String(acs[0]?.ac_no || "");
    if (activeTab === "villages") {
      setVillageForm({
        village_id: "",
        ac_no: defaultAc,
        name: "",
        village_code: "",
        village_lgd: "",
        habitation_status: "INHABITED",
        sentiment: "NEUTRAL",
        identity_disambiguator: "",
      });
    } else {
      setWardForm({
        ward_id: "",
        ac_no: defaultAc,
        ward_no: "",
        ward_name: "",
        ward_code: "",
        ward_lgd: "",
        municipality: "",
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
      village_lgd: row.village_lgd ? String(row.village_lgd) : "",
      habitation_status: row.habitation_status || "INHABITED",
      sentiment: row.sentiment || "NEUTRAL",
      identity_disambiguator: row.identity_disambiguator || "",
    });
    setDrawerOpen(true);
  };

  const openEditWard = (row) => {
    setActiveTab("wards");
    setIsEdit(true);
    setFormError("");
    setWardForm({
      ward_id: String(row.ward_id),
      ac_no: String(row.ac_no),
      ward_no: row.ward_no || "",
      ward_name: row.ward_name,
      ward_code: row.ward_code || "",
      ward_lgd: row.ward_lgd ? String(row.ward_lgd) : "",
      municipality: row.municipality || "",
    });
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      if (activeTab === "villages") {
        await saveVillage(villageForm, isEdit);
        pushToast(`${isEdit ? "Updated" : "Created"} village "${villageForm.name}".`);
      } else {
        await saveUrbanWard(wardForm, isEdit);
        pushToast(`${isEdit ? "Updated" : "Created"} urban ward "${wardForm.ward_name}".`);
      }
      setDrawerOpen(false);
    } catch (err) {
      setFormError(err?.message || "Failed to save locality.");
    } finally {
      setSaving(false);
    }
  };

  const villageColumns = [
    { key: "village_id", label: "village_id", sortable: true, render: (r) => <span className="ra-code">{r.village_id}</span> },
    {
      key: "name",
      label: "Village Name",
      sortable: true,
      render: (r) => (
        <div>
          <strong>{r.name}</strong>
          {r.identity_disambiguator && (
            <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
              disambiguator: <span className="ra-code">{r.identity_disambiguator}</span>
            </div>
          )}
        </div>
      ),
    },
    { key: "ac_no", label: "AC", sortable: true, render: (r) => `AC ${r.ac_no} · ${acMap.get(r.ac_no) || ""}` },
    { key: "village_code", label: "village_code", render: (r) => (r.village_code ? <span className="ra-code">{r.village_code}</span> : "—") },
    { key: "village_lgd", label: "village_lgd", render: (r) => r.village_lgd ?? "—" },
    {
      key: "habitation_status",
      label: "Status",
      render: (r) => (
        <StatusBadge tone={r.habitation_status === "INHABITED" ? "success" : "warning"}>
          {r.habitation_status || "UNKNOWN"}
        </StatusBadge>
      ),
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
    { key: "ward_id", label: "ward_id", sortable: true, render: (r) => <span className="ra-code">{r.ward_id}</span> },
    { key: "ward_no", label: "ward_no", sortable: true, render: (r) => <span className="ra-code">{r.ward_no || "—"}</span> },
    { key: "ward_name", label: "ward_name", sortable: true, render: (r) => <strong>{r.ward_name}</strong> },
    { key: "ac_no", label: "AC", sortable: true, render: (r) => `AC ${r.ac_no} · ${acMap.get(r.ac_no) || ""}` },
    { key: "municipality", label: "municipality", sortable: true },
    { key: "ward_code", label: "ward_code", render: (r) => (r.ward_code ? <span className="ra-code">{r.ward_code}</span> : "—") },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEditWard(r)}>
          Edit
        </button>
      ),
    },
  ];

  const currentTable = activeTab === "villages" ? villageTable : wardTable;

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Localities: Villages & Urban Wards</h1>
          <p>
            Manage <span className="ra-code">villages</span> (rural) and <span className="ra-code">urban_wards</span> (urban) linked to Assembly Constituencies.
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
          Villages ({villages.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "wards"}
          className={`ra-tab ${activeTab === "wards" ? "is-active" : ""}`}
          onClick={() => setActiveTab("wards")}
        >
          Urban Wards ({wards.length})
        </button>
      </div>

      <FilterBar
        search={currentTable.search}
        onSearchChange={currentTable.setSearch}
        searchPlaceholder={
          activeTab === "villages"
            ? "Search village name, village_code, LGD, or disambiguator..."
            : "Search ward name, ward_no, ward_code, or municipality..."
        }
        onReset={currentTable.resetFilters}
        filters={[
          {
            key: "ac_no",
            label: "Filter by AC",
            value: currentTable.filters.ac_no || "ALL",
            onChange: (v) => currentTable.setFilter("ac_no", v),
            options: [
              { value: "ALL", label: "All Constituencies" },
              ...acs.map((a) => ({ value: String(a.ac_no), label: `AC ${a.ac_no} · ${a.name}` })),
            ],
          },
        ]}
      />

      {activeTab === "villages" ? (
        <DataTable
          columns={villageColumns}
          rows={villageTable.pagedRows}
          getRowId={(r) => r.village_id}
          loading={loading && !data}
          error={error}
          onRetry={reload}
          sortKey={villageTable.sortKey}
          sortDir={villageTable.sortDir}
          onSort={villageTable.toggleSort}
          page={villageTable.page}
          totalPages={villageTable.totalPages}
          pageSize={villageTable.pageSize}
          totalItems={villageTable.sortedRows.length}
          onPageChange={villageTable.setPage}
          onPageSizeChange={villageTable.setPageSize}
        />
      ) : (
        <DataTable
          columns={wardColumns}
          rows={wardTable.pagedRows}
          getRowId={(r) => r.ward_id}
          loading={loading && !data}
          error={error}
          onRetry={reload}
          sortKey={wardTable.sortKey}
          sortDir={wardTable.sortDir}
          onSort={wardTable.toggleSort}
          page={wardTable.page}
          totalPages={wardTable.totalPages}
          pageSize={wardTable.pageSize}
          totalItems={wardTable.sortedRows.length}
          onPageChange={wardTable.setPage}
          onPageSizeChange={wardTable.setPageSize}
        />
      )}

      <FormDrawer
        open={drawerOpen}
        title={
          activeTab === "villages"
            ? isEdit
              ? `Edit Village #${villageForm.village_id}`
              : "Create Synthetic Village"
            : isEdit
              ? `Edit Urban Ward #${wardForm.ward_id}`
              : "Create Synthetic Urban Ward"
        }
        subtitle={`Aligned to SQLAlchemy ${activeTab === "villages" ? "Villages" : "UrbanWards"} model.`}
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        {activeTab === "villages" ? (
          <>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-v-ac">ac_no (FK → ac)</label>
              <select
                id="ra-v-ac"
                className="ra-select"
                value={villageForm.ac_no}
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
              <label className="ra-form-label" htmlFor="ra-v-name">name</label>
              <input
                id="ra-v-name"
                className="ra-input"
                value={villageForm.name}
                onChange={(e) => setVillageForm((p) => ({ ...p, name: e.target.value }))}
                required
              />
            </div>
            <div className="ra-grid-2">
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-v-code">village_code</label>
                <input
                  id="ra-v-code"
                  className="ra-input"
                  value={villageForm.village_code}
                  onChange={(e) => setVillageForm((p) => ({ ...p, village_code: e.target.value }))}
                />
              </div>
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-v-lgd">village_lgd</label>
                <input
                  id="ra-v-lgd"
                  type="number"
                  className="ra-input"
                  value={villageForm.village_lgd}
                  onChange={(e) => setVillageForm((p) => ({ ...p, village_lgd: e.target.value }))}
                />
              </div>
            </div>
            <div className="ra-grid-2">
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-v-hab">habitation_status</label>
                <select
                  id="ra-v-hab"
                  className="ra-select"
                  value={villageForm.habitation_status}
                  onChange={(e) => setVillageForm((p) => ({ ...p, habitation_status: e.target.value }))}
                >
                  <option value="INHABITED">INHABITED</option>
                  <option value="UNINHABITED">UNINHABITED</option>
                  <option value="UNMAPPED_REVIEW">UNMAPPED_REVIEW</option>
                </select>
              </div>
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-v-disamb">identity_disambiguator</label>
                <input
                  id="ra-v-disamb"
                  className="ra-input"
                  value={villageForm.identity_disambiguator}
                  onChange={(e) => setVillageForm((p) => ({ ...p, identity_disambiguator: e.target.value }))}
                  placeholder="Optional source provenance key"
                />
              </div>
            </div>
          </>
        ) : (
          <>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-w-ac">ac_no (FK → ac)</label>
              <select
                id="ra-w-ac"
                className="ra-select"
                value={wardForm.ac_no}
                onChange={(e) => setWardForm((p) => ({ ...p, ac_no: e.target.value }))}
                required
              >
                {acs.map((a) => (
                  <option key={a.ac_no} value={a.ac_no}>
                    AC {a.ac_no} · {a.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="ra-grid-2">
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-w-no">ward_no</label>
                <input
                  id="ra-w-no"
                  className="ra-input"
                  value={wardForm.ward_no}
                  onChange={(e) => setWardForm((p) => ({ ...p, ward_no: e.target.value }))}
                />
              </div>
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-w-code">ward_code</label>
                <input
                  id="ra-w-code"
                  className="ra-input"
                  value={wardForm.ward_code}
                  onChange={(e) => setWardForm((p) => ({ ...p, ward_code: e.target.value }))}
                />
              </div>
            </div>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-w-name">ward_name</label>
              <input
                id="ra-w-name"
                className="ra-input"
                value={wardForm.ward_name}
                onChange={(e) => setWardForm((p) => ({ ...p, ward_name: e.target.value }))}
                required
              />
            </div>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-w-muni">municipality</label>
              <input
                id="ra-w-muni"
                className="ra-input"
                value={wardForm.municipality}
                onChange={(e) => setWardForm((p) => ({ ...p, municipality: e.target.value }))}
              />
            </div>
          </>
        )}
      </FormDrawer>
    </div>
  );
}
