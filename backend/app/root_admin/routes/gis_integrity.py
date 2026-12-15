"""Authenticated AC-scoped GIS integrity HTTP workflow; no implicit migrations."""
import json
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import insert, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from electoral_db.models import (
    GIS_INTEGRITY_AUDITS_TABLE as A,
    GIS_INTEGRITY_ISSUES_TABLE as I,
    GIS_VERIFIED_EXCEPTIONS_TABLE as VE,
)
from ..dependencies import require_root_admin
from ..services.audit import record_admin_audit
from ..services.gis_integrity import corrections
from ..services.gis_integrity.ai_providers import AiConfig, AiProviderFactory
from ..services.gis_integrity.boundary_versioning import (
    compare_boundary_versions as compare_bv,
    compute_geometry_fingerprint,
    list_boundary_versions as list_bv,
)
from ..services.gis_integrity.common import (
    ac_snapshot,
    actor_id,
    ensure_orchestration_schema,
    ensure_schema,
    one,
    rows,
    scoped_audit,
    scoped_plan,
    serialize,
    utcnow,
)
from ..services.gis_integrity.contracts import EvidenceRef
from ..services.gis_integrity.job_maintenance import (
    find_active_ac_gis_job,
    queue_ops_snapshot,
    reconcile_exhausted_stale_jobs,
)
from ..services.gis_integrity.queue import PostgresQueueAdapter
from ...job_infra.dispatch_relay import notify_outbox_relay

router = APIRouter(prefix="/gis-integrity", tags=["GIS Integrity"])
_queue = PostgresQueueAdapter()


class Scoped(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ac_no: int = Field(gt=0, le=2147483647)


class Preview(Scoped):
    audit_id: UUID
    kind: Literal[
        "duplicate_cleanup",
        "boundary_village_link",
        "booth_village_link",
        "ac_boundary_transfer",
        "district_assignment_fix",
        "blank_name_repair",
        "orphan_blank_boundary_retire",
        "composite_ac_repair",
        "geometry_repair",
        "srid_normalization",
        "orphan_relationship_fix",
        "lgd_association_fix",
        "village_boundary_replace",
        "typed_batch_correction",
    ] = "duplicate_cleanup"
    issue_ids: list[UUID] = Field(default_factory=list, max_length=500)
    all_verified: bool = False
    retire_transfer_duplicates: bool = True
    entity_id: int | None = Field(default=None, gt=0)
    village_id: int | None = Field(default=None, gt=0)
    reason: str = Field(min_length=20, max_length=4000)
    # P2–P7 spatial correction fields (Workstream A)
    provenance: dict[str, Any] | None = None
    canonical_source_oid: int | None = Field(default=None, gt=0)
    replacement_geojson: dict[str, Any] | None = None
    allow_major_area_change: bool = False
    orphan_kind: Literal[
        "dangling_link",
        "missing_village_row",
        "booth_village_link",
        "boundary_village_link",
    ] | None = None
    source_village_id: int | None = Field(default=None, gt=0)
    action: Literal["relink", "remove_dangling_link", "clear"] | None = None
    target_vil_lgd: int | None = Field(default=None, gt=0)
    items: list[dict[str, Any]] | None = None
    evidence_refs: list[EvidenceRef] | None = None
    investigation_id: UUID | None = None
    cluster_id: str | None = Field(default=None, max_length=128)
    allow_preview_only: bool = False

    @model_validator(mode="after")
    def selection(self):
        if self.all_verified and (
            self.kind not in ("duplicate_cleanup", "composite_ac_repair", "blank_name_repair")
            or self.issue_ids
        ):
            raise ValueError("All-verified selection is exclusive to duplicate cleanup, blank-name repair, or composite AC repair")
        if self.kind == "typed_batch_correction" and self.items:
            return self
        if not self.all_verified and not self.issue_ids:
            raise ValueError("Select at least one audited issue")
        return self


class Action(Scoped):
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=10, max_length=4000)
    confirmation: str = Field(default="", max_length=80)
    allow_version_conflict_resolution: bool = False
    allow_conflict_resolution: bool = False  # UI alias
    conflict_resolution_note: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def alias_conflict_flags(self):
        if self.allow_conflict_resolution and not self.allow_version_conflict_resolution:
            self.allow_version_conflict_resolution = True
        return self


class InvestigationProposalRequest(Scoped):
    """Create a dry-run correction plan from a completed investigation proposal."""

    pass


class Approval(Action):
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class Review(Scoped):
    disposition: Literal[
        "needs_evidence",
        "legitimate_shared",
        "verified_identity",
        "valid_cross_district_boundary",
    ]
    evidence: str = Field(min_length=20, max_length=4000)


class AiTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["gemini", "openai"]
    model: str | None = Field(default=None, max_length=120)


class JobCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_type: Literal[
        "ac",
        "district",
        "bulk_flagged",
        "bulk_all",
        "post_correction",
        "investigation",
        "cluster_investigation",
    ] = "ac"
    ac_no: int | None = Field(default=None, gt=0, le=2147483647)
    district_code: int | None = Field(default=None, gt=0, le=2147483647)
    audit_id: UUID | None = None
    cluster_id: str | None = Field(default=None, max_length=128)
    issue_ids: list[UUID] = Field(default_factory=list, max_length=500)
    path_hint: Literal["deterministic", "ai_assisted", "manual_review"] | None = None
    ai_mode: Literal["deterministic", "hybrid", "full_ai"] = "hybrid"
    ai_provider: Literal["gemini", "openai"] | None = None
    ai_model: str | None = Field(default=None, max_length=120)
    priority: int = Field(default=100, ge=1, le=1000)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)
    threshold_pct: float = Field(default=5.0, ge=0.1, le=95.0)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.scope_type == "ac" and self.ac_no is None:
            raise ValueError("ac_no is required for scope_type='ac'")
        if self.scope_type == "district" and self.district_code is None:
            raise ValueError("district_code is required for scope_type='district'")
        if self.scope_type == "post_correction" and self.ac_no is None:
            raise ValueError("ac_no is required for scope_type='post_correction'")
        if self.scope_type in ("investigation", "cluster_investigation"):
            if self.ac_no is None or self.audit_id is None:
                raise ValueError("ac_no and audit_id are required for investigation scopes")
            if self.scope_type == "cluster_investigation" and not self.cluster_id:
                raise ValueError("cluster_id is required for scope_type='cluster_investigation'")
            if self.scope_type == "investigation" and not self.issue_ids and not self.cluster_id:
                raise ValueError("Provide issue_ids and/or cluster_id for investigation jobs")
        return self


class ExceptionCreateRequest(Scoped):
    district_code: int = Field(gt=0, le=2147483647)
    exception_type: Literal[
        "valid_cross_district_boundary",
        "shared_municipal_boundary",
        "delimitation_enclave",
        "water_body",
        "incomplete_source_coverage",
        "legitimate_containment",
        "confirmed_geographic_defect",
        "verified_enclave",
        "verified_water_body",
        "legitimate_shared_geometry",
        "historical_boundary_difference",
        "administrative_classification_difference",
        "insufficient_evidence",
    ] = "valid_cross_district_boundary"
    reason: str = Field(min_length=20, max_length=4000)
    evidence_refs: list[str] = Field(default_factory=list, max_length=50)


class InvestigationCreateRequest(Scoped):
    audit_id: UUID
    issue_ids: list[UUID] = Field(default_factory=list, max_length=500)
    cluster_id: str | None = Field(default=None, max_length=128)
    path_hint: Literal["deterministic", "ai_assisted", "manual_review"] | None = None
    ai_mode: Literal["deterministic", "hybrid", "full_ai"] = "hybrid"
    ai_provider: Literal["gemini", "openai"] | None = None
    ai_model: str | None = Field(default=None, max_length=120)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)
    priority: int = Field(default=100, ge=1, le=1000)

    @model_validator(mode="after")
    def selection(self):
        if not self.issue_ids and not self.cluster_id:
            raise ValueError("Provide issue_ids and/or cluster_id")
        return self


class ReasonBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=10, max_length=4000)


class RejectPlanRequest(Scoped):
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=10, max_length=4000)


