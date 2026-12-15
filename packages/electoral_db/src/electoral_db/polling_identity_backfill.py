"""One-shot backfill + duplicate supersede for legacy_20261215_06 (sync DB connection)."""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from electoral_db.polling_identity_identity import correction_identity


def _row_identity(row: dict[str, Any]) -> str:
    preview = row.get("preview")
    if isinstance(preview, str):
        preview = json.loads(preview)
    preview = preview or {}
    return correction_identity(
        ac_no=int(row["ac_no"]),
        kind=row["kind"],
        ps_id=row.get("ps_id"),
        booth_id=row.get("booth_id"),
        village_id=row.get("village_id"),
        preview=preview,
    )


def _pick_keeper(ids: list[UUID]) -> UUID:
    """Prefer first id from SQL ordering: approved before draft, oldest created_at."""
    return ids[0]


def supersede_preview_duplicate_active(conn: Connection) -> int:
    """Collapse legacy duplicates that share the same entity + preview blob."""
    groups = conn.execute(
        text(
            """
            SELECT array_agg(proposal_id ORDER BY
              CASE status WHEN 'approved' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END,
              created_at ASC
            ) AS ids
            FROM public.polling_identity_proposals
            WHERE status IN ('draft', 'approved')
            GROUP BY ac_no, kind, ps_id, booth_id, village_id, preview
            HAVING count(*) > 1
            """
        )
    ).mappings()
    superseded = 0
    for group in groups:
        ids = [UUID(str(x)) for x in group["ids"]]
        keeper = _pick_keeper(ids)
        for loser in ids[1:]:
            conn.execute(
                text(
                    """
                    UPDATE public.polling_identity_proposals
                    SET status = 'superseded',
                        superseded_by = :keeper,
                        reason = left(
                          COALESCE(reason, '') || ' | Migration: duplicate preview on active row',
                          2000
                        )
                    WHERE proposal_id = :loser AND status IN ('draft', 'approved')
                    """
                ),
                {"keeper": keeper, "loser": loser},
            )
            superseded += 1
    return superseded


def backfill_correction_identities(conn: Connection) -> int:
    rows = conn.execute(
        text(
            """
            SELECT proposal_id, ac_no, kind, ps_id, booth_id, village_id, preview, status
            FROM public.polling_identity_proposals
            WHERE correction_identity IS NULL
            ORDER BY created_at ASC
            """
        )
    ).mappings()
    updated = 0
    for row in rows:
        ident = _row_identity(dict(row))
        pid = row["proposal_id"]
        if row["status"] in ("draft", "approved"):
            holder = conn.execute(
                text(
                    """
                    SELECT proposal_id FROM public.polling_identity_proposals
                    WHERE correction_identity = :ident
                      AND status IN ('draft', 'approved')
                      AND proposal_id <> :pid
                    LIMIT 1
                    """
                ),
                {"ident": ident, "pid": pid},
            ).scalar_one_or_none()
            if holder:
                conn.execute(
                    text(
                        """
                        UPDATE public.polling_identity_proposals
                        SET status = 'superseded',
                            superseded_by = :keeper,
                            reason = left(
                              COALESCE(reason, '') || ' | Migration: duplicate correction_identity',
                              2000
                            )
                        WHERE proposal_id = :pid AND status IN ('draft', 'approved')
                        """
                    ),
                    {"keeper": holder, "pid": pid},
                )
                continue
        conn.execute(
            text(
                "UPDATE public.polling_identity_proposals "
                "SET correction_identity = :ident WHERE proposal_id = :pid"
            ),
            {"ident": ident, "pid": pid},
        )
        updated += 1
    return updated


def supersede_verified_duplicate_active(conn: Connection) -> int:
    """Keep one active row per correction_identity; supersede verified duplicates."""
    dups = conn.execute(
        text(
            """
            SELECT correction_identity, array_agg(proposal_id ORDER BY
              CASE status WHEN 'approved' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END,
              created_at ASC
            ) AS ids
            FROM public.polling_identity_proposals
            WHERE correction_identity IS NOT NULL
              AND status IN ('draft', 'approved')
            GROUP BY correction_identity
            HAVING count(*) > 1
            """
        )
    ).mappings()
    superseded = 0
    for group in dups:
        ids = [UUID(str(x)) for x in group["ids"]]
        keeper = _pick_keeper(ids)
        for loser in ids[1:]:
            conn.execute(
                text(
                    """
                    UPDATE public.polling_identity_proposals
                    SET status = 'superseded',
                        superseded_by = :keeper,
                        reason = left(
                          COALESCE(reason, '') || ' | Migration: duplicate active correction_identity',
                          2000
                        )
                    WHERE proposal_id = :loser
                      AND status IN ('draft', 'approved')
                    """
                ),
                {"keeper": keeper, "loser": loser},
            )
            superseded += 1
    return superseded


def run_legacy_dedup_upgrade(conn: Connection) -> dict[str, int]:
    preview_dupes = supersede_preview_duplicate_active(conn)
    backfilled = backfill_correction_identities(conn)
    dupes = supersede_verified_duplicate_active(conn)
    return {
        "superseded_preview_duplicate_active": preview_dupes,
        "backfilled_identities": backfilled,
        "superseded_duplicate_active": dupes,
    }