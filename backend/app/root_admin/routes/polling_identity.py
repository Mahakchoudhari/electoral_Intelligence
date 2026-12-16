"""Root Admin Polling Identity HTTP API — separate from GIS geometry repairs."""
from __future__ import annotations

import logging
import json
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..services.polling_identity import corrections
from ..services.polling_identity.analysis import analyze_ac_proposals, count_scope_eligible, latest_completed_job_id
from ..services.polling_identity.ai import ai_public_config
from ..services.polling_identity import defaults as correction_defaults
from ..services.polling_identity.ai_contract import V2_PROMPT_VERSION
from ..services.polling_identity.audit import scan_ac
from ..services.polling_identity.ai_retry import assert_retryable_proposal

from ..services.polling_identity.scan_summary import summarize_findings
from ..services.polling_identity.common import (
    actor_id,
    ensure_schema,
    one,
    rows,
    serialize,
    serialize_job_summary,
)
from ...job_infra.dispatch_relay import notify_outbox_relay
from ..services.polling_identity.queue import get_identity_queue

router = APIRouter(prefix="/polling-identity", tags=["Polling Identity"])
_queue = get_identity_queue()
logger = logging.getLogger("electoral_intelligence.polling_identity_routes")


def _resolve_provider_model(
    ai_mode: str,
    ai_provider: str | None,
    ai_model: str | None,
) -> tuple[str | None, str | None]:
    selected_provider = ai_provider or (correction_defaults.PROVIDER if ai_mode == "adaptive_ai" else None)
    cleaned_model = ai_model.strip() if isinstance(ai_model, str) and ai_model.strip() else None
    if cleaned_model is not None:
        return selected_provider, cleaned_model
    if selected_provider is None:
        return None, None
    providers_cfg = (ai_public_config().get("providers") or {})
    if selected_provider == "openai":
        default_model = (
            correction_defaults.MODEL
            if ai_mode == "adaptive_ai"
            else providers_cfg.get("openai", {}).get("model") or correction_defaults.MODEL
        )
        return selected_provider, default_model
    if selected_provider == "gemini":
        default_model = providers_cfg.get("gemini", {}).get("model") or "gemini-2.5-flash"
        return selected_provider, default_model
    return selected_provider, None


def public_identity_job(row):
    data = serialize(dict(row))
    payload = dict(data.get("payload") or {})
    v1 = payload.pop("ai_checkpoints", {})
    v2 = payload.pop("ai_v2_checkpoints", {})
    failures = payload.pop("ai_v2_failures", {})
    payload.pop("ai_v2_cursor", None)
    data["payload"] = payload
    if isinstance(data.get("result"), dict):
        result = dict(data["result"])
        result.pop("provider_diagnostics", None)
        data["result"] = result
    data["checkpoint_records"] = (len(v1) if isinstance(v1, dict) else 0) + (len(v2) if isinstance(v2, dict) else 0)
    data["failed_station_count"] = len(failures) if isinstance(failures, dict) else 0
    return data


class JobCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_type: Literal["ac", "district"] = "ac"
    ac_no: int | None = Field(default=None, gt=0, le=2147483647)
    district_code: int | None = Field(default=None, gt=0, le=2147483647)
    ai_mode: Literal["deterministic", "hybrid", "full_ai", "ai_first", "deep_ai", "adaptive_ai"] = correction_defaults.STRATEGY
    batch_size: int = Field(default=correction_defaults.MAX_BATCH_SIZE, ge=1, le=50)
    max_tokens: int = Field(default=correction_defaults.MAX_TOKENS, ge=1000, le=10000000)
    max_cost_usd: float = Field(default=correction_defaults.MAX_COST_USD, gt=0, le=100)
    deadline_seconds: int = Field(default=correction_defaults.DEADLINE_SECONDS, ge=30, le=86400)
    ai_provider: Literal["gemini", "openai"] | None = None
    ai_model: str | None = Field(default=None, max_length=120)
    priority: int = Field(default=100, ge=1, le=1000)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.scope_type == "ac" and self.ac_no is None:
            raise ValueError("ac_no is required for scope_type='ac'")
        if self.scope_type == "district" and self.district_code is None:
            raise ValueError("district_code is required for scope_type='district'")
        return self


class ProposalBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ac_no: int = Field(gt=0, le=2147483647)
    proposal_ids: list[UUID] = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=10, max_length=4000)
    confirmation: str = Field(default="", max_length=80)


class ProposalAiRetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ai_provider: Literal["gemini", "openai"] | None = None
    ai_model: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=2000)


class ProposalEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=10, max_length=2000)


@router.patch("/proposals/{proposal_id}")
async def edit_proposal(proposal_id: UUID, body: ProposalEditRequest, actor=Depends(require_root_admin), session: AsyncSession = Depends(get_database_session)):
    await ensure_schema(session)
    result = await corrections.edit_draft(session, proposal_id=proposal_id, value=body.value, reason=body.reason, actor=actor)
    await session.commit()
    return result


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ac_no: int = Field(gt=0, le=2147483647)
    proposal_ids: list[UUID] = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=10, max_length=4000)


class RevalidateRejectedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ac_no: int | None = Field(default=None, gt=0, le=2147483647)
    proposal_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=200)
    dry_run: bool = True
    include_conflicted_drafts: bool = False
    reason: str = Field(
        default="Revalidate proposals rejected by AC-wide duplicate validation",
        min_length=10,
        max_length=4000,
    )


class ApplyAcRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ac_no: int = Field(gt=0, le=2147483647)
    mode: Literal["approve_and_apply", "apply_approved"] = "approve_and_apply"
    reason: str = Field(min_length=10, max_length=4000)
    confirmation: str = Field(min_length=1, max_length=80)
    job_id: UUID | None = None
    kind: str | None = Field(default=None, max_length=64)
    encoding_filter: str | None = Field(default=None, max_length=64)


@router.get("/config")
async def get_config(actor=Depends(require_root_admin)) -> dict[str, Any]:
    return {
        "ai": ai_public_config(),
        "processing_modes": ["adaptive_ai", "deterministic", "ai_first", "deep_ai", "hybrid", "full_ai"],
        "recommended_mode": correction_defaults.STRATEGY,
        "default_batch_size": correction_defaults.MAX_BATCH_SIZE,
        "correction_defaults": correction_defaults.public_defaults(),
        "confirmation": {
            "apply": "APPLY AC {ac_no}",
            "rollback": "ROLLBACK AC {ac_no}",
        },
        "approval_ttl_minutes": corrections.APPROVAL_TTL_MINUTES,
        "apply_job_behavior": {
            "skips_already_applied": True,
            "refreshes_approval_on_enqueue": True,
            "per_proposal_transactions": True,
        },
        "retry_ai_runs_on": "dedicated_worker",
        "proposal_kinds": sorted(corrections.PROPOSAL_KINDS),
    }