async def orch_runtime(request: Request):
    rt = await runtime(request)
    async with rt.read_only_session() as s:
        await ensure_orchestration_schema(s)
    return rt


async def runtime(request: Request):
    value = getattr(request.app.state, "database_runtime", None)
    if value is None:
        raise HTTPException(503, "Database unavailable")
    async with value.read_only_session() as s:
        await ensure_schema(s)
    return value


def db_conflict(exc):
    code = getattr(getattr(exc, "orig", None), "sqlstate", None)
    if code in ("23505", "23503", "55P03", "40P01", "40001", "57014"):
        raise HTTPException(409, "Concurrent change, dependency, or lock timeout. Refresh the audit/plan before retrying.") from exc
    raise exc


@router.post("/audits", status_code=202)
async def start_audit(body: Scoped, rt=Depends(orch_runtime), actor=Depends(require_root_admin)):
    """Legacy AC audit entrypoint — enqueues a durable gis_jobs row for the dedicated worker."""
    try:
        async with rt.transaction() as s:
            if not await one(s, "SELECT ac_no FROM public.ac WHERE ac_no=:ac", ac=body.ac_no):
                raise HTTPException(404, "AC not found")
            active_job = await find_active_ac_gis_job(s, ac_no=body.ac_no)
            if active_job:
                audit_id = active_job.get("audit_id")
                if audit_id:
                    existing = await one(s, "SELECT * FROM public.gis_integrity_audits WHERE audit_id=:id", id=audit_id)
                    if existing:
                        return {
                            **serialize(existing),
                            "job_id": str(active_job["job_id"]),
                            "deduplicated": True,
                            "routing": "dedicated_worker",
                        }
                return {
                    **serialize(active_job),
                    "deduplicated": True,
                    "routing": "dedicated_worker",
                    "audit_id": str(audit_id) if audit_id else None,
                }

            audit_id = uuid4()
            row = (
                await s.execute(
                    insert(A)
                    .values(
                        audit_id=audit_id,
                        ac_no=body.ac_no,
                        requested_by=actor_id(actor),
                        status="queued",
                        progress=0,
                        phase="Queued for dedicated GIS worker",
                    )
                    .returning(A)
                )
            ).mappings().one()
            job = await _queue.enqueue(
                s,
                requested_by=actor_id(actor),
                scope_type="ac",
                ac_no=body.ac_no,
                audit_id=audit_id,
                idempotency_key=f"legacy-ac-{body.ac_no}",
                ai_mode="hybrid",
            )
            await record_admin_audit(
                s,
                acting_root_admin=actor,
                action="GIS_INTEGRITY_AUDIT_REQUEST",
                entity_type="gis_integrity_audit",
                entity_id=str(row["audit_id"]),
                updated_value={"ac_no": body.ac_no, "job_id": str(job["job_id"]), "routing": "dedicated_worker"},
                reason="AC-scoped audit requested via legacy /audits (durable job queue)",
            )
            return {**serialize(row), "job_id": str(job["job_id"]), "routing": "dedicated_worker"}
    except IntegrityError as exc:
        db_conflict(exc)


@router.get("/audits")
async def history(
    ac_no: int = Query(gt=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    rt=Depends(runtime),
):
    async with rt.read_only_session() as s:
        total = await s.scalar(text("SELECT count(*) FROM gis_integrity_audits WHERE ac_no=:ac"), {"ac": ac_no})
        data = await rows(
            s,
            "SELECT audit_id,ac_no,status,progress,phase,summary,error,created_at,finished_at "
            "FROM gis_integrity_audits WHERE ac_no=:ac ORDER BY created_at DESC LIMIT :limit OFFSET :offset",
            ac=ac_no,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return dict(items=[serialize(r) for r in data], total=total, page=page, page_size=page_size)


@router.get("/audits/{audit_id}")
async def audit_status(audit_id: UUID, rt=Depends(runtime)):
    async with rt.read_only_session() as s:
        row = serialize(await scoped_audit(s, audit_id))
        row.pop("lease_id", None)
        row.pop("baseline", None)
        return row


@router.get("/audits/{audit_id}/issues")
async def issues(
    audit_id: UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    category: str | None = None,
    classification: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    eligible: bool | None = None,
    cluster_id: str | None = Query(default=None, max_length=128),
    q: str = Query(default="", max_length=100),
    rt=Depends(runtime),
):
    async with rt.read_only_session() as s:
        await scoped_audit(s, audit_id)
        where = """audit_id=:audit AND (CAST(:category AS text) IS NULL OR category=:category)
          AND (CAST(:classification AS text) IS NULL OR classification=:classification)
          AND (CAST(:severity AS text) IS NULL OR severity=:severity)
          AND (CAST(:status AS text) IS NULL OR status=:status)
          AND (CAST(:eligible AS boolean) IS NULL OR eligible=:eligible)
          AND (CAST(:cluster_id AS text) IS NULL OR cluster_id=:cluster_id)
          AND label ILIKE :q"""
        params = dict(
            audit=audit_id,
            category=category,
            classification=classification,
            severity=severity,
            status=status,
            eligible=eligible,
            cluster_id=cluster_id,
            q=f"%{q}%",
        )
        total = await s.scalar(text("SELECT count(*) FROM gis_integrity_issues WHERE " + where), params)
        data = await rows(
            s,
            """SELECT issue_id,audit_id,category,severity,classification,entity_type,entity_id,label,eligible,status,
          cluster_id,investigation_status,
          details->'overlap_pct' AS overlap_pct,details->'canonical_id' AS canonical_id,
          details->'canonical_ac' AS canonical_ac,details->'dependencies' AS dependencies,
          details->'outside_dist_km2' AS outside_dist_km2,details->'transfer_area_km2' AS transfer_area_km2,
          details->'outside_discrepancy_km2' AS outside_discrepancy_km2,
          details->'reconciliation_note' AS reconciliation_note
          FROM gis_integrity_issues WHERE """
            + where
            + " ORDER BY eligible DESC,severity,entity_id,issue_id LIMIT :limit OFFSET :offset",
            **params,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        categories = await rows(
            s,
            "SELECT category,count(*) count FROM gis_integrity_issues WHERE audit_id=:audit GROUP BY category ORDER BY category",
            audit=audit_id,
        )
        classifications = await rows(
            s,
            "SELECT classification,count(*) count FROM gis_integrity_issues WHERE audit_id=:audit GROUP BY classification ORDER BY classification",
            audit=audit_id,
        )
        severities = await rows(
            s,
            "SELECT severity,count(*) count FROM gis_integrity_issues WHERE audit_id=:audit GROUP BY severity ORDER BY severity",
            audit=audit_id,
        )
        status_rows = await rows(
            s,
            """
            SELECT
              count(*) FILTER (WHERE status = 'open') AS open,
              count(*) FILTER (WHERE status = 'resolved') AS resolved
            FROM gis_integrity_issues WHERE audit_id=:audit
            """,
            audit=audit_id,
        )
        status_counts = dict(status_rows[0]) if status_rows else {"open": 0, "resolved": 0}
        return dict(
            items=[serialize(r) for r in data],
            total=total,
            page=page,
            page_size=page_size,
            categories=[dict(r) for r in categories],
            classifications=[dict(r) for r in classifications],
            severities=[dict(r) for r in severities],
            status_counts=status_counts,
        )


async def collection(s, records, role):
    if not records:
        return {"type": "FeatureCollection", "features": []}
    payload = [
        {"objectid": r["objectid"], "ac_no": r["ac_no"], "name": r["name"], "geometry": r["gis_object"]}
        for r in records
        if r.get("gis_object")
    ]
    if not payload:
        return {"type": "FeatureCollection", "features": []}
    geometries = await rows(
        s,
        """SELECT objectid,ac_no,name,ST_AsGeoJSON(ST_GeomFromEWKB(decode(geometry,'hex'))) geometry
      FROM jsonb_to_recordset(CAST(:data AS jsonb)) r(objectid bigint,ac_no bigint,name text,geometry text)""",
        data=json.dumps(payload),
    )
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": json.loads(r["geometry"]),
                "properties": {"objectid": r["objectid"], "ac_no": r["ac_no"], "name": r["name"], "role": role},
            }
            for r in geometries
        ],
    }


