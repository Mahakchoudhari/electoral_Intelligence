/**
 * Candidates and election nominations — live Root Admin APIs.
 *
 * Composite nomination key: (election_id, ac_no, candidate_id).
 * No surrogate election_candidate_id in the database.
 */

import { geographySearchParams, rootAdminRequest } from "./http.js";

function candidatesSearchParams(params = {}) {
  const search = new URLSearchParams(geographySearchParams(params));
  if (params.party_id != null && params.party_id !== "" && params.party_id !== "ALL") {
    search.set("party_id", String(params.party_id));
  }
  if (params.election_id != null && params.election_id !== "" && params.election_id !== "ALL") {
    search.set("election_id", String(params.election_id));
  }
  if (params.candidate_id != null && params.candidate_id !== "" && params.candidate_id !== "ALL") {
    search.set("candidate_id", String(params.candidate_id));
  }
  return search.toString();
}

export async function listCandidates(params = {}) {
  const query = candidatesSearchParams(params);
  return rootAdminRequest(`/api/root-admin/candidates?${query}`);
}

export async function getCandidate(candidateId) {
  return rootAdminRequest(`/api/root-admin/candidates/${encodeURIComponent(candidateId)}`);
}

export async function saveCandidate(payload, isEdit = false) {
  const name = String(payload.name || "").trim();
  if (!name) throw new Error("Candidate name is required.");

  const partyRaw = payload.party_id;
  const partyId =
    partyRaw === undefined || partyRaw === null || partyRaw === "" || partyRaw === "NONE"
      ? null
      : Number(partyRaw);

  if (isEdit) {
    const candidateId = Number(payload.candidate_id);
    if (!candidateId) throw new Error("candidate_id is required for edit.");
    const body = { name };
    if (payload.party_locked) {
      // Affiliation locked once nominated — name-only updates.
    } else if (payload.clear_party_id === true || partyId === null) {
      body.clear_party_id = true;
    } else if (Number.isFinite(partyId) && partyId > 0) {
      body.party_id = partyId;
    }
    if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
      body.is_active = Boolean(payload.is_active);
    }
    return rootAdminRequest(`/api/root-admin/candidates/${encodeURIComponent(candidateId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  }

  return rootAdminRequest("/api/root-admin/candidates", {
    method: "POST",
    body: JSON.stringify({
      name,
      party_id: Number.isFinite(partyId) && partyId > 0 ? partyId : null,
      is_active: payload.is_active !== false,
    }),
  });
}

export async function listNominations(params = {}) {
  const query = candidatesSearchParams(params);
  return rootAdminRequest(`/api/root-admin/nominations?${query}`);
}

export async function getNomination(electionId, acNo, candidateId) {
  return rootAdminRequest(
    `/api/root-admin/nominations/${encodeURIComponent(electionId)}/${encodeURIComponent(acNo)}/${encodeURIComponent(candidateId)}`
  );
}

/**
 * Create a candidate (optional) + nomination, or update votes_received on an existing nomination.
 * PK fields are immutable after create.
 */
export async function saveCandidateNomination(payload, isEdit = false) {
  const electionId = Number(payload.election_id);
  const acNo = Number(payload.ac_no);
  let candidateId = Number(payload.candidate_id);
  const votesRaw = payload.votes_received;
  const votesReceived =
    votesRaw === undefined || votesRaw === null || votesRaw === ""
      ? null
      : Number(votesRaw);

  if (!electionId) throw new Error("election_id is required.");
  if (!acNo) throw new Error("ac_no is required.");

  if (isEdit) {
    if (!candidateId) throw new Error("candidate_id is required for nomination edit.");
    const body = {};
    if (votesReceived === null) {
      body.clear_votes_received = true;
    } else {
      if (!Number.isInteger(votesReceived) || votesReceived < 0) {
        throw new Error("votes_received must be an integer >= 0.");
      }
      body.votes_received = votesReceived;
    }
    return rootAdminRequest(
      `/api/root-admin/nominations/${encodeURIComponent(electionId)}/${encodeURIComponent(acNo)}/${encodeURIComponent(candidateId)}`,
      {
        method: "PATCH",
        body: JSON.stringify(body),
      }
    );
  }

  // Create path: reuse existing candidate_id or create a new candidate first.
  if (!candidateId) {
    const candidateName = String(payload.candidate_name || "").trim();
    if (!candidateName) throw new Error("candidate_name is required when candidate_id is empty.");
    const partyRaw = payload.party_id;
    const partyId =
      partyRaw === undefined || partyRaw === null || partyRaw === "" || partyRaw === "NONE"
        ? null
        : Number(partyRaw);
    const created = await saveCandidate({
      name: candidateName,
      party_id: partyId,
    });
    candidateId = created.candidate_id;
  }

  if (votesReceived !== null && (!Number.isInteger(votesReceived) || votesReceived < 0)) {
    throw new Error("votes_received must be an integer >= 0.");
  }

  return rootAdminRequest("/api/root-admin/nominations", {
    method: "POST",
    body: JSON.stringify({
      election_id: electionId,
      ac_no: acNo,
      candidate_id: candidateId,
      votes_received: votesReceived,
    }),
  });
}
