import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import {
  CatalogActiveField,
  CatalogActiveStatus,
  CATALOG_ACTIVE_FILTER_OPTIONS,
} from "../../components/CatalogActiveStatus.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { useServerPagination } from "../../hooks/useServerPagination.js";
import { bulkDeleteVillages, deleteVillage, listConstituencyOptions, listVillages, saveVillage } from "../../services/rootAdminApi.js";

const LOCALITY_TYPES = [
  { value: "unknown", label: "Unknown" },
  { value: "village", label: "Village" },
  { value: "city_town", label: "City / Town" },
  { value: "ward", label: "Ward" },
  { value: "area", label: "Area" },
];

const emptyLocalityForm = {
  village_id: "",
  ac_no: "",
  name: "",
  village_code: "",
  sentiment: "NEUTRAL",
  locality_type: "unknown",
  reason: "",
  is_active: true,
};

export default function VillagesPage() {
  const { pushToast } = useRootAdminToast();
  const [acs, setAcs] = useState([]);
  const [catalogError, setCatalogError] = useState("");
  const [search, setSearch] = useState("");
  const [acFilter, setAcFilter] = useState("ALL");
  const [activeFilter, setActiveFilter] = useState("ALL");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isEdit, setIsEdit] = useState(false);
  const [originalAc, setOriginalAc] = useState("");
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [selection, setSelection] = useState({ rows: null, ids: new Set() });
  const [bulkTargets, setBulkTargets] = useState([]);
  const [geometryTarget, setGeometryTarget] = useState(null);
  const [localityForm, setLocalityForm] = useState(emptyLocalityForm);
  const acMap = useMemo(() => new Map(acs.map((a) => [a.ac_no, a.name])), [acs]);
  useEffect(() => {
    let active = true;
    listConstituencyOptions()
      .then((data) => {
        if (active) setAcs(data.items || []);
      })
      .catch((err) => {
        if (active) setCatalogError(err.message || "Failed to load constituencies.");
      });
    return () => {
      active = false;
    };
  }, []);
  const { rows, total, page, setPage, pageSize, setPageSize, totalPages, loading, error, reload } =
    useServerPagination({
      filterKey: `${search}|${acFilter}|${activeFilter}`,
      fetcher: ({ page, page_size }) =>
        listVillages({
          q: search || undefined,
          ac_no: acFilter !== "ALL" ? acFilter : undefined,
          is_active: activeFilter !== "ALL" ? activeFilter : undefined,
          page,
          page_size,
        }),
    });
  const selectedIds = selection.rows === rows && !loading ? selection.ids : new Set();
  const toggleRow = (villageId) => {
    const ids = new Set(selectedIds);
    if (ids.has(villageId)) ids.delete(villageId);
    else ids.add(villageId);
    setSelection({ rows, ids });
  };
  const toggleAll = () => {
    const allSelected = rows.every((row) => selectedIds.has(row.village_id));
    setSelection({ rows, ids: new Set(allSelected ? [] : rows.map((row) => row.village_id)) });
  };
  const openCreate = () => {
    setIsEdit(false);
    setFormError("");
    setLocalityForm({ ...emptyLocalityForm, ac_no: String(acs[0]?.ac_no || "") });
    setDrawerOpen(true);
  };
  const openEditLocality = (row) => {
    setIsEdit(true);
    setOriginalAc(String(row.ac_no));
    setFormError("");
    setLocalityForm({
      village_id: String(row.village_id),
      ac_no: String(row.ac_no),
      name: row.name,
      village_code: row.village_code || "",
      sentiment: row.sentiment || "NEUTRAL",
      locality_type: row.locality_type || "unknown",
      reason: "",
      is_active: row.is_active !== false,
    });
    setDrawerOpen(true);
  };
  const handleSave = async () => {
    setFormError("");
    setSaving(true);
    try {
      if (isEdit && localityForm.ac_no !== originalAc && !localityForm.reason.trim()) {
        throw new Error("Enter a reason for changing the locality's AC.");
      }
      await saveVillage(localityForm, isEdit);
      pushToast(`${isEdit ? "Updated" : "Created"} locality "${localityForm.name}".`);
      setDrawerOpen(false);
      reload();
    } catch (err) {
      setFormError(err.message || "Failed to save locality.");
    } finally {
      setSaving(false);
    }
  };
  const handleDelete = async () => {
    if ((!deleteTarget && !bulkTargets.length) || deleting) return;
    setDeleting(true);
    setDeleteError("");
    try {
      const count = bulkTargets.length || 1;
      if (bulkTargets.length) {
        await bulkDeleteVillages(bulkTargets.map((row) => row.village_id));
        pushToast(`Deleted ${count} localities.`);
      } else {
        await deleteVillage(deleteTarget.village_id);
        pushToast(`Deleted locality "${deleteTarget.name}" (#${deleteTarget.village_id}).`);
      }
      setDeleteTarget(null);
      setBulkTargets([]);
      setSelection({ rows: null, ids: new Set() });
      if (rows.length === count && page > 1) setPage(page - 1);
      else reload();
    } catch (err) {
      setDeleteError(err?.message || "Failed to delete locality.");
    } finally {
      setDeleting(false);
    }
  };
  const localityColumns = [
    {
      key: "village_id",
      label: "village_id",
      sortable: false,
      render: (r) => <span className="ra-code">{r.village_id}</span>,
    },
    {
      key: "name",
      label: "Locality Name",
      sortable: false,
      render: (r) => <strong>{r.name}</strong>,
    },
    {
      key: "locality_type",
      label: "Type",
      sortable: false,
      render: (r) => r.locality_type || "unknown",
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
      key: "is_active",
      label: "Status",
      render: (r) => <CatalogActiveStatus isActive={r.is_active} />,
    },
    {
      key: "boundaries",
      label: "Geometry",
      render: (r) => {
        const boundaries = r.boundaries || [];
        if (!boundaries.length) return r.has_geometry ? (
          <Link className="ra-btn ra-btn-sm" to={`/root-admin/geography/villages/${r.village_id}/geometry`}>
            View Geometry
          </Link>
        ) : <span className="ra-text-muted">No geometry linked</span>;
        if (boundaries.length === 1 && boundaries[0].confirmed) return (
          <Link className="ra-btn ra-btn-sm" to={`/root-admin/geography/boundaries/${boundaries[0].objectid}/edit`}>
            Open Geometry
          </Link>
        );
        return (
          <button type="button" className="ra-btn ra-btn-sm" onClick={() => setGeometryTarget(r)}>
            {boundaries.some((boundary) => !boundary.confirmed) ? "Review geometry link" : `View ${boundaries.length} boundaries`}
          </button>
        );
      },
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEditLocality(r)}>
            Edit
          </button>
          <button
            type="button"
            className="ra-btn ra-btn-sm ra-btn-danger"
            aria-label={`Delete locality ${r.name} (#${r.village_id})`}
            onClick={() => { setDeleteError(""); setDeleteTarget(r); }}
          >
            Delete
          </button>
        </div>
      ),
    },
  ];

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>Localities</h1>
          <p>
            Villages, cities, wards, and areas within each assembly constituency. Stored as{" "}
            <span className="ra-code">villages</span>; API paths keep <span className="ra-code">village_id</span>.
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate} disabled={!acs.length}>
            <IconPlus size={15} />
            Add Locality
          </button>
        </div>
      </div>
      {catalogError && (
        <div className="ra-alert ra-alert-warning" role="alert">
          {catalogError}
        </div>
      )}
      <FilterBar
        search={search}
        onSearchChange={setSearch}
        searchPlaceholder="Search locality name, code, or ID..."
        onReset={() => {
          setSearch("");
          setAcFilter("ALL");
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
            key: "is_active",
            label: "Catalog status",
            value: activeFilter,
            onChange: setActiveFilter,
            options: CATALOG_ACTIVE_FILTER_OPTIONS,
          },
        ]}
      />
      <DataTable
        columns={localityColumns}
        rows={rows}
        getRowId={(r) => r.village_id}
        selectable
        selectedIds={selectedIds}
        onToggleRow={toggleRow}
        onToggleAll={toggleAll}
        onClearSelection={() => setSelection({ rows, ids: new Set() })}
        bulkActions={
          <button
            type="button"
            className="ra-btn ra-btn-sm ra-btn-danger"
            disabled={deleting || !selectedIds.size}
            onClick={() => {
              setDeleteError("");
              setBulkTargets(rows.filter((row) => selectedIds.has(row.village_id)));
            }}
          >
            Delete selected ({selectedIds.size})
          </button>
        }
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
        open={Boolean(geometryTarget)}
        title={`Geometry · ${geometryTarget?.name || "Locality"}`}
        subtitle="Review the boundary identity and link evidence before opening its editor."
        onClose={() => setGeometryTarget(null)}
      >
        {(geometryTarget?.boundaries || []).map((boundary) => (
          <div key={boundary.objectid} className="ra-form-field">
            {!boundary.confirmed && (
              <div className="ra-alert ra-alert-warning" role="alert">
                Unverified match: {geometryTarget.name} (#{geometryTarget.village_id}) → {boundary.name} (#{boundary.objectid}).
                {boundary.primary_village_id != null && Number(boundary.primary_village_id) !== Number(geometryTarget.village_id)
                  ? ` This boundary is primarily linked to a different locality (#${boundary.primary_village_id}).` : ""}
                {` Match method: ${boundary.match_method}. This is a candidate link, not a confirmed geometry assignment.`}
              </div>
            )}
            <Link className="ra-btn" to={`/root-admin/geography/boundaries/${boundary.objectid}/edit`}>
              {boundary.confirmed ? "Open" : "Inspect"} #{boundary.objectid} · {boundary.name} · AC {boundary.ac_no}
            </Link>
          </div>
        ))}
      </FormDrawer>
      <ConfirmDialog
        open={Boolean(deleteTarget) || bulkTargets.length > 0}
        title={bulkTargets.length ? "Delete Selected Localities" : "Delete Locality"}
        message={`Permanently delete ${bulkTargets.length ? `${bulkTargets.length} selected localities` : `${deleteTarget?.name} (#${deleteTarget?.village_id})`}? This cannot be undone. Localities referenced by other records must be unlinked first. If any selected locality cannot be deleted, none will be deleted.`}
        confirmLabel={bulkTargets.length ? `Delete ${bulkTargets.length} Localities` : "Delete Locality"}
        tone="danger"
        busy={deleting}
        onConfirm={handleDelete}
        onCancel={() => { setDeleteTarget(null); setBulkTargets([]); }}
      >
        {deleteError && <p role="alert" style={{ color: "var(--ra-danger)" }}>{deleteError}</p>}
      </ConfirmDialog>
      <FormDrawer
        open={drawerOpen}
        title={isEdit ? `Edit Locality #${localityForm.village_id}` : "Create Locality"}
        subtitle="Edit locality details and constituency assignment. Changes are recorded in the audit log."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSave}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-v-ac">
            ac_no (FK → ac)
          </label>
          <select
            id="ra-v-ac"
            className="ra-select"
            value={localityForm.ac_no}
            disabled={saving}
            onChange={(e) => setLocalityForm((p) => ({ ...p, ac_no: e.target.value }))}
            required
          >
            {acs.map((a) => (
              <option key={a.ac_no} value={a.ac_no}>
                AC {a.ac_no} · {a.name}
              </option>
            ))}
          </select>
        </div>
        {isEdit && localityForm.ac_no !== originalAc && (
          <>
            <div className="ra-alert ra-alert-warning">
              This changes the locality's AC. Linked boundaries, polling stations, and election booths keep their current AC assignments; review those separately.
            </div>
            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-v-ac-reason">AC change reason</label>
              <input
                id="ra-v-ac-reason"
                className="ra-input"
                value={localityForm.reason}
                onChange={(e) => setLocalityForm((p) => ({ ...p, reason: e.target.value }))}
                placeholder="Why is this locality changing constituency?"
                disabled={saving}
                required
              />
            </div>
          </>
        )}
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-v-name">
            name
          </label>
          <input
            id="ra-v-name"
            className="ra-input"
            value={localityForm.name}
            onChange={(e) => setLocalityForm((p) => ({ ...p, name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-v-type">
            locality_type
          </label>
          <select
            id="ra-v-type"
            className="ra-select"
            value={localityForm.locality_type}
            onChange={(e) => setLocalityForm((p) => ({ ...p, locality_type: e.target.value }))}
          >
            {LOCALITY_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-v-code">
            village_code
          </label>
          <input
            id="ra-v-code"
            className="ra-input"
            value={localityForm.village_code}
            onChange={(e) => setLocalityForm((p) => ({ ...p, village_code: e.target.value }))}
          />
        </div>
        <CatalogActiveField
          id="ra-v-active"
          checked={localityForm.is_active}
          onChange={(is_active) => setLocalityForm((p) => ({ ...p, is_active }))}
        />
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-v-sent">
            sentiment
          </label>
          <select
            id="ra-v-sent"
            className="ra-select"
            value={localityForm.sentiment}
            onChange={(e) => setLocalityForm((p) => ({ ...p, sentiment: e.target.value }))}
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