async def ac_geometry(s, ac_no):
    gj = await s.scalar(text("SELECT ST_AsGeoJSON(gis_boundary) FROM ac WHERE ac_no=:ac"), {"ac": ac_no})
    return {"type": "Feature", "geometry": json.loads(gj) if gj else None, "properties": {"ac_no": ac_no, "role": "reference"}}


async def _ac_issue_evidence(s, ac_no: int, issue: dict):
    cat = issue["category"]
    details = issue["details"] or {}
    orig_features: list[dict] = []
    canon_features: list[dict] = []
    if cat == "ac_district_boundary_mismatch":
        row = await one(
            s,
            """
            SELECT ST_AsGeoJSON(ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))) AS ext_gj,
                   ST_AsGeoJSON(d.gis_boundary) AS dist_gj,
                   d.name AS dist_name, d.district_code
            FROM public.ac a
            JOIN public.districts d ON d.district_code = a.district_code
            WHERE a.ac_no = :ac AND a.gis_boundary IS NOT NULL AND d.gis_boundary IS NOT NULL
            """,
            ac=ac_no,
        )
        if row and row["ext_gj"]:
            orig_features.append(
                {
                    "type": "Feature",
                    "geometry": json.loads(row["ext_gj"]),
                    "properties": {"objectid": ac_no, "ac_no": ac_no, "name": "Outside district portion", "role": "original"},
                }
            )
        if row and row["dist_gj"]:
            canon_features.append(
                {
                    "type": "Feature",
                    "geometry": json.loads(row["dist_gj"]),
                    "properties": {"objectid": row["district_code"], "ac_no": ac_no, "name": f"District {row['dist_name']}", "role": "canonical"},
                }
            )
    elif cat == "ac_territory_transfer_candidate":
        oids = [int(x) for x in details.get("boundary_objectids", [])]
        target_ac = int(details.get("target_ac_no") or issue["entity_id"])
        if oids:
            vb_rows = await rows(
                s,
                "SELECT objectid, ac_no, name, ST_AsGeoJSON(gis_object) AS gj FROM public.village_boundaries WHERE objectid=ANY(:ids)",
                ids=oids,
            )
            for vr in vb_rows:
                orig_features.append(
                    {
                        "type": "Feature",
                        "geometry": json.loads(vr["gj"]),
                        "properties": {"objectid": vr["objectid"], "ac_no": vr["ac_no"], "name": vr["name"], "role": "original"},
                    }
                )
        t_gj = await s.scalar(text("SELECT ST_AsGeoJSON(gis_boundary) FROM public.ac WHERE ac_no=:ac"), {"ac": target_ac})
        if t_gj:
            canon_features.append(
                {
                    "type": "Feature",
                    "geometry": json.loads(t_gj),
                    "properties": {"objectid": target_ac, "ac_no": target_ac, "name": f"Target AC {target_ac}", "role": "canonical"},
                }
            )
    elif cat == "overlapping_ac_polygons":
        other_ac = int(details.get("other_ac_no") or 0)
        if other_ac:
            ov_row = await one(
                s,
                """
                SELECT ST_AsGeoJSON(ST_Intersection(ST_MakeValid(a.gis_boundary), ST_MakeValid(b.gis_boundary))) AS ov_gj,
                       ST_AsGeoJSON(b.gis_boundary) AS b_gj, b.name AS b_name
                FROM public.ac a, public.ac b
                WHERE a.ac_no = :ac AND b.ac_no = :other
                """,
                ac=ac_no,
                other=other_ac,
            )
            if ov_row and ov_row["ov_gj"]:
                orig_features.append(
                    {
                        "type": "Feature",
                        "geometry": json.loads(ov_row["ov_gj"]),
                        "properties": {"objectid": other_ac, "ac_no": ac_no, "name": f"Overlap with AC {other_ac}", "role": "original"},
                    }
                )
            if ov_row and ov_row["b_gj"]:
                canon_features.append(
                    {
                        "type": "Feature",
                        "geometry": json.loads(ov_row["b_gj"]),
                        "properties": {"objectid": other_ac, "ac_no": other_ac, "name": ov_row["b_name"], "role": "canonical"},
                    }
                )
    elif cat == "boundary_gaps":
        gap_gj = await s.scalar(
            text(
                """
                WITH ac_g AS (SELECT ST_MakeValid(gis_boundary) AS geom FROM public.ac WHERE ac_no=:ac),
                     vb_g AS (SELECT ST_Union(ST_MakeValid(gis_object)) AS geom FROM public.village_boundaries WHERE ac_no=:ac AND gis_object IS NOT NULL)
                SELECT ST_AsGeoJSON(CASE WHEN vb_g.geom IS NULL THEN ac_g.geom ELSE ST_Difference(ac_g.geom, vb_g.geom) END)
                FROM ac_g, vb_g
                """
            ),
            {"ac": ac_no},
        )
        if gap_gj:
            orig_features.append(
                {
                    "type": "Feature",
                    "geometry": json.loads(gap_gj),
                    "properties": {"objectid": ac_no, "ac_no": ac_no, "name": "Uncovered AC gap", "role": "original"},
                }
            )
    elif cat == "village_geometry_overlap":
        a_id = details.get("a_objectid") or issue.get("entity_id")
        b_id = details.get("b_objectid")
        ids = [int(x) for x in (a_id, b_id) if x is not None]
        if ids:
            vb_rows = await rows(
                s,
                "SELECT objectid, ac_no, name, ST_AsGeoJSON(gis_object) AS gj FROM public.village_boundaries WHERE objectid=ANY(:ids)",
                ids=ids,
            )
            for vr in vb_rows:
                role = "original" if int(vr["objectid"]) == int(a_id or 0) else "canonical"
                feat = {
                    "type": "Feature",
                    "geometry": json.loads(vr["gj"]),
                    "properties": {"objectid": vr["objectid"], "ac_no": vr["ac_no"], "name": vr["name"], "role": role},
                }
                (orig_features if role == "original" else canon_features).append(feat)
    elif cat in ("sliver_polygon", "orphan_gis_relationship") and issue.get("entity_type") == "boundary":
        oid = int(issue["entity_id"])
        vr = await one(
            s,
            "SELECT objectid, ac_no, name, ST_AsGeoJSON(gis_object) AS gj FROM public.village_boundaries WHERE objectid=:id",
            id=oid,
        )
        if vr and vr["gj"]:
            orig_features.append(
                {
                    "type": "Feature",
                    "geometry": json.loads(vr["gj"]),
                    "properties": {"objectid": vr["objectid"], "ac_no": vr["ac_no"], "name": vr["name"], "role": "original"},
                }
            )
    elif cat == "polling_station_spatial":
        lon, lat = details.get("lon"), details.get("lat")
        if lon is not None and lat is not None:
            orig_features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [float(lon), float(lat)]},
                    "properties": {
                        "objectid": int(issue["entity_id"]),
                        "ac_no": ac_no,
                        "name": issue.get("label") or f"PS {issue['entity_id']}",
                        "role": "original",
                    },
                }
            )
        vb_id = details.get("village_boundary_id")
        if vb_id:
            vr = await one(
                s,
                "SELECT objectid, ac_no, name, ST_AsGeoJSON(gis_object) AS gj FROM public.village_boundaries WHERE objectid=:id",
                id=int(vb_id),
            )
            if vr and vr["gj"]:
                canon_features.append(
                    {
                        "type": "Feature",
                        "geometry": json.loads(vr["gj"]),
                        "properties": {"objectid": vr["objectid"], "ac_no": vr["ac_no"], "name": vr["name"], "role": "canonical"},
                    }
                )
    return (
        {"type": "FeatureCollection", "features": orig_features},
        {"type": "FeatureCollection", "features": canon_features},
    )


