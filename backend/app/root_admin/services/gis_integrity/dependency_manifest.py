"""Lightweight AC dependency manifest for change-aware GIS integrity runs."""
from __future__ import annotations

import hashlib
import json

from .common import one
from .detection_config import DETECTION_CONFIG

GIS_RULES_VERSION = hashlib.sha256(
    json.dumps(DETECTION_CONFIG, sort_keys=True, default=str).encode()
).hexdigest()[:16]


async def compute_ac_dependency_manifest(session, ac_no: int) -> dict:
    """
    Aggregate versions and row digests — no full geometry hydration.
    District neighbours in same district included for cross-AC boundary drift.
    """
    row = await one(
        session,
        """
        WITH ac_row AS (
          SELECT a.ac_no, a.district_code,
                 encode(sha256(convert_to(row_to_json(a)::text, 'UTF8')), 'hex') AS ac_row_fp,
                 (SELECT COALESCE(MAX(v.version_no), 0)
                  FROM public.ac_boundary_versions v WHERE v.ac_no = a.ac_no) AS ac_boundary_version
          FROM public.ac a WHERE a.ac_no = :ac
        ),
        dist AS (
          SELECT encode(sha256(convert_to(row_to_json(d)::text, 'UTF8')), 'hex') AS district_row_fp
          FROM ac_row ar JOIN public.districts d ON d.district_code = ar.district_code
        ),
        vb AS (
          SELECT count(*)::bigint AS boundary_count,
                 md5(string_agg(
                   b.objectid::text || ':' ||
                   COALESCE((SELECT max(v.version_no) FROM public.village_boundary_versions v
                             WHERE v.objectid = b.objectid), 0)::text,
                   ',' ORDER BY b.objectid
                 )) AS boundary_versions_digest
          FROM public.village_boundaries b WHERE b.ac_no = :ac
        ),
        booths AS (
          SELECT count(*)::bigint AS booth_count,
                 md5(string_agg(eb.booth_id::text || ':' || COALESCE(eb.village_id::text, ''), ',' ORDER BY eb.booth_id)) AS booth_assoc_digest
          FROM public.election_booths eb WHERE eb.ac_no = :ac
        ),
        district_ac_versions AS (
          SELECT md5(string_agg(
            a2.ac_no::text || ':' ||
            COALESCE((SELECT max(v.version_no) FROM public.ac_boundary_versions v WHERE v.ac_no = a2.ac_no), 0)::text,
            ',' ORDER BY a2.ac_no
          )) AS district_ac_boundary_digest
          FROM public.ac a2
          WHERE a2.district_code = (SELECT district_code FROM ac_row)
        )
        SELECT ar.ac_no, ar.district_code, ar.ac_row_fp, ar.ac_boundary_version,
               d.district_row_fp, vb.boundary_count, vb.boundary_versions_digest,
               booths.booth_count, booths.booth_assoc_digest,
               dav.district_ac_boundary_digest,
               :rules AS gis_rules_version
        FROM ac_row ar
        CROSS JOIN dist d CROSS JOIN vb CROSS JOIN booths CROSS JOIN district_ac_versions dav
        """,
        ac=ac_no,
        rules=GIS_RULES_VERSION,
    )
    if not row:
        raise ValueError(f"AC {ac_no} not found")
    manifest = dict(row)
    manifest["manifest_version"] = 1
    manifest["digest"] = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, default=str).encode()
    ).hexdigest()
    return manifest


async def clone_issues_to_audit(session, *, source_audit_id, target_audit_id) -> int:
    """Copy issues from a prior audit (new issue_id, same findings)."""
    from uuid import uuid4

    from electoral_db.models import GIS_INTEGRITY_ISSUES_TABLE as I
    from sqlalchemy import insert, text as sa_text

    from .common import rows

    src = await rows(
        session,
        "SELECT * FROM public.gis_integrity_issues WHERE audit_id = :id",
        id=source_audit_id,
    )
    if not src:
        return 0
    await session.execute(sa_text("DELETE FROM public.gis_integrity_issues WHERE audit_id = :id"), {"id": target_audit_id})
    batch = []
    for row in src:
        data = {k: v for k, v in row.items() if k not in ("issue_id", "audit_id")}
        data["issue_id"] = uuid4()
        data["audit_id"] = target_audit_id
        batch.append(data)
    for offset in range(0, len(batch), 100):
        chunk = batch[offset : offset + 100]
        if chunk:
            await session.execute(insert(I), chunk)
    return len(batch)


async def find_reusable_completed_audit(session, ac_no: int, manifest: dict) -> dict | None:
    """Last completed job with identical dependency digest (same AC)."""
    digest = manifest.get("digest")
    if not digest:
        return None
    return await one(
        session,
        """
        SELECT j.job_id, j.audit_id, j.finished_at
        FROM public.gis_jobs j
        WHERE j.ac_no = :ac AND j.scope_type = 'ac' AND j.status = 'completed'
          AND j.payload->'dependency_manifest'->>'digest' = :digest
        ORDER BY j.finished_at DESC NULLS LAST
        LIMIT 1
        """,
        ac=ac_no,
        digest=digest,
    )