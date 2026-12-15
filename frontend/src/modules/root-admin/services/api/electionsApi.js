/**
 * Elections master-data client — live Root Admin APIs.
 */

import { geographySearchParams, rootAdminRequest } from "./http.js";

function electionsSearchParams(params = {}) {
  const search = new URLSearchParams(geographySearchParams(params));
  if (params.election_year != null && params.election_year !== "" && params.election_year !== "ALL") {
    search.set("election_year", String(params.election_year));
  }
  if (params.election_type && params.election_type !== "ALL") {
    search.set("election_type", String(params.election_type).toLowerCase());
  }
  return search.toString();
}

export async function listElections(params = {}) {
  const query = electionsSearchParams(params);
  return rootAdminRequest(`/api/root-admin/elections?${query}`);
}

export async function getElection(electionId) {
  return rootAdminRequest(`/api/root-admin/elections/${encodeURIComponent(electionId)}`);
}

/** Detail payload used by ElectionDetailPage — coverage counts only (no mock bags). */
export async function getElectionDetail(electionId) {
  const election = await getElection(electionId);
  return {
    election,
    booth_count: election.booth_count,
    ac_count: election.ac_count,
    result_count: election.result_count,
    nomination_count: election.nomination_count,
    year_type_locked: election.year_type_locked,
    deletion_allowed: false,
  };
}

export async function saveElection(payload, isEdit = false) {
  const year = Number(payload.election_year);
  const type = String(payload.election_type || "").trim().toLowerCase();
  const nameRaw = payload.election_name;
  const name = nameRaw === undefined || nameRaw === null ? undefined : String(nameRaw).trim();

  if (!Number.isInteger(year) || year < 1950 || year > 2100) {
    throw new Error("election_year must be a valid 4-digit year.");
  }
  if (!type) throw new Error("election_type is required.");

  if (isEdit) {
    const electionId = Number(payload.election_id);
    if (!electionId) throw new Error("election_id is required for edit.");
    const body = {};
    if (payload.year_type_locked) {
      // Only name is mutable when historical booths/results exist.
      if (name !== undefined) body.election_name = name || null;
    } else {
      body.election_year = year;
      body.election_type = type;
      if (name !== undefined) body.election_name = name || null;
    }
    if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
      body.is_active = Boolean(payload.is_active);
    }
    return rootAdminRequest(`/api/root-admin/elections/${encodeURIComponent(electionId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  }

  return rootAdminRequest("/api/root-admin/elections", {
    method: "POST",
    body: JSON.stringify({
      election_year: year,
      election_type: type,
      election_name: name || null,
      is_active: payload.is_active !== false,
    }),
  });
}

/** @deprecated Prefer listElections / listParties / listCandidates. Kept for transitional callers. */
export async function listElectoralData() {
  // page_size=1 meta probes — never hydrate large electoral tables for summary callers.
  const [elections, parties, candidates, nominations] = await Promise.all([
    listElections({ page: 1, page_size: 1 }),
    rootAdminRequest(`/api/root-admin/parties?${geographySearchParams({ page: 1, page_size: 1 })}`),
    rootAdminRequest(`/api/root-admin/candidates?${geographySearchParams({ page: 1, page_size: 1 })}`),
    rootAdminRequest(`/api/root-admin/nominations?${geographySearchParams({ page: 1, page_size: 1 })}`),
  ]);
  return {
    elections: elections.items || [],
    parties: parties.items || [],
    candidates: candidates.items || [],
    electionCandidates: nominations.items || [],
    boothResults: [],
    boothVotes: [],
    electionBooths: [],
    pollingStations: [],
    acs: [],
    importBatches: [],
    totals: {
      elections: Number(elections.total || 0),
      parties: Number(parties.total || 0),
      candidates: Number(candidates.total || 0),
      nominations: Number(nominations.total || 0),
    },
    schema_notes: {
      parties_empty_is_valid: true,
      candidates_empty_is_valid: true,
      historical_votes_source: "booth_results",
    },
  };
}

/** Booth result mutations remain Phase 5 / approval-gated. */
export async function saveBoothResult() {
  throw new Error(
    "Historical booth result mutation is disabled. Use the read-only Results console (Phase 5)."
  );
}
