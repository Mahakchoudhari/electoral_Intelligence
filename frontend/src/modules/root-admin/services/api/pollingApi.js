/**
 * Polling stations & election booths — mock-backed until Phase 3 live APIs.
 */

import {
  getMockState,
  mutateMockState,
  nextNumericId,
  recordAuditEntry,
  withSimulatedDelay,
} from "../../mocks/mockRepository.js";

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

export async function listPollingData() {
  return withSimulatedDelay(() => {
    const s = getMockState();
    return clone({
      pollingStations: s.pollingStations,
      electionBooths: s.electionBooths,
      boothHistory: s.boothHistory,
      acs: s.acs,
      elections: s.elections,
      villages: s.villages,
      urbanWards: s.urbanWards,
    });
  });
}

export async function savePollingStation(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const acNo = Number(payload.ac_no);
    const name = String(payload.name || "").trim();
    if (!acNo) throw new Error("ac_no is required.");
    if (!name) throw new Error("Station name is required.");

    const s = getMockState();
    const psId = isEdit ? Number(payload.ps_id) : nextNumericId(s.pollingStations, "ps_id");
    const stationCode = String(payload.station_code || "").trim() || null;

    if (
      stationCode &&
      s.pollingStations.some((p) => p.station_code === stationCode && p.ps_id !== psId)
    ) {
      throw new Error(`station_code "${stationCode}" must be unique.`);
    }

    const lat = payload.lat !== undefined && payload.lat !== "" ? Number(payload.lat) : null;
    const lng = payload.lng !== undefined && payload.lng !== "" ? Number(payload.lng) : null;
    const location =
      Number.isFinite(lat) && Number.isFinite(lng)
        ? { type: "Point", coordinates: [lng, lat] }
        : null;

    const existing = s.pollingStations.find((p) => p.ps_id === psId);
    const record = {
      ps_id: psId,
      ac_no: acNo,
      name,
      normalized_name: name.toUpperCase().replace(/\s+/g, " ").trim(),
      address: String(payload.address || "").trim() || null,
      station_code: stationCode,
      location,
      identity_disambiguator: String(payload.identity_disambiguator || "").trim(),
      created_at: existing?.created_at || new Date().toISOString(),
    };

    mutateMockState((draft) => {
      if (isEdit && existing) {
        const idx = draft.pollingStations.findIndex((p) => p.ps_id === psId);
        draft.pollingStations[idx] = record;
      } else {
        draft.pollingStations.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "POLLING_STATION_UPDATE" : "POLLING_STATION_CREATE",
      entity_type: "polling_station",
      entity_id: psId,
      entity_label: `${name} (${stationCode || `PS-${psId}`})`,
      previous_value: existing ? { name: existing.name, station_code: existing.station_code } : null,
      updated_value: { ps_id: psId, name, ac_no: acNo, station_code: stationCode },
      notes: isEdit ? "Updated physical polling station." : "Created physical polling station.",
    });

    return clone(record);
  });
}

export async function saveElectionBooth(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const electionId = Number(payload.election_id);
    const acNo = Number(payload.ac_no);
    const psId = Number(payload.ps_id);
    const boothNo = Number(payload.booth_no);
    const areaType = payload.area_type || "UNKNOWN";

    if (!electionId) throw new Error("election_id is required.");
    if (!acNo) throw new Error("ac_no is required.");
    if (!psId) throw new Error("Physical polling station (ps_id) is required.");
    if (!Number.isInteger(boothNo) || boothNo <= 0) {
      throw new Error("booth_no must be an integer greater than 0.");
    }

    let villageId = payload.village_id ? Number(payload.village_id) : null;
    let wardId = payload.ward_id ? Number(payload.ward_id) : null;

    if (areaType === "RURAL") wardId = null;
    if (areaType === "URBAN") villageId = null;
    if (villageId && wardId) {
      throw new Error("Booth cannot reference both a village and an urban ward simultaneously.");
    }

    const s = getMockState();
    const boothId = isEdit ? Number(payload.booth_id) : nextNumericId(s.electionBooths, "booth_id");
    if (
      s.electionBooths.some(
        (b) =>
          b.election_id === electionId &&
          b.ac_no === acNo &&
          b.booth_no === boothNo &&
          b.booth_id !== boothId
      )
    ) {
      throw new Error(`Booth #${boothNo} already exists for AC ${acNo} in this election.`);
    }

    const existing = s.electionBooths.find((b) => b.booth_id === boothId);
    const record = {
      booth_id: boothId,
      election_id: electionId,
      ac_no: acNo,
      ps_id: psId,
      village_id: villageId,
      ward_id: wardId,
      booth_no: boothNo,
      area_type: areaType,
      station_name_override: String(payload.station_name_override || "").trim() || null,
      source_file: existing?.source_file || "root_admin_manual_entry",
      source_line: existing?.source_line || null,
    };

    mutateMockState((draft) => {
      if (isEdit && existing) {
        const idx = draft.electionBooths.findIndex((b) => b.booth_id === boothId);
        draft.electionBooths[idx] = record;
      } else {
        draft.electionBooths.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "ELECTION_BOOTH_UPDATE" : "ELECTION_BOOTH_CREATE",
      entity_type: "election_booth",
      entity_id: boothId,
      entity_label: `Booth #${boothNo} (AC ${acNo})`,
      previous_value: existing ? { booth_no: existing.booth_no, ps_id: existing.ps_id } : null,
      updated_value: {
        booth_id: boothId,
        election_id: electionId,
        ac_no: acNo,
        ps_id: psId,
        booth_no: boothNo,
        area_type: areaType,
      },
      notes: isEdit ? "Updated election booth mapping." : "Created election booth mapping.",
    });

    return clone(record);
  });
}
