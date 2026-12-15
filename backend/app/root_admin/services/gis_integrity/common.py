from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

PLACEHOLDER = re.compile(r"^Locality\s+\d+$", re.I)
ROW_HASH = "encode(sha256(convert_to(row_to_json(b)::text,'UTF8')),'hex')"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def serialize(row):
    if row is None:
        return None
    return {k: (str(v) if isinstance(v, UUID) else v.isoformat() if isinstance(v, datetime) else v)
            for k, v in dict(row).items()}


def actor_id(actor):
    return int(actor["root_admin_id"])


async def rows(session, sql, **params):
    return list((await session.execute(text(sql), params)).mappings().all())


async def one(session, sql, **params):
    return (await session.execute(text(sql), params)).mappings().first()


async def ensure_schema(session):
    ok = await session.scalar(
        text(
            "SELECT to_regclass('public.gis_integrity_audits') IS NOT NULL "
            "AND to_regclass('public.ac_boundary_versions') IS NOT NULL"
        )
    )
    if not ok:
        raise HTTPException(
            503,
            "GIS Integrity requires the reviewed Alembic migrations legacy_20261214_07 and legacy_20261214_08. No automatic migration is performed.",
        )


async def ensure_orchestration_schema(session):
    ok = await session.scalar(
        text(
            "SELECT to_regclass('public.gis_jobs') IS NOT NULL "
            "AND to_regclass('public.gis_evidence') IS NOT NULL "
            "AND to_regclass('public.gis_ai_runs') IS NOT NULL "
            "AND to_regclass('public.gis_verified_exceptions') IS NOT NULL "
            "AND to_regclass('public.gis_repair_history') IS NOT NULL"
        )
    )
    if not ok:
        raise HTTPException(
            503,
            "GIS Worker & AI Orchestration requires the reviewed Alembic migration legacy_20261214_10. No automatic migration is performed.",
        )
    p2 = await session.scalar(
        text(
            "SELECT to_regclass('public.gis_anomaly_clusters') IS NOT NULL "
            "AND to_regclass('public.gis_investigations') IS NOT NULL "
            "AND EXISTS ("
            "  SELECT 1 FROM information_schema.columns "
            "  WHERE table_schema='public' AND table_name='village_boundary_versions' "
            "    AND column_name='geometry_fingerprint'"
            ")"
        )
    )
    if not p2:
        raise HTTPException(
            503,
            "GIS Integrity P2–P7 requires the reviewed Alembic migration legacy_20261214_12. No automatic migration is performed.",
        )


async def scoped_audit(session, audit_id, ac_no=None):
    row = await one(session, "SELECT * FROM public.gis_integrity_audits WHERE audit_id=:id", id=audit_id)
    if not row:
        raise HTTPException(404, "Audit not found")
    if ac_no is not None and int(row["ac_no"]) != int(ac_no):
        raise HTTPException(409, "Selected AC does not match the audit")
    return row


async def scoped_plan(session, plan_id, ac_no=None, lock=False):
    row = await one(session, "SELECT * FROM public.gis_integrity_plans WHERE plan_id=:id" +
                    (" FOR UPDATE NOWAIT" if lock else ""), id=plan_id)
    if not row:
        raise HTTPException(404, "Correction plan not found")
    if ac_no is not None and int(row["ac_no"]) != int(ac_no):
        raise HTTPException(409, "Selected AC does not match the correction plan")
    return row


async def boundary(session, objectid):
    return (await boundary_batch(session,[objectid])).get(objectid)


async def boundary_batch(session, objectids):
    if not objectids:
        return {}
    data = await rows(session, f"""
        SELECT b.objectid,b.ac_no,b.district_code,b.name,b.village_id,b.vil_lgd,b.source_properties,
          {ROW_HASH} AS fingerprint,
          to_jsonb(b) || jsonb_build_object('gis_object',encode(ST_AsEWKB(b.gis_object),'hex')) AS original,
          ST_IsValid(b.gis_object) AS valid,ST_IsEmpty(b.gis_object) AS empty,
          ST_SRID(b.gis_object) AS srid,
          (SELECT COALESCE(MAX(version_no),0) FROM public.village_boundary_versions v WHERE v.objectid=b.objectid) AS version
        FROM public.village_boundaries b WHERE b.objectid=ANY(:ids)
    """, ids=list(set(objectids)))
    return {r["objectid"]:r for r in data}


