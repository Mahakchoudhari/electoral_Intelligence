/**
 * Data quality checks — mock-backed until Phase 7 live APIs.
 */

import {
  getMockState,
  mutateMockState,
  recordAuditEntry,
  withSimulatedDelay,
} from "../../mocks/mockRepository.js";
import { validateGeoJsonGeometry } from "../geometryValidation.js";

export function computeDataQualityIssues(state = getMockState()) {
  const issues = [];
  const resolvedSet = new Set(state.resolvedQualityIds || []);

  state.users.forEach((user) => {
    const activeRoles = state.userRoleAssignments.filter(
      (a) => a.user_pid === user.pid && a.is_active
    );
    if (user.is_active && !user.is_blocked && activeRoles.length === 0) {
      issues.push({
        id: `DQ-USER-${user.pid}`,
        severity: "WARNING",
        category: "Missing Portal Access",
        entity_type: "user",
        entity_id: user.pid,
        entity_label: user.username,
        description: "Active user account has zero active Analytics or Caller portal role assignments.",
        target_route: `/root-admin/users/${user.pid}`,
        resolved: resolvedSet.has(`DQ-USER-${user.pid}`),
      });
    }
  });

  state.villageBoundaries.forEach((boundary) => {
    if (!boundary.village_id) {
      issues.push({
        id: `DQ-GIS-LINK-${boundary.objectid}`,
        severity: "ERROR",
        category: "Missing Relationship",
        entity_type: "village_boundary",
        entity_id: boundary.objectid,
        entity_label: `${boundary.name} (#${boundary.objectid})`,
        description: "Village boundary polygon is missing a foreign-key link to villages.village_id.",
        target_route: `/root-admin/geography/boundaries/${boundary.objectid}/edit`,
        resolved: resolvedSet.has(`DQ-GIS-LINK-${boundary.objectid}`),
      });
    }
    const geoCheck = validateGeoJsonGeometry(boundary.gis_object);
    if (!geoCheck.valid) {
      issues.push({
        id: `DQ-GIS-GEO-${boundary.objectid}`,
        severity: "ERROR",
        category: "Invalid Geometry",
        entity_type: "village_boundary",
        entity_id: boundary.objectid,
        entity_label: `${boundary.name} (#${boundary.objectid})`,
        description: geoCheck.errors[0] || "Geometry failed GeoJSON validation.",
        target_route: `/root-admin/geography/boundaries/${boundary.objectid}/edit`,
        resolved: resolvedSet.has(`DQ-GIS-GEO-${boundary.objectid}`),
      });
    }
  });

  state.pollingStations.forEach((ps) => {
    if (!ps.location || !ps.station_code) {
      issues.push({
        id: `DQ-PS-${ps.ps_id}`,
        severity: "WARNING",
        category: "Incomplete Station Metadata",
        entity_type: "polling_station",
        entity_id: ps.ps_id,
        entity_label: ps.name,
        description: !ps.location
          ? "Physical polling station has no geographic coordinates (location IS NULL)."
          : "Physical polling station is missing station_code.",
        target_route: "/root-admin/polling/stations",
        resolved: resolvedSet.has(`DQ-PS-${ps.ps_id}`),
      });
    }
  });

  state.electionBooths.forEach((booth) => {
    if (
      booth.area_type === "UNKNOWN" ||
      (booth.area_type === "RURAL" && !booth.village_id) ||
      (booth.area_type === "URBAN" && !booth.ward_id)
    ) {
      issues.push({
        id: `DQ-BOOTH-${booth.booth_id}`,
        severity: "WARNING",
        category: "Missing Locality Mapping",
        entity_type: "election_booth",
        entity_id: booth.booth_id,
        entity_label: `Booth #${booth.booth_no} (AC ${booth.ac_no})`,
        description: `Booth #${booth.booth_no} has area_type=${booth.area_type} without a verified village or ward link.`,
        target_route: "/root-admin/polling/booths",
        resolved: resolvedSet.has(`DQ-BOOTH-${booth.booth_id}`),
      });
    }
  });

  const seenBoothKeys = new Map();
  state.electionBooths.forEach((booth) => {
    const key = `${booth.election_id}:${booth.ac_no}:${booth.booth_no}`;
    if (seenBoothKeys.has(key)) {
      issues.push({
        id: `DQ-DUP-BOOTH-${booth.booth_id}`,
        severity: "ERROR",
        category: "Duplicate Booth Number",
        entity_type: "election_booth",
        entity_id: booth.booth_id,
        entity_label: `Booth #${booth.booth_no} (AC ${booth.ac_no})`,
        description: `Collides with existing booth #${booth.booth_no} in election_id=${booth.election_id}, ac_no=${booth.ac_no}.`,
        target_route: "/root-admin/polling/booths",
        resolved: resolvedSet.has(`DQ-DUP-BOOTH-${booth.booth_id}`),
      });
    } else {
      seenBoothKeys.set(key, booth.booth_id);
    }
  });

  state.stagingRows.forEach((row) => {
    if (row.validation_error) {
      issues.push({
        id: `DQ-STG-${row.staging_id}`,
        severity: row.match_status === "ERROR" ? "ERROR" : "WARNING",
        category: "Staging Validation Error",
        entity_type: "staging_row",
        entity_id: row.staging_id,
        entity_label: `${row.source_file} · Line ${row.source_line}`,
        description: row.validation_error,
        target_route: "/root-admin/imports",
        resolved: resolvedSet.has(`DQ-STG-${row.staging_id}`),
      });
    }
  });

  state.boundaryCsvMatches.forEach((match) => {
    if (match.review_status !== "VERIFIED") {
      issues.push({
        id: `DQ-MATCH-${match.boundary_objectid}-${match.village_id}`,
        severity: "INFO",
        category: "Boundary Match Review",
        entity_type: "village_boundary",
        entity_id: match.boundary_objectid,
        entity_label: `Boundary #${match.boundary_objectid} ↔ Village #${match.village_id}`,
        description: `Candidate match score ${match.candidate_score} (${match.review_status}) awaiting confirmation.`,
        target_route: `/root-admin/geography/boundaries/${match.boundary_objectid}/edit`,
        resolved: resolvedSet.has(`DQ-MATCH-${match.boundary_objectid}-${match.village_id}`),
      });
    }
  });

  return issues;
}

export async function resolveQualityIssue(issueId) {
  return withSimulatedDelay(() => {
    mutateMockState((draft) => {
      if (!draft.resolvedQualityIds.includes(issueId)) {
        draft.resolvedQualityIds.push(issueId);
      }
    });
    recordAuditEntry({
      action: "DATA_QUALITY_RESOLVE",
      entity_type: "data_quality",
      entity_id: issueId,
      entity_label: issueId,
      previous_value: { resolved: false },
      updated_value: { resolved: true },
      notes: "Marked data quality finding as reviewed/resolved in demo console.",
    });
    return true;
  });
}
