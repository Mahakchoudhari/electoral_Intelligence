"""Query-only projections preserving existing analytics contracts on Better NF.

These CTEs are not database objects or alternate model definitions. Only trusted
application SQL passed through the shared helpers is projected; arbitrary AI SQL
continues to use the separate restricted read-only executor unchanged.

Party votes may come from either:
- Better NF ``booth_votes`` + ``election_candidates`` + ``parties`` (preferred when loaded), or
- Legacy wide ``booth_results.votes_*`` columns (NEW_NEON production archive).

Never fabricate candidate rows or invent zeros as verified winners.
"""
from __future__ import annotations
import re


class CompatibilityDataError(RuntimeError):
    """The schema is supported, but required verified vote data is unavailable."""


_PARTIES = {
    "bjp": "BJP", "rld": "RLD", "samajwadi": "SP", "bsp": "BSP",
    "inc": "INC", "aap": "AAP", "aimim": "AIMIM", "asp": "ASP", "ind": "IND",
}

_PARTY_VOTES_RE = re.compile(
    r"\bvotes_(?:" + "|".join(_PARTIES) + r")\b", re.I
)


def statement_references_legacy_party_votes(statement: str) -> bool:
    return bool(_PARTY_VOTES_RE.search(statement))


def project_application_sql(
    statement: str,
    *,
    party_mode: str = "nf",
    schema_mode: str = "nf",
) -> tuple[str, bool]:
    """Project known removed fields in fixed SELECTs, retaining positional binds.

    party_mode:
      - ``nf``: rewrite ``votes_*`` via booth_votes pivot (Better NF).
      - ``legacy``: leave native ``booth_results.votes_*`` columns untouched.
      - ``none``: caller should raise before executing party-vote SQL.
    """
    if not re.match(r"\s*(SELECT|WITH)\b", statement, re.I):
        return statement, False
    if schema_mode == "legacy":
        return statement, statement_references_legacy_party_votes(statement)
    ctes = []
    votes = statement_references_legacy_party_votes(statement)
    if votes and party_mode == "nf":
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
    elif votes and party_mode == "legacy":
        # Native wide columns are authoritative on NEW_NEON until booth_votes is loaded.
        pass
    elif votes and party_mode == "none":
        pass
    else:
        votes = False
    statement, districts = re.subn(
        r"\b(FROM|JOIN)\s+(?:public\.)?districts\b", r"\1 _nf_districts", statement, flags=re.I
    )
    if districts:
        # Prefer states.state_name; fall back to legacy districts.state_name when present.
        # Avoid ``d.*, s.state_name`` — that duplicates state_name on NEW_NEON (ambiguous).
        # to_jsonb(d)->>'state_name' is NULL when the legacy column is absent (Better NF).
        ctes.append("""_nf_districts AS (
            SELECT
                d.district_code,
                d.district_lgd,
                d.name,
                d.state_code,
                d.gis_boundary,
                d.source_properties,
                COALESCE(
                    NULLIF(TRIM(s.state_name), ''),
                    NULLIF(TRIM(to_jsonb(d)->>'state_name'), '')
                ) AS state_name
            FROM public.districts d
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
        return statement, votes
    prefix = "WITH " + ", ".join(ctes)
    if re.match(r"\s*WITH\s+RECURSIVE\b", statement, re.I):
        raise CompatibilityDataError("Recursive legacy projections require an explicitly reviewed query.")
    if re.match(r"\s*WITH\b", statement, re.I):
        return prefix + ", " + re.sub(r"^\s*WITH\s+", "", statement, count=1, flags=re.I), votes
    return prefix + " " + statement, votes


# Schema/vote source shape is fixed for a running process; cache to avoid
# information_schema and existence probes on every analytics statement.
_PARTY_VOTE_MODE_CACHE: str | None = None
_SCHEMA_MODE_CACHE: str | None = None


def clear_compatibility_caches() -> None:
    """Reset process-local detection caches (tests / rare schema switches)."""
    global _PARTY_VOTE_MODE_CACHE, _SCHEMA_MODE_CACHE
    _PARTY_VOTE_MODE_CACHE = None
    _SCHEMA_MODE_CACHE = None


async def detect_party_vote_mode(connection) -> str:
    """Return ``nf``, ``legacy``, or ``none`` based on loaded vote material."""
    global _PARTY_VOTE_MODE_CACHE
    if _PARTY_VOTE_MODE_CACHE is not None:
        return _PARTY_VOTE_MODE_CACHE
    # Catalog existence must be checked before referencing optional relations.
    catalog = await connection.exec_driver_sql("""
        SELECT to_regclass('public.booth_votes') IS NOT NULL AS has_nf,
        EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema='public' AND table_name='booth_results'
                  AND column_name='votes_bjp') AS has_legacy_col
    """)
    row = catalog.mappings().one()
    mode = 'none'
    if row['has_legacy_col']:
        present = await connection.exec_driver_sql("""SELECT EXISTS (
            SELECT 1 FROM public.booth_results
            WHERE votes_bjp IS NOT NULL OR votes_rld IS NOT NULL
               OR votes_samajwadi IS NOT NULL OR votes_bsp IS NOT NULL
            LIMIT 1)""")
        if present.scalar():
            mode = 'legacy'
    if mode == 'none' and row['has_nf']:
        present = await connection.exec_driver_sql('SELECT EXISTS (SELECT 1 FROM public.booth_votes LIMIT 1)')
        if present.scalar():
            mode = 'nf'
    _PARTY_VOTE_MODE_CACHE = mode
    return mode


async def detect_schema_mode(connection) -> str:
    global _SCHEMA_MODE_CACHE
    if _SCHEMA_MODE_CACHE is not None:
        return _SCHEMA_MODE_CACHE
    result = await connection.exec_driver_sql("""SELECT EXISTS (
        SELECT 1 FROM information_schema.columns WHERE table_schema='public'
        AND table_name='districts' AND column_name='state_name')""")
    mode = 'legacy' if result.scalar() else 'nf'
    _SCHEMA_MODE_CACHE = mode
    return mode


async def require_verified_party_votes(connection) -> None:
    """Fail clearly rather than presenting unmapped candidate votes as zeros.

    This conservative completeness gate covers the Better NF dataset. Legacy
    wide ``votes_*`` archives are handled separately via ``detect_party_vote_mode``.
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
        raise CompatibilityDataError(
            "Better NF party analytics require complete verified candidate votes and supported "
            "party abbreviations. Historical party aggregates were not converted into candidate votes."
        )
