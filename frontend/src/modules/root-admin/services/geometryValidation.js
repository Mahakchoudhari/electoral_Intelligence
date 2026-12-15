/**
 * Pure GeoJSON geometry inspection and validation utilities (SRID 4326).
 * Shared across Geography, GIS Boundary Editor, Bulk Imports, and Data Quality.
 */

export function cloneGeometry(geometry) {
  return geometry ? JSON.parse(JSON.stringify(geometry)) : null;
}

export function extractPolygons(geometry) {
  if (!geometry || !geometry.type || !Array.isArray(geometry.coordinates)) {
    return [];
  }
  if (geometry.type === "Polygon") {
    return [geometry.coordinates];
  }
  if (geometry.type === "MultiPolygon") {
    return geometry.coordinates;
  }
  return [];
}

export function countGeometryVertices(geometry) {
  const polygons = extractPolygons(geometry);
  let count = 0;
  for (const poly of polygons) {
    if (!Array.isArray(poly)) continue;
    for (const ring of poly) {
      if (Array.isArray(ring)) {
        // Exclude duplicated closing vertex if ring is closed
        const isClosed =
          ring.length > 1 && samePoint(ring[0], ring.at(-1));
        count += isClosed ? ring.length - 1 : ring.length;
      }
    }
  }
  return count;
}

export function computeGeometryBbox(geometry) {
  const polygons = extractPolygons(geometry);
  let minLng = Infinity;
  let minLat = Infinity;
  let maxLng = -Infinity;
  let maxLat = -Infinity;
  let found = false;

  for (const poly of polygons) {
    if (!Array.isArray(poly)) continue;
    for (const ring of poly) {
      if (!Array.isArray(ring)) continue;
      for (const coord of ring) {
        if (!Array.isArray(coord) || coord.length < 2) continue;
        const [lng, lat] = coord;
        if (!Number.isFinite(lng) || !Number.isFinite(lat)) continue;
        found = true;
        if (lng < minLng) minLng = lng;
        if (lat < minLat) minLat = lat;
        if (lng > maxLng) maxLng = lng;
        if (lat > maxLat) maxLat = lat;
      }
    }
  }

  if (!found) return null;
  return { minLng, minLat, maxLng, maxLat };
}

/** Approximate planar area in sq km using equirectangular projection at centroid latitude. */
export function approximateAreaSqKm(geometry) {
  const polygons = extractPolygons(geometry);
  if (!polygons.length) return 0;

  let totalArea = 0;
  const degToRad = Math.PI / 180;
  const earthRadiusKm = 6371;

  for (const poly of polygons) {
    if (!Array.isArray(poly) || !Array.isArray(poly[0]) || !poly[0].every(isCoordinate)) continue;
    const outer = poly[0];
    if (outer.length < 4) continue;
    const meanLat = outer.reduce((sum, [, lat]) => sum + lat, 0) / outer.length;
    const scale = degToRad * earthRadiusKm;
    const [shell, ...holes] = poly.map((ring) =>
      Array.isArray(ring) && ring.every(isCoordinate) ? ringAreaDegrees(ring) : 0
    );
    totalArea += Math.max(0, shell - holes.reduce((sum, area) => sum + area, 0)) *
      scale ** 2 * Math.cos(meanLat * degToRad);
  }

  return Number(totalArea.toFixed(3));
}

function isCoordinate(point) {
  return Array.isArray(point) && point.length >= 2 &&
    Number.isFinite(point[0]) && Number.isFinite(point[1]);
}

function samePoint(a, b) {
  return isCoordinate(a) && isCoordinate(b) && a[0] === b[0] && a[1] === b[1];
}

function cross(a, b, c) {
  return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
}

function ringAreaDegrees(ring) {
  let area = 0;
  for (let i = 1; i < ring.length - 1; i++) {
    area += cross(ring[0], ring[i], ring[i + 1]);
  }
  return Math.abs(area / 2);
}

function segmentsIntersect(a1, a2, b1, b2) {
  const ab1 = cross(a1, a2, b1);
  const ab2 = cross(a1, a2, b2);
  const ba1 = cross(b1, b2, a1);
  const ba2 = cross(b1, b2, a2);
  const onSegment = (a, b, p) =>
    p[0] >= Math.min(a[0], b[0]) && p[0] <= Math.max(a[0], b[0]) &&
    p[1] >= Math.min(a[1], b[1]) && p[1] <= Math.max(a[1], b[1]);
  return (
    (ab1 * ab2 < 0 && ba1 * ba2 < 0) ||
    (ab1 === 0 && onSegment(a1, a2, b1)) ||
    (ab2 === 0 && onSegment(a1, a2, b2)) ||
    (ba1 === 0 && onSegment(b1, b2, a1)) ||
    (ba2 === 0 && onSegment(b1, b2, a2))
  );
}

function ringHasSelfIntersection(ring) {
  if (!Array.isArray(ring) || ring.length < 5) return false;
  const edgeCount = ring.length - 1;
  for (let i = 0; i < edgeCount; i++) {
    for (let j = i + 2; j < edgeCount; j++) {
      if (i === 0 && j === edgeCount - 1) continue;
      if (segmentsIntersect(ring[i], ring[i + 1], ring[j], ring[j + 1])) {
        return true;
      }
    }
  }
  return false;
}

export function validateGeoJsonGeometry(geometry) {
  const errors = [];
  const warnings = [];
  let topologyChecked = true;

  if (!geometry || typeof geometry !== "object") {
    return { valid: false, errors: ["Geometry object is missing."], warnings };
  }

  if (!["Polygon", "MultiPolygon"].includes(geometry.type)) {
    errors.push(`Unsupported geometry type "${geometry.type || "unknown"}". Expected Polygon or MultiPolygon.`);
    return { valid: false, errors, warnings };
  }

  const polygons = extractPolygons(geometry);
  if (polygons.length === 0) {
    errors.push("Geometry contains zero polygon rings.");
    return { valid: false, errors, warnings };
  }

  polygons.forEach((poly, polyIdx) => {
    if (!Array.isArray(poly) || poly.length === 0) {
      errors.push(`Polygon #${polyIdx + 1} has no coordinate rings.`);
      return;
    }

    poly.forEach((ring, ringIdx) => {
      if (!Array.isArray(ring) || ring.length < 4) {
        errors.push(`Polygon #${polyIdx + 1} ring #${ringIdx + 1} requires at least 4 coordinates (3 distinct vertices + closing vertex).`);
        return;
      }

      if (!ring.every(isCoordinate)) {
        errors.push(`Polygon #${polyIdx + 1} ring #${ringIdx + 1} has malformed or non-numeric coordinates.`);
        return;
      }

      const closed = samePoint(ring[0], ring.at(-1));
      if (!closed) {
        errors.push(`Polygon #${polyIdx + 1} ring #${ringIdx + 1} is not closed (first and last coordinate must match).`);
      }

      const vertices = closed ? ring.slice(0, -1) : ring;
      if (new Set(vertices.map(([lng, lat]) => `${lng},${lat}`)).size !== vertices.length) {
        errors.push(`Polygon #${polyIdx + 1} ring #${ringIdx + 1} has repeated vertices.`);
      }

      for (let i = 0; i < ring.length; i++) {
        const [lng, lat] = ring[i];
        if (lng < -180 || lng > 180 || lat < -90 || lat > 90) {
          errors.push(`Polygon #${polyIdx + 1} vertex #${i + 1} (${lng}, ${lat}) is outside WGS84 SRID 4326 bounds.`);
          break;
        }
        if (lng < 65 || lng > 98 || lat < 6 || lat > 38) {
          warnings.push(`Vertex #${i + 1} lies outside typical India bounding coordinates (verify SRID 4326 lng/lat order).`);
        }
      }

      const closedRing = closed ? ring : [...ring, ring[0]];
      // Avoid quadratic work on the browser's main thread for detailed parcels.
      // Geometry writes are still validated by PostGIS on the server.
      if (closedRing.length > 1000) {
        topologyChecked = false;
        warnings.push("Detailed polygon: use Validate (server) to check self-intersections.");
      }
      if (closedRing.length <= 1000 && ringHasSelfIntersection(closedRing)) {
        errors.push(`Polygon #${polyIdx + 1} ring #${ringIdx + 1} has self-intersecting edges.`);
      } else if (ringAreaDegrees(closedRing) <= 1e-15) {
        errors.push(`Polygon #${polyIdx + 1} ring #${ringIdx + 1} has zero area.`);
      }
    });
  });

  const areaSqKm = approximateAreaSqKm(geometry);
  if (areaSqKm <= 0.0001 && errors.length === 0) {
    warnings.push("Polygon area is near zero (< 0.0001 sq km).");
  }

  return {
    valid: errors.length === 0,
    topologyChecked,
    errors,
    warnings: Array.from(new Set(warnings)),
    vertexCount: countGeometryVertices(geometry),
    polygonCount: polygons.length,
    areaSqKm,
    bbox: computeGeometryBbox(geometry),
  };
}

export function closeRing(ring) {
  if (!Array.isArray(ring) || ring.length === 0) return [];
  const cleaned = ring.map(([lng, lat]) => [
    Number(Number(lng).toFixed(6)),
    Number(Number(lat).toFixed(6)),
  ]);
  const first = cleaned[0];
  const last = cleaned[cleaned.length - 1];
  if (first[0] !== last[0] || first[1] !== last[1]) {
    cleaned.push([first[0], first[1]]);
  }
  return cleaned;
}

/** Normalize Polygon → MultiPolygon for API payloads (SRID 4326). */
export function normalizeToMultiPolygon(geometry) {
  if (!geometry || typeof geometry !== "object") return null;
  if (geometry.type === "MultiPolygon") {
    return { type: "MultiPolygon", coordinates: geometry.coordinates };
  }
  if (geometry.type === "Polygon") {
    return { type: "MultiPolygon", coordinates: [geometry.coordinates] };
  }
  return null;
}
