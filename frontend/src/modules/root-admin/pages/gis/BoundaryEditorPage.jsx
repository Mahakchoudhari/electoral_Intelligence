import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import L from "leaflet";
import {
  GeoJSON,
  MapContainer,
  Marker,
  Polygon,
  Polyline,
  TileLayer,
  Tooltip,
  useMap,
  useMapEvents,
} from "react-leaflet";
import "leaflet/dist/leaflet.css";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import { getBoundaryEditorCatalogs } from "../../services/api/gisApi.js";
import {
  cloneGeometry,
  closeRing,
  computeGeometryBbox,
  countGeometryVertices,
  extractPolygons,
  validateGeoJsonGeometry,
} from "../../services/geometryValidation.js";
import {
  exportBoundaryGeoJson,
  getBoundaryById,
  listBoundaryVersions,
  mergeBoundaries,
  rollbackBoundary,
  saveBoundary,
  snapBoundary,
  splitBoundary,
  validateBoundaryGeometry,
} from "../../services/rootAdminApi.js";

const DEFAULT_SNAP_TOLERANCE_DEG = 0.00015;
const VERTEX_PAGE_SIZE = 200;

const SAMPLE_UPLOAD_GEOJSON = {
  type: "Feature",
  properties: { source: "Sample geometry template" },
  geometry: {
    type: "MultiPolygon",
    coordinates: [
      [
        [
          [77.18, 29.028],
          [77.212, 29.025],
          [77.22, 29.055],
          [77.192, 29.064],
          [77.175, 29.048],
          [77.18, 29.028],
        ],
      ],
      [
        [
          [77.224, 29.032],
          [77.242, 29.032],
          [77.242, 29.048],
          [77.224, 29.048],
          [77.224, 29.032],
        ],
      ],
    ],
  },
};

function FitBoundsHelper({ geometry }) {
  const map = useMap();
  useEffect(() => {
    const observer = new ResizeObserver(() => map.invalidateSize({ pan: false }));
    observer.observe(map.getContainer());
    return () => observer.disconnect();
  }, [map]);
  useEffect(() => {
    const bbox = computeGeometryBbox(geometry);
    if (!bbox) return;
    map.fitBounds(
      [
        [bbox.minLat, bbox.minLng],
        [bbox.maxLat, bbox.maxLng],
      ],
      { padding: [36, 36], maxZoom: 15, animate: false }
    );
  }, [map, geometry]);
  return null;
}

function MapDrawEvents({ active, onAddPoint }) {
  useMapEvents({
    click(event) {
      if (!active) return;
      onAddPoint([
        Number(event.latlng.lng.toFixed(6)),
        Number(event.latlng.lat.toFixed(6)),
      ]);
    },
  });
  return null;
}

function createVertexIcon(isSelected) {
  return L.divIcon({
    className: "",
    html: `<div class="ra-vertex-handle ${isSelected ? "is-active" : ""}"></div>`,
    iconSize: [12, 12],
    iconAnchor: [6, 6],
  });
}

function boundaryMetadata(boundary) {
  return {
    name: boundary.name || "",
    alternate_name: boundary.alternate_name || "",
    ac_no: String(boundary.ac_no ?? ""),
    village_id: String(boundary.village_id ?? ""),
    v_lgd: String(boundary.vil_lgd ?? boundary.v_lgd ?? ""),
  };
}

function initialDraft(geometry) {
  return { geometry, undo: [], redo: [] };
}

function createMidpointIcon() {
  return L.divIcon({
    className: "ra-midpoint-handle",
    html: `<div style="width:9px;height:9px;border-radius:50%;background:#f59e0b;border:2px solid #fff;opacity:0.9;"></div>`,
    iconSize: [9, 9],
    iconAnchor: [4.5, 4.5],
  });
}

export default function BoundaryEditorPage() {
  const { id } = useParams();
  const { data, loading, error } = useRootAdminResource(
    ({ signal }) => getBoundaryById(id, { include_geojson: "full", signal }),
    id
  );

  if (loading && !data) {
    return (
      <div className="ra-card">
        <div className="ra-card-body" aria-busy="true">Loading GIS Boundary Editor...</div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="ra-card">
        <div className="ra-state-box" role="alert">
          <h3>Boundary not found</h3>
          <p>{error}</p>
          <Link to="/root-admin/geography/boundaries" className="ra-btn ra-btn-primary">
            Back to GIS Boundaries
          </Link>
        </div>
      </div>
    );
  }

  if (!data) return null;
  return <BoundaryEditor key={id} id={id} data={data} />;
}