@router.get("/audits/{audit_id}/issues/{issue_id}")
async def issue_detail(audit_id: UUID, issue_id: UUID, rt=Depends(runtime)):
    async with rt.read_only_session() as s:
        audit = await scoped_audit(s, audit_id)
        issue = await one(s, "SELECT * FROM gis_integrity_issues WHERE audit_id=:audit AND issue_id=:id", audit=audit_id, id=issue_id)
        if not issue:
            raise HTTPException(404, "Issue not found in this audit")
        details = issue["details"] or {}
        cat = issue["category"]
        if issue["entity_type"] == "ac" or cat in (
            "village_geometry_overlap",
            "sliver_polygon",
            "orphan_gis_relationship",
            "polling_station_spatial",
            "boundary_gaps",
        ):
            orig_col, canon_col = await _ac_issue_evidence(s, audit["ac_no"], dict(issue))
        else:
            orig_col = await collection(s, [details["boundary"]] if details.get("boundary") else [], "original")
            canon_col = await collection(s, [details["canonical"]] if details.get("canonical") else [], "canonical")
        norm_ev = []
        ai_runs = []
        if await s.scalar(text("SELECT to_regclass('public.gis_evidence') IS NOT NULL")):
            norm_ev = [
                serialize(r)
                for r in await rows(
                    s,
                    "SELECT evidence_id,source_type,source_ref,source_version,trust_level,retrieved_at,record_ids,payload,checksum "
                    "FROM public.gis_evidence WHERE audit_id=:a AND issue_id=:i ORDER BY retrieved_at",
                    a=audit_id,
                    i=issue_id,
                )
            ]
        if await s.scalar(text("SELECT to_regclass('public.gis_ai_runs') IS NOT NULL")):
            ai_runs = [
                serialize(r)
                for r in await rows(
                    s,
                    "SELECT ai_run_id,provider,model,mode,status,prompt_tokens,completion_tokens,total_tokens,"
                    "estimated_cost_usd,latency_ms,evidence_ids,structured_output,validation_errors,error,created_at "
                    "FROM public.gis_ai_runs WHERE audit_id=:a AND issue_id=:i ORDER BY created_at DESC",
                    a=audit_id,
                    i=issue_id,
                )
            ]
        return {
            **serialize(issue),
            "evidence": {
                "original": orig_col,
                "canonical": canon_col,
                "ac": await ac_geometry(s, audit["ac_no"]),
                "note": "Original coordinates. AC overlap screens spatial agreement; identity remains subject to review.",
            },
            "normalized_evidence": norm_ev,
            "ai_runs": ai_runs,
        }


@router.post("/audits/{audit_id}/issues/{issue_id}/review")
async def review(audit_id: UUID, issue_id: UUID, body: Review, rt=Depends(runtime), actor=Depends(require_root_admin)):
    async with rt.transaction() as s:
        await scoped_audit(s, audit_id, body.ac_no)
        issue = await one(s, "SELECT * FROM gis_integrity_issues WHERE audit_id=:audit AND issue_id=:id FOR UPDATE", audit=audit_id, id=issue_id)
        if not issue:
            raise HTTPException(404, "Issue not found")
        if issue["status"] != "open":
            raise HTTPException(409, "Resolved evidence is retained unchanged")
        details = {
            **issue["details"],
            "manual_review": {
                "disposition": body.disposition,
                "evidence": body.evidence,
                "reviewed_by": actor_id(actor),
                "reviewed_at": utcnow().isoformat(),
            },
        }
        await s.execute(update(I).where(I.c.issue_id == issue_id).values(details=details, eligible=False))
        await record_admin_audit(
            s,
            acting_root_admin=actor,
            action="GIS_INTEGRITY_MANUAL_REVIEW",
            entity_type="gis_integrity_audit",
            entity_id=str(audit_id),
            updated_value={"ac_no": body.ac_no, "issue_id": str(issue_id), "disposition": body.disposition},
            reason=body.evidence,
        )
        return {"recorded": True, "source_records_changed": False}


@router.post("/plans/preview", status_code=201)
async def preview(body: Preview, rt=Depends(runtime), actor=Depends(require_root_admin)):
    return await corrections.preview(rt, actor, body)


