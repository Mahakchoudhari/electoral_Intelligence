/**
 * Elections, parties, candidates, results — mock-backed until Phase 4/5 live APIs.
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

export async function listElectoralData() {
  return withSimulatedDelay(() => {
    const s = getMockState();
    return clone({
      elections: s.elections,
      parties: s.parties,
      candidates: s.candidates,
      electionCandidates: s.electionCandidates,
      boothResults: s.boothResults,
      boothVotes: s.boothVotes,
      electionBooths: s.electionBooths,
      pollingStations: s.pollingStations,
      acs: s.acs,
      importBatches: s.importBatches,
    });
  });
}

export async function getElectionDetail(electionId) {
  return withSimulatedDelay(() => {
    const s = getMockState();
    const id = Number(electionId);
    const election = s.elections.find((e) => e.election_id === id);
    if (!election) throw new Error(`Election id=${electionId} not found.`);

    const booths = s.electionBooths.filter((b) => b.election_id === id);
    const boothIds = new Set(booths.map((b) => b.booth_id));
    const results = s.boothResults.filter((r) => boothIds.has(r.booth_id));
    const nominations = s.electionCandidates.filter((ec) => ec.election_id === id);
    const batches = s.importBatches.filter((b) => b.election_id === id);

    return clone({
      election,
      booths,
      results,
      nominations,
      batches,
      parties: s.parties,
      candidates: s.candidates,
      acs: s.acs,
      pollingStations: s.pollingStations,
    });
  });
}

export async function saveElection(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const year = Number(payload.election_year);
    const type = String(payload.election_type || "").trim();
    const name = String(payload.election_name || "").trim();
    if (!Number.isInteger(year) || year < 1950 || year > 2100) {
      throw new Error("election_year must be a valid 4-digit year.");
    }
    if (!type) throw new Error("election_type is required.");
    if (!name) throw new Error("election_name is required.");

    const s = getMockState();
    const electionId = isEdit ? Number(payload.election_id) : nextNumericId(s.elections, "election_id");
    if (
      s.elections.some(
        (e) =>
          e.election_year === year &&
          e.election_type === type &&
          e.election_name === name &&
          e.election_id !== electionId
      )
    ) {
      throw new Error("An election with this year, type, and name already exists.");
    }

    const existing = s.elections.find((e) => e.election_id === electionId);
    const record = {
      election_id: electionId,
      election_year: year,
      election_type: type,
      election_name: name,
    };

    mutateMockState((draft) => {
      if (isEdit && existing) {
        const idx = draft.elections.findIndex((e) => e.election_id === electionId);
        draft.elections[idx] = record;
      } else {
        draft.elections.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "ELECTION_UPDATE" : "ELECTION_CREATE",
      entity_type: "election",
      entity_id: electionId,
      entity_label: `${name} (${year})`,
      previous_value: existing || null,
      updated_value: record,
      notes: isEdit ? "Updated election dataset." : "Created synthetic election dataset.",
    });

    return clone(record);
  });
}

export async function saveParty(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const name = String(payload.name || "").trim();
    const abbreviation = String(payload.abbreviation || "").trim().toUpperCase();
    if (!name) throw new Error("Party name is required.");
    if (!abbreviation) throw new Error("Party abbreviation is required.");

    const s = getMockState();
    const partyId = isEdit ? Number(payload.party_id) : nextNumericId(s.parties, "party_id");
    if (s.parties.some((p) => p.abbreviation.toUpperCase() === abbreviation && p.party_id !== partyId)) {
      throw new Error(`Abbreviation "${abbreviation}" must be unique.`);
    }

    const existing = s.parties.find((p) => p.party_id === partyId);
    const record = { party_id: partyId, name, abbreviation };

    mutateMockState((draft) => {
      if (isEdit && existing) {
        const idx = draft.parties.findIndex((p) => p.party_id === partyId);
        draft.parties[idx] = record;
      } else {
        draft.parties.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "PARTY_UPDATE" : "PARTY_CREATE",
      entity_type: "party",
      entity_id: partyId,
      entity_label: `${name} [${abbreviation}]`,
      previous_value: existing || null,
      updated_value: record,
      notes: isEdit ? "Updated political party." : "Created political party.",
    });

    return clone(record);
  });
}

export async function saveCandidateNomination(payload, isEdit = false) {
  return withSimulatedDelay(() => {
    const candidateName = String(payload.candidate_name || "").trim();
    const electionId = Number(payload.election_id);
    const acNo = Number(payload.ac_no);
    const partyId = payload.party_id ? Number(payload.party_id) : null;
    const votesReceived =
      payload.votes_received !== "" && payload.votes_received !== null && payload.votes_received !== undefined
        ? Number(payload.votes_received)
        : null;

    if (!candidateName) throw new Error("Candidate name is required.");
    if (!electionId) throw new Error("election_id is required.");
    if (!acNo) throw new Error("ac_no is required.");
    if (votesReceived !== null && (Number.isNaN(votesReceived) || votesReceived < 0)) {
      throw new Error("votes_received must be >= 0.");
    }

    const s = getMockState();
    let candidateId = payload.candidate_id ? Number(payload.candidate_id) : null;
    if (!candidateId) {
      const existingCandidate = s.candidates.find(
        (c) => c.name.toLowerCase() === candidateName.toLowerCase()
      );
      candidateId = existingCandidate
        ? existingCandidate.candidate_id
        : nextNumericId(s.candidates, "candidate_id");
    }

    const ecId = isEdit
      ? Number(payload.election_candidate_id)
      : nextNumericId(s.electionCandidates, "election_candidate_id");
    const party = s.parties.find((p) => p.party_id === partyId);
    const sourceLabel =
      String(payload.source_candidate_label || "").trim() ||
      `${candidateName.toUpperCase()} [${party?.abbreviation || "IND"}]`;

    const existingEc = s.electionCandidates.find((ec) => ec.election_candidate_id === ecId);
    const record = {
      election_candidate_id: ecId,
      election_id: electionId,
      ac_no: acNo,
      candidate_id: candidateId,
      party_id: partyId,
      source_candidate_label: sourceLabel,
      votes_received: votesReceived,
    };

    mutateMockState((draft) => {
      const candIdx = draft.candidates.findIndex((c) => c.candidate_id === candidateId);
      if (candIdx >= 0) {
        draft.candidates[candIdx].name = candidateName;
      } else {
        draft.candidates.push({ candidate_id: candidateId, name: candidateName });
      }
      if (isEdit && existingEc) {
        const idx = draft.electionCandidates.findIndex((ec) => ec.election_candidate_id === ecId);
        draft.electionCandidates[idx] = record;
      } else {
        draft.electionCandidates.unshift(record);
      }
    });

    recordAuditEntry({
      action: isEdit ? "CANDIDATE_UPDATE" : "CANDIDATE_CREATE",
      entity_type: "election_candidate",
      entity_id: ecId,
      entity_label: `${candidateName} (AC ${acNo})`,
      previous_value: existingEc || null,
      updated_value: record,
      notes: isEdit ? "Updated candidate nomination." : "Created candidate nomination.",
    });

    return clone(record);
  });
}

export async function saveBoothResult(payload) {
  return withSimulatedDelay(() => {
    const boothId = Number(payload.booth_id);
    const electors = Number(payload.electors);
    const votesPolled = Number(payload.votes_polled);
    const validVotes = Number(payload.valid_votes);
    const votesItemised = Number(payload.votes_itemised);
    const votesOtherNota = Number(payload.votes_other_nota);
    const votesNota = Number(payload.votes_nota);

    if (!boothId) throw new Error("booth_id is required.");
    if (
      [electors, votesPolled, validVotes, votesItemised, votesOtherNota, votesNota].some(
        (n) => !Number.isSafeInteger(n) || n < 0
      )
    ) {
      throw new Error("All ballot counts must be non-negative integers.");
    }
    if (votesPolled > electors) {
      throw new Error("votes_polled cannot exceed electors (booth_results_check).");
    }
    if (validVotes > votesPolled) {
      throw new Error("valid_votes cannot exceed votes_polled (booth_results_check1).");
    }

    const shareNota = votesPolled > 0 ? Number((votesNota / votesPolled).toFixed(4)) : 0;
    const s = getMockState();
    const existing = s.boothResults.find((r) => r.booth_id === boothId);
    const record = {
      booth_id: boothId,
      electors,
      votes_polled: votesPolled,
      valid_votes: validVotes,
      votes_itemised: votesItemised,
      votes_other_nota: votesOtherNota,
      votes_nota: votesNota,
      share_nota: shareNota,
    };

    mutateMockState((draft) => {
      const idx = draft.boothResults.findIndex((r) => r.booth_id === boothId);
      if (idx >= 0) {
        draft.boothResults[idx] = record;
      } else {
        draft.boothResults.unshift(record);
      }
    });

    recordAuditEntry({
      action: existing ? "BOOTH_RESULT_UPDATE" : "BOOTH_RESULT_CREATE",
      entity_type: "booth_result",
      entity_id: boothId,
      entity_label: `Booth Result #${boothId}`,
      previous_value: existing || null,
      updated_value: record,
      notes: "Saved booth ballot totals with SQL check constraint validation.",
    });

    return clone(record);
  });
}
