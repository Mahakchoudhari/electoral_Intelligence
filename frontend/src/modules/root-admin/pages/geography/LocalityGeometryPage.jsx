import { useEffect, useMemo } from "react";
import { Link, useParams } from "react-router-dom";
import L from "leaflet";
import { GeoJSON, MapContainer, TileLayer, useMap } from "react-leaflet";
import "leaflet/dist/leaflet.css";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { getVillageGeometry } from "../../services/api/geographyApi.js";

function FitGeometry({ geometry }) {
  const map = useMap();
  useEffect(() => {
    const bounds = L.geoJSON(geometry).getBounds();
    if (bounds.isValid()) map.fitBounds(bounds, { padding: [24, 24], maxZoom: 16 });
  }, [geometry, map]);
  return null;
}

export default function LocalityGeometryPage() {
  const { id } = useParams();
  const { data, loading, error, reload } = useRootAdminResource(
    ({ signal }) => getVillageGeometry(id, { signal }), id,
  );
  const feature = useMemo(() => data?.geometry ? {
    type: "Feature", properties: { name: data.name }, geometry: data.geometry,
  } : null, [data]);

  return (
    <div className="ra-page">
      <div className="ra-page-header">
        <div>
          <h1>{data?.name || "Locality Geometry"}</h1>
          <p>Locality #{id}{data ? ` · AC ${data.ac_no}` : ""} · Stored locality geometry</p>
        </div>
        <Link className="ra-btn" to="/root-admin/geography/villages">Back to Localities</Link>
      </div>
      {loading ? <p role="status">Loading geometry…</p> : error ? (
        <div className="ra-alert ra-alert-error" role="alert">
          {error} <button type="button" className="ra-btn" onClick={reload}>Retry</button>
        </div>
      ) : feature ? (
        <div className="ra-card" style={{ overflow: "hidden" }}>
          <MapContainer center={[27, 80]} zoom={6} preferCanvas style={{ height: "65vh", minHeight: "320px" }}>
            <TileLayer url="https://tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap contributors" />
            <GeoJSON key={id} data={feature} style={{ color: "#234e4b", weight: 2, fillOpacity: 0.25 }} />
            <FitGeometry geometry={data.geometry} />
          </MapContainer>
        </div>
      ) : <p>No geometry is stored for this locality.</p>}
    </div>
  );
}
