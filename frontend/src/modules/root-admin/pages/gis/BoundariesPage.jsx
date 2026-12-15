import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import DataTable from "../../components/DataTable.jsx";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import {
  CatalogActiveField,
  CatalogActiveStatus,
  CATALOG_ACTIVE_FILTER_OPTIONS,
} from "../../components/CatalogActiveStatus.jsx";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { useServerPagination } from "../../hooks/useServerPagination.js";
import { validateGeoJsonGeometry } from "../../services/geometryValidation.js";
import {
  importBoundariesGeoJson,
  deleteBoundary,
  bulkDeleteBoundaries,
  listBoundaries,
  listConstituencyOptions,
  saveBoundary,
} from "../../services/rootAdminApi.js";

const EMPTY_ROWS = [];
const SAMPLE_POLYGON = `{
  "type": "Polygon",
  "coordinates": [
    [
      [77.22, 29.02],
      [77.23, 29.02],
      [77.23, 29.03],
      [77.22, 29.03],
      [77.22, 29.02]
    ]
  ]
}`;

function parseGeometryInput(raw) {
  const text = String(raw || "").trim();
  if (!text) {
    throw new Error("Geometry GeoJSON is required.");
  }
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new Error("Geometry must be valid JSON.");
  }
  if (parsed?.type === "Feature") {
    parsed = parsed.geometry;
  } else if (parsed?.type === "FeatureCollection") {
    const first = parsed.features?.[0];
    parsed = first?.geometry || null;
  }
  const check = validateGeoJsonGeometry(parsed);
  if (!check.valid) {
    throw new Error(check.errors?.[0] || "Invalid Polygon/MultiPolygon geometry.");
  }
  return parsed;
}

