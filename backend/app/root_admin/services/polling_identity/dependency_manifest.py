"""Lightweight manifests for change-aware polling identity scans."""
from __future__ import annotations

import hashlib
import json

from .common import one

# Bump when decoder/parser/script_repair behaviour changes.
IDENTITY_DECODER_VERSION = "script_repair_v2_eci_latin_20261215"
IDENTITY_PARSER_VERSION = "parser_v1"


async def compute_ac_dependency_manifest(session, ac_no: int) -> dict:
    row = await one(
        session,
        """
        SELECT
          :decoder AS decoder_version,
          :parser AS parser_version,
          (SELECT count(*)::bigint FROM public.polling_stations WHERE ac_no = :ac) AS station_count,
          (SELECT md5(string_agg(ps_id::text || ':' || md5(COALESCE(name, '')), ',' ORDER BY ps_id))
           FROM public.polling_stations WHERE ac_no = :ac) AS station_name_digest,
          (SELECT count(*)::bigint FROM public.election_booths WHERE ac_no = :ac) AS booth_count,
          (SELECT md5(string_agg(booth_id::text || ':' || md5(COALESCE(booth_name, '')), ',' ORDER BY booth_id))
           FROM public.election_booths WHERE ac_no = :ac) AS booth_name_digest,
          (SELECT count(*)::bigint FROM public.villages WHERE ac_no = :ac) AS village_count
        """,
        ac=ac_no,
        decoder=IDENTITY_DECODER_VERSION,
        parser=IDENTITY_PARSER_VERSION,
    )
    if not row:
        raise ValueError(f"AC {ac_no} missing")
    manifest = dict(row)
    manifest["manifest_version"] = 1
    manifest["ac_no"] = ac_no
    manifest["digest"] = hashlib.sha256(json.dumps(manifest, sort_keys=True, default=str).encode()).hexdigest()
    return manifest


async def find_reusable_completed_job(session, ac_no: int, manifest: dict):
    digest = manifest.get("digest")
    if not digest:
        return None
    return await one(
        session,
        """
        SELECT job_id, finished_at
        FROM public.polling_identity_jobs
        WHERE ac_no = :ac AND scope_type = 'ac' AND status = 'completed'
          AND payload->'dependency_manifest'->>'digest' = :digest
        ORDER BY finished_at DESC NULLS LAST
        LIMIT 1
        """,
        ac=ac_no,
        digest=digest,
    )