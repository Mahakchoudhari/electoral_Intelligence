/** Party management client — live Root Admin APIs. */

import { geographySearchParams, rootAdminRequest } from "./http.js";

export async function listParties(params = {}) {
  const query = geographySearchParams(params);
  return rootAdminRequest(`/api/root-admin/parties?${query}`);
}

export async function getParty(partyId) {
  return rootAdminRequest(`/api/root-admin/parties/${encodeURIComponent(partyId)}`);
}

export async function saveParty(payload, isEdit = false) {
  const name = String(payload.name || "").trim();
  const abbrRaw = payload.abbreviation;
  const abbreviation =
    abbrRaw === undefined || abbrRaw === null ? undefined : String(abbrRaw).trim().toUpperCase();

  if (!name) throw new Error("Party name is required.");

  if (isEdit) {
    const partyId = Number(payload.party_id);
    if (!partyId) throw new Error("party_id is required for edit.");
    const body = { name };
    if (payload.clear_abbreviation === true || abbreviation === "") {
      body.clear_abbreviation = true;
    } else if (abbreviation !== undefined) {
      body.abbreviation = abbreviation || null;
    }
    if (Object.prototype.hasOwnProperty.call(payload, "is_active")) {
      body.is_active = Boolean(payload.is_active);
    }
    return rootAdminRequest(`/api/root-admin/parties/${encodeURIComponent(partyId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  }

  return rootAdminRequest("/api/root-admin/parties", {
    method: "POST",
    body: JSON.stringify({
      name,
      abbreviation: abbreviation || null,
      is_active: payload.is_active !== false,
    }),
  });
}
