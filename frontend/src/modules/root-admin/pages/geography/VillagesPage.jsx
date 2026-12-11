import { useEffect, useMemo, useState } from "react";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { useServerPagination } from "../../hooks/useServerPagination.js";
import { fetchCatalogPages } from "../../services/api/pagination.js";
import { listConstituencies, listVillages, saveVillage } from "../../services/rootAdminApi.js";

const emptyVillageForm = { village_id: "", ac_no: "", name: "", village_code: "", sentiment: "NEUTRAL" };

export default function VillagesPage() {
  const { pushToast } = useRootAdminToast();
  const [acs, setAcs] = useState([]);
  const [catalogError, setCatalogError] = useState("");
  const [search, setSearch] = useState("");
  const [acFilter, setAcFilter] = useState("ALL");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [villageForm, setVillageForm] = useState(emptyVillageForm);
  const acMap = useMemo(() => new Map(acs.map(a => [a.ac_no, a.name])), [acs]);
  useEffect(() => {
    let active = true;
    fetchCatalogPages(listConstituencies, {}).then(data => {
      if (active) setAcs(data.items || []);
    }).catch(err => { if (active) setCatalogError(err.message || "Failed to load constituencies."); });
    return () => { active = false; };
  }, []);
  const { rows, total, page, setPage, pageSize, setPageSize, totalPages, loading, error, reload } = useServerPagination({
    filterKey: `${search}|${acFilter}`,
    fetcher: ({ page, page_size }) => listVillages({ q: search || undefined, ac_no: acFilter !== "ALL" ? acFilter : undefined, page, page_size }),
  });
  const openCreate = () => {
    setIsEdit(false); setFormError("");
    setVillageForm({ ...emptyVillageForm, ac_no: String(acs[0]?.ac_no || "") });
    setDrawerOpen(true);
  };
  const openEditVillage = row => {
    setIsEdit(true); setFormError("");
    setVillageForm({ village_id: String(row.village_id), ac_no: String(row.ac_no), name: row.name, village_code: row.village_code || "", sentiment: row.sentiment || "NEUTRAL" });
    setDrawerOpen(true);
  };
  const handleSave = async () => {
    setFormError(""); setSaving(true);
    try {
      await saveVillage(villageForm, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} village "${villageForm.name}".`);
      setDrawerOpen(false); reload();
    } catch (err) { setFormError(err.message || "Failed to save village."); }
    finally { setSaving(false); }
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

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div><h1>Villages</h1><p>Manage geographic records within each assembly constituency. Original names are retained.</p></div>
        <div className="ra-page-actions"><button type="button" className="ra-btn ra-btn-primary" onClick={openCreate} disabled={!acs.length}><IconPlus size={15} />Add Village</button></div>
      </div>
      {catalogError && <div className="ra-alert ra-alert-warning" role="alert">{catalogError}</div>}
      <FilterBar search={search} onSearchChange={setSearch} searchPlaceholder="Search village name, code, or ID..." onReset={() => { setSearch(""); setAcFilter("ALL"); }}
        filters={[{ key: "ac_no", label: "Filter by AC", value: acFilter, onChange: setAcFilter, options: [{ value: "ALL", label: "All Constituencies" }, ...acs.map(a => ({ value: String(a.ac_no), label: `AC ${a.ac_no} · ${a.name}` }))] }]} />
      <DataTable columns={villageColumns} rows={rows} getRowId={r => r.village_id} loading={loading} error={error} onRetry={reload} page={page} totalPages={totalPages} pageSize={pageSize} totalItems={total} onPageChange={setPage} onPageSizeChange={setPageSize} />
      <FormDrawer open={drawerOpen} title={isEdit ? `Edit Village #${villageForm.village_id}` : "Create Village"} subtitle="Village records stay within their original constituency." onClose={() => setDrawerOpen(false)} onSubmit={handleSave} submitting={saving} error={formError}>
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

      </FormDrawer>
    </div>
  );
}
