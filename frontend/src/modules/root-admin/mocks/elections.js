/**
 * Synthetic elections, parties, candidates, and booth results dataset aligned to
 * `elections`, `parties`, `candidates`, `election_candidates`, `booth_results`, and `booth_votes`.
 * Uses fictionalized sample candidate names and synthetic counts.
 */

export const INITIAL_ELECTIONS = [
  {
    election_id: 1,
    election_year: 2017,
    election_type: "VIDHAN_SABHA",
    election_name: "State Legislative Assembly Election 2017 (Demo)",
  },
  {
    election_id: 2,
    election_year: 2022,
    election_type: "VIDHAN_SABHA",
    election_name: "State Legislative Assembly Election 2022 (Demo)",
  },
  {
    election_id: 3,
    election_year: 2024,
    election_type: "LOK_SABHA",
    election_name: "Parliamentary General Election 2024 (Demo)",
  },
];

export const INITIAL_PARTIES = [
  { party_id: 1, name: "Janata Pragati Dal (Demo)", abbreviation: "JPD" },
  { party_id: 2, name: "Rashtriya Samata Party (Demo)", abbreviation: "RSP" },
  { party_id: 3, name: "Kisan Lok Manch (Demo)", abbreviation: "KLM" },
  { party_id: 4, name: "Bahujan Ekta Morcha (Demo)", abbreviation: "BEM" },
  { party_id: 5, name: "Independent / Unaffiliated", abbreviation: "IND" },
];

export const INITIAL_CANDIDATES = [
  { candidate_id: 301, name: "Aaravendra Singh (Sample)" },
  { candidate_id: 302, name: "Meenakshi Verma (Sample)" },
  { candidate_id: 303, name: "Harpreet Chaudhary (Sample)" },
  { candidate_id: 304, name: "Devendra Kashyap (Sample)" },
  { candidate_id: 305, name: "Rukhsana Siddiqui (Sample)" },
  { candidate_id: 306, name: "Vikramjit Tomar (Sample)" },
];

export const INITIAL_ELECTION_CANDIDATES = [
  {
    election_candidate_id: 601,
    election_id: 2,
    ac_no: 50,
    candidate_id: 301,
    party_id: 3,
    source_candidate_label: "AARAVENDRA SINGH [KLM]",
    votes_received: 84520,
  },
  {
    election_candidate_id: 602,
    election_id: 2,
    ac_no: 50,
    candidate_id: 302,
    party_id: 1,
    source_candidate_label: "MEENAKSHI VERMA [JPD]",
    votes_received: 78110,
  },
  {
    election_candidate_id: 603,
    election_id: 2,
    ac_no: 50,
    candidate_id: 304,
    party_id: 4,
    source_candidate_label: "DEVENDRA KASHYAP [BEM]",
    votes_received: 21400,
  },
  {
    election_candidate_id: 604,
    election_id: 2,
    ac_no: 47,
    candidate_id: 302,
    party_id: 1,
    source_candidate_label: "MEENAKSHI VERMA [JPD]",
    votes_received: 96340,
  },
  {
    election_candidate_id: 605,
    election_id: 2,
    ac_no: 47,
    candidate_id: 305,
    party_id: 2,
    source_candidate_label: "RUKHSANA SIDDIQUI [RSP]",
    votes_received: 88910,
  },
  {
    election_candidate_id: 606,
    election_id: 2,
    ac_no: 52,
    candidate_id: 303,
    party_id: 3,
    source_candidate_label: "HARPREET CHAUDHARY [KLM]",
    votes_received: 67250,
  },
  {
    election_candidate_id: 607,
    election_id: 1,
    ac_no: 50,
    candidate_id: 306,
    party_id: 1,
    source_candidate_label: "VIKRAMJIT TOMAR [JPD]",
    votes_received: 71800,
  },
];

export const INITIAL_BOOTH_RESULTS = [
  {
    booth_id: 8001,
    electors: 1120,
    votes_polled: 784,
    valid_votes: 778,
    votes_itemised: 772,
    votes_other_nota: 6,
    votes_nota: 6,
    share_nota: 0.0077,
  },
  {
    booth_id: 8002,
    electors: 980,
    votes_polled: 690,
    valid_votes: 685,
    votes_itemised: 681,
    votes_other_nota: 4,
    votes_nota: 4,
    share_nota: 0.0058,
  },
  {
    booth_id: 8003,
    electors: 1050,
    votes_polled: 712,
    valid_votes: 705,
    votes_itemised: 699,
    votes_other_nota: 6,
    votes_nota: 6,
    share_nota: 0.0084,
  },
  {
    booth_id: 8004,
    electors: 1240,
    votes_polled: 830,
    valid_votes: 821,
    votes_itemised: 814,
    votes_other_nota: 7,
    votes_nota: 7,
    share_nota: 0.0084,
  },
  {
    booth_id: 8005,
    electors: 1360,
    votes_polled: 845,
    valid_votes: 836,
    votes_itemised: 825,
    votes_other_nota: 11,
    votes_nota: 11,
    share_nota: 0.013,
  },
  {
    booth_id: 8006,
    electors: 1190,
    votes_polled: 750,
    valid_votes: 742,
    votes_itemised: 734,
    votes_other_nota: 8,
    votes_nota: 8,
    share_nota: 0.0107,
  },
  {
    booth_id: 8009,
    electors: 1080,
    votes_polled: 704,
    valid_votes: 698,
    votes_itemised: 693,
    votes_other_nota: 5,
    votes_nota: 5,
    share_nota: 0.0071,
  },
];

export const INITIAL_BOOTH_VOTES = [
  { booth_id: 8001, election_candidate_id: 601, election_id: 2, ac_no: 50, votes: 412, vote_share: 0.5296 },
  { booth_id: 8001, election_candidate_id: 602, election_id: 2, ac_no: 50, votes: 298, vote_share: 0.383 },
  { booth_id: 8001, election_candidate_id: 603, election_id: 2, ac_no: 50, votes: 62, vote_share: 0.0797 },

  { booth_id: 8002, election_candidate_id: 601, election_id: 2, ac_no: 50, votes: 365, vote_share: 0.5328 },
  { booth_id: 8002, election_candidate_id: 602, election_id: 2, ac_no: 50, votes: 268, vote_share: 0.3912 },
  { booth_id: 8002, election_candidate_id: 603, election_id: 2, ac_no: 50, votes: 48, vote_share: 0.0701 },

  { booth_id: 8003, election_candidate_id: 601, election_id: 2, ac_no: 50, votes: 334, vote_share: 0.4738 },
  { booth_id: 8003, election_candidate_id: 602, election_id: 2, ac_no: 50, votes: 312, vote_share: 0.4426 },
  { booth_id: 8003, election_candidate_id: 603, election_id: 2, ac_no: 50, votes: 53, vote_share: 0.0752 },

  { booth_id: 8005, election_candidate_id: 604, election_id: 2, ac_no: 47, votes: 458, vote_share: 0.5478 },
  { booth_id: 8005, election_candidate_id: 605, election_id: 2, ac_no: 47, votes: 367, vote_share: 0.439 },
];
