"""Read-only proposal analytics for an AC (Root Admin investigations)."""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text

from .common import one, rows
from .proposal_identity import (
    ACTIVE_STATUSES,
    correction_identity,
    entity_tuple,
    proposed_after_value,
)


_READABLE_ENCODING = frozenset(
    {"readable_english", "unicode_devanagari", "readable_latin", "readable", "unknown"}
)

# JSONB-safe; avoids ::boolean cast failures on malformed evidence.
NEEDS_REVIEW_EXCLUSION = "(evidence->'needs_review' IS DISTINCT FROM 'true'::jsonb)"


def append_proposal_job_scope(
    clauses: list[str],
    params: dict[str, Any],
    job_id: UUID | str | None,
) -> None:
    """Match rows for a scan job, including drafts reused on that run (seen_on_job_ids)."""
    if job_id is None:
        return
    jid = str(job_id)
    clauses.append(
        """(
            job_id = CAST(:jid AS uuid)
            OR (
                jsonb_typeof(COALESCE(evidence->'seen_on_job_ids', 'null'::jsonb)) = 'array'
                AND evidence->'seen_on_job_ids' @> CAST(:jid_json AS jsonb)
            )
        )"""
    )
    params["jid"] = jid
    params["jid_json"] = json.dumps([jid])

_SCHEMA_HAS_CORRECTION_IDENTITY: bool | None = None


async def proposals_has_correction_identity(session) -> bool:
    """True when legacy_20261215_06 is applied (cached per process)."""
    global _SCHEMA_HAS_CORRECTION_IDENTITY
    if _SCHEMA_HAS_CORRECTION_IDENTITY is not None:
        return _SCHEMA_HAS_CORRECTION_IDENTITY
    ok = await session.scalar(
        text(
            """
            SELECT EXISTS (
              SELECT 1 FROM information_schema.columns
              WHERE table_schema = 'public'
                AND table_name = 'polling_identity_proposals'
                AND column_name = 'correction_identity'
            )
            """
        )
    )
    _SCHEMA_HAS_CORRECTION_IDENTITY = bool(ok)
    return _SCHEMA_HAS_CORRECTION_IDENTITY


def encoding_filter_clause(encoding_filter: str | None) -> tuple[str, dict[str, Any]]:
    """Optional UI encoding scope (matches PollingIdentityPage filters)."""
    if not encoding_filter or encoding_filter == "all":
        return "", {}
    if encoding_filter == "encoded":
        return (
            " AND COALESCE(evidence->'script_repair'->>'encoding_type', 'unknown') "
            "NOT IN ('readable_english', 'unicode_devanagari', 'readable_latin')",
            {},
        )
    return (
        " AND COALESCE(evidence->'script_repair'->>'encoding_type', 'unknown') = :enc",
        {"enc": encoding_filter},
    )


def _encoding_type(evidence: dict | None) -> str | None:
    if not evidence:
        return None
    sr = evidence.get("script_repair") if isinstance(evidence, dict) else None
    if isinstance(sr, dict):
        return sr.get("encoding_type")
    return None


async def latest_completed_job_id(session, ac_no: int) -> str | None:
    row = await one(
        session,
        """
        SELECT job_id::text
        FROM public.polling_identity_jobs
        WHERE ac_no = :ac AND scope_type = 'ac' AND status = 'completed'
          AND COALESCE(payload->>'op', '') NOT IN ('apply_ac', 'retry_ai')
        ORDER BY finished_at DESC NULLS LAST, created_at DESC
        LIMIT 1
        """,
        ac=ac_no,
    )
    return row["job_id"] if row else None


