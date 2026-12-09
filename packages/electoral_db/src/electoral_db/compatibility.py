"""Query-only projections preserving existing analytics contracts on Better NF.

These CTEs are not database objects or alternate model definitions. Only trusted
application SQL passed through the shared helpers is projected; arbitrary AI SQL
continues to use the separate restricted read-only executor unchanged.
"""
from __future__ import annotations
import re


class BetterNFDataError(RuntimeError):
    """The schema is supported, but required verified vote data is unavailable."""


_PARTIES = {
    "bjp": "BJP", "rld": "RLD", "samajwadi": "SP", "bsp": "BSP",
    "inc": "INC", "aap": "AAP", "aimim": "AIMIM", "asp": "ASP", "ind": "IND",
}


def project_application_sql(statement: str) -> tuple[str, bool]:
    """Project known removed fields in fixed SELECTs, retaining positional binds."""
    if not re.match(r"\s*(SELECT|WITH)\b", statement, re.I):
        return statement, False
    ctes = []
    votes = bool(re.search(r"\bvotes_(?:" + "|".join(_PARTIES) + r")\b", statement, re.I))
    if votes:
        pattern = r"\b(FROM|JOIN)\s+(?:public\.)?booth_results\b"
        statement, count = re.subn(pattern, r"\1 _nf_results", statement, flags=re.I)
        if count:
            pivot = ",\n".join(
                f"SUM(bv.votes) FILTER (WHERE p.abbreviation = '{label}')::bigint AS votes_{key}"
                for key, label in _PARTIES.items()
            )
            select = ", ".join(f"pv.votes_{key}" for key in _PARTIES)
            ctes.append(f"""_nf_party_votes AS (
                SELECT bv.booth_id, {pivot}
                FROM public.booth_votes bv
                JOIN public.election_candidates ec ON ec.election_candidate_id = bv.election_candidate_id
                LEFT JOIN public.parties p ON p.party_id = ec.party_id
                GROUP BY bv.booth_id
            ), _nf_results AS (
                SELECT br.*, {select}
                FROM public.booth_results br
                LEFT JOIN _nf_party_votes pv USING (booth_id)
            )""")
        else:
            votes = False
    statement, districts = re.subn(
        r"\b(FROM|JOIN)\s+(?:public\.)?districts\b", r"\1 _nf_districts", statement, flags=re.I
    )
    if districts:
        ctes.append("""_nf_districts AS (
            SELECT d.*, s.state_name FROM public.districts d
            LEFT JOIN public.states s ON s.state_code = d.state_code
        )""")
    statement, boundaries = re.subn(
        r"\b(FROM|JOIN)\s+(?:public\.)?village_boundaries\b", r"\1 _nf_boundaries", statement, flags=re.I
    )
    if boundaries:
        ctes.append("""_nf_boundaries AS (
            SELECT vb.*, vb.v_lgd AS vil_lgd, a.district_code
            FROM public.village_boundaries vb LEFT JOIN public.ac a ON a.ac_no = vb.ac_no
        )""")
    if not ctes:
        return statement, False
    prefix = "WITH " + ", ".join(ctes)
    if re.match(r"\s*WITH\s+RECURSIVE\b", statement, re.I):
        raise BetterNFDataError("Recursive legacy projections require an explicitly reviewed query.")
    if re.match(r"\s*WITH\b", statement, re.I):
        return prefix + ", " + re.sub(r"^\s*WITH\s+", "", statement, count=1, flags=re.I), votes
    return prefix + " " + statement, votes


async def require_verified_party_votes(connection) -> None:
    """Fail clearly rather than presenting unmapped candidate votes as zeros.

    This conservative completeness gate covers the loaded dataset. It can be
    narrowed to request scopes later once migration provenance is complete.
    """
    result = await connection.exec_driver_sql("""
        SELECT EXISTS (
            SELECT 1 FROM public.booth_results br
            JOIN public.election_booths eb USING (booth_id)
            WHERE COALESCE(br.valid_votes, br.votes_polled, 0) > 0
              AND (
                NOT EXISTS (SELECT 1 FROM public.election_candidates ec
                            WHERE ec.election_id=eb.election_id AND ec.ac_no=eb.ac_no)
                OR EXISTS (
                    SELECT 1 FROM public.election_candidates ec
                    WHERE ec.election_id=eb.election_id AND ec.ac_no=eb.ac_no
                      AND NOT EXISTS (SELECT 1 FROM public.booth_votes bv
                                      WHERE bv.booth_id=br.booth_id
                                        AND bv.election_candidate_id=ec.election_candidate_id)
                )
              )
        ) OR EXISTS (
            SELECT 1 FROM public.booth_votes bv
            JOIN public.election_candidates ec USING (election_candidate_id)
            LEFT JOIN public.parties p ON p.party_id = ec.party_id
            WHERE p.abbreviation IS NULL OR p.abbreviation NOT IN
                ('BJP','RLD','SP','BSP','INC','AAP','AIMIM','ASP','IND')
        ) AS missing_verified_mapping
    """)
    if result.scalar():
        raise BetterNFDataError(
            "Better NF party analytics require complete verified candidate votes and supported "
            "party abbreviations. Historical party aggregates were not converted into candidate votes."
        )