@router.get("/plans")
async def plans(
    ac_no: int = Query(gt=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    rt=Depends(runtime),
):
    async with rt.read_only_session() as s:
        total = await s.scalar(text("SELECT count(*) FROM gis_integrity_plans WHERE ac_no=:ac"), {"ac": ac_no})
        data = await rows(
            s,
            "SELECT * FROM gis_integrity_plans WHERE ac_no=:ac ORDER BY created_at DESC LIMIT :limit OFFSET :offset",
            ac=ac_no,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return dict(items=[corrections.public_plan(p) for p in data], total=total, page=page, page_size=page_size)


@router.get("/plans/{plan_id}")
async def get_plan(plan_id: UUID, rt=Depends(runtime)):
    async with rt.read_only_session() as s:
        return corrections.public_plan(await scoped_plan(s, plan_id))


@router.get("/plans/{plan_id}/snapshot")
async def snapshot(plan_id: UUID, rt=Depends(runtime)):
    async with rt.read_only_session() as s:
        plan = await scoped_plan(s, plan_id)
        corrections.verify_digest(plan)
        return {
            "format_version": 2,
            "plan_id": str(plan_id),
            "ac_no": plan["ac_no"],
            "digest": plan["digest"],
            "kind": plan["kind"],
            "snapshot": plan["snapshot"],
        }


@router.get("/plans/{plan_id}/evidence")
async def plan_evidence(plan_id: UUID, rt=Depends(runtime)):
    async with rt.read_only_session() as s:
        plan = await scoped_plan(s, plan_id)
        preview_data = plan["preview"] or {}
        if preview_data.get("before_geojson") and preview_data.get("after_geojson"):
            return {
                "before": preview_data["before_geojson"],
                "after": preview_data["after_geojson"],
                "ac": await ac_geometry(s, plan["ac_no"]),
                "note": "Before/after AC boundary comparison preview. Valid cross-district territory is retained.",
            }
        snap = plan["snapshot"]
        orig_records = [r["original"] for r in snap.get("rows", []) if r.get("original", {}).get("gis_object")]
        orig_records.extend([bi["row"]["original"] for bi in snap.get("blank_items", []) if bi.get("row", {}).get("original", {}).get("gis_object")])
        orig_records.extend([df["row"]["original"] for df in snap.get("district_fixes", []) if df.get("row", {}).get("original", {}).get("gis_object")])
        canon = [r["original"] for r in snap.get("canonical", {}).values() if r["ac_no"] == plan["ac_no"]]
        return {
            "before": await collection(s, orig_records, "original"),
            "after": await collection(s, canon if plan["kind"] in ("duplicate_cleanup", "blank_name_repair") else orig_records, "canonical"),
            "ac": await ac_geometry(s, plan["ac_no"]),
            "note": "Affected polygons only. Original geometry is never clipped automatically.",
        }


@router.post("/plans/{plan_id}/approve")
async def approve(plan_id: UUID, body: Approval, rt=Depends(runtime), actor=Depends(require_root_admin)):
    try:
        async with rt.transaction() as s:
            return await corrections.approve(s, actor, plan_id, body)
    except DBAPIError as exc:
        db_conflict(exc)


@router.post("/plans/{plan_id}/apply")
async def apply(plan_id: UUID, body: Action, rt=Depends(runtime), actor=Depends(require_root_admin)):
    try:
        async with rt.transaction() as s:
            return await corrections.execute(s, actor, plan_id, body)
    except DBAPIError as exc:
        db_conflict(exc)


@router.post("/plans/{plan_id}/validate")
async def validate(plan_id: UUID, body: Scoped, rt=Depends(runtime), actor=Depends(require_root_admin)):
    return await corrections.validate(rt, plan_id, body.ac_no, actor=actor)


@router.post("/plans/{plan_id}/reject")
async def reject_plan(plan_id: UUID, body: RejectPlanRequest, rt=Depends(runtime), actor=Depends(require_root_admin)):
    try:
        async with rt.transaction() as s:
            return await corrections.reject(s, actor, plan_id, body)
    except DBAPIError as exc:
        db_conflict(exc)


@router.post("/plans/{plan_id}/rollback")
async def rollback(plan_id: UUID, body: Action, rt=Depends(runtime), actor=Depends(require_root_admin)):
    try:
        async with rt.transaction() as s:
            return await corrections.execute(s, actor, plan_id, body, rollback=True)
    except DBAPIError as exc:
        db_conflict(exc)


@router.get("/plans/{plan_id}/history")
async def plan_repair_history(plan_id: UUID, rt=Depends(orch_runtime)):
    async with rt.read_only_session() as s:
        await scoped_plan(s, plan_id)
        data = await rows(
            s,
            """
            SELECT h.*, ra.username AS actor_username
            FROM public.gis_repair_history h
            LEFT JOIN public.root_admins ra ON ra.root_admin_id = h.actor_id
            WHERE h.plan_id = :pid
            ORDER BY h.created_at DESC
            """,
            pid=plan_id,
        )
        return {"items": [serialize(r) for r in data]}


@router.get("/repair-history")
async def repair_history(
    ac_no: int | None = Query(default=None, gt=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    rt=Depends(orch_runtime),
):
    async with rt.read_only_session() as s:
        where = "(CAST(:ac AS bigint) IS NULL OR h.ac_no = :ac)"
        total = await s.scalar(text(f"SELECT count(*) FROM public.gis_repair_history h WHERE {where}"), {"ac": ac_no})
        data = await rows(
            s,
            f"""
            SELECT h.*, p.kind AS plan_kind, p.status AS plan_status, ra.username AS actor_username
            FROM public.gis_repair_history h
            JOIN public.gis_integrity_plans p ON p.plan_id = h.plan_id
            LEFT JOIN public.root_admins ra ON ra.root_admin_id = h.actor_id
            WHERE {where}
            ORDER BY h.created_at DESC
            LIMIT :limit OFFSET :offset
            """,
            ac=ac_no,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return {"items": [serialize(r) for r in data], "total": total, "page": page, "page_size": page_size}


# ---- AI Configuration & Investigation Runs ----

@router.get("/ai/config")
async def ai_config(rt=Depends(runtime)):
    cfg = AiConfig.from_env()
    return cfg.public_summary()


@router.post("/ai/test")
async def ai_test_connection(body: AiTestRequest, rt=Depends(runtime), actor=Depends(require_root_admin)):
    factory = AiProviderFactory()
    adapter = factory.create(body.provider, body.model)
    result = await adapter.test_connection()
    async with rt.transaction() as s:
        await record_admin_audit(
            s,
            acting_root_admin=actor,
            action="GIS_AI_PROVIDER_TEST",
            entity_type="gis_ai_provider",
            entity_id=body.provider,
            updated_value={"provider": body.provider, "model": adapter.model, "ok": result["ok"], "latency_ms": result["latency_ms"]},
            reason=f"Root Admin tested connectivity to {body.provider}",
        )
    return result


@router.get("/audits/{audit_id}/ai-runs")
async def audit_ai_runs(audit_id: UUID, rt=Depends(orch_runtime)):
    async with rt.read_only_session() as s:
        await scoped_audit(s, audit_id)
        runs = await rows(
            s,
            """
            SELECT r.*, i.label AS issue_label, i.category AS issue_category
            FROM public.gis_ai_runs r
            LEFT JOIN public.gis_integrity_issues i ON i.issue_id = r.issue_id
            WHERE r.audit_id = :aid
            ORDER BY r.created_at DESC
            """,
            aid=audit_id,
        )
        ev_count = await s.scalar(text("SELECT count(*) FROM public.gis_evidence WHERE audit_id=:aid"), {"aid": audit_id})
        return {"items": [serialize(r) for r in runs], "evidence_count": int(ev_count or 0)}


@router.get("/audits/{audit_id}/issues/{issue_id}/evidence")
async def issue_evidence(audit_id: UUID, issue_id: UUID, rt=Depends(orch_runtime)):
    async with rt.read_only_session() as s:
        await scoped_audit(s, audit_id)
        ev = await rows(
            s,
            "SELECT * FROM public.gis_evidence WHERE audit_id=:a AND issue_id=:i ORDER BY retrieved_at",
            a=audit_id,
            i=issue_id,
        )
        runs = await rows(
            s,
            "SELECT * FROM public.gis_ai_runs WHERE audit_id=:a AND issue_id=:i ORDER BY created_at DESC",
            a=audit_id,
            i=issue_id,
        )
        return {"evidence": [serialize(r) for r in ev], "ai_runs": [serialize(r) for r in runs]}


# ---- Dedicated Worker Health & Durable Job Queue ----

@router.get("/workers/status")
async def workers_status(
    request: Request,
    ac_no: int | None = Query(default=None, gt=0),
    rt=Depends(orch_runtime),
):
    async with rt.read_only_session() as s:
        ops = await queue_ops_snapshot(s, ac_no=ac_no)
        embedded = getattr(request.app.state, "gis_embedded_worker", False)
        counts = ops.get("gis_job_counts") or {}
        return {
            "worker_mode": "embedded" if embedded else "external",
            "embedded_worker_enabled": embedded,
            "workers": ops.get("workers") or [],
            "queue_counts": {
                "queued": counts.get("queued", 0),
                "running": counts.get("running", 0),
                "completed": counts.get("completed", 0),
                "failed": counts.get("failed", 0),
                "cancelled": counts.get("cancelled", 0),
            },
            "polling_identity_job_counts": ops.get("polling_identity_job_counts") or {},
            "stale_running_gis_jobs": ops.get("stale_running_gis_jobs") or [],
            "stale_running_identity_jobs": ops.get("stale_running_identity_jobs") or [],
            "queued_waiting_sample": ops.get("queued_waiting_sample") or [],
            "recent_failed_gis_jobs": ops.get("recent_failed_gis_jobs") or [],
            "active_polling_identity_jobs": ops.get("active_polling_identity_jobs") or [],
            "active_gis_jobs": ops.get("active_gis_jobs") or [],
            "as_of": ops.get("as_of"),
        }


@router.post("/workers/reconcile-stale")
async def reconcile_stale_jobs(rt=Depends(orch_runtime), actor=Depends(require_root_admin)):
    """Mark exhausted running jobs with expired leases as failed (safe terminal transition)."""
    async with rt.transaction() as s:
        gis = await reconcile_exhausted_stale_jobs(s, table="gis_jobs")
        identity = {"table": "polling_identity_jobs", "failed_stale_exhausted": [], "count": 0}
        if await s.scalar(text("SELECT to_regclass('public.polling_identity_jobs') IS NOT NULL")):
            identity = await reconcile_exhausted_stale_jobs(s, table="polling_identity_jobs")
        await record_admin_audit(
            s,
            acting_root_admin=actor,
            action="GIS_WORKER_RECONCILE_STALE",
            entity_type="gis_worker",
            entity_id="queue",
            updated_value={"gis_jobs": gis, "polling_identity_jobs": identity},
            reason="Reconciled stale exhausted leases into terminal failed state",
        )
        return {"gis_jobs": gis, "polling_identity_jobs": identity}


@router.post("/jobs", status_code=202)
async def create_job(body: JobCreateRequest, rt=Depends(orch_runtime), actor=Depends(require_root_admin)):
    try:
        async with rt.transaction() as s:
            if body.scope_type in ("ac", "post_correction", "investigation", "cluster_investigation"):
                if not await one(s, "SELECT ac_no FROM public.ac WHERE ac_no=:ac", ac=body.ac_no):
                    raise HTTPException(404, "AC not found")
            elif body.scope_type == "district":
                if not await one(s, "SELECT district_code FROM public.districts WHERE district_code=:dc", dc=body.district_code):
                    raise HTTPException(404, "District not found")
            if body.audit_id is not None:
                await scoped_audit(s, body.audit_id, body.ac_no)

            payload = {"threshold_pct": body.threshold_pct}
            if body.scope_type in ("investigation", "cluster_investigation", "post_correction"):
                payload.update(
                    {
                        "audit_id": str(body.audit_id) if body.audit_id else None,
                        "cluster_id": body.cluster_id,
                        "issue_ids": [str(i) for i in body.issue_ids],
                        "path_hint": body.path_hint,
                    }
                )

            if body.scope_type in ("ac", "post_correction") and body.ac_no is not None:
                active_job = await find_active_ac_gis_job(s, ac_no=body.ac_no)
                if active_job and body.scope_type == "ac":
                    return {**serialize(active_job), "deduplicated": True}

            job = await _queue.enqueue(
                s,
                requested_by=actor_id(actor),
                scope_type=body.scope_type,
                ac_no=body.ac_no,
                district_code=body.district_code,
                audit_id=body.audit_id,
                idempotency_key=body.idempotency_key
                or (
                    f"ac-{body.ac_no}"
                    if body.scope_type == "ac" and body.ac_no is not None
                    else None
                ),
                priority=body.priority,
                ai_mode=body.ai_mode,
                ai_provider=body.ai_provider,
                ai_model=body.ai_model,
                payload=payload,
            )
            await record_admin_audit(
                s,
                acting_root_admin=actor,
                action="GIS_JOB_ENQUEUE",
                entity_type="gis_job",
                entity_id=str(job["job_id"]),
                updated_value={
                    "scope_type": body.scope_type,
                    "ac_no": body.ac_no,
                    "district_code": body.district_code,
                    "ai_mode": body.ai_mode,
                    "ai_provider": body.ai_provider,
                    "audit_id": str(body.audit_id) if body.audit_id else None,
                    "cluster_id": body.cluster_id,
                },
                reason=f"Submitted GIS job ({body.scope_type})",
            )
        notify_outbox_relay()
        return job
    except IntegrityError as exc:
        db_conflict(exc)


@router.get("/jobs")
async def list_jobs(
    status: str | None = None,
    scope_type: str | None = None,
    ac_no: int | None = Query(default=None, gt=0),
    district_code: int | None = Query(default=None, gt=0),
    parent_only: bool = True,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    rt=Depends(orch_runtime),
):
    async with rt.read_only_session() as s:
        where = """
          (CAST(:status AS text) IS NULL OR status = :status)
          AND (CAST(:scope_type AS text) IS NULL OR scope_type = :scope_type)
          AND (CAST(:ac_no AS bigint) IS NULL OR ac_no = :ac_no)
          AND (CAST(:district_code AS bigint) IS NULL OR district_code = :district_code)
          AND (NOT :parent_only OR parent_job_id IS NULL)
        """
        params = dict(status=status, scope_type=scope_type, ac_no=ac_no, district_code=district_code, parent_only=parent_only)
        total = await s.scalar(text(f"SELECT count(*) FROM public.gis_jobs WHERE {where}"), params)
        data = await rows(
            s,
            f"SELECT * FROM public.gis_jobs WHERE {where} ORDER BY created_at DESC LIMIT :limit OFFSET :offset",
            **params,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return {"items": [serialize(r) for r in data], "total": total, "page": page, "page_size": page_size}


@router.get("/jobs/{job_id}")
async def get_job(job_id: UUID, rt=Depends(orch_runtime)):
    async with rt.read_only_session() as s:
        job = await one(s, "SELECT * FROM public.gis_jobs WHERE job_id=:id", id=job_id)
        if not job:
            raise HTTPException(404, "GIS job not found")
        children = await rows(s, "SELECT * FROM public.gis_jobs WHERE parent_job_id=:id ORDER BY ac_no, created_at", id=job_id)
        return {**serialize(job), "children": [serialize(c) for c in children]}


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: UUID, rt=Depends(orch_runtime), actor=Depends(require_root_admin)):
    async with rt.transaction() as s:
        cur = await one(s, "SELECT * FROM public.gis_jobs WHERE job_id=:id FOR UPDATE", id=job_id)
        if not cur:
            raise HTTPException(404, "GIS job not found")
        if cur["status"] in ("completed", "failed", "cancelled"):
            return serialize(cur)
        row = await one(
            s,
            """
            UPDATE public.gis_jobs
            SET cancel_requested = true,
                status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END,
                phase = CASE WHEN status = 'queued' THEN 'Cancelled by Root Admin' ELSE 'Cancellation requested' END,
                finished_at = CASE WHEN status = 'queued' THEN now() ELSE finished_at END
            WHERE job_id = :id
            RETURNING *
            """,
            id=job_id,
        )
        await s.execute(
            text(
                "UPDATE public.gis_jobs SET cancel_requested=true, "
                "status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END "
                "WHERE parent_job_id=:id AND status IN ('queued','running')"
            ),
            {"id": job_id},
        )
        await record_admin_audit(
            s,
            acting_root_admin=actor,
            action="GIS_JOB_CANCEL",
            entity_type="gis_job",
            entity_id=str(job_id),
            updated_value={"status": row["status"]},
            reason="Root Admin cancelled GIS job",
        )
        return serialize(row)


@router.post("/jobs/{job_id}/retry")
async def retry_job(job_id: UUID, rt=Depends(orch_runtime), actor=Depends(require_root_admin)):
    async with rt.transaction() as s:
        cur = await one(s, "SELECT * FROM public.gis_jobs WHERE job_id=:id FOR UPDATE", id=job_id)
        if not cur:
            raise HTTPException(404, "GIS job not found")
        if cur["status"] not in ("failed", "cancelled"):
            raise HTTPException(409, "Only failed or cancelled jobs can be retried")
        row = await one(
            s,
            """
            UPDATE public.gis_jobs
            SET status = 'queued',
                cancel_requested = false,
                next_run_at = now(),
                max_attempts = GREATEST(max_attempts, attempt + 1),
                lease_id = NULL,
                lease_expires_at = NULL,
                phase = 'Queued for retry',
                error = NULL,
                finished_at = NULL
            WHERE job_id = :id
            RETURNING *
            """,
            id=job_id,
        )
        await record_admin_audit(
            s,
            acting_root_admin=actor,
            action="GIS_JOB_RETRY",
            entity_type="gis_job",
            entity_id=str(job_id),
            updated_value={"attempt": row["attempt"]},
            reason="Root Admin retried GIS job",
        )
        return serialize(row)


# ---- Verified Cross-District Exception Management ----

@router.get("/exceptions")
async def list_exceptions(
    ac_no: int | None = Query(default=None, gt=0),
    active_only: bool = True,
    exception_type: str | None = Query(default=None, max_length=80),
    district_code: int | None = Query(default=None, gt=0),
    q: str = Query(default="", max_length=100),
    rt=Depends(orch_runtime),
):
    async with rt.read_only_session() as s:
        where = """
          (CAST(:ac AS bigint) IS NULL OR e.ac_no = :ac)
          AND (NOT :active_only OR e.active = true)
          AND (CAST(:exception_type AS text) IS NULL OR e.exception_type = :exception_type)
          AND (CAST(:district_code AS bigint) IS NULL OR e.district_code = :district_code)
          AND (
            CAST(:q AS text) = ''
            OR e.reason ILIKE :q_like
            OR a.name ILIKE :q_like
            OR d.name ILIKE :q_like
            OR e.exception_type ILIKE :q_like
          )
        """
        data = await rows(
            s,
            f"""
            SELECT e.*, a.name AS ac_name, d.name AS district_name, ra.username AS approved_username
            FROM public.gis_verified_exceptions e
            JOIN public.ac a ON a.ac_no = e.ac_no
            JOIN public.districts d ON d.district_code = e.district_code
            LEFT JOIN public.root_admins ra ON ra.root_admin_id = e.approved_by
            WHERE {where}
            ORDER BY e.created_at DESC
            """,
            ac=ac_no,
            active_only=active_only,
            exception_type=exception_type,
            district_code=district_code,
            q=q or "",
            q_like=f"%{q}%",
        )
        return {"items": [serialize(r) for r in data]}


@router.post("/exceptions", status_code=201)
async def create_exception(body: ExceptionCreateRequest, rt=Depends(orch_runtime), actor=Depends(require_root_admin)):
    async with rt.transaction() as s:
        ac_snap = await ac_snapshot(s, body.ac_no)
        if not ac_snap:
            raise HTTPException(404, "AC not found")
        dist_row = await one(
            s,
            """
            SELECT d.district_code,
                   encode(sha256(convert_to(row_to_json(d)::text,'UTF8')),'hex') AS fingerprint,
                   CASE WHEN a.gis_boundary IS NOT NULL AND d.gis_boundary IS NOT NULL
                        THEN ST_Area(ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography)/1e6
                        ELSE 0.0 END AS outside_km2
            FROM public.ac a
            JOIN public.districts d ON d.district_code = :dc
            WHERE a.ac_no = :ac
            """,
            ac=body.ac_no,
            dc=body.district_code,
        )
        if not dist_row:
            raise HTTPException(404, "District not found")

        exc_id = uuid4()
        row = (
            await s.execute(
                insert(VE)
                .values(
                    exception_id=exc_id,
                    ac_no=body.ac_no,
                    district_code=body.district_code,
                    exception_type=body.exception_type,
                    ac_geometry_fingerprint=ac_snap["fingerprint"],
                    district_geometry_fingerprint=dist_row["fingerprint"],
                    area_km2=round(float(dist_row["outside_km2"] or 0.0), 4),
                    evidence_refs=body.evidence_refs,
                    reason=body.reason,
                    approved_by=actor_id(actor),
                    active=True,
                )
                .returning(VE)
            )
        ).mappings().one()
        await record_admin_audit(
            s,
            acting_root_admin=actor,
            action="GIS_VERIFIED_EXCEPTION_CREATE",
            entity_type="gis_verified_exception",
            entity_id=str(exc_id),
            updated_value={"ac_no": body.ac_no, "district_code": body.district_code, "area_km2": float(row["area_km2"])},
            reason=body.reason,
        )
        return serialize(row)


@router.post("/exceptions/{exception_id}/revoke")
async def revoke_exception(exception_id: UUID, body: ReasonBody, rt=Depends(orch_runtime), actor=Depends(require_root_admin)):
    async with rt.transaction() as s:
        cur = await one(s, "SELECT * FROM public.gis_verified_exceptions WHERE exception_id=:id FOR UPDATE", id=exception_id)
        if not cur:
            raise HTTPException(404, "Verified exception not found")
        if not cur["active"]:
            return serialize(cur)
        row = (
            await s.execute(
                update(VE)
                .where(VE.c.exception_id == exception_id)
                .values(active=False, revoked_at=utcnow(), revoked_by=actor_id(actor))
                .returning(VE)
            )
        ).mappings().one()
        await record_admin_audit(
            s,
            acting_root_admin=actor,
            action="GIS_VERIFIED_EXCEPTION_REVOKE",
            entity_type="gis_verified_exception",
            entity_id=str(exception_id),
            updated_value={"ac_no": row["ac_no"], "active": False},
            reason=body.reason,
        )
        return serialize(row)


# ---- P2–P7 clusters / investigations / boundary versions ----

@router.get("/clusters")
async def list_clusters(
    audit_id: UUID = Query(...),
    ac_no: int = Query(gt=0),
    strategy: str | None = Query(default=None, max_length=80),
    severity: str | None = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    rt=Depends(orch_runtime),
):
    async with rt.read_only_session() as s:
        await scoped_audit(s, audit_id, ac_no)
        where = """
          audit_id=:audit_id AND ac_no=:ac
          AND (CAST(:strategy AS text) IS NULL OR strategy=:strategy)
          AND (CAST(:severity AS text) IS NULL OR severity=:severity)
        """
        params = dict(audit_id=audit_id, ac=ac_no, strategy=strategy, severity=severity)
        total = await s.scalar(
            text(f"SELECT count(*) FROM public.gis_anomaly_clusters WHERE {where}"),
            params,
        )
        data = await rows(
            s,
            f"""
            SELECT cluster_id, audit_id, ac_no, strategy, issue_ids, issue_fingerprints,
                   entity_ids, probable_root_causes, severity, classification,
                   evidence_fingerprint, summary, details, created_at
            FROM public.gis_anomaly_clusters
            WHERE {where}
            ORDER BY created_at DESC
            LIMIT :limit OFFSET :offset
            """,
            **params,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return {"items": [serialize(r) for r in data], "total": total, "page": page, "page_size": page_size}


@router.get("/clusters/{cluster_id}")
async def get_cluster(
    cluster_id: str,
    ac_no: int = Query(gt=0),
    rt=Depends(orch_runtime),
):
    async with rt.read_only_session() as s:
        row = await one(
            s,
            "SELECT * FROM public.gis_anomaly_clusters WHERE cluster_id=:id AND ac_no=:ac",
            id=cluster_id,
            ac=ac_no,
        )
        if not row:
            raise HTTPException(404, "Anomaly cluster not found")
        return serialize(row)


@router.post("/investigations", status_code=202)
async def create_investigation(
    body: InvestigationCreateRequest,
    rt=Depends(orch_runtime),
    actor=Depends(require_root_admin),
):
    try:
        async with rt.transaction() as s:
            await scoped_audit(s, body.audit_id, body.ac_no)
            if body.cluster_id:
                cluster = await one(
                    s,
                    "SELECT cluster_id FROM public.gis_anomaly_clusters "
                    "WHERE cluster_id=:id AND audit_id=:audit_id AND ac_no=:ac",
                    id=body.cluster_id,
                    audit_id=body.audit_id,
                    ac=body.ac_no,
                )
                if not cluster:
                    raise HTTPException(404, "Anomaly cluster not found for audit/AC")
            scope = "cluster_investigation" if body.cluster_id and not body.issue_ids else "investigation"
            job = await _queue.enqueue(
                s,
                requested_by=actor_id(actor),
                scope_type=scope,
                ac_no=body.ac_no,
                audit_id=body.audit_id,
                idempotency_key=body.idempotency_key,
                priority=body.priority,
                ai_mode=body.ai_mode,
                ai_provider=body.ai_provider,
                ai_model=body.ai_model,
                payload={
                    "audit_id": str(body.audit_id),
                    "cluster_id": body.cluster_id,
                    "issue_ids": [str(i) for i in body.issue_ids],
                    "path_hint": body.path_hint,
                },
            )
            await record_admin_audit(
                s,
                acting_root_admin=actor,
                action="GIS_INVESTIGATION_ENQUEUE",
                entity_type="gis_job",
                entity_id=str(job["job_id"]),
                updated_value={
                    "scope_type": scope,
                    "ac_no": body.ac_no,
                    "audit_id": str(body.audit_id),
                    "cluster_id": body.cluster_id,
                    "issue_count": len(body.issue_ids),
                },
                reason="Queued GIS integrity investigation",
            )
            return job
    except IntegrityError as exc:
        db_conflict(exc)


@router.get("/investigations")
async def list_investigations(
    audit_id: UUID | None = None,
    ac_no: int | None = Query(default=None, gt=0),
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    rt=Depends(orch_runtime),
):
    async with rt.read_only_session() as s:
        where = """
          (CAST(:audit_id AS uuid) IS NULL OR audit_id = :audit_id)
          AND (CAST(:ac_no AS bigint) IS NULL OR ac_no = :ac_no)
          AND (CAST(:status AS text) IS NULL OR status = :status)
        """
        params = dict(audit_id=audit_id, ac_no=ac_no, status=status)
        total = await s.scalar(text(f"SELECT count(*) FROM public.gis_investigations WHERE {where}"), params)
        data = await rows(
            s,
            f"""
            SELECT investigation_id, audit_id, ac_no, job_id, cluster_id, issue_ids, path, status,
                   evidence_fingerprint, config_fingerprint, result, proposal, missing_evidence,
                   ai_run_id, error, requested_by, created_at, started_at, finished_at
            FROM public.gis_investigations
            WHERE {where}
            ORDER BY created_at DESC
            LIMIT :limit OFFSET :offset
            """,
            **params,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return {"items": [serialize(r) for r in data], "total": total, "page": page, "page_size": page_size}


@router.get("/investigations/{investigation_id}")
async def get_investigation(investigation_id: UUID, rt=Depends(orch_runtime)):
    async with rt.read_only_session() as s:
        row = await one(
            s,
            "SELECT * FROM public.gis_investigations WHERE investigation_id=:id",
            id=investigation_id,
        )
        if not row:
            raise HTTPException(404, "Investigation not found")
        return serialize(row)


@router.post("/investigations/{investigation_id}/proposal", status_code=201)
async def proposal_from_investigation(
    investigation_id: UUID,
    body: InvestigationProposalRequest,
    rt=Depends(orch_runtime),
    actor=Depends(require_root_admin),
):
    async with rt.read_only_session() as s:
        inv = await one(
            s,
            "SELECT * FROM public.gis_investigations WHERE investigation_id=:id",
            id=investigation_id,
        )
        if not inv:
            raise HTTPException(404, "Investigation not found")
        if int(inv["ac_no"]) != int(body.ac_no):
            raise HTTPException(409, "Investigation AC does not match request ac_no")
        if inv.get("status") not in ("completed", "succeeded", "done"):
            raise HTTPException(409, "Investigation must be completed before generating a plan preview")
        proposal = inv.get("proposal") or {}
        if not isinstance(proposal, dict) or not proposal.get("proposal_kind"):
            raise HTTPException(409, "Investigation has no typed correction proposal")
        eligibility = str(proposal.get("eligibility") or "")
        if eligibility in ("blocked", "insufficient_evidence"):
            raise HTTPException(
                409,
                f"Proposal eligibility '{eligibility}' cannot create an executable plan preview",
            )

        issue_ids_raw = proposal.get("affected_issue_ids") or inv.get("issue_ids") or []
        try:
            issue_ids = [UUID(str(i)) for i in issue_ids_raw]
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "Investigation proposal has invalid affected_issue_ids") from exc
        if not issue_ids:
            raise HTTPException(422, "Investigation proposal has no affected issues")

        expected = proposal.get("expected_changes") or {}
        note = proposal.get("confidence_note") or "Investigation-backed correction plan preview"
        reason = str(note)
        if len(reason) < 20:
            reason = f"{reason} — generated from completed GIS integrity investigation."
        reason = reason[:4000]

        preview_kwargs: dict[str, Any] = {
            "ac_no": body.ac_no,
            "audit_id": inv["audit_id"],
            "kind": proposal["proposal_kind"],
            "issue_ids": issue_ids,
            "reason": reason,
            "investigation_id": investigation_id,
            "cluster_id": inv.get("cluster_id") or proposal.get("cluster_id"),
            "allow_preview_only": eligibility != "executable",
            "evidence_refs": None,
        }
        if expected.get("canonical_source_oid"):
            preview_kwargs["canonical_source_oid"] = int(expected["canonical_source_oid"])
        if expected.get("replacement_geojson"):
            preview_kwargs["replacement_geojson"] = expected["replacement_geojson"]
        if expected.get("allow_major_area_change") is not None:
            preview_kwargs["allow_major_area_change"] = bool(expected["allow_major_area_change"])
        if expected.get("orphan_kind"):
            preview_kwargs["orphan_kind"] = expected["orphan_kind"]
        if expected.get("source_village_id"):
            preview_kwargs["source_village_id"] = int(expected["source_village_id"])
        if expected.get("action"):
            preview_kwargs["action"] = expected["action"]
        if expected.get("target_vil_lgd"):
            preview_kwargs["target_vil_lgd"] = int(expected["target_vil_lgd"])
        if expected.get("items"):
            preview_kwargs["items"] = expected["items"]
        if expected.get("provenance"):
            preview_kwargs["provenance"] = expected["provenance"]
        if expected.get("entity_id"):
            preview_kwargs["entity_id"] = int(expected["entity_id"])
        if expected.get("village_id"):
            preview_kwargs["village_id"] = int(expected["village_id"])
        supporting = proposal.get("supporting_evidence_ids") or []
        if supporting:
            preview_kwargs["evidence_refs"] = [
                EvidenceRef(
                    evidence_id=str(eid),
                    trust_level="verified_internal",
                    source_type="investigation",
                )
                for eid in supporting[:50]
            ]

        try:
            preview_body = Preview(**preview_kwargs)
        except Exception as exc:
            raise HTTPException(422, f"Unable to build plan preview from investigation proposal: {exc}") from exc

    return await corrections.preview(rt, actor, preview_body)


@router.get("/boundary-versions")
async def list_boundary_versions(
    ac_no: int = Query(gt=0),
    objectid: int | None = Query(default=None, gt=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    rt=Depends(orch_runtime),
):
    async with rt.read_only_session() as s:
        where = "ac_no = :ac AND (CAST(:objectid AS bigint) IS NULL OR objectid = :objectid)"
        params = dict(ac=ac_no, objectid=objectid)
        total = await s.scalar(
            text(f"SELECT count(*) FROM public.village_boundary_versions WHERE {where}"),
            params,
        )
        data = await rows(
            s,
            f"""
            SELECT version_id, objectid, ac_no, version_no, change_type, plan_id,
                   geometry_fingerprint, validation_outcome, acting_root_admin_id,
                   acting_username, created_at,
                   (gis_object IS NOT NULL) AS has_geometry
            FROM public.village_boundary_versions
            WHERE {where}
            ORDER BY objectid, version_no DESC
            LIMIT :limit OFFSET :offset
            """,
            **params,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return {"items": [serialize(r) for r in data], "total": total, "page": page, "page_size": page_size}


@router.get("/ac-boundary-versions")
async def list_ac_boundary_versions_paged(
    ac_no: int = Query(gt=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    rt=Depends(orch_runtime),
):
    async with rt.read_only_session() as s:
        where = "ac_no = :ac"
        params = dict(ac=ac_no)
        total = await s.scalar(
            text(f"SELECT count(*) FROM public.ac_boundary_versions WHERE {where}"),
            params,
        )
        data = await rows(
            s,
            f"""
            SELECT version_id, ac_no, version_no, change_type, plan_id,
                   acting_root_admin_id, acting_username, created_at,
                   encode(ST_AsEWKB(gis_boundary), 'hex') AS ewkb_hex,
                   ST_SRID(gis_boundary) AS srid,
                   (gis_boundary IS NOT NULL) AS has_geometry
            FROM public.ac_boundary_versions
            WHERE {where}
            ORDER BY version_no DESC
            LIMIT :limit OFFSET :offset
            """,
            **params,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        items = []
        for r in data:
            row = dict(r)
            ewkb = row.pop("ewkb_hex", None)
            srid = row.pop("srid", None)
            created_at = row.get("created_at")
            items.append(
                {
                    "version_id": str(row["version_id"]) if row.get("version_id") is not None else None,
                    "ac_no": int(row["ac_no"]),
                    "entity_type": "ac",
                    "entity_id": int(row["ac_no"]),
                    "version_no": int(row["version_no"]),
                    "change_type": row.get("change_type"),
                    "plan_id": str(row["plan_id"]) if row.get("plan_id") is not None else None,
                    "geometry_fingerprint": compute_geometry_fingerprint(ewkb, srid=srid),
                    "validation_outcome": {},
                    "actor": row.get("acting_username")
                    or (str(row["acting_root_admin_id"]) if row.get("acting_root_admin_id") is not None else None),
                    "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else created_at,
                    "has_geometry": bool(row.get("has_geometry")),
                }
            )
        return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/boundary-versions/compare")
async def compare_boundary_versions_endpoint(
    entity_type: Literal["village_boundary", "ac"] = Query(...),
    ac_no: int = Query(gt=0),
    from_version: int = Query(ge=1),
    to_version: int = Query(ge=1),
    objectid: int | None = Query(default=None, gt=0),
    rt=Depends(orch_runtime),
):
    async with rt.read_only_session() as s:
        return await compare_bv(
            s,
            entity_type=entity_type,
            ac_no=ac_no,
            from_version=from_version,
            to_version=to_version,
            objectid=objectid,
        )


@router.get("/boundaries/{objectid}/versions")
async def list_village_boundary_versions_by_oid(
    objectid: int,
    limit: int = Query(default=50, ge=1, le=200),
    rt=Depends(orch_runtime),
    _actor=Depends(require_root_admin),
):
    async with rt.read_only_session() as s:
        items = await list_bv(s, entity_type="village_boundary", entity_id=objectid, limit=limit)
        return {"items": items, "objectid": objectid}


@router.get("/ac/{ac_no}/versions")
async def list_ac_boundary_versions(
    ac_no: int,
    limit: int = Query(default=50, ge=1, le=200),
    rt=Depends(orch_runtime),
    _actor=Depends(require_root_admin),
):
    async with rt.read_only_session() as s:
        items = await list_bv(s, entity_type="ac", entity_id=ac_no, limit=limit)
        return {"items": items, "ac_no": ac_no}
