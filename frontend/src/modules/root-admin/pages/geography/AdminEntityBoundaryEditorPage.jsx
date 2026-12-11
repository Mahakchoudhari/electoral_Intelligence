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
import {
  cloneGeometry,
  closeRing,
  computeGeometryBbox,
  countGeometryVertices,
  extractPolygons,
  validateGeoJsonGeometry,
} from "../../services/geometryValidation.js";
import {
  getConstituency,
  getDistrict,
  updateConstituency,
  updateDistrict,
} from "../../services/rootAdminApi.js";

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

function createMidpointIcon() {
  return L.divIcon({
    className: "ra-midpoint-handle",
    html: `<div style="width:9px;height:9px;border-radius:50%;background:#f59e0b;border:2px solid #fff;opacity:0.9;"></div>`,
    iconSize: [9, 9],
    iconAnchor: [4.5, 4.5],
  });
}

function initialDraft(geometry) {
  return { geometry: geometry || null, undo: [], redo: [] };
}

function resolveEntityConfig(entityType) {
  if (entityType === "district") {
    return {
      entityType: "district",
      label: "District",
      listPath: "/root-admin/geography/districts",
      idParam: "code",
      load: (id) => getDistrict(id, { include_geojson: "full" }),
      save: (id, body) => updateDistrict(id, body),
      titleOf: (entity) => `${entity.name} (${entity.district_code})`,
      idOf: (entity) => entity.district_code,
      allowClear: false,
    };
  }
  return {
    entityType: "ac",
    label: "Constituency",
    listPath: "/root-admin/geography/constituencies",
    idParam: "acNo",
    load: (id) => getConstituency(id, { include_geojson: "full" }),
    save: (id, body) => updateConstituency(id, body),
    titleOf: (entity) => `AC ${entity.ac_no} · ${entity.name}`,
    idOf: (entity) => entity.ac_no,
    allowClear: true,
  };
}

export default function AdminEntityBoundaryEditorPage({ entityType: entityTypeProp }) {
  const params = useParams();
  const entityType = entityTypeProp || params.entityType || "district";
  const config = resolveEntityConfig(entityType);
  const id = params[config.idParam] || params.code || params.acNo || params.id;

  const { data, loading, error, reload } = useRootAdminResource(
    () => config.load(id),
    `${entityType}:${id}`
  );

  if (loading && !data) {
    return (
      <div className="ra-card">
        <div className="ra-card-body" aria-busy="true">
          Loading {config.label} boundary editor…
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="ra-card">
        <div className="ra-state-box" role="alert">
          <h3>{config.label} not found</h3>
          <p>{error}</p>
          <Link to={config.listPath} className="ra-btn ra-btn-primary">
            Back to {config.label}s
          </Link>
        </div>
      </div>
    );
  }

  if (!data) return null;
  return (
    <EntityBoundaryEditor
      key={`${entityType}:${id}`}
      config={config}
      id={id}
      entity={data}
      onReload={reload}
    />
  );
}