async def ac_snapshot(session, ac_no):
    row = await one(session, """
        SELECT a.ac_no, a.name, a.district_code, a.geojson_name, a.geojson_properties,
          encode(sha256(convert_to(row_to_json(a)::text,'UTF8')),'hex') AS fingerprint,
          to_jsonb(a) || jsonb_build_object(
            'gis_boundary', encode(ST_AsEWKB(a.gis_boundary),'hex'),
            'location', CASE WHEN a.location IS NOT NULL THEN encode(ST_AsEWKB(a.location),'hex') ELSE NULL END
          ) AS original,
          ST_AsGeoJSON(a.gis_boundary) AS geojson,
          ST_IsValid(a.gis_boundary) AS valid,
          ST_IsEmpty(a.gis_boundary) AS empty,
          ST_SRID(a.gis_boundary) AS srid,
          ST_Area(a.gis_boundary::geography) / 1e6 AS area_km2,
          (SELECT COALESCE(MAX(version_no),0) FROM public.ac_boundary_versions v WHERE v.ac_no=a.ac_no) AS version
        FROM public.ac a WHERE a.ac_no=:ac
    """, ac=ac_no)
    return dict(row) if row else None


async def dependencies(session, objectids):
    """Discover all incoming FKs plus unregistered audit/JSON references; never cascade."""
    result = {int(oid): [] for oid in objectids}
    if not result:
        return result
    ids = list(result)
    fks = await rows(session, """SELECT c.oid,c.conrelid::regclass::text AS relation,c.conname,
        array_agg(ca.attname ORDER BY k.n) child_columns,array_agg(pa.attname ORDER BY k.n) parent_columns
      FROM pg_constraint c CROSS JOIN LATERAL unnest(c.conkey,c.confkey) WITH ORDINALITY k(child,parent,n)
      JOIN pg_attribute ca ON ca.attrelid=c.conrelid AND ca.attnum=k.child
      JOIN pg_attribute pa ON pa.attrelid=c.confrelid AND pa.attnum=k.parent
      WHERE c.contype='f' AND c.confrelid='public.village_boundaries'::regclass
      GROUP BY c.oid,c.conrelid,c.conname""")
    quote = session.bind.dialect.identifier_preparer.quote
    for fk in fks:
        predicate = " AND ".join(f"c.{quote(c)}=b.{quote(p)}" for c,p in zip(fk["child_columns"],fk["parent_columns"]))
        hits = await rows(session, f"SELECT b.objectid,count(*) AS n FROM {fk['relation']} c JOIN public.village_boundaries b ON {predicate} WHERE b.objectid=ANY(:ids) GROUP BY b.objectid", ids=ids)
        for hit in hits:
            result[hit["objectid"]].append({"table": fk["relation"], "constraint": fk["conname"], "count": hit["n"]})
    audit_hits = await rows(session, """SELECT entity_id,count(*) n FROM public.root_admin_audit_logs
        WHERE entity_id=ANY(:ids) AND COALESCE(entity_type,'') NOT IN ('gis_integrity_plan','gis_integrity_audit')
        GROUP BY entity_id""", ids=[str(x) for x in ids])
    for hit in audit_hits:
        result[int(hit["entity_id"])].append({"table":"root_admin_audit_logs", "count":hit["n"]})
    # Boundary-specific keys avoid treating arbitrary vote counts as boundary IDs.
    pattern = r'"(objectid|boundary_objectid|boundary_id|polygon_object_id)"\s*:\s*"?(' + "|".join(map(str, ids)) + r')"?\s*[,}]'
    cols = await rows(session, """SELECT table_name,column_name FROM information_schema.columns
        WHERE table_schema='public' AND data_type IN ('json','jsonb')
          AND table_name NOT LIKE 'gis_%' AND table_name <> 'ac_boundary_versions'""")
    for col in cols:
        table, column = quote(col["table_name"]), quote(col["column_name"])
        exclusion = " AND objectid<>ALL(:ids) AND COALESCE(name,'') !~* '^Locality\\s+[0-9]+$'" if col["table_name"] == "village_boundaries" else ""
        if col["table_name"] == "root_admin_audit_logs":
            exclusion += " AND COALESCE(entity_type,'') NOT IN ('gis_integrity_plan','gis_integrity_audit')"
        hits = await rows(session, f"""SELECT hit[2] AS id,count(*) AS n FROM public.{table},
          LATERAL regexp_matches({column}::text,:pattern,'g') hit WHERE true {exclusion} GROUP BY hit[2]""",
          **({"ids":ids} if col["table_name"]=="village_boundaries" else {}), pattern=pattern)
        for hit in hits:
            result[int(hit["id"])].append({"table":col["table_name"],"column":col["column_name"],"count":hit["n"],"soft_reference":True})
    return result