async def analyze_ac_proposals(session, *, ac_no: int) -> dict[str, Any]:
    """Breakdown for investigation UI and ops reports."""
    total = int(
        await session.scalar(
            text("SELECT count(*) FROM public.polling_identity_proposals WHERE ac_no = :ac"),
            {"ac": ac_no},
        )
        or 0
    )
    by_status = [
        dict(r)
        for r in await rows(
            session,
            """
            SELECT status, count(*)::int AS count
            FROM public.polling_identity_proposals WHERE ac_no = :ac
            GROUP BY status ORDER BY count DESC
            """,
            ac=ac_no,
        )
    ]
    by_kind = [
        dict(r)
        for r in await rows(
            session,
            """
            SELECT kind, count(*)::int AS count
            FROM public.polling_identity_proposals WHERE ac_no = :ac
            GROUP BY kind ORDER BY count DESC
            """,
            ac=ac_no,
        )
    ]
    by_job = [
        dict(r)
        for r in await rows(
            session,
            """
            SELECT j.job_id::text AS job_id, j.status AS job_status, j.finished_at,
                   p.status AS proposal_status, count(*)::int AS count
            FROM public.polling_identity_proposals p
            JOIN public.polling_identity_jobs j ON j.job_id = p.job_id
            WHERE p.ac_no = :ac
            GROUP BY 1, 2, 3, 4
            ORDER BY count DESC
            LIMIT 30
            """,
            ac=ac_no,
        )
    ]
    if total:
        ut_row = (
            await rows(
                session,
                """
                SELECT
                  count(DISTINCT ps_id) FILTER (WHERE ps_id IS NOT NULL)::int AS polling_stations,
                  count(DISTINCT booth_id) FILTER (WHERE booth_id IS NOT NULL)::int AS booths,
                  count(DISTINCT village_id) FILTER (WHERE village_id IS NOT NULL)::int AS villages
                FROM public.polling_identity_proposals WHERE ac_no = :ac
                """,
                ac=ac_no,
            )
        )[0]
        unique_targets = dict(ut_row)
    else:
        unique_targets = {"polling_stations": 0, "booths": 0, "villages": 0}
  # encoding breakdown from evidence JSON
    encoding_rows = await rows(
        session,
        """
        SELECT COALESCE(evidence->'script_repair'->>'encoding_type', 'unknown') AS encoding_type,
               count(*)::int AS count
        FROM public.polling_identity_proposals WHERE ac_no = :ac
        GROUP BY 1 ORDER BY count DESC
        """,
        ac=ac_no,
    )
    exact_dup_active = int(
        await session.scalar(
            text(
                """
                SELECT COALESCE(sum(c - 1), 0)::int FROM (
                  SELECT count(*)::int AS c
                  FROM public.polling_identity_proposals
                  WHERE ac_no = :ac AND status IN ('draft', 'approved')
                  GROUP BY kind, ps_id, booth_id, village_id, preview
                  HAVING count(*) > 1
                ) d
                """
            ),
            {"ac": ac_no},
        )
        or 0
    )
    eligible_dedup = await count_scope_eligible(
        session, ac_no=ac_no, job_id=None, kind=None, status="draft"
    )
    latest_job = await latest_completed_job_id(session, ac_no)
    distinct_canonical = await _count_distinct_canonical(session, ac_no=ac_no, status="draft")
    conflicts = await _detect_field_conflicts(session, ac_no=ac_no)

    return {
        "ac_no": ac_no,
        "total_rows": total,
        "by_status": by_status,
        "by_kind": by_kind,
        "by_job": by_job,
        "unique_targets": unique_targets,
        "by_encoding": [dict(r) for r in encoding_rows],
        "exact_duplicate_active_rows": exact_dup_active,
        "distinct_canonical_draft_corrections": distinct_canonical,
        "eligible_apply_draft_count": eligible_dedup["eligible_count"],
        "latest_completed_scan_job_id": latest_job,
        "field_conflicts_among_active": conflicts,
        "interpretation": {
            "duplicate_excess": max(0, exact_dup_active),
            "legitimate_distinct_estimate": distinct_canonical,
        },
    }


async def _count_distinct_canonical(session, *, ac_no: int, status: str) -> int:
    found = await rows(
        session,
        """
        SELECT proposal_id, kind, ps_id, booth_id, village_id, preview
        FROM public.polling_identity_proposals
        WHERE ac_no = :ac AND status = :st
        """,
        ac=ac_no,
        st=status,
    )
    seen: set[str] = set()
    for row in found:
        ident = correction_identity(
            ac_no=ac_no,
            kind=row["kind"],
            ps_id=row["ps_id"],
            booth_id=row["booth_id"],
            village_id=row["village_id"],
            preview=dict(row["preview"] or {}),
        )
        seen.add(ident)
    return len(seen)


async def _detect_field_conflicts(session, *, ac_no: int) -> list[dict[str, Any]]:
    """Multiple active proposals on same entity+kind with different proposed after values."""
    found = await rows(
        session,
        """
        SELECT proposal_id::text, kind, ps_id, booth_id, village_id, preview, status
        FROM public.polling_identity_proposals
        WHERE ac_no = :ac AND status IN ('draft', 'approved')
        ORDER BY kind, ps_id NULLS LAST, booth_id NULLS LAST
        """,
        ac=ac_no,
    )
    buckets: dict[tuple, list[dict]] = {}
    for row in found:
        key = (
            row["kind"],
            *entity_tuple(
                row["kind"],
                ps_id=row["ps_id"],
                booth_id=row["booth_id"],
                village_id=row["village_id"],
            ),
        )
        buckets.setdefault(key, []).append(dict(row))
    conflicts: list[dict[str, Any]] = []
    for key, items in buckets.items():
        afters = {proposed_after_value(i["kind"], i.get("preview") or {}) for i in items}
        if len(afters) <= 1:
            continue
        conflicts.append(
            {
                "kind": key[0],
                "entity": {"ps_id": key[2], "booth_id": key[3], "village_id": key[4]},
                "proposal_ids": [i["proposal_id"] for i in items],
                "proposed_after_values": sorted(afters),
            }
        )
    return conflicts