@router.get("/scan/{ac_no}")
async def preview_scan(
    ac_no: int,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    findings = await scan_ac(session, ac_no=ac_no)
    return {
        "ac_no": ac_no,
        "count": len(findings),
        "summary": summarize_findings(findings),
        "findings": findings[:500],
    }


@router.get("/ac/{ac_no}/station-count")
async def station_count(ac_no: int, actor=Depends(require_root_admin), session: AsyncSession = Depends(get_database_session)):
    count = await one(session, "SELECT count(*) AS total_records FROM public.polling_stations WHERE ac_no=:ac", ac=ac_no)
    return {"ac_no": ac_no, "total_records": int(count["total_records"] or 0)}


@router.post("/jobs", status_code=202)
async def create_job(
    body: JobCreateRequest,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    selected_provider, selected_model = _resolve_provider_model(body.ai_mode, body.ai_provider, body.ai_model)
    requested_batch_size = (correction_defaults.LEGACY_MAX_BATCH_SIZE
                            if body.ai_mode != "adaptive_ai" and "batch_size" not in body.model_fields_set
                            else body.batch_size)
    job = await _queue.enqueue(
        session,
        requested_by=actor_id(actor),
        scope_type=body.scope_type,
        ac_no=body.ac_no,
        district_code=body.district_code,
        idempotency_key=body.idempotency_key,
        priority=body.priority,
        ai_mode="full_ai" if body.ai_mode in ("ai_first", "deep_ai", "adaptive_ai") else body.ai_mode,
        ai_provider=selected_provider,
        ai_model=selected_model,
        payload={"source": "root_admin_ui", "processing_mode": body.ai_mode,
                 **({"interpretation_contract": "v2", "prompt_version": V2_PROMPT_VERSION}
                    if body.ai_mode == "adaptive_ai" else {}),
                 "batch_size": min(requested_batch_size, correction_defaults.MAX_BATCH_SIZE)
                    if body.ai_mode == "adaptive_ai" else requested_batch_size,
                 "max_tokens": body.max_tokens, "max_cost_usd": body.max_cost_usd, "deadline_seconds": body.deadline_seconds},
    )
    await session.commit()
    notify_outbox_relay()
    return job


_JOB_LIST_SUMMARY_SELECT = """
        job_id, status, cancel_requested, progress, phase,
        ac_no, scope_type, created_at, heartbeat_at, finished_at
        """


@router.get("/jobs")
async def list_jobs(
    ac_no: int | None = Query(default=None, gt=0),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    summary: bool = Query(
        default=False,
        description="Return slim rows for UI polling (no payload/result/error/lease fields).",
    ),
    active_only: bool = Query(
        default=False,
        description="Only queued/running jobs (for lightweight progress polling).",
    ),
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    clauses = ["1=1"]
    params: dict[str, Any] = {"lim": limit}
    if ac_no is not None:
        clauses.append("ac_no = :ac")
        params["ac"] = ac_no
    if active_only:
        clauses.append("status IN ('queued', 'running')")
    elif status_filter:
        clauses.append("status = :st")
        params["st"] = status_filter
    columns = _JOB_LIST_SUMMARY_SELECT if summary else "*"
    to_json = serialize_job_summary if summary else public_identity_job
    found = await rows(
        session,
        f"""
        SELECT {columns} FROM public.polling_identity_jobs
        WHERE {' AND '.join(clauses)}
        ORDER BY created_at DESC
        LIMIT :lim
        """,
        **params,
    )
    return {"items": [to_json(dict(r)) for r in found]}


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: UUID,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    row = await one(session, "SELECT * FROM public.polling_identity_jobs WHERE job_id=:jid", jid=job_id)
    if not row:
        raise HTTPException(404, "Job not found")
    return public_identity_job(dict(row))


class ResumeJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_cost_usd: float | None = Field(default=None, gt=0, le=100)
    ai_provider: Literal["gemini", "openai"] | None = None
    ai_model: str | None = Field(default=None, max_length=120)


@router.post("/jobs/{job_id}/resume", status_code=202)
async def resume_job(job_id: UUID, body: ResumeJobRequest | None = None, actor=Depends(require_root_admin), session: AsyncSession = Depends(get_database_session)):
    await ensure_schema(session)
    current = await one(session, "SELECT * FROM public.polling_identity_jobs WHERE job_id=:jid FOR UPDATE", jid=job_id)
    if not current:
        raise HTTPException(404, "Job not found")
    if current["status"] not in ("failed", "cancelled", "queued"):
        raise HTTPException(409, "Only stopped or waiting jobs can resume")
    payload = current.get("payload") or {}
    processing_mode = payload.get("processing_mode")
    if processing_mode not in ("ai_first", "deep_ai", "adaptive_ai"):
        raise HTTPException(409, "Resume is supported for checkpointed AI scans")
    if body and body.max_cost_usd is not None:
        if current["status"] != "failed" or "budget limit reached" not in (current.get("phase") or "").lower():
            raise HTTPException(409, "Budget can only be increased for a budget-paused job")
        if body.max_cost_usd <= float(payload.get("max_cost_usd", correction_defaults.MAX_COST_USD)):
            raise HTTPException(422, "New cost limit must exceed the current limit")
        payload["max_cost_usd"] = body.max_cost_usd
    elif "budget limit reached" in (current.get("phase") or "").lower():
        raise HTTPException(409, "Increase the cost limit to resume this job")
    next_provider = current.get("ai_provider")
    next_model = current.get("ai_model")
    if body and (body.ai_provider is not None or body.ai_model is not None):
        target_provider = body.ai_provider or next_provider or correction_defaults.PROVIDER
        cleaned_model = body.ai_model.strip() if isinstance(body.ai_model, str) and body.ai_model.strip() else None
        if cleaned_model is not None:
            next_provider, next_model = target_provider, cleaned_model
        elif body.ai_provider is not None and body.ai_provider != next_provider:
            next_provider, next_model = _resolve_provider_model(processing_mode, target_provider, None)
        else:
            next_provider, next_model = _resolve_provider_model(processing_mode, target_provider, next_model)
    updated = await one(session, "UPDATE public.polling_identity_jobs SET ai_provider=:provider, ai_model=:model, payload=CAST(:payload AS jsonb), status='queued', cancel_requested=false, attempt=0, next_run_at=now(), started_at=now(), finished_at=NULL, error=NULL, phase='Resume requested', dispatch_generation=dispatch_generation+1 WHERE job_id=:jid RETURNING *", jid=job_id, provider=next_provider, model=next_model, payload=json.dumps(payload))
    from ...job_infra.queue_hooks import on_job_enqueued
    await on_job_enqueued(session, domain="polling_identity", job_id=job_id,
        dispatch_generation=int(updated["dispatch_generation"]), ac_no=updated.get("ac_no"))
    from ..services.audit import record_admin_audit
    await record_admin_audit(session, acting_root_admin=actor, action="POLLING_IDENTITY_RESUME",
        entity_type="polling_identity_jobs", entity_id=str(job_id),
        previous_value={"status": current["status"], "ai_provider": current.get("ai_provider"), "ai_model": current.get("ai_model")},
        updated_value={"status": "queued", "ai_provider": next_provider, "ai_model": next_model},
        reason="Admin resumed checkpointed AI scan")
    await session.commit()
    notify_outbox_relay()
    return public_identity_job(updated)


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(
    job_id: UUID,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    row = await one(
        session,
        """
        UPDATE public.polling_identity_jobs
        SET cancel_requested = true,
            phase = CASE WHEN status = 'queued' THEN 'Cancel requested' ELSE phase END,
            status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END,
            finished_at = CASE WHEN status = 'queued' THEN now() ELSE finished_at END
        WHERE job_id = :jid AND status IN ('queued', 'running')
        RETURNING *
        """,
        jid=job_id,
    )
    if not row:
        raise HTTPException(404, "Job not found or not cancellable")
    await session.commit()
    return serialize(dict(row))


@router.get("/proposals")
async def list_proposals(
    ac_no: int | None = Query(default=None, gt=0),
    job_id: UUID | None = None,
    kind: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    needs_review: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    return await corrections.list_proposals(
        session,
        ac_no=ac_no,
        job_id=job_id,
        kind=kind,
        status=status_filter,
        needs_review=needs_review,
        page=page,
        page_size=page_size,
    )


@router.get("/ac/{ac_no}/proposal-breakdown")
async def proposal_breakdown(
    ac_no: int,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    return await analyze_ac_proposals(session, ac_no=ac_no)


@router.get("/proposals/scope-summary")
async def proposal_scope_summary(
    ac_no: int = Query(gt=0),
    job_id: UUID | None = None,
    kind: str | None = None,
    status: str = Query(default="draft"),
    encoding_filter: str | None = Query(default=None, max_length=64),
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    latest = await latest_completed_job_id(session, ac_no)
    counts = await count_scope_eligible(
        session,
        ac_no=ac_no,
        job_id=job_id,
        kind=kind,
        status=status,
        encoding_filter=encoding_filter,
    )
    from ..services.polling_identity.analysis import proposals_has_correction_identity

    dedup_ready = await proposals_has_correction_identity(session)
    return {
        "latest_completed_scan_job_id": latest,
        "deduplication_schema_ready": dedup_ready,
        **counts,
    }


@router.get("/proposals/{proposal_id}")
async def get_proposal(
    proposal_id: UUID,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    return await corrections.get_proposal(session, proposal_id)


@router.post("/proposals/{proposal_id}/retry-ai", status_code=202)
async def retry_proposal_ai(
    proposal_id: UUID,
    body: ProposalAiRetryRequest,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Queue GIS worker job to re-run AI on one draft correction."""
    await ensure_schema(session)
    cfg = ai_public_config()
    if not cfg.get("enabled"):
        raise HTTPException(503, "AI is not enabled for this environment")
    prop = await assert_retryable_proposal(session, proposal_id=proposal_id)
    retry_provider, retry_model = _resolve_provider_model("full_ai", body.ai_provider, body.ai_model)
    job = await _queue.enqueue(
        session,
        requested_by=actor_id(actor),
        scope_type="ac",
        ac_no=int(prop["ac_no"]),
        idempotency_key=f"retry-ai-{proposal_id}",
        priority=25,
        ai_mode="full_ai",
        ai_provider=retry_provider,
        ai_model=retry_model,
        payload={
            "op": "retry_ai",
            "admin_notes": body.notes,
            "proposal_id": str(proposal_id),
            "requested_by_username": str(actor.get("username") or ""),
            "source": "root_admin_ui",
        },
    )
    await session.commit()
    notify_outbox_relay()
    return {
        **job,
        "routing": "dedicated_worker",
        "proposal_id": str(proposal_id),
    }


@router.post("/proposals/approve-scoped")
async def approve_scoped(
    body: ApplyAcRequest,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Approve drafts in optional job/kind scope without applying."""
    await ensure_schema(session)
    corrections.check_apply_confirmation(body.confirmation, body.ac_no)
    count = await corrections.approve_all_drafts_for_ac(
        session,
        actor=actor,
        ac_no=body.ac_no,
        confirmation=body.confirmation.strip(),
        reason=body.reason,
        job_id=body.job_id,
        kind=body.kind,
        encoding_filter=body.encoding_filter,
    )
    await session.commit()
    return {"ac_no": body.ac_no, "approved_count": count}


@router.post("/proposals/apply-ac", status_code=202)
async def enqueue_apply_ac(
    body: ApplyAcRequest,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Queue one worker job to approve (optional) and apply every matching proposal for an AC."""
    await ensure_schema(session)
    corrections.check_apply_confirmation(body.confirmation, body.ac_no)
    approve_drafts_first = body.mode == "approve_and_apply"
    counts = await corrections.count_proposals_for_apply(
        session,
        ac_no=body.ac_no,
        approve_drafts_first=approve_drafts_first,
        job_id=body.job_id,
        kind=body.kind,
        encoding_filter=body.encoding_filter,
    )
    if int(counts.get("to_apply") or 0) == 0:
        raise HTTPException(
            409,
            "No approved proposals left to apply for this AC and filter. "
            "Already-applied rows are skipped automatically — check History or widen the job filter.",
        )

    refreshed = 0
    if not approve_drafts_first:
        refreshed = await corrections.refresh_scope_approval_timestamps(
            session,
            ac_no=body.ac_no,
            job_id=body.job_id,
            kind=body.kind,
            encoding_filter=body.encoding_filter,
        )

    job = await _queue.enqueue(
        session,
        requested_by=actor_id(actor),
        scope_type="ac",
        ac_no=body.ac_no,
        idempotency_key=f"apply-ac-{body.ac_no}",
        priority=40,
        ai_mode="deterministic",
        payload={
            "op": "apply_ac",
            "mode": body.mode,
            "reason": body.reason,
            "confirmation": body.confirmation.strip(),
            "source": "root_admin_ui",
            "requested_by_username": str(actor.get("username") or ""),
            "job_id": str(body.job_id) if body.job_id else None,
            "kind": body.kind,
            "encoding_filter": body.encoding_filter,
        },
    )
    await session.commit()
    notify_outbox_relay()
    return {
        **job,
        "routing": "dedicated_worker",
        "counts": counts,
        "approval_window_refreshed": refreshed,
    }


@router.post("/proposals/approve")
async def approve_proposals(
    body: ProposalBatchRequest,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    result = await corrections.approve(
        session,
        actor=actor,
        proposal_ids=body.proposal_ids,
        ac_no=body.ac_no,
        confirmation=body.confirmation,
        reason=body.reason,
    )
    await session.commit()
    return result


@router.post("/proposals/reject")
async def reject_proposals(
    body: RejectRequest,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    result = await corrections.reject(
        session,
        actor=actor,
        proposal_ids=body.proposal_ids,
        ac_no=body.ac_no,
        reason=body.reason,
    )
    await session.commit()
    return result


@router.post("/proposals/acknowledge-collision")
async def acknowledge_proposal_collisions(
    body: RejectRequest,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    result = await corrections.acknowledge_collision(
        session,
        actor=actor,
        proposal_ids=body.proposal_ids,
        ac_no=body.ac_no,
        reason=body.reason,
    )
    await session.commit()
    return result


@router.post("/proposals/revalidate-rejected")
async def revalidate_rejected_proposals_endpoint(
    body: RevalidateRejectedRequest,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Re-evaluate rejected station-name proposals without rerunning paid AI scans."""
    from ..services.polling_identity.revalidation import revalidate_rejected_proposals

    await ensure_schema(session)
    result = await revalidate_rejected_proposals(
        session,
        ac_no=body.ac_no,
        proposal_ids=body.proposal_ids,
        actor=actor,
        dry_run=body.dry_run,
        include_conflicted_drafts=body.include_conflicted_drafts,
        reason=body.reason,
    )
    if not body.dry_run:
        await session.commit()
    return result


@router.post("/proposals/apply")
async def apply_proposals(
    body: ProposalBatchRequest,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    result = await corrections.apply(
        session,
        actor=actor,
        proposal_ids=body.proposal_ids,
        ac_no=body.ac_no,
        confirmation=body.confirmation,
        reason=body.reason,
    )
    await session.commit()
    return result


@router.post("/proposals/rollback")
async def rollback_proposals(
    body: ProposalBatchRequest,
    actor=Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    await ensure_schema(session)
    result = await corrections.rollback(
        session,
        actor=actor,
        proposal_ids=body.proposal_ids,
        ac_no=body.ac_no,
        confirmation=body.confirmation,
        reason=body.reason,
    )
    await session.commit()
    return result