async def baseline(session, ac_no):
    """AC-only source fingerprints and historical totals; no workflow tables included."""
    queries = {
        "ac": "SELECT a.* FROM public.ac a WHERE a.ac_no=:ac",
        "boundaries": "SELECT b.* FROM public.village_boundaries b WHERE b.ac_no=:ac",
        "villages": "SELECT v.* FROM public.villages v WHERE v.ac_no=:ac",
        "stations": "SELECT p.* FROM public.polling_stations p WHERE p.ac_no=:ac",
        "booths": "SELECT eb.* FROM public.election_booths eb WHERE eb.ac_no=:ac",
        "results": "SELECT br.* FROM public.booth_results br JOIN public.election_booths eb USING(booth_id) WHERE eb.ac_no=:ac",
        "links": "SELECT l.* FROM public.village_boundary_village_links l JOIN public.village_boundaries b ON b.objectid=l.boundary_objectid WHERE b.ac_no=:ac",
        "reviews": "SELECT l.* FROM public.village_boundary_csv_match_review l JOIN public.village_boundaries b ON b.objectid=l.boundary_objectid WHERE b.ac_no=:ac",
        "versions": "SELECT l.* FROM public.village_boundary_versions l WHERE l.ac_no=:ac",
    }
    parts = [f"SELECT '{name}' AS name,count(*) AS count,md5(COALESCE(string_agg(h,'' ORDER BY h),'')) AS hash FROM (SELECT md5(row_to_json(r)::text) h FROM ({query}) r) hashes"
             for name,query in queries.items()]
    result = {r["name"]:{"count":r["count"],"hash":r["hash"]} for r in await rows(session," UNION ALL ".join(parts),ac=ac_no)}
    result["elections"] = [dict(r) for r in await rows(session, """SELECT e.election_id,e.election_year,
      count(*) AS booths,count(br.booth_id) AS results,COALESCE(sum(br.votes_polled),0)::text AS votes_polled,
      md5(COALESCE(string_agg(md5(row_to_json(br)::text),'' ORDER BY eb.booth_id),'')) AS checksum
      FROM public.election_booths eb JOIN public.elections e USING(election_id)
      LEFT JOIN public.booth_results br USING(booth_id) WHERE eb.ac_no=:ac GROUP BY e.election_id,e.election_year ORDER BY e.election_year,e.election_id""", ac=ac_no)]
    return result


def preserved(before, after, kind):
    allowed_map = {
        "duplicate_cleanup": {"boundaries"},
        "boundary_village_link": {"links"},
        "booth_village_link": {"booths"},
        "ac_boundary_transfer": {"ac", "boundaries"},
        "district_assignment_fix": {"boundaries", "versions"},
        "blank_name_repair": {"boundaries", "links"},
        "orphan_blank_boundary_retire": {"boundaries", "links"},
        "composite_ac_repair": {"ac", "boundaries", "links", "versions"},
        # P2–P7 NEW_PLAN_KINDS
        "geometry_repair": {"boundaries", "versions"},
        "srid_normalization": {"boundaries", "versions"},
        "orphan_relationship_fix": {"boundaries", "links", "booths", "versions"},
        "lgd_association_fix": {"boundaries", "versions"},
        "village_boundary_replace": {"boundaries", "versions"},
        "typed_batch_correction": {"boundaries", "links", "booths", "versions"},
    }
    allowed = allowed_map.get(kind, set())
    return all(before[k] == after[k] for k in before if k not in allowed)


def utcnow():
    return datetime.now(timezone.utc)