function BoundaryEditor({ id, data }) {
  const navigate = useNavigate();
  const { pushToast } = useRootAdminToast();
  const [saved, setSaved] = useState(data.boundary);
  const [expectedVersionNo, setExpectedVersionNo] = useState(
    () => data.expected_version_no ?? data.boundary?.version_no ?? 0
  );
  const [meta, setMeta] = useState(() => boundaryMetadata(saved));
  const [villageCatalog, setVillageCatalog] = useState({ ac: String(saved.ac_no), items: data.villages || [] });
  const [editorCatalog, setEditorCatalog] = useState({ acs: [], allBoundaries: [] });
  const [villagesLoading, setVillagesLoading] = useState(false);
  const [villagesError, setVillagesError] = useState("");
  const [draft, setDraft] = useState(() => initialDraft(saved.gis_object));
  const draftGeom = draft.geometry;
  const originalGeom = saved.gis_object;
  const [activePolyIdx, setActivePolyIdx] = useState(0);
  const [selectedVertexIdx, setSelectedVertexIdx] = useState(null);
  const [vertexPage, setVertexPage] = useState(0);
  const [showOriginalOverlay, setShowOriginalOverlay] = useState(true);
  const [showBasemap, setShowBasemap] = useState(true);
  const [drawMode, setDrawMode] = useState(false);
  const [drawAppendMulti, setDrawAppendMulti] = useState(false);
  const [drawnPoints, setDrawnPoints] = useState([]);
  const [toolMode, setToolMode] = useState("idle"); // idle | snap | split | merge
  const [snapTolerance, setSnapTolerance] = useState(DEFAULT_SNAP_TOLERANCE_DEG);
  const [snapReferenceId, setSnapReferenceId] = useState("");
  const [bladePoints, setBladePoints] = useState([]);
  const [mergeSourceId, setMergeSourceId] = useState("");
  const [mergePreviewGeom, setMergePreviewGeom] = useState(null);
  const [advancedReason, setAdvancedReason] = useState("");
  const [confirmAdvanced, setConfirmAdvanced] = useState(null); // snap | split | merge
  const [fitTriggerGeom, setFitTriggerGeom] = useState(originalGeom);
  const [saving, setSaving] = useState(false);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [pendingRoute, setPendingRoute] = useState("");
  const [geojsonError, setGeojsonError] = useState("");
  const [saveReason, setSaveReason] = useState("");
  const [confirmSave, setConfirmSave] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [versions, setVersions] = useState([]);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [rollbackVersionNo, setRollbackVersionNo] = useState("");
  const [rollbackReason, setRollbackReason] = useState("");
  const [serverValidation, setServerValidation] = useState(null);
  const fileInputRef = useRef(null);
  const readOnly = data?.read_only === true || data?.writable === false;
  const canEdit = !readOnly;

  useEffect(() => {
    if (!meta.ac_no) return;
    let active = true;
    const controller = new AbortController();
    (async () => {
      setVillagesLoading(true);
      setVillagesError("");
      try {
        const result = await getBoundaryEditorCatalogs(meta.ac_no, { signal: controller.signal });
        if (!active) return;
        setVillageCatalog({ ac: meta.ac_no, items: result.villages || [] });
        setEditorCatalog(result);
      } catch (err) {
        if (active) setVillagesError(err?.message || "Unable to load villages for this AC.");
      } finally {
        if (active) setVillagesLoading(false);
      }
    })();
    return () => { active = false; controller.abort(); };
  }, [meta.ac_no]);

  const clearAdvancedTool = () => {
    setToolMode("idle");
    setBladePoints([]);
    setMergePreviewGeom(null);
    setConfirmAdvanced(null);
  };

  const validation = useMemo(() => validateGeoJsonGeometry(draftGeom), [draftGeom]);
  const originalVertexCount = useMemo(() => countGeometryVertices(originalGeom), [originalGeom]);
  const polygons = useMemo(() => extractPolygons(draftGeom), [draftGeom]);
  const activeOuterRing = polygons[activePolyIdx]?.[0] || [];
  const first = activeOuterRing[0];
  const last = activeOuterRing.at(-1);
  const isClosed = first && last && first[0] === last[0] && first[1] === last[1];
  const editableVertices = isClosed ? activeOuterRing.slice(0, -1) : activeOuterRing;
  const vertexPageCount = Math.max(1, Math.ceil(editableVertices.length / VERTEX_PAGE_SIZE));
  const visibleVertexPage = Math.min(vertexPage, vertexPageCount - 1);
  const vertexOffset = visibleVertexPage * VERTEX_PAGE_SIZE;
  const visibleVertices = editableVertices.slice(vertexOffset, vertexOffset + VERTEX_PAGE_SIZE);
  const savedMeta = boundaryMetadata(saved);
  const geometryDirty = useMemo(() => JSON.stringify(draftGeom) !== JSON.stringify(originalGeom), [draftGeom, originalGeom]);
  const isDirty = Object.keys(meta).some((key) => meta[key] !== savedMeta[key]) || geometryDirty;
  const hasUnsavedEdits = isDirty || drawnPoints.length > 0;

  useEffect(() => {
    if (!hasUnsavedEdits) return;
    const confirmLeave = (event) => {
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener("beforeunload", confirmLeave);
    return () => window.removeEventListener("beforeunload", confirmLeave);
  }, [hasUnsavedEdits]);

  useEffect(() => {
    if (!canEdit || !id) return;
    let cancelled = false;
    (async () => {
      setVersionsLoading(true);
      try {
        const result = await listBoundaryVersions(id, { page: 1, page_size: 25 });
        if (!cancelled) setVersions(result.items || []);
      } catch {
        if (!cancelled) setVersions([]);
      } finally {
        if (!cancelled) setVersionsLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [canEdit, id, expectedVersionNo]);

  const selectPart = (index) => {
    setActivePolyIdx(index);
    setSelectedVertexIdx(null);
    setVertexPage(0);
  };

  const requestRoute = (path) => {
    if (!hasUnsavedEdits) {
      navigate(path);
      return;
    }
    setPendingRoute(path);
    setConfirmDiscard(true);
  };

  const commitDraftGeometry = (nextGeom) => {
    setDraft((current) => {
      const undo = [...current.undo.slice(-24), current.geometry];
      let vertices = undo.reduce((sum, geom) => sum + countGeometryVertices(geom), 0);
      while (undo.length > 1 && vertices > 250000) vertices -= countGeometryVertices(undo.shift());
      return { geometry: nextGeom, undo, redo: [] };
    });
  };

  const updateVertex = (vertexIdx, nextLng, nextLat) => {
    if (!draftGeom) return;
    const next = cloneGeometry(draftGeom);
    const polyList = next.type === "Polygon" ? [next.coordinates] : next.coordinates;
    const ring = polyList[activePolyIdx]?.[0];
    if (!ring) return;

    const rounded = [Number(Number(nextLng).toFixed(6)), Number(Number(nextLat).toFixed(6))];
    if (ring[vertexIdx][0] === rounded[0] && ring[vertexIdx][1] === rounded[1]) return;
    const vertices = editableVertices.slice();
    vertices[vertexIdx] = rounded;
    polyList[activePolyIdx][0] = closeRing(vertices);
    commitDraftGeometry(next);
    setSelectedVertexIdx(vertexIdx);
  };

  const insertMidpointVertex = (afterIdx) => {
    if (!draftGeom || editableVertices.length < 2) return;
    const next = cloneGeometry(draftGeom);
    const polyList = next.type === "Polygon" ? [next.coordinates] : next.coordinates;
    const ring = polyList[activePolyIdx]?.[0];
    if (!ring) return;

    const p1 = editableVertices[afterIdx];
    const p2 = editableVertices[(afterIdx + 1) % editableVertices.length];
    const mid = [
      Number(((p1[0] + p2[0]) / 2).toFixed(6)),
      Number(((p1[1] + p2[1]) / 2).toFixed(6)),
    ];
    const vertices = editableVertices.slice();
    vertices.splice(afterIdx + 1, 0, mid);
    polyList[activePolyIdx][0] = closeRing(vertices);
    commitDraftGeometry(next);
    setSelectedVertexIdx(afterIdx + 1);
  };

  const deleteVertex = (vertexIdx) => {
    if (editableVertices.length <= 3) {
      pushToast("A polygon ring requires at least 3 distinct vertices.", { type: "warning" });
      return;
    }
    const next = cloneGeometry(draftGeom);
    const polyList = next.type === "Polygon" ? [next.coordinates] : next.coordinates;
    const ring = polyList[activePolyIdx]?.[0];
    if (!ring) return;
    const open = editableVertices.slice();
    open.splice(vertexIdx, 1);
    polyList[activePolyIdx][0] = closeRing(open);
    commitDraftGeometry(next);
    setSelectedVertexIdx(null);
  };

  const handleFinishDrawing = () => {
    if (drawnPoints.length < 3) {
      pushToast("Click at least 3 points on the map before finishing a polygon.", { type: "warning" });
      return;
    }
    const closed = closeRing(drawnPoints);
    let nextGeom;
    if (drawAppendMulti && draftGeom) {
      const existingPolys = extractPolygons(draftGeom);
      nextGeom = {
        type: "MultiPolygon",
        coordinates: [...existingPolys, [closed]],
      };
      selectPart(existingPolys.length);
    } else {
      nextGeom = {
        type: "Polygon",
        coordinates: [closed],
      };
      selectPart(0);
    }
    commitDraftGeometry(nextGeom);
    setDrawMode(false);
    setDrawnPoints([]);
    pushToast("Applied drawn polygon to draft geometry.");
  };

  const handleUploadGeoJsonFile = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setGeojsonError("");
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      if (parsed?.type === "FeatureCollection" && parsed.features?.length !== 1) {
        throw new Error("Upload a single GeoJSON feature or combine polygon parts into a MultiPolygon.");
      }
      const geom =
        parsed.type === "FeatureCollection"
          ? parsed.features?.[0]?.geometry
          : parsed.type === "Feature"
            ? parsed.geometry
            : parsed;
      const check = validateGeoJsonGeometry(geom);
      if (!check.valid) {
        setGeojsonError(check.errors.join(" "));
        return;
      }
      commitDraftGeometry(geom);
      setFitTriggerGeom(geom);
      selectPart(0);
      pushToast(`Loaded ${geom.type} from "${file.name}".`);
    } catch (err) {
      setGeojsonError(err?.message || "Invalid GeoJSON file.");
    }
  };

  const handleLoadSampleGeoJson = () => {
    setGeojsonError("");
    const geom = cloneGeometry(SAMPLE_UPLOAD_GEOJSON.geometry);
    commitDraftGeometry(geom);
    setFitTriggerGeom(geom);
    selectPart(0);
    pushToast("Loaded sample MultiPolygon GeoJSON into draft editor.");
  };

  const stepHistory = (direction) => {
    const other = direction === "undo" ? "redo" : "undo";
    const geometry = draft[direction].at(-1);
    setDraft({
      geometry,
      [direction]: draft[direction].slice(0, -1),
      [other]: [...draft[other].slice(-24), draftGeom],
    });
    setFitTriggerGeom(geometry);
    selectPart(Math.min(activePolyIdx, Math.max(0, extractPolygons(geometry).length - 1)));
  };

  const handleDiscardChanges = () => {
    setMeta(boundaryMetadata(saved));
    setDraft(initialDraft(originalGeom));
    setFitTriggerGeom(originalGeom);
    selectPart(0);
    setDrawMode(false);
    setDrawnPoints([]);
    setGeojsonError("");
    setConfirmDiscard(false);
    if (pendingRoute) navigate(pendingRoute);
    setPendingRoute("");
    pushToast("Discarded unsaved GIS boundary changes.", { type: "warning" });
  };

  const handleServerValidate = async () => {
    if (!draftGeom) return;
    try {
      const result = await validateBoundaryGeometry(draftGeom);
      setServerValidation(result);
      if (result.valid) {
        pushToast(
          `Server validation passed (${result.vertex_count} vertices, ${Number(result.area_sq_km).toFixed(4)} km²).`
        );
      } else {
        pushToast((result.errors || []).join(" ") || "Server validation failed.", {
          type: "warning",
        });
      }
    } catch (err) {
      pushToast(err?.message || "Server validation request failed.", { type: "error" });
    }
  };

  const handleSave = async () => {
    if (saving || !confirmSave) return;
    if (!canEdit) {
      pushToast("GIS boundary updates are not available in this session.", { type: "warning" });
      return;
    }
    if (!validation.valid) {
      pushToast("Fix client-side geometry errors before saving.", { type: "warning" });
      return;
    }
    const reason = saveReason.trim();
    if (!reason) {
      setSaveError("Enter a reason before saving boundary changes.");
      return;
    }
    setSaveError("");
    setSaving(true);
    try {
      const result = await saveBoundary({
        objectid: Number(id),
        geometry: geometryDirty ? draftGeom : undefined,
        ac_no: Number(meta.ac_no),
        expected_version_no: expectedVersionNo,
        name: meta.name,
        alternate_name: meta.alternate_name || null,
        village_id: meta.village_id ? Number(meta.village_id) : null,
        clear_village_id: !meta.village_id,
        vil_lgd: meta.v_lgd ? Number(meta.v_lgd) : null,
        clear_vil_lgd: !meta.v_lgd,
        reason,
      });
      const nextBoundary = result.boundary || result;
      setSaved(nextBoundary);
      setExpectedVersionNo(
        result.expected_version_no ?? nextBoundary.version_no ?? expectedVersionNo + 1
      );
      setMeta(boundaryMetadata(nextBoundary));
      setDraft(initialDraft(nextBoundary.gis_object));
      setFitTriggerGeom(nextBoundary.gis_object);
      setSaveReason("");
      setConfirmSave(false);
      setDrawMode(false);
      setDrawnPoints([]);
      pushToast(`Saved boundary #${nextBoundary.objectid} as version ${nextBoundary.version_no}.`);
    } catch (err) {
      const status = err?.status || err?.statusCode;
      setSaveError(
        err?.message ||
          (status === 409
            ? "Stale version — reload the boundary and retry."
            : "Failed to save boundary.")
      );
    } finally {
      setSaving(false);
    }
  };

  const handleExport = async () => {
    try {
      const feature = await exportBoundaryGeoJson(id);
      const blob = new Blob([JSON.stringify(feature, null, 2)], {
        type: "application/geo+json",
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `village_boundary_${id}.geojson`;
      anchor.click();
      URL.revokeObjectURL(url);
      pushToast(`Exported boundary #${id} GeoJSON.`);
    } catch (err) {
      pushToast(err?.message || "Export failed.", { type: "error" });
    }
  };

  const handleRollback = async () => {
    if (!canEdit) return;
    const target = Number(rollbackVersionNo);
    const reason = rollbackReason.trim();
    if (!Number.isFinite(target) || target < 1) {
      pushToast("Select a target version to roll back to.", { type: "warning" });
      return;
    }
    if (!reason) {
      pushToast("Enter a reason for rollback.", { type: "warning" });
      return;
    }
    setSaving(true);
    try {
      const result = await rollbackBoundary(id, {
        target_version_no: target,
        expected_version_no: expectedVersionNo,
        reason,
      });
      const nextBoundary = result.boundary || result;
      setSaved(nextBoundary);
      setExpectedVersionNo(
        result.expected_version_no ?? nextBoundary.version_no ?? expectedVersionNo + 1
      );
      setMeta(boundaryMetadata(nextBoundary));
      setDraft(initialDraft(nextBoundary.gis_object));
      setFitTriggerGeom(nextBoundary.gis_object);
      setRollbackReason("");
      setRollbackVersionNo("");
      pushToast(`Rolled back to version ${target}; now at version ${nextBoundary.version_no}.`);
    } catch (err) {
      pushToast(err?.message || "Rollback failed.", { type: "error" });
    } finally {
      setSaving(false);
    }
  };

  const applyBoundaryResult = (result, message) => {
    const nextBoundary = result.boundary || result;
    if (nextBoundary?.gis_object) {
      setSaved(nextBoundary);
      setExpectedVersionNo(
        result.expected_version_no ?? nextBoundary.version_no ?? expectedVersionNo + 1
      );
      setMeta(boundaryMetadata(nextBoundary));
      setDraft(initialDraft(nextBoundary.gis_object));
      setFitTriggerGeom(nextBoundary.gis_object);
    } else if (result.original?.version_no != null) {
      setExpectedVersionNo(result.original.version_no);
    }
    setAdvancedReason("");
    clearAdvancedTool();
    pushToast(message);
  };

  const beginSnapTool = () => {
    if (!canEdit) return;
    if (hasUnsavedEdits) {
      pushToast("Save or discard draft edits before snapping the saved geometry.", {
        type: "warning",
      });
      return;
    }
    setDrawMode(false);
    setDrawnPoints([]);
    setBladePoints([]);
    setMergePreviewGeom(null);
    setToolMode("snap");
    setAdvancedReason("");
  };

  const beginSplitTool = () => {
    if (!canEdit) return;
    if (hasUnsavedEdits) {
      pushToast("Save or discard draft edits before splitting the saved geometry.", {
        type: "warning",
      });
      return;
    }
    setDrawMode(false);
    setDrawnPoints([]);
    setMergePreviewGeom(null);
    setBladePoints([]);
    setToolMode("split");
    setAdvancedReason("");
    pushToast("Click the map to draw a cutting LineString (2+ points).", { type: "info" });
  };

  const beginMergeTool = () => {
    if (!canEdit) return;
    if (hasUnsavedEdits) {
      pushToast("Save or discard draft edits before merging.", { type: "warning" });
      return;
    }
    setDrawMode(false);
    setDrawnPoints([]);
    setBladePoints([]);
    setMergePreviewGeom(null);
    setToolMode("merge");
    setAdvancedReason("");
  };

  const loadMergePreview = async () => {
    const sourceId = Number(mergeSourceId);
    if (!Number.isFinite(sourceId) || sourceId <= 0) {
      pushToast("Enter a valid source objectid to preview merge.", { type: "warning" });
      return;
    }
    if (sourceId === Number(id)) {
      pushToast("Source objectid must differ from the current boundary.", { type: "warning" });
      return;
    }
    try {
      const detail = await getBoundaryById(sourceId, { include_geojson: "full" });
      const geom = detail?.boundary?.gis_object || detail?.gis_object;
      if (!geom) {
        pushToast("Source boundary has no geometry to preview.", { type: "warning" });
        return;
      }
      if (detail?.boundary?.ac_no != null && Number(detail.boundary.ac_no) !== Number(meta.ac_no)) {
        pushToast(
          `Source AC ${detail.boundary.ac_no} differs from current AC ${meta.ac_no}; merge will be rejected.`,
          { type: "warning" }
        );
      }
      setMergePreviewGeom(geom);
      pushToast(`Loaded merge preview for #${sourceId}. Source village links are preserved.`);
    } catch (err) {
      pushToast(err?.message || `Failed to load boundary #${sourceId}.`, { type: "error" });
    }
  };

  const requestAdvancedConfirm = (kind) => {
    const reason = advancedReason.trim();
    if (!reason) {
      pushToast(`Enter a reason before ${kind}.`, { type: "warning" });
      return;
    }
    if (kind === "snap") {
      const tol = Number(snapTolerance);
      if (!Number.isFinite(tol) || tol <= 0 || tol > 0.01) {
        pushToast("Snap tolerance must be in (0, 0.01] degrees.", { type: "warning" });
        return;
      }
    }
    if (kind === "split" && bladePoints.length < 2) {
      pushToast("Draw a cutting line with at least 2 points.", { type: "warning" });
      return;
    }
    if (kind === "merge") {
      const sourceId = Number(mergeSourceId);
      if (!Number.isFinite(sourceId) || sourceId <= 0 || sourceId === Number(id)) {
        pushToast("Enter a different valid source objectid to merge.", { type: "warning" });
        return;
      }
      if (!mergePreviewGeom) {
        pushToast("Load merge preview before confirming.", { type: "warning" });
        return;
      }
    }
    setConfirmAdvanced(kind);
  };

  const executeAdvancedOp = async () => {
    const kind = confirmAdvanced;
    if (!kind || !canEdit) return;
    const reason = advancedReason.trim();
    setConfirmAdvanced(null);
    setSaving(true);
    try {
      if (kind === "snap") {
        const result = await snapBoundary(id, {
          expected_version_no: expectedVersionNo,
          reason,
          tolerance_deg: Number(snapTolerance),
          reference_objectid: snapReferenceId ? Number(snapReferenceId) : undefined,
        });
        applyBoundaryResult(
          result,
          `Snapped boundary #${id} (tolerance ${snapTolerance}°). New version ${result.boundary?.version_no ?? ""}.`
        );
      } else if (kind === "split") {
        const blade = { type: "LineString", coordinates: bladePoints };
        const result = await splitBoundary(id, {
          expected_version_no: expectedVersionNo,
          reason,
          blade,
        });
        const created = (result.created || []).map((c) => c.objectid).join(", ");
        pushToast(
          `Split complete. Original #${id} → v${result.original?.version_no}; created: ${created || "none"}.`
        );
        setAdvancedReason("");
        clearAdvancedTool();
        const refreshed = await getBoundaryById(id, { include_geojson: "full" });
        const nextBoundary = refreshed.boundary || refreshed;
        setSaved(nextBoundary);
        setExpectedVersionNo(
          refreshed.expected_version_no ?? nextBoundary.version_no ?? expectedVersionNo + 1
        );
        setMeta(boundaryMetadata(nextBoundary));
        setDraft(initialDraft(nextBoundary.gis_object));
        setFitTriggerGeom(nextBoundary.gis_object);
      } else if (kind === "merge") {
        const result = await mergeBoundaries({
          target_objectid: Number(id),
          source_objectid: Number(mergeSourceId),
          expected_version_no: expectedVersionNo,
          reason,
          retire_source: false,
        });
        applyBoundaryResult(
          result,
          `Merged #${mergeSourceId} into #${id}. Source preserved; village links unchanged.`
        );
      }
    } catch (err) {
      const status = err?.status || err?.statusCode;
      pushToast(
        err?.message ||
          (status === 409
            ? "Stale version — reload and retry."
            : `${kind} failed.`),
        { type: status === 409 ? "warning" : "error" }
      );
    } finally {
      setSaving(false);
    }
  };

  const allBoundaries = editorCatalog.allBoundaries.some((b) => b.objectid === saved.objectid)
    ? editorCatalog.allBoundaries : [saved, ...editorCatalog.allBoundaries];
  const villageOptions = villageCatalog.ac === meta.ac_no ? villageCatalog.items : [];
  const villages = meta.village_id && !villageOptions.some((v) => String(v.village_id) === meta.village_id)
    ? [{ village_id: Number(meta.village_id), name: saved.village_name || `Village #${meta.village_id}` }, ...villageOptions]
    : villageOptions;
  const acs = editorCatalog.acs.length ? editorCatalog.acs : [{ ac_no: saved.ac_no, name: saved.ac_name || `AC ${saved.ac_no}` }];

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>
            GIS Boundary Editor · #{data.boundary.objectid}{" "}
            {canEdit ? (
              <StatusBadge tone="success">Writable</StatusBadge>
            ) : (
              <StatusBadge tone="warning">Read-only</StatusBadge>
            )}
          </h1>
          <p>
            Edit SRID 4326 Polygon / MultiPolygon geometries against live{" "}
            <span className="ra-code">village_boundaries</span>. Saves create version history and
            audit rows. Current version: <strong>{expectedVersionNo}</strong>.
          </p>
        </div>
        <div className="ra-page-actions">
          <select
            className="ra-select ra-select-inline"
            aria-label="Switch boundary"
            value={id}
            disabled={saving}
            onChange={(e) => requestRoute(`/root-admin/geography/boundaries/${e.target.value}/edit`)}
          >
            {allBoundaries.map((b) => (
              <option key={b.objectid} value={b.objectid}>
                #{b.objectid} · {b.name}
              </option>
            ))}
          </select>
          <button type="button" className="ra-btn" disabled={saving} onClick={() => requestRoute("/root-admin/geography/boundaries")}>
            ← Boundaries List
          </button>
          <button
            type="button"
            className="ra-btn"
            disabled={saving || !hasUnsavedEdits}
            onClick={() => {
              setPendingRoute("");
              setConfirmDiscard(true);
            }}
          >
            Discard / Reset
          </button>
          <button type="button" className="ra-btn" disabled={saving} onClick={handleExport}>
            Export GeoJSON
          </button>
          <button
            type="button"
            className="ra-btn ra-btn-primary"
            disabled={saving || !canEdit || !validation.valid || !isDirty}
            title={
              canEdit
                ? "Save geometry and metadata (reason required)"
                : "GIS writes unavailable for this session"
            }
            onClick={() => {
              setSaveReason("");
              setSaveError("");
              setConfirmSave(true);
            }}
          >
            {saving ? "Saving…" : "Save Boundary"}
          </button>
        </div>
      </div>

      {!canEdit ? (
        <div className="ra-alert ra-alert-warning" role="status">
          GIS writes are disabled for this session (capabilities or auth). Map preview remains available.
        </div>
      ) : (
        <div className="ra-alert ra-alert-info" role="status">
          Draw, vertex edit, snap, split, merge, validate, export, history, and rollback are live.
          Advanced ops require a reason and confirmation; they use the saved server geometry and
          concurrency version (save or discard draft edits first). Split/merge preserve village
          identities — merge never deletes the source parcel.
        </div>
      )}

      <div className="ra-gis-layout">
        <section className="ra-card" style={{ display: "flex", flexDirection: "column" }}>
          <div className="ra-card-header" style={{ flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
              <button
                type="button"
                className="ra-btn ra-btn-sm"
                disabled={!canEdit || saving || draft.undo.length === 0}
                onClick={() => stepHistory("undo")}
              >
                Undo ({draft.undo.length})
              </button>
              <button
                type="button"
                className="ra-btn ra-btn-sm"
                disabled={!canEdit || saving || draft.redo.length === 0}
                onClick={() => stepHistory("redo")}
              >
                Redo ({draft.redo.length})
              </button>
              <button
                type="button"
                disabled={!canEdit || saving || toolMode !== "idle"}
                className={`ra-btn ra-btn-sm ${drawMode ? "ra-btn-primary" : ""}`}
                onClick={() => {
                  if (!canEdit) return;
                  clearAdvancedTool();
                  setDrawMode((prev) => !prev);
                  setDrawnPoints([]);
                }}
              >
                {drawMode ? "Cancel Draw" : "Draw New Polygon"}
              </button>
              {drawMode && (
                <>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "4px", fontSize: "12px" }}>
                    <input
                      type="checkbox"
                      checked={drawAppendMulti}
                      onChange={(e) => setDrawAppendMulti(e.target.checked)}
                    />
                    Append as MultiPolygon part
                  </label>
                  <button
                    type="button"
                    className="ra-btn ra-btn-sm ra-btn-primary"
                    disabled={drawnPoints.length < 3}
                    onClick={handleFinishDrawing}
                  >
                    Finish Polygon ({drawnPoints.length} pts)
                  </button>
                </>
              )}
              <button
                type="button"
                className="ra-btn ra-btn-sm"
                disabled={!canEdit || saving || !draftGeom}
                onClick={handleServerValidate}
              >
                Validate (server)
              </button>
              <button
                type="button"
                className={`ra-btn ra-btn-sm ${toolMode === "snap" ? "ra-btn-primary" : ""}`}
                disabled={!canEdit || saving}
                title="Snap vertices to nearby AC boundaries (PostGIS ST_Snap)"
                onClick={() => (toolMode === "snap" ? clearAdvancedTool() : beginSnapTool())}
              >
                {toolMode === "snap" ? "Cancel Snap" : "Snap"}
              </button>
              <button
                type="button"
                className={`ra-btn ra-btn-sm ${toolMode === "split" ? "ra-btn-primary" : ""}`}
                disabled={!canEdit || saving}
                title="Split polygon with a cutting LineString"
                onClick={() => (toolMode === "split" ? clearAdvancedTool() : beginSplitTool())}
              >
                {toolMode === "split" ? "Cancel Split" : "Split"}
              </button>
              <button
                type="button"
                className={`ra-btn ra-btn-sm ${toolMode === "merge" ? "ra-btn-primary" : ""}`}
                disabled={!canEdit || saving}
                title="Merge another boundary into this one (source preserved)"
                onClick={() => (toolMode === "merge" ? clearAdvancedTool() : beginMergeTool())}
              >
                {toolMode === "merge" ? "Cancel Merge" : "Merge"}
              </button>
            </div>

            <div role="group" aria-label="Map layers" style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "10px" }}>
              <label style={{ display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "12px" }}>
                <input type="checkbox" checked={showBasemap} onChange={(e) => setShowBasemap(e.target.checked)} />
                Basemap
              </label>
              <label style={{ display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "12px" }}>
                <input
                  type="checkbox"
                  checked={showOriginalOverlay}
                  onChange={(e) => setShowOriginalOverlay(e.target.checked)}
                />
                Preview Original Overlay
              </label>
            </div>
          </div>

          <div className="ra-card-body" style={{ padding: "12px" }}>
            <div className="ra-map-frame">
              <MapContainer
                preferCanvas
                center={[29.02, 77.22]}
                zoom={12}
                zoomAnimation={false}
                style={{ height: "100%", width: "100%" }}
              >
                {showBasemap && (
                  <TileLayer
                    attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
                    url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
                  />
                )}
                <FitBoundsHelper geometry={fitTriggerGeom} />
                <MapDrawEvents
                  active={canEdit && (drawMode || toolMode === "split")}
                  onAddPoint={(pt) => {
                    if (toolMode === "split") {
                      setBladePoints((prev) => [...prev, pt]);
                      return;
                    }
                    setDrawnPoints((prev) => [...prev, pt]);
                  }}
                />

                {showOriginalOverlay && originalGeom && (
                  <GeoJSON
                    key={`orig-${JSON.stringify(originalGeom)}`}
                    data={originalGeom}
                    interactive={false}
                    style={{
                      color: "#64748b",
                      weight: 2,
                      dashArray: "6 5",
                      fillOpacity: 0.06,
                    }}
                  />
                )}

                {mergePreviewGeom && (
                  <GeoJSON
                    key={`merge-src-${JSON.stringify(mergePreviewGeom)}`}
                    data={mergePreviewGeom}
                    interactive={false}
                    style={{
                      color: "#ec6745",
                      weight: 2,
                      dashArray: "4 3",
                      fillColor: "#ec6745",
                      fillOpacity: 0.12,
                    }}
                  />
                )}

                {bladePoints.length > 0 && (
                  <Polyline
                    positions={bladePoints.map(([lng, lat]) => [lat, lng])}
                    pathOptions={{ color: "#234e4b", weight: 3, dashArray: "8 4" }}
                  />
                )}
                {bladePoints.map(([lng, lat], idx) => (
                  <Marker
                    key={`blade-${idx}`}
                    position={[lat, lng]}
                    icon={createVertexIcon(false)}
                    interactive={false}
                  />
                ))}

                {polygons.map((polygon, index) => (
                  <Polygon
                    key={index}
                    className="ra-draft-polygon"
                    positions={polygon.map((ring) => ring.map(([lng, lat]) => [lat, lng]))}
                    pathOptions={{
                      color: validation.valid ? "#1d4ed8" : "#dc2626",
                      weight: index === activePolyIdx ? 3 : 1.5,
                      fillColor: validation.valid ? "#3b82f6" : "#ef4444",
                      fillOpacity: index === activePolyIdx ? 0.22 : 0.1,
                      bubblingMouseEvents: drawMode,
                    }}
                    eventHandlers={{ click: () => !drawMode && selectPart(index) }}
                  />
                ))}

                {canEdit && !drawMode && toolMode === "idle" && !saving &&
                  visibleVertices.map((pt, localIdx) => {
                    const idx = vertexOffset + localIdx;
                    return (
                    <Marker
                      key={`v-${activePolyIdx}-${idx}-${pt[0]}-${pt[1]}`}
                      position={[pt[1], pt[0]]}
                      icon={createVertexIcon(selectedVertexIdx === idx)}
                      draggable
                      eventHandlers={{
                        click: () => setSelectedVertexIdx(idx),
                        dragend: (e) => {
                          const ll = e.target.getLatLng();
                          updateVertex(idx, ll.lng, ll.lat);
                        },
                      }}
                    >
                      <Tooltip direction="top" offset={[0, -6]}>
                        Vertex #{idx + 1} ({pt[1].toFixed(4)}, {pt[0].toFixed(4)})
                      </Tooltip>
                    </Marker>
                    );
                  })}

                {canEdit && !drawMode && toolMode === "idle" && !saving &&
                  editableVertices.length >= 2 &&
                  visibleVertices.map((pt, localIdx) => {
                    const idx = vertexOffset + localIdx;
                    const nextPt = editableVertices[(idx + 1) % editableVertices.length];
                    const midLat = (pt[1] + nextPt[1]) / 2;
                    const midLng = (pt[0] + nextPt[0]) / 2;
                    return (
                      <Marker
                        key={`mid-${activePolyIdx}-${idx}-${midLng}-${midLat}`}
                        position={[midLat, midLng]}
                        icon={createMidpointIcon()}
                        eventHandlers={{
                          click: () => insertMidpointVertex(idx),
                        }}
                      >
                        <Tooltip direction="top">Click to insert vertex</Tooltip>
                      </Marker>
                    );
                  })}

                {drawMode && drawnPoints.length > 0 && (
                  <>
                    <Polyline
                      interactive={false}
                      positions={drawnPoints.map(([lng, lat]) => [lat, lng])}
                      pathOptions={{ color: "#dc2626", weight: 2.5, dashArray: "4 4" }}
                    />
                    {drawnPoints.length >= 3 && (
                      <Polygon
                        interactive={false}
                        positions={drawnPoints.map(([lng, lat]) => [lat, lng])}
                        pathOptions={{ color: "#dc2626", fillColor: "#f87171", fillOpacity: 0.2 }}
                      />
                    )}
                    {drawnPoints.map(([lng, lat], idx) => (
                      <Marker
                        key={`draw-${idx}`}
                        position={[lat, lng]}
                        icon={createVertexIcon(true)}
                        interactive={false}
                      />
                    ))}
                  </>
                )}
              </MapContainer>
            </div>
            <div style={{ marginTop: "8px", fontSize: "11.5px", color: "var(--ra-text-secondary)", display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "8px" }}>
              <span>
                {toolMode === "split"
                  ? "Split Mode: click the map to draw a cutting LineString (2+ points), then confirm below."
                  : toolMode === "snap"
                    ? "Snap Mode: set tolerance and reason below, then confirm. Uses saved geometry."
                    : toolMode === "merge"
                      ? "Merge Mode: enter source objectid, load preview, then confirm. Source identity is preserved."
                      : drawMode
                        ? "Draw Mode: click anywhere on the map to place polygon vertices, then click Finish Polygon."
                        : "Edit Mode: drag blue vertex handles to reshape, or click amber midpoints to insert vertices."}
              </span>
              <span>
                Vertices: <strong>{validation.vertexCount || 0}</strong> (was {originalVertexCount}) · Area:{" "}
                <strong>{validation.areaSqKm || 0} km²</strong>
              </span>
            </div>
          </div>
        </section>

        <div style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
          {canEdit && toolMode !== "idle" && (
            <section className="ra-card">
              <div className="ra-card-header">
                <h2>
                  {toolMode === "snap" && "Snap to Neighbors"}
                  {toolMode === "split" && "Split Polygon"}
                  {toolMode === "merge" && "Merge Boundaries"}
                </h2>
                <StatusBadge tone="info">{toolMode}</StatusBadge>
              </div>
              <div className="ra-card-body" style={{ display: "grid", gap: "10px" }}>
                {toolMode === "snap" && (
                  <>
                    <div className="ra-alert ra-alert-info">
                      Snaps vertices of the saved geometry to nearby AC boundaries via PostGIS ST_Snap.
                      Draft vertex edits must be saved or discarded first.
                    </div>
                    <div className="ra-form-field">
                      <label className="ra-form-label" htmlFor="ra-gis-snap-tol">
                        Snap tolerance (degrees)
                      </label>
                      <input
                        id="ra-gis-snap-tol"
                        className="ra-input"
                        type="number"
                        step="0.0001"
                        min="0.00001"
                        max="0.01"
                        value={snapTolerance}
                        disabled={saving}
                        onChange={(e) => setSnapTolerance(e.target.value)}
                      />
                    </div>
                    <div className="ra-form-field">
                      <label className="ra-form-label" htmlFor="ra-gis-snap-ref">
                        Optional reference objectid
                      </label>
                      <input
                        id="ra-gis-snap-ref"
                        className="ra-input"
                        type="number"
                        placeholder="Leave empty for AC-wide neighbors"
                        value={snapReferenceId}
                        disabled={saving}
                        onChange={(e) => setSnapReferenceId(e.target.value)}
                      />
                    </div>
                  </>
                )}
                {toolMode === "split" && (
                  <>
                    <div className="ra-alert ra-alert-info">
                      Draw a cutting LineString on the map (2+ points). New parcels keep AC/village
                      provenance; the original boundary identity is retained with a split change_type.
                    </div>
                    <div style={{ fontSize: "12.5px", color: "var(--ra-text-secondary)" }}>
                      Blade points: <strong>{bladePoints.length}</strong>
                      {bladePoints.length >= 2 ? " — ready" : " — need at least 2"}
                    </div>
                    <button
                      type="button"
                      className="ra-btn ra-btn-sm"
                      disabled={saving || bladePoints.length === 0}
                      onClick={() => setBladePoints([])}
                    >
                      Clear cutting line
                    </button>
                  </>
                )}
                {toolMode === "merge" && (
                  <>
                    <div className="ra-alert ra-alert-warning">
                      Merge unions geometry into this target. The source objectid is never retired;
                      village and booth associations on both sides are preserved. Same-AC required.
                    </div>
                    <div className="ra-form-field">
                      <label className="ra-form-label" htmlFor="ra-gis-merge-src">
                        Source objectid
                      </label>
                      <input
                        id="ra-gis-merge-src"
                        className="ra-input"
                        type="number"
                        value={mergeSourceId}
                        disabled={saving}
                        onChange={(e) => {
                          setMergeSourceId(e.target.value);
                          setMergePreviewGeom(null);
                        }}
                      />
                    </div>
                    <button
                      type="button"
                      className="ra-btn ra-btn-sm"
                      disabled={saving || !mergeSourceId}
                      onClick={loadMergePreview}
                    >
                      Load merge preview
                    </button>
                    {mergePreviewGeom && (
                      <div className="ra-alert ra-alert-success">
                        Source geometry loaded (magenta overlay). Confirm to apply union.
                      </div>
                    )}
                  </>
                )}
                <div className="ra-form-field">
                  <label className="ra-form-label" htmlFor="ra-gis-advanced-reason">
                    Reason (required)
                  </label>
                  <input
                    id="ra-gis-advanced-reason"
                    className="ra-input"
                    value={advancedReason}
                    disabled={saving}
                    placeholder={`Why are you performing ${toolMode}?`}
                    onChange={(e) => setAdvancedReason(e.target.value)}
                  />
                </div>
                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="ra-btn ra-btn-sm ra-btn-primary"
                    disabled={saving || !advancedReason.trim()}
                    onClick={() => requestAdvancedConfirm(toolMode)}
                  >
                    Confirm {toolMode}
                  </button>
                  <button
                    type="button"
                    className="ra-btn ra-btn-sm"
                    disabled={saving}
                    onClick={clearAdvancedTool}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            </section>
          )}

          <section className="ra-card">
            <div className="ra-card-header">
              <h2>Geometry Validation</h2>
              <StatusBadge tone={validation.valid ? "success" : "danger"}>
                {validation.valid ? (validation.topologyChecked ? "Valid SRID 4326" : "Structure valid") : "Invalid Geometry"}
              </StatusBadge>
            </div>
            <div className="ra-card-body" style={{ display: "grid", gap: "8px" }}>
              <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                <StatusBadge tone="info">{draftGeom?.type || "None"}</StatusBadge>
                <StatusBadge tone="neutral">{validation.polygonCount || 0} polygon part(s)</StatusBadge>
                <StatusBadge tone="neutral">{validation.vertexCount || 0} vertices</StatusBadge>
              </div>
              {validation.errors.map((errMsg, i) => (
                <div key={i} className="ra-alert ra-alert-error">{errMsg}</div>
              ))}
              {validation.warnings.map((warnMsg, i) => (
                <div key={i} className="ra-alert ra-alert-warning">{warnMsg}</div>
              ))}
              {validation.valid && validation.warnings.length === 0 && (
                <div className="ra-alert ra-alert-success">
                  Closed rings, valid WGS84 coordinates, and zero self-intersections detected.
                </div>
              )}
              {serverValidation && (
                <div
                  className={`ra-alert ${serverValidation.valid ? "ra-alert-success" : "ra-alert-error"}`}
                >
                  Server: {serverValidation.valid ? "valid" : "invalid"}
                  {serverValidation.errors?.length
                    ? ` — ${serverValidation.errors.join("; ")}`
                    : ""}
                </div>
              )}
            </div>
          </section>

          <section className="ra-card">
            <div className="ra-card-header">
              <h2>Boundary Metadata {canEdit ? "" : "(read-only)"}</h2>
            </div>
            <div className="ra-card-body" style={{ display: "grid", gap: "10px" }}>
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-gis-name">name</label>
                <input
                  id="ra-gis-name"
                  className="ra-input"
                  value={meta.name}
                  disabled={!canEdit || saving}
                  onChange={(e) => setMeta((prev) => ({ ...prev, name: e.target.value }))}
                />
              </div>
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-gis-alt">alternate_name</label>
                <input
                  id="ra-gis-alt"
                  className="ra-input"
                  value={meta.alternate_name}
                  disabled={!canEdit || saving}
                  onChange={(e) =>
                    setMeta((prev) => ({ ...prev, alternate_name: e.target.value }))
                  }
                />
              </div>
              <div className="ra-grid-2">
                <div className="ra-form-field">
                  <label className="ra-form-label" htmlFor="ra-gis-ac">ac_no</label>
                  <select
                    id="ra-gis-ac"
                    className="ra-select"
                    value={meta.ac_no}
                    disabled={!canEdit || saving}
                    onChange={(e) => {
                      setMeta((prev) => ({ ...prev, ac_no: e.target.value, village_id: "" }));
                      clearAdvancedTool();
                    }}
                  >
                    <option value="" disabled>Select constituency</option>
                    {acs.map((a) => (
                      <option key={a.ac_no} value={a.ac_no}>
                        AC {a.ac_no} · {a.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="ra-form-field">
                  <label className="ra-form-label" htmlFor="ra-gis-vil">village_id</label>
                  <select
                    id="ra-gis-vil"
                    className="ra-select"
                    value={meta.village_id}
                    disabled={!canEdit || saving || villagesLoading}
                    onChange={(e) =>
                      setMeta((prev) => ({ ...prev, village_id: e.target.value }))
                    }
                  >
                    <option value="">Unlinked (NULL)</option>
                    {villages.map((v) => (
                      <option key={v.village_id} value={v.village_id}>
                        #{v.village_id} · {v.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {meta.ac_no !== savedMeta.ac_no && (
                <div className="ra-alert ra-alert-warning">
                  Changing AC clears the previous village link. Select a village in the new AC or leave it unlinked. The polygon stays the same unless you edit it.
                </div>
              )}
              {villagesLoading && <p role="status">Loading villages for selected AC…</p>}
              {villagesError && <p role="alert">{villagesError}</p>}

              {polygons.length > 1 && (
                <div className="ra-form-field">
                  <label className="ra-form-label" htmlFor="ra-gis-part">Active MultiPolygon Part</label>
                  <select
                    id="ra-gis-part"
                    className="ra-select"
                    value={activePolyIdx}
                    onChange={(e) => {
                      setActivePolyIdx(Number(e.target.value));
                      setSelectedVertexIdx(null);
                    }}
                  >
                    {polygons.map((_, idx) => (
                      <option key={idx} value={idx}>
                        Polygon Part #{idx + 1} ({(polygons[idx]?.[0]?.length || 1) - 1} vertices)
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", paddingTop: "4px" }}>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".json,.geojson,application/geo+json,application/json"
                  style={{ display: "none" }}
                  onChange={handleUploadGeoJsonFile}
                />
                <button
                  type="button"
                  className="ra-btn ra-btn-sm"
                  disabled={!canEdit || saving}
                  onClick={() => fileInputRef.current?.click()}
                >
                  Upload GeoJSON
                </button>
                <button
                  type="button"
                  className="ra-btn ra-btn-sm"
                  disabled={!canEdit || saving}
                  onClick={handleLoadSampleGeoJson}
                >
                  Load Sample MultiPolygon
                </button>
              </div>
              {geojsonError && <div className="ra-alert ra-alert-error">{geojsonError}</div>}
            </div>
          </section>

          <section className="ra-card">
            <div className="ra-card-header">
              <h2>Vertices (Part #{activePolyIdx + 1})</h2>
              <span className="ra-badge ra-badge-neutral">{editableVertices.length} pts</span>
            </div>
            {vertexPageCount > 1 && (
              <div className="ra-card-body" style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                <button type="button" className="ra-btn ra-btn-sm" disabled={visibleVertexPage === 0} onClick={() => setVertexPage(visibleVertexPage - 1)}>Previous vertices</button>
                <span role="status">{vertexOffset + 1}–{Math.min(vertexOffset + VERTEX_PAGE_SIZE, editableVertices.length)} of {editableVertices.length}</span>
                <button type="button" className="ra-btn ra-btn-sm" disabled={visibleVertexPage + 1 >= vertexPageCount} onClick={() => setVertexPage(visibleVertexPage + 1)}>Next vertices</button>
              </div>
            )}
            <div className="ra-table-scroll" style={{ maxHeight: "200px" }}>
              <table className="ra-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Lng / Lat</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {visibleVertices.map((pt, localIdx) => {
                    const idx = vertexOffset + localIdx;
                    return (
                    <tr key={idx} className={selectedVertexIdx === idx ? "is-selected" : ""}>
                      <td><span className="ra-code">{idx + 1}</span></td>
                      <td style={{ fontFamily: "monospace", fontSize: "11.5px" }}>
                        {pt[0].toFixed(4)}, {pt[1].toFixed(4)}
                      </td>
                      <td style={{ textAlign: "right" }}>
                        <button
                          type="button"
                          className="ra-btn ra-btn-sm"
                          onClick={() => deleteVertex(idx)}
                          disabled={!canEdit || saving}
                        >
                          Remove
                        </button>
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>

          {canEdit && (
            <section className="ra-card">
              <div className="ra-card-header">
                <h2>Version History</h2>
                <span className="ra-badge ra-badge-neutral">
                  {versionsLoading ? "…" : `${versions.length} shown`}
                </span>
              </div>
              <div className="ra-card-body" style={{ display: "grid", gap: "10px" }}>
                <div className="ra-table-scroll" style={{ maxHeight: "180px" }}>
                  <table className="ra-table">
                    <thead>
                      <tr>
                        <th>v</th>
                        <th>Type</th>
                        <th>Reason</th>
                        <th>By</th>
                      </tr>
                    </thead>
                    <tbody>
                      {versions.map((v) => (
                        <tr key={v.version_id || v.version_no}>
                          <td><span className="ra-code">{v.version_no}</span></td>
                          <td>{v.change_type}</td>
                          <td style={{ fontSize: "11.5px" }}>{v.reason || "—"}</td>
                          <td style={{ fontSize: "11.5px" }}>{v.acting_username || "—"}</td>
                        </tr>
                      ))}
                      {!versionsLoading && versions.length === 0 && (
                        <tr>
                          <td colSpan={4}>No versions yet (legacy baseline created on first edit).</td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
                <div className="ra-grid-2">
                  <div className="ra-form-field">
                    <label className="ra-form-label" htmlFor="ra-gis-rollback-v">Rollback to version</label>
                    <select
                      id="ra-gis-rollback-v"
                      className="ra-select"
                      value={rollbackVersionNo}
                      disabled={saving || versions.length === 0}
                      onChange={(e) => setRollbackVersionNo(e.target.value)}
                    >
                      <option value="">Select version…</option>
                      {versions.map((v) => (
                        <option key={v.version_no} value={v.version_no}>
                          v{v.version_no} · {v.change_type}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="ra-form-field">
                    <label className="ra-form-label" htmlFor="ra-gis-rollback-reason">Rollback reason</label>
                    <input
                      id="ra-gis-rollback-reason"
                      className="ra-input"
                      value={rollbackReason}
                      disabled={saving}
                      onChange={(e) => setRollbackReason(e.target.value)}
                    />
                  </div>
                </div>
                <button
                  type="button"
                  className="ra-btn ra-btn-sm"
                  disabled={saving || !rollbackVersionNo || !rollbackReason.trim()}
                  onClick={handleRollback}
                >
                  Rollback
                </button>
              </div>
            </section>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={confirmSave}
        title={`Save Boundary #${id}`}
        message="Enter the reason for these changes. It will be recorded in version history and the audit log."
        confirmLabel="Save changes"
        busy={saving}
        confirmDisabled={!saveReason.trim()}
        onCancel={() => setConfirmSave(false)}
        onConfirm={handleSave}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-gis-reason">Save reason (required)</label>
          <textarea
            id="ra-gis-reason"
            className="ra-input"
            value={saveReason}
            disabled={saving}
            placeholder="Why is this boundary changing?"
            onChange={(e) => setSaveReason(e.target.value)}
            maxLength={2000}
            rows={3}
            required
            autoFocus
          />
        </div>
        {saveError && <p className="ra-alert ra-alert-error" role="alert">{saveError}</p>}
      </ConfirmDialog>

      <ConfirmDialog
        open={confirmDiscard}
        title="Discard unsaved geometry and metadata edits?"
        message="This will revert all vertex modifications and metadata changes back to the last saved boundary state."
        confirmLabel="Discard Changes"
        tone="danger"
        onCancel={() => {
          setConfirmDiscard(false);
          setPendingRoute("");
        }}
        onConfirm={handleDiscardChanges}
      />

      <ConfirmDialog
        open={Boolean(confirmAdvanced)}
        title={
          confirmAdvanced === "snap"
            ? "Confirm snap operation?"
            : confirmAdvanced === "split"
              ? "Confirm split operation?"
              : confirmAdvanced === "merge"
                ? "Confirm merge operation?"
                : "Confirm advanced GIS operation?"
        }
        message={
          confirmAdvanced === "snap"
            ? `Snap boundary #${id} with tolerance ${snapTolerance}°. Server PostGIS validation and version concurrency apply. Reason: ${advancedReason.trim()}`
            : confirmAdvanced === "split"
              ? `Split boundary #${id} with a ${bladePoints.length}-point cutting line. New parcels are created; original identity retained. Reason: ${advancedReason.trim()}`
              : confirmAdvanced === "merge"
                ? `Merge source #${mergeSourceId} into target #${id}. Source is not retired; village links preserved. Reason: ${advancedReason.trim()}`
                : ""
        }
        confirmLabel={
          confirmAdvanced === "snap"
            ? "Apply Snap"
            : confirmAdvanced === "split"
              ? "Apply Split"
              : confirmAdvanced === "merge"
                ? "Apply Merge"
                : "Confirm"
        }
        tone="danger"
        onCancel={() => setConfirmAdvanced(null)}
        onConfirm={executeAdvancedOp}
      />
    </div>
  );
}
