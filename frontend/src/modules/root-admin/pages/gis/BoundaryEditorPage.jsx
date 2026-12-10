import { useEffect, useMemo, useState } from "react";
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
import { getBoundaryById, saveBoundary } from "../../services/rootAdminApi.js";

const SAMPLE_UPLOAD_GEOJSON = {
  type: "Feature",
  properties: { source: "Sample Survey Upload (Demo)" },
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
    v_lgd: String(boundary.v_lgd ?? ""),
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
    () => getBoundaryById(id, { include_geojson: "full" }),
    id,
    { subscribeMock: false }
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
  const [meta, setMeta] = useState(() => boundaryMetadata(saved));
  const [draft, setDraft] = useState(() => initialDraft(saved.gis_object));
  const draftGeom = draft.geometry;
  const originalGeom = saved.gis_object;
  const [activePolyIdx, setActivePolyIdx] = useState(0);
  const [selectedVertexIdx, setSelectedVertexIdx] = useState(null);
  const [showOriginalOverlay, setShowOriginalOverlay] = useState(true);
  const [showBasemap, setShowBasemap] = useState(true);
  const [drawMode, setDrawMode] = useState(false);
  const [drawAppendMulti, setDrawAppendMulti] = useState(false);
  const [drawnPoints, setDrawnPoints] = useState([]);
  const [fitTriggerGeom, setFitTriggerGeom] = useState(originalGeom);
  const [saving, setSaving] = useState(false);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [pendingRoute, setPendingRoute] = useState("");
  const [geojsonError, setGeojsonError] = useState("");

  const validation = useMemo(() => validateGeoJsonGeometry(draftGeom), [draftGeom]);
  const originalVertexCount = useMemo(() => countGeometryVertices(originalGeom), [originalGeom]);
  const polygons = useMemo(() => extractPolygons(draftGeom), [draftGeom]);
  const activeOuterRing = polygons[activePolyIdx]?.[0] || [];
  const first = activeOuterRing[0];
  const last = activeOuterRing.at(-1);
  const isClosed = first && last && first[0] === last[0] && first[1] === last[1];
  const editableVertices = isClosed ? activeOuterRing.slice(0, -1) : activeOuterRing;
  const savedMeta = boundaryMetadata(saved);
  const isDirty = Object.keys(meta).some((key) => meta[key] !== savedMeta[key]) ||
    JSON.stringify(draftGeom) !== JSON.stringify(originalGeom);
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

  const handleSave = async () => {
    setSaving(true);
    try {
      await saveBoundary();
    } catch (err) {
      pushToast(
        err?.message || "GIS boundary update is disabled in Phase 1 (read-only).",
        { type: "warning" }
      );
    } finally {
      setSaving(false);
    }
  };

  const readOnly = data?.read_only !== false;

  const allBoundaries = data?.allBoundaries || [];
  const villages = data?.villages || [];
  const acs = data?.acs || [];

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>
            GIS Boundary Viewer · #{data.boundary.objectid}{" "}
            <StatusBadge tone="warning">Read-only</StatusBadge>
          </h1>
          <p>
            Phase 1 load-only map preview for SRID 4326 Polygon / MultiPolygon geometries. Save, create, and upload-apply are disabled.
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
            disabled
            title="Discard is unused in Phase 1 read-only viewer."
          >
            Discard / Reset
          </button>
          <button
            type="button"
            className="ra-btn ra-btn-primary"
            disabled
            title="GIS boundary update is disabled in Phase 1 (read-only)."
            onClick={handleSave}
          >
            Save Boundary
          </button>
        </div>
      </div>

      {readOnly ? (
        <div className="ra-alert ra-alert-warning" role="status">
          Phase 1 GIS is read-only. Vertex editing, drawing, upload-apply, and save are disabled. Map shows the live GeoJSON preview.
        </div>
      ) : null}

      <div className="ra-gis-layout">
        <section className="ra-card" style={{ display: "flex", flexDirection: "column" }}>
          <div className="ra-card-header" style={{ flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
              <button
                type="button"
                className="ra-btn ra-btn-sm"
                disabled
                title="Editing disabled in Phase 1 read-only viewer."
              >
                Undo ({draft.undo.length})
              </button>
              <button
                type="button"
                className="ra-btn ra-btn-sm"
                disabled
                title="Editing disabled in Phase 1 read-only viewer."
              >
                Redo ({draft.redo.length})
              </button>
              <button
                type="button"
                disabled
                className="ra-btn ra-btn-sm"
                title="Drawing disabled in Phase 1 read-only viewer."
                onClick={() => {
                  pushToast("GIS drawing is disabled in Phase 1 (read-only).", { type: "warning" });
                }}
              >
                Draw New Polygon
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

                {!drawMode && !saving &&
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

                {!drawMode && !saving &&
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
                {drawMode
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
          <section className="ra-card">
            <div className="ra-card-header">
              <h2>Geometry Validation</h2>
              <StatusBadge tone={validation.valid ? "success" : "danger"}>
                {validation.valid ? "Valid SRID 4326" : "Invalid Geometry"}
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
            </div>
          </section>

          <section className="ra-card">
            <div className="ra-card-header">
              <h2>Boundary Metadata (read-only)</h2>
            </div>
            <div className="ra-card-body" style={{ display: "grid", gap: "10px" }}>
              <div className="ra-form-field">
                <label className="ra-form-label" htmlFor="ra-gis-name">name</label>
                <input
                  id="ra-gis-name"
                  className="ra-input"
                  value={meta.name}
                  disabled
                  readOnly
                />
              </div>
              <div className="ra-grid-2">
                <div className="ra-form-field">
                  <label className="ra-form-label" htmlFor="ra-gis-ac">ac_no</label>
                  <select
                    id="ra-gis-ac"
                    className="ra-select"
                    value={meta.ac_no}
                    disabled
                  >
                    <option value="">Unassigned</option>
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
                    disabled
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
                <button
                  type="button"
                  className="ra-btn ra-btn-sm"
                  disabled
                  title="Upload-apply is disabled in Phase 1 (read-only)."
                  onClick={() =>
                    pushToast("GIS upload-apply is disabled in Phase 1 (read-only).", {
                      type: "warning",
                    })
                  }
                >
                  Upload GeoJSON
                </button>
                <button
                  type="button"
                  className="ra-btn ra-btn-sm"
                  disabled
                  title="Sample load is unused in Phase 1 read-only viewer."
                  onClick={() =>
                    pushToast("GIS sample load is disabled in Phase 1 (read-only).", {
                      type: "warning",
                    })
                  }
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
                  {editableVertices.map((pt, idx) => (
                    <tr key={idx} className={selectedVertexIdx === idx ? "is-selected" : ""}>
                      <td><span className="ra-code">{idx + 1}</span></td>
                      <td style={{ fontFamily: "monospace", fontSize: "11.5px" }}>
                        {pt[0].toFixed(4)}, {pt[1].toFixed(4)}
                      </td>
                      <td style={{ textAlign: "right" }}>
                        <button
                          type="button"
                          className="ra-btn ra-btn-sm"
                          onClick={() =>
                            pushToast("Vertex edit is disabled in Phase 1 (read-only).", {
                              type: "warning",
                            })
                          }
                          disabled
                          title="Vertex edit is disabled in Phase 1 (read-only)."
                        >
                          Remove
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      </div>

      <ConfirmDialog
        open={confirmDiscard}
        title="Discard unsaved geometry and metadata edits?"
        message="This will revert all vertex modifications and metadata changes back to the last saved mock boundary state."
        confirmLabel="Discard Changes"
        tone="danger"
        onCancel={() => {
          setConfirmDiscard(false);
          setPendingRoute("");
        }}
        onConfirm={handleDiscardChanges}
      />
    </div>
  );
}