function EntityBoundaryEditor({ config, id, entity, onReload }) {
  const navigate = useNavigate();
  const { pushToast } = useRootAdminToast();
  const [savedGeom, setSavedGeom] = useState(() => entity.gis_boundary || null);
  const [draft, setDraft] = useState(() => initialDraft(entity.gis_boundary || null));
  const draftGeom = draft.geometry;
  const [activePolyIdx, setActivePolyIdx] = useState(0);
  const [selectedVertexIdx, setSelectedVertexIdx] = useState(null);
  const [showOriginalOverlay, setShowOriginalOverlay] = useState(true);
  const [showBasemap, setShowBasemap] = useState(true);
  const [drawMode, setDrawMode] = useState(false);
  const [drawAppendMulti, setDrawAppendMulti] = useState(false);
  const [drawnPoints, setDrawnPoints] = useState([]);
  const [fitTriggerGeom, setFitTriggerGeom] = useState(() => entity.gis_boundary || null);
  const [saving, setSaving] = useState(false);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [pendingRoute, setPendingRoute] = useState("");
  const [geojsonError, setGeojsonError] = useState("");
  const [saveReason, setSaveReason] = useState("");
  const [pasteText, setPasteText] = useState("");
  const fileInputRef = useRef(null);

  const validation = useMemo(() => validateGeoJsonGeometry(draftGeom), [draftGeom]);
  const originalVertexCount = useMemo(() => countGeometryVertices(savedGeom), [savedGeom]);
  const polygons = useMemo(() => extractPolygons(draftGeom), [draftGeom]);
  const activeOuterRing = polygons[activePolyIdx]?.[0] || [];
  const first = activeOuterRing[0];
  const last = activeOuterRing.at(-1);
  const isClosed = first && last && first[0] === last[0] && first[1] === last[1];
  const editableVertices = isClosed ? activeOuterRing.slice(0, -1) : activeOuterRing;
  const isDirty = JSON.stringify(draftGeom) !== JSON.stringify(savedGeom);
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

  const selectPart = (index) => {
    setActivePolyIdx(index);
    setSelectedVertexIdx(null);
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
    setDraft((current) => ({
      geometry: nextGeom,
      undo: [...current.undo.slice(-24), current.geometry],
      redo: [],
    }));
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
    if (!polyList[activePolyIdx]?.[0]) return;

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
    if (!polyList[activePolyIdx]?.[0]) return;
    const open = editableVertices.slice();
    open.splice(vertexIdx, 1);
    polyList[activePolyIdx][0] = closeRing(open);
    commitDraftGeometry(next);
    setSelectedVertexIdx(null);
  };

  const handleFinishDrawing = () => {
    if (drawnPoints.length < 3) {
      pushToast("Click at least 3 points on the map before finishing a polygon.", {
        type: "warning",
      });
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

  const applyUploadedGeometry = (geom, label) => {
    const check = validateGeoJsonGeometry(geom);
    if (!check.valid) {
      setGeojsonError(check.errors.join(" "));
      return;
    }
    commitDraftGeometry(geom);
    setFitTriggerGeom(geom);
    selectPart(0);
    setGeojsonError("");
    pushToast(`Loaded ${geom.type}${label ? ` from ${label}` : ""}.`);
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
        throw new Error(
          "Upload a single GeoJSON feature or combine polygon parts into a MultiPolygon."
        );
      }
      const geom =
        parsed.type === "FeatureCollection"
          ? parsed.features?.[0]?.geometry
          : parsed.type === "Feature"
            ? parsed.geometry
            : parsed;
      applyUploadedGeometry(geom, `"${file.name}"`);
    } catch (err) {
      setGeojsonError(err?.message || "Invalid GeoJSON file.");
    }
  };

  const handlePasteGeoJson = () => {
    setGeojsonError("");
    try {
      const parsed = JSON.parse(pasteText);
      const geom =
        parsed.type === "FeatureCollection"
          ? parsed.features?.[0]?.geometry
          : parsed.type === "Feature"
            ? parsed.geometry
            : parsed;
      applyUploadedGeometry(geom, "paste");
    } catch (err) {
      setGeojsonError(err?.message || "Invalid GeoJSON paste.");
    }
  };

  const handleLoadSampleGeoJson = () => {
    applyUploadedGeometry(cloneGeometry(SAMPLE_UPLOAD_GEOJSON.geometry), "sample");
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
    setDraft(initialDraft(savedGeom));
    setFitTriggerGeom(savedGeom);
    selectPart(0);
    setDrawMode(false);
    setDrawnPoints([]);
    setGeojsonError("");
    setConfirmDiscard(false);
    if (pendingRoute) navigate(pendingRoute);
    setPendingRoute("");
    pushToast("Discarded unsaved boundary changes.", { type: "warning" });
  };

  const handleSave = async () => {
    if (!draftGeom) {
      pushToast("Draw or upload a polygon before saving.", { type: "warning" });
      return;
    }
    if (!validation.valid) {
      pushToast("Fix client-side geometry errors before saving.", { type: "warning" });
      return;
    }
    const reason = saveReason.trim();
    if (!reason) {
      pushToast("Enter a reason before saving geometry changes.", { type: "warning" });
      return;
    }
    setSaving(true);
    try {
      const result = await config.save(id, {
        gis_boundary: draftGeom,
        reason,
      });
      const nextGeom = result.gis_boundary || draftGeom;
      setSavedGeom(nextGeom);
      setDraft(initialDraft(nextGeom));
      setFitTriggerGeom(nextGeom);
      setSaveReason("");
      setDrawMode(false);
      setDrawnPoints([]);
      pushToast(`Saved ${config.label.toLowerCase()} boundary for ${config.titleOf(result)}.`);
      if (typeof onReload === "function") onReload();
    } catch (err) {
      pushToast(err?.message || `Failed to save ${config.label.toLowerCase()} boundary.`, {
        type: "error",
      });
    } finally {
      setSaving(false);
    }
  };

  const handleClearGeometry = async () => {
    if (!config.allowClear) return;
    const reason = saveReason.trim();
    if (!reason) {
      pushToast("Enter a reason before clearing geometry.", { type: "warning" });
      return;
    }
    setSaving(true);
    try {
      const result = await config.save(id, {
        clear_gis_boundary: true,
        reason,
      });
      setSavedGeom(null);
      setDraft(initialDraft(null));
      setFitTriggerGeom(null);
      setSaveReason("");
      pushToast(`Cleared boundary for ${config.titleOf(result)}.`);
      if (typeof onReload === "function") onReload();
    } catch (err) {
      pushToast(err?.message || "Failed to clear boundary.", { type: "error" });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>
            {config.label} Boundary · {config.titleOf(entity)}{" "}
            <StatusBadge tone={entity.has_geometry || savedGeom ? "success" : "warning"}>
              {entity.has_geometry || savedGeom ? "Present" : "Missing"}
            </StatusBadge>
          </h1>
          <p>
            Set or replace <span className="ra-code">gis_boundary</span> with draw, vertex edit, or
            GeoJSON upload. No versioning, snap, split, or merge on this surface.
          </p>
        </div>
        <div className="ra-page-actions">
          <button
            type="button"
            className="ra-btn"
            disabled={saving}
            onClick={() => requestRoute(config.listPath)}
          >
            ← {config.label}s List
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
          <button
            type="button"
            className="ra-btn ra-btn-primary"
            disabled={saving || !validation.valid || !isDirty || !draftGeom}
            onClick={handleSave}
          >
            {saving ? "Saving…" : "Save Boundary"}
          </button>
        </div>
      </div>

      <div className="ra-alert ra-alert-info" role="status">
        Draw a new polygon, drag vertices, or upload/paste GeoJSON. A non-empty reason is required
        when saving geometry.
      </div>

      <div className="ra-gis-layout">
        <section className="ra-card" style={{ display: "flex", flexDirection: "column" }}>
          <div className="ra-card-header" style={{ flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
              <button
                type="button"
                className="ra-btn ra-btn-sm"
                disabled={saving || draft.undo.length === 0}
                onClick={() => stepHistory("undo")}
              >
                Undo ({draft.undo.length})
              </button>
              <button
                type="button"
                className="ra-btn ra-btn-sm"
                disabled={saving || draft.redo.length === 0}
                onClick={() => stepHistory("redo")}
              >
                Redo ({draft.redo.length})
              </button>
              <button
                type="button"
                disabled={saving}
                className={`ra-btn ra-btn-sm ${drawMode ? "ra-btn-primary" : ""}`}
                onClick={() => {
                  setDrawMode((prev) => !prev);
                  setDrawnPoints([]);
                }}
              >
                {drawMode ? "Cancel Draw" : "Draw New Polygon"}
              </button>
              {drawMode && (
                <>
                  <label
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      gap: "4px",
                      fontSize: "12px",
                    }}
                  >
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
            </div>
            <div
              role="group"
              aria-label="Map layers"
              style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "10px" }}
            >
              <label
                style={{ display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "12px" }}
              >
                <input
                  type="checkbox"
                  checked={showBasemap}
                  onChange={(e) => setShowBasemap(e.target.checked)}
                />
                Basemap
              </label>
              <label
                style={{ display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "12px" }}
              >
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
                  active={drawMode}
                  onAddPoint={(pt) => setDrawnPoints((prev) => [...prev, pt])}
                />

                {showOriginalOverlay && savedGeom && (
                  <GeoJSON
                    key={`orig-${JSON.stringify(savedGeom)}`}
                    data={savedGeom}
                    interactive={false}
                    style={{
                      color: "#64748b",
                      weight: 2,
                      dashArray: "6 5",
                      fillOpacity: 0.06,
                    }}
                  />
                )}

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

                {!drawMode &&
                  !saving &&
                  editableVertices.map((pt, idx) => (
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
                  ))}

                {!drawMode &&
                  !saving &&
                  editableVertices.length >= 2 &&
                  editableVertices.map((pt, idx) => {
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
                        pathOptions={{
                          color: "#dc2626",
                          fillColor: "#f87171",
                          fillOpacity: 0.2,
                        }}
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
            <div
              style={{
                marginTop: "8px",
                fontSize: "11.5px",
                color: "var(--ra-text-secondary)",
              }}
            >
              {drawMode
                ? "Draw Mode: click the map to place vertices, then Finish Polygon."
                : "Edit Mode: drag blue handles to reshape, or click amber midpoints to insert vertices."}
            </div>
          </div>
        </section>

        <aside className="ra-card">
          <div className="ra-card-header">
            <h3>Geometry &amp; Save</h3>
          </div>
          <div className="ra-card-body" style={{ display: "grid", gap: "12px" }}>
            <div style={{ fontSize: "12px", color: "var(--ra-text-secondary)" }}>
              Draft: {draftGeom?.type || "none"} · {countGeometryVertices(draftGeom)} vertices
              {savedGeom
                ? ` · saved ${originalVertexCount} vertices`
                : " · no saved geometry yet"}
            </div>

            {!validation.valid && (
              <div className="ra-alert ra-alert-warning" role="alert">
                {(validation.errors || []).join(" ") || "Invalid draft geometry."}
              </div>
            )}

            {polygons.length > 1 && (
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-entity-poly-part">
                  Active MultiPolygon part
                </label>
                <select
                  id="ra-entity-poly-part"
                  className="ra-select"
                  value={activePolyIdx}
                  onChange={(e) => selectPart(Number(e.target.value))}
                >
                  {polygons.map((_, idx) => (
                    <option key={idx} value={idx}>
                      Part {idx + 1}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {selectedVertexIdx != null && (
              <button
                type="button"
                className="ra-btn ra-btn-sm"
                disabled={saving}
                onClick={() => deleteVertex(selectedVertexIdx)}
              >
                Delete selected vertex #{selectedVertexIdx + 1}
              </button>
            )}

            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-entity-boundary-reason">
                Reason (required to save)
              </label>
              <textarea
                id="ra-entity-boundary-reason"
                className="ra-textarea"
                rows={2}
                value={saveReason}
                onChange={(e) => setSaveReason(e.target.value)}
                placeholder="Why is this boundary being set or replaced?"
              />
            </div>

            <div className="ra-form-field">
              <span className="ra-form-label">Upload GeoJSON</span>
              <input
                ref={fileInputRef}
                type="file"
                accept=".json,.geojson,application/geo+json,application/json"
                style={{ display: "none" }}
                onChange={handleUploadGeoJsonFile}
              />
              <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="ra-btn ra-btn-sm"
                  disabled={saving}
                  onClick={() => fileInputRef.current?.click()}
                >
                  Choose file
                </button>
                <button
                  type="button"
                  className="ra-btn ra-btn-sm"
                  disabled={saving}
                  onClick={handleLoadSampleGeoJson}
                >
                  Load sample
                </button>
              </div>
            </div>

            <div className="ra-form-field">
              <label className="ra-form-label" htmlFor="ra-entity-geojson-paste">
                Paste GeoJSON
              </label>
              <textarea
                id="ra-entity-geojson-paste"
                className="ra-textarea"
                rows={5}
                value={pasteText}
                onChange={(e) => setPasteText(e.target.value)}
                placeholder='{"type":"MultiPolygon","coordinates":[...]}'
              />
              <button
                type="button"
                className="ra-btn ra-btn-sm"
                style={{ marginTop: "6px" }}
                disabled={saving || !pasteText.trim()}
                onClick={handlePasteGeoJson}
              >
                Apply paste
              </button>
            </div>

            {geojsonError && (
              <div className="ra-alert ra-alert-warning" role="alert">
                {geojsonError}
              </div>
            )}

            {config.allowClear && (
              <button
                type="button"
                className="ra-btn ra-btn-sm"
                disabled={saving || (!savedGeom && !entity.has_geometry)}
                onClick={handleClearGeometry}
              >
                Clear AC gis_boundary
              </button>
            )}
          </div>
        </aside>
      </div>

      <ConfirmDialog
        open={confirmDiscard}
        title="Discard unsaved boundary edits?"
        message="Unsaved draw/vertex/upload changes will be lost."
        confirmLabel="Discard"
        onCancel={() => {
          setConfirmDiscard(false);
          setPendingRoute("");
        }}
        onConfirm={handleDiscardChanges}
      />
    </div>
  );
}