export default function BoundariesPage() {
  const navigate = useNavigate();
  const { pushToast } = useRootAdminToast();

  const [acs, setAcs] = useState(EMPTY_ROWS);
  const [search, setSearch] = useState("");
  const [acFilter, setAcFilter] = useState("ALL");
  const [linkFilter, setLinkFilter] = useState("ALL");
  const [activeFilter, setActiveFilter] = useState("ALL");

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [form, setForm] = useState({
    name: "",
    ac_no: "",
    district_code: "",
    village_id: "",
    vil_lgd: "",
    alternate_name: "",
    reason: "",
    geometry: SAMPLE_POLYGON,
    is_active: true,
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [importBusy, setImportBusy] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [selection, setSelection] = useState({ rows: null, ids: new Set() });
  const [bulkTargets, setBulkTargets] = useState([]);

  useEffect(() => {
    let active = true;
    listConstituencyOptions()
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

  const filterKey = `${search}|${acFilter}|${linkFilter}|${activeFilter}`;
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
    fetcher: ({ page: p, page_size }) => {
      const linked =
        linkFilter === "LINKED" ? true : linkFilter === "UNLINKED" ? false : undefined;
      return listBoundaries({
        q: search || undefined,
        ac_no: acFilter !== "ALL" ? acFilter : undefined,
        linked,
        is_active: activeFilter !== "ALL" ? activeFilter : undefined,
        page: p,
        page_size,
      });
    },
    mapItems: (items) =>
      items.map((b) => ({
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
  });

  // Selection belongs to the loaded page; a refresh or page/filter change clears it.
  const selectedIds = selection.rows === rows && !loading ? selection.ids : new Set();
  const toggleRow = (objectid) => {
    const ids = new Set(selectedIds);
    if (ids.has(objectid)) ids.delete(objectid);
    else ids.add(objectid);
    setSelection({ rows, ids });
  };
  const toggleAll = () => {
    const allSelected = rows.every((row) => selectedIds.has(row.objectid));
    setSelection({ rows, ids: new Set(allSelected ? [] : rows.map((row) => row.objectid)) });
  };

  const resetFilters = () => {
    setSearch("");
    setAcFilter("ALL");
    setLinkFilter("ALL");
    setActiveFilter("ALL");
  };

  const openCreate = () => {
    setForm({
      name: "",
      ac_no: acs[0] ? String(acs[0].ac_no) : "",
      district_code: "",
      village_id: "",
      vil_lgd: "",
      alternate_name: "",
      reason: "Create boundary parcel from Root Admin list",
      geometry: SAMPLE_POLYGON,
      is_active: true,
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const handleCreate = async (event) => {
    event?.preventDefault?.();
    setFormError("");
    setSaving(true);
    try {
      const geometry = parseGeometryInput(form.geometry);
      if (!form.name.trim()) {
        throw new Error("name is required.");
      }
      if (!form.ac_no) {
        throw new Error("ac_no is required.");
      }
      const result = await saveBoundary({
        name: form.name.trim(),
        ac_no: Number(form.ac_no),
        district_code: form.district_code ? Number(form.district_code) : undefined,
        village_id: form.village_id ? Number(form.village_id) : undefined,
        vil_lgd: form.vil_lgd ? Number(form.vil_lgd) : undefined,
        alternate_name: form.alternate_name.trim() || undefined,
        reason: form.reason.trim() || undefined,
        geometry,
        is_active: form.is_active !== false,
      });
      const created = result?.boundary || result;
      const objectid = created?.objectid;
      pushToast(`Created boundary #${objectid ?? "?"} · ${created?.name || form.name}`);
      setDrawerOpen(false);
      reload();
      if (objectid != null) {
        navigate(`/root-admin/geography/boundaries/${objectid}/edit`);
      }
    } catch (err) {
      setFormError(err?.message || "Failed to create boundary.");
    } finally {
      setSaving(false);
    }
  };

  const handleImportFile = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setImportBusy(true);
    try {
      const text = await file.text();
      let parsed;
      try {
        parsed = JSON.parse(text);
      } catch {
        throw new Error("Import file must be valid GeoJSON JSON.");
      }
      const result = await importBoundariesGeoJson({
        geojson: parsed,
        reason: `Bulk GeoJSON import from ${file.name}`,
        apply: true,
      });
      const created = result?.created_count ?? result?.created?.length ?? 0;
      const skipped = result?.skipped_count ?? result?.skipped?.length ?? 0;
      pushToast(`Import complete: ${created} created, ${skipped} skipped.`);
      reload();
    } catch (err) {
      pushToast(err?.message || "GeoJSON import failed.", { type: "error" });
    } finally {
      setImportBusy(false);
    }
  };

  const handleDelete = async () => {
    if ((!deleteTarget && !bulkTargets.length) || deleting) return;
    setDeleting(true);
    setDeleteError("");
    try {
      const count = bulkTargets.length || 1;
      if (bulkTargets.length) {
        await bulkDeleteBoundaries(bulkTargets);
        pushToast(`Deleted ${count} boundary parcels.`);
      } else {
        await deleteBoundary(deleteTarget.objectid, deleteTarget.version_no ?? 0);
        pushToast(`Deleted boundary #${deleteTarget.objectid} · ${deleteTarget.name}`);
      }
      setDeleteTarget(null);
      setBulkTargets([]);
      setSelection({ rows: null, ids: new Set() });
      if (rows.length === count && page > 1) setPage(page - 1);
      else reload();
    } catch (err) {
      setDeleteError(err?.message || "Failed to delete boundary.");
    } finally {
      setDeleting(false);
    }
  };

  const columns = [
    {
      key: "objectid",
      label: "objectid",
      sortable: false,
      render: (r) => <span className="ra-code">#{r.objectid}</span>,
    },
    {
      key: "name",
      label: "Boundary Parcel",
      sortable: false,
      render: (r) => (
        <div>
          <strong>{r.name}</strong>
          {r.alternate_name && (
            <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>alt: {r.alternate_name}</div>
          )}
        </div>
      ),
    },
    { key: "ac_name", label: "AC", sortable: false },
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
      key: "is_active",
      label: "Status",
      render: (r) => <CatalogActiveStatus isActive={r.is_active} />,
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          <Link to={`/root-admin/geography/boundaries/${r.objectid}/edit`} className="ra-btn ra-btn-sm ra-btn-primary">
            Open GIS Editor
          </Link>
          <button
            type="button"
            className="ra-btn ra-btn-sm ra-btn-danger"
            aria-label={`Delete boundary ${r.name} (#${r.objectid})`}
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
          <h1>GIS Boundaries</h1>
          <p>
            Live <span className="ra-code">village_boundaries</span> parcels (SRID 4326). Create parcels here,
            then open the editor for draw, vertex edit, snap/split/merge, version history, and rollback.
          </p>
        </div>
        <div className="ra-page-actions">
          <label className="ra-btn" style={{ cursor: importBusy ? "wait" : "pointer" }}>
            {importBusy ? "Importing…" : "Import GeoJSON"}
            <input
              type="file"
              accept=".json,.geojson,application/geo+json,application/json"
              hidden
              disabled={importBusy}
              onChange={handleImportFile}
            />
          </label>
          <button
            type="button"
            className="ra-btn"
            disabled={!rows.length}
            title="Open a boundary editor and use Export GeoJSON for a full Feature download."
            onClick={() =>
              pushToast("Open a boundary in the editor to export its GeoJSON Feature.", {
                type: "info",
              })
            }
          >
            Export GeoJSON
          </button>
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            New Boundary Parcel
          </button>
        </div>
      </div>

      <FilterBar
        search={search}
        onSearchChange={setSearch}
        searchPlaceholder="Search boundary name, objectid, v_lgd, or village..."
        onReset={resetFilters}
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
            key: "link",
            label: "Filter by village link",
            value: linkFilter,
            onChange: setLinkFilter,
            options: [
              { value: "ALL", label: "All Link States" },
              { value: "LINKED", label: "Linked to Village" },
              { value: "UNLINKED", label: "Unlinked (Missing FK)" },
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
        getRowId={(r) => r.objectid}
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
              setBulkTargets(rows.filter((row) => selectedIds.has(row.objectid)));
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

      <ConfirmDialog
        open={Boolean(deleteTarget) || bulkTargets.length > 0}
        title={bulkTargets.length ? "Delete Selected Boundary Parcels" : "Delete Boundary Parcel"}
        message={`Permanently delete ${bulkTargets.length ? `${bulkTargets.length} selected boundary parcels` : `${deleteTarget?.name} (#${deleteTarget?.objectid})`} and their version history and boundary links? This cannot be undone in the editor. Linked villages are kept.`}
        confirmLabel={bulkTargets.length ? `Delete ${bulkTargets.length} Boundaries` : "Delete Boundary"}
        tone="danger"
        busy={deleting}
        onConfirm={handleDelete}
        onCancel={() => { setDeleteTarget(null); setBulkTargets([]); }}
      >
        {deleteError && <p role="alert" style={{ color: "var(--ra-danger)" }}>{deleteError}</p>}
      </ConfirmDialog>

      <FormDrawer
        open={drawerOpen}
        title="Create Boundary Parcel"
        subtitle="name + ac_no + valid Polygon/MultiPolygon geometry required. Server PostGIS validation applies."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleCreate}
        submitting={saving}
        error={formError}
        size="lg"
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-bnd-name">name</label>
          <input
            id="ra-bnd-name"
            className="ra-input"
            value={form.name}
            onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
            required
          />
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-bnd-ac">ac_no</label>
          <select
            id="ra-bnd-ac"
            className="ra-select"
            value={form.ac_no}
            onChange={(e) => setForm((p) => ({ ...p, ac_no: e.target.value }))}
            required
          >
            <option value="">Select constituency</option>
            {acs.map((a) => (
              <option key={a.ac_no} value={a.ac_no}>
                AC {a.ac_no} · {a.name}
              </option>
            ))}
          </select>
        </div>
        <div className="ra-grid-2" style={{ gap: "10px" }}>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-bnd-district">district_code (optional)</label>
            <input
              id="ra-bnd-district"
              type="number"
              className="ra-input"
              value={form.district_code}
              onChange={(e) => setForm((p) => ({ ...p, district_code: e.target.value }))}
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-bnd-village">village_id (optional)</label>
            <input
              id="ra-bnd-village"
              type="number"
              className="ra-input"
              value={form.village_id}
              onChange={(e) => setForm((p) => ({ ...p, village_id: e.target.value }))}
            />
          </div>
        </div>
        <div className="ra-grid-2" style={{ gap: "10px" }}>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-bnd-lgd">vil_lgd (optional)</label>
            <input
              id="ra-bnd-lgd"
              type="number"
              className="ra-input"
              value={form.vil_lgd}
              onChange={(e) => setForm((p) => ({ ...p, vil_lgd: e.target.value }))}
            />
          </div>
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-bnd-alt">alternate_name</label>
            <input
              id="ra-bnd-alt"
              className="ra-input"
              value={form.alternate_name}
              onChange={(e) => setForm((p) => ({ ...p, alternate_name: e.target.value }))}
            />
          </div>
        </div>
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-bnd-reason">reason</label>
          <input
            id="ra-bnd-reason"
            className="ra-input"
            value={form.reason}
            onChange={(e) => setForm((p) => ({ ...p, reason: e.target.value }))}
          />
        </div>
        <CatalogActiveField
          id="ra-bnd-active"
          checked={form.is_active}
          onChange={(is_active) => setForm((p) => ({ ...p, is_active }))}
        />
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-bnd-geom">geometry (GeoJSON Polygon/MultiPolygon)</label>
          <textarea
            id="ra-bnd-geom"
            className="ra-input"
            rows={12}
            value={form.geometry}
            onChange={(e) => setForm((p) => ({ ...p, geometry: e.target.value }))}
            required
            spellCheck={false}
            style={{ fontFamily: "ui-monospace, monospace", fontSize: "12px" }}
          />
        </div>
      </FormDrawer>
    </div>
  );
}
