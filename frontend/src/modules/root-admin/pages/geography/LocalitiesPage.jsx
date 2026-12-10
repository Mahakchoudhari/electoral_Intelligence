import { useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { listConstituencies, listLocalities, saveVillage } from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];

async function fetchLocalitiesPage() {
  const [villages, wards, acs] = await Promise.all([
    listLocalities({ type: "village", page: 1, page_size: 100 }),
    listLocalities({ type: "ward", page: 1, page_size: 100 }),
    listConstituencies({ page: 1, page_size: 100 }),
  ]);
  return { villages, wards, acs };
}

export default function LocalitiesPage() {
  const { data, loading, error, reload } = useRootAdminResource(fetchLocalitiesPage, "localities", {
    subscribeMock: false,
  });
  const { pushToast } = useRootAdminToast();
  const [activeTab, setActiveTab] = useState("villages");

  const acs = data?.acs?.items ?? EMPTY_ROWS;
  const villages = data?.villages?.items || [];
  const wardsAvailable = data?.wards?.available !== false;
  const wards = data?.wards?.items || [];
  const wardsReason =
    data?.wards?.reason || "urban_wards table not in active schema";
  const acMap = useMemo(() => new Map(acs.map((a) => [a.ac_no, a.name || a.ac_name])), [acs]);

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
    sentiment: "NEUTRAL",
  });

  const openCreate = () => {
    if (activeTab === "wards") {
      pushToast(wardsReason, { type: "warning" });
      return;
    }
    setIsEdit(false);
    setFormError("");
    setVillageForm({
      village_id: "",
      ac_no: String(acs[0]?.ac_no || ""),
      name: "",
      village_code: "",
      sentiment: "NEUTRAL",
    });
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

  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      await saveVillage(villageForm, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} village "${villageForm.name}".`);
      setDrawerOpen(false);
      reload();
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
      render: (r) => <strong>{r.name}</strong>,
    },
    {
      key: "ac_no",
      label: "AC",
      sortable: true,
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
      sortable: true,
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

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Localities: Villages & Urban Wards</h1>
          <p>
            Manage <span className="ra-code">villages</span> linked to Assembly Constituencies. Urban wards are unavailable until the schema includes{" "}
            <span className="ra-code">urban_wards</span>.
          </p>
        </div>
        <div className="ra-page-actions">
          <button
            type="button"
            className="ra-btn ra-btn-primary"
            onClick={openCreate}
            disabled={activeTab === "wards"}
            title={activeTab === "wards" ? wardsReason : undefined}
          >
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
          Urban Wards {wardsAvailable ? `(${wards.length})` : "(unavailable)"}
        </button>
      </div>

      {activeTab === "wards" && !wardsAvailable ? (
        <div className="ra-alert ra-alert-warning" role="status">
          Urban wards are unavailable: {wardsReason}. Create and edit are disabled for this tab.
        </div>
      ) : (
        <FilterBar
          search={activeTab === "villages" ? villageTable.search : wardTable.search}
          onSearchChange={activeTab === "villages" ? villageTable.setSearch : wardTable.setSearch}
          searchPlaceholder={
            activeTab === "villages"
              ? "Search village name, village_code, or AC..."
              : "Search ward name, ward_no, ward_code, or municipality..."
          }
          onReset={activeTab === "villages" ? villageTable.resetFilters : wardTable.resetFilters}
          filters={[
            {
              key: "ac_no",
              label: "Filter by AC",
              value: (activeTab === "villages" ? villageTable.filters.ac_no : wardTable.filters.ac_no) || "ALL",
              onChange: (v) =>
                (activeTab === "villages" ? villageTable : wardTable).setFilter("ac_no", v),
              options: [
                { value: "ALL", label: "All Constituencies" },
                ...acs.map((a) => ({ value: String(a.ac_no), label: `AC ${a.ac_no} · ${a.name}` })),
              ],
            },
          ]}
        />
      )}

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
        <div className="ra-card">
          <div className="ra-state-box" style={{ padding: "28px" }}>
            <h3>Urban Wards Unavailable</h3>
            <p>{wardsReason}</p>
            <p style={{ color: "var(--ra-text-muted)", marginTop: "8px" }}>
              No ward IDs are invented. Switch to the Villages tab to manage rural localities.
            </p>
          </div>
        </div>
      )}

      <FormDrawer
        open={drawerOpen}
        title={isEdit ? `Edit Village #${villageForm.village_id}` : "Create Village"}
        subtitle="Aligned to SQLAlchemy Villages model. AC reassignment is not allowed on edit."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-v-ac">ac_no (FK → ac)</label>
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
          <label className="ra-form-label" htmlFor="ra-v-name">name</label>
          <input
            id="ra-v-name"
            className="ra-input"
            value={villageForm.name}
            onChange={(e) => setVillageForm((p) => ({ ...p, name: e.target.value }))}
            required
          />
        </div>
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
          <label className="ra-form-label" htmlFor="ra-v-sent">sentiment</label>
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
      </FormDrawer>
    </div>
  );
}
