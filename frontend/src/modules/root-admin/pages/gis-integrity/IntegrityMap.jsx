import { useEffect, useMemo } from "react";
import { GeoJSON, MapContainer, TileLayer, useMap } from "react-leaflet";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

const MAX_MAP_FEATURES = 100;

function boundFeatures(collection) {
  const raw = Array.isArray(collection?.features) ? collection.features : [];
  if (raw.length <= MAX_MAP_FEATURES) {
    return { collection: raw.length ? { ...collection, features: raw } : null, total: raw.length, truncated: false };
  }
  return {
    collection: { ...collection, type: "FeatureCollection", features: raw.slice(0, MAX_MAP_FEATURES) },
    total: raw.length,
    truncated: true,
  };
}

function featureStyle(feature, defaultRole) {
  const role = feature?.properties?.role || defaultRole;
  if (role === "canonical" || role === "version_from") {
    return { color: "#234E4B", weight: 2.2, fillOpacity: 0.24 };
  }
  if (role === "transfer") {
    return { color: "#D97706", weight: 2.2, fillOpacity: 0.4, dashArray: "4 2" };
  }
  if (role === "target_after" || role === "compare" || role === "version_to") {
    return { color: "#0284C7", weight: 2.2, fillOpacity: 0.18, dashArray: "6 3" };
  }
  if (role === "cluster") {
    return { color: "#7C3AED", weight: 2, fillOpacity: 0.22 };
  }
  return { color: "#EC6745", weight: 2.2, fillOpacity: 0.25 };
}

function bindFeatureTooltip(feature, layer) {
  const labelNode = document.createElement("span");
  const p = feature?.properties || {};
  const parts = [p.name || (feature?.geometry?.type === "Point" ? "Polling station" : "Boundary geometry")];
  if (p.objectid != null) parts.push(`#${p.objectid}`);
  if (p.ac_no != null) parts.push(`AC ${p.ac_no}`);
  if (p.version_no != null) parts.push(`v${p.version_no}`);
  if (p.role) parts.push(String(p.role).replaceAll("_", " "));
  labelNode.textContent = parts.join(" · ");
  layer.bindTooltip(labelNode);
}

function Fit({ data, compareData, reference }) {
  const map = useMap();
  useEffect(() => {
    const features = [
      ...(data?.features || []),
      ...(compareData?.features || []),
      ...(reference?.geometry ? [reference] : []),
    ];
    if (!features.length) return;
    try {
      const bounds = L.geoJSON({ type: "FeatureCollection", features }).getBounds();
      if (bounds.isValid()) map.fitBounds(bounds, { padding: [22, 22], maxZoom: 13 });
    } catch {
      // Ignore malformed GeoJSON bounds cleanly
    }
    map.invalidateSize();
  }, [data, compareData, reference, map]);
  return null;
}

export default function IntegrityMap({
  data,
  compareData = null,
  reference,
  label,
  height = "280px",
  showLegend = true,
  emptyMessage = "No polygon evidence is available for this record. No location has been inferred.",
}) {
  const primary = useMemo(() => boundFeatures(data), [data]);
  const secondary = useMemo(() => boundFeatures(compareData), [compareData]);
  const available = Boolean(
    primary.collection?.features?.length || secondary.collection?.features?.length || reference?.geometry
  );
  const truncated = primary.truncated || secondary.truncated;

  return (
    <section className="gi-map-panel" aria-label={label}>
      <div className="gi-map-title">
        <span>{label}</span>
        {truncated && (
          <span className="gi-map-cap" title="Capped for browser rendering safety">
            Bounded to {MAX_MAP_FEATURES} features
          </span>
        )}
      </div>
      {available ? (
        <>
          <MapContainer center={[29.3, 77.5]} zoom={9} scrollWheelZoom={false} style={{ height, width: "100%" }}>
            <TileLayer attribution="© OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
            {reference?.geometry && (
              <GeoJSON
                key={`ref-${JSON.stringify(reference.geometry)}`}
                data={reference}
                style={{ color: "#234E4B", weight: 2, fillOpacity: 0.02, dashArray: "6 4" }}
              />
            )}
            {primary.collection?.features?.length > 0 && (
              <GeoJSON
                key={`primary-${JSON.stringify(primary.collection)}`}
                data={primary.collection}
                style={(f) => featureStyle(f, "original")}
                pointToLayer={(f, latlng) =>
                  L.circleMarker(latlng, {
                    radius: 7,
                    color: f.properties?.role === "canonical" ? "#234E4B" : "#EC6745",
                    weight: 2,
                    fillOpacity: 0.65,
                  })
                }
                onEachFeature={bindFeatureTooltip}
              />
            )}
            {secondary.collection?.features?.length > 0 && (
              <GeoJSON
                key={`compare-${JSON.stringify(secondary.collection)}`}
                data={secondary.collection}
                style={(f) => featureStyle(f, "compare")}
                pointToLayer={(_f, latlng) =>
                  L.circleMarker(latlng, {
                    radius: 6,
                    color: "#0284C7",
                    weight: 2,
                    fillOpacity: 0.6,
                  })
                }
                onEachFeature={bindFeatureTooltip}
              />
            )}
            <Fit data={primary.collection} compareData={secondary.collection} reference={reference} />
          </MapContainer>
          {showLegend && (
            <div className="gi-map-legend" aria-label="Map legend">
              {reference?.geometry && (
                <span>
                  <i className="gi-swatch gi-swatch-ref" /> AC Reference
                </span>
              )}
              {primary.collection?.features?.length > 0 && (
                <span>
                  <i className="gi-swatch gi-swatch-orig" /> Primary / Issue
                </span>
              )}
              {secondary.collection?.features?.length > 0 && (
                <span>
                  <i className="gi-swatch gi-swatch-cmp" /> Comparison / Target
                </span>
              )}
            </div>
          )}
        </>
      ) : (
        <div className="gi-map-empty">{emptyMessage}</div>
      )}
    </section>
  );
}