async def count_scope_eligible(
    session,
    *,
    ac_no: int,
    job_id: UUID | str | None,
    kind: str | None,
    status: str = "draft",
    encoding_filter: str | None = None,
) -> dict[str, int]:
    """Counts for filtered bulk operations (eligible = pending status, in scope)."""
    clauses = [
        "ac_no = :ac",
        "status = :st",
        NEEDS_REVIEW_EXCLUSION,
    ]
    params: dict[str, Any] = {"ac": ac_no, "st": status}
    append_proposal_job_scope(clauses, params, job_id)
    if kind:
        clauses.append("kind = :kind")
        params["kind"] = kind
    enc_sql, enc_params = encoding_filter_clause(encoding_filter)
    params.update(enc_params)
    if status == "draft":
        clauses.extend(
            [
                "kind NOT IN ('investigate_village_conflict', 'unresolved_encoding', 'merge_duplicate_station')",
                "(confidence IS NULL OR confidence >= 0.75)",
                "(kind <> 'link_station_locality' OR confidence IS NULL OR confidence >= 0.85)",
                "(preview->'conflict' IS DISTINCT FROM 'true'::jsonb)",
                "(preview->'requires_investigation' IS DISTINCT FROM 'true'::jsonb)",
            ]
        )
    where = " AND ".join(clauses) + enc_sql
    has_identity = await proposals_has_correction_identity(session)
    distinct_key = (
        "COALESCE(correction_identity, proposal_id::text)"
        if has_identity
        else "proposal_id::text"
    )
    eligible = int(
        await session.scalar(
            text(
                f"SELECT count(DISTINCT {distinct_key}) "
                f"FROM public.polling_identity_proposals WHERE {where}"
            ),
            params,
        )
        or 0
    )
    row_total = int(
        await session.scalar(
            text(f"SELECT count(*) FROM public.polling_identity_proposals WHERE {where}"),
            params,
        )
        or 0
    )
    unique_ps = int(
        await session.scalar(
            text(
                f"SELECT count(DISTINCT ps_id) FROM public.polling_identity_proposals "
                f"WHERE {where} AND ps_id IS NOT NULL"
            ),
            params,
        )
        or 0
    )
    unique_booth = int(
        await session.scalar(
            text(
                f"SELECT count(DISTINCT booth_id) FROM public.polling_identity_proposals "
                f"WHERE {where} AND booth_id IS NOT NULL"
            ),
            params,
        )
        or 0
    )
    unique_vil = int(
        await session.scalar(
            text(
                f"SELECT count(DISTINCT village_id) FROM public.polling_identity_proposals "
                f"WHERE {where} AND village_id IS NOT NULL"
            ),
            params,
        )
        or 0
    )
    blocked_cross_review = 0
    if status in ("draft", "approved") and kind in (None, "normalize_station_name"):
        from .duplicate_validation import load_v2_proposal_review

        in_scope_sn = await rows(
            session,
            f"""
            SELECT proposal_id, evidence
            FROM public.polling_identity_proposals
            WHERE {where} AND kind = 'normalize_station_name'
            """,
            **params,
        )
        has_v2_sn = any(
            isinstance((r.get("evidence") or {}).get("validation"), dict)
            and (r.get("evidence") or {}).get("validation", {}).get("contract") == "v2"
            for r in in_scope_sn
        )
        if has_v2_sn:
            review_map = await load_v2_proposal_review(session, ac_no=ac_no)
            blocked_cross_review = sum(
                1 for r in in_scope_sn if str(r["proposal_id"]) in review_map
            )
            eligible = max(0, eligible - blocked_cross_review)

    return {
        "eligible_count": eligible,
        "blocked_by_cross_proposal_review": blocked_cross_review,
        "row_count": row_total,
        "unique_polling_stations": unique_ps,
        "unique_booths": unique_booth,
        "unique_villages": unique_vil,
    }