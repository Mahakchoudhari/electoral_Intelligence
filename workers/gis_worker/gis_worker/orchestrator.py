"""Dedicated GIS Worker Orchestrator: SKIP LOCKED jobs, heartbeats, process pool, AI & graceful shutdown."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import psutil
from sqlalchemy import insert, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from electoral_db.models import (
    GIS_INTEGRITY_AUDITS_TABLE as A,
    GIS_INTEGRITY_ISSUES_TABLE as I,
    GIS_JOBS_TABLE as J,
    GIS_WORKER_HEARTBEATS_TABLE as WH,
)
from app.root_admin.services.gis_integrity.ai_providers import AiConfig, AiProviderFactory
from app.root_admin.services.gis_integrity.audit import inspect_ac
from app.root_admin.services.gis_integrity.dependency_manifest import (
    clone_issues_to_audit,
    compute_ac_dependency_manifest,
    find_reusable_completed_audit,
)
from app.root_admin.services.gis_integrity.common import one, rows
from app.root_admin.services.gis_integrity.queue import (
    BaseQueueAdapter,
    JobCancelledError,
    LeaseLostError,
    get_queue_adapter,
)
from app.root_admin.services.gis_integrity.reasoning import execute_ai_investigation
from app.root_admin.services.polling_identity.job_runner import execute_claimed_job as execute_identity_job
from app.root_admin.services.polling_identity.queue import get_identity_queue
from .config import WorkerConfig
from .process_pool import SpatialProcessPool

try:
    from app.root_admin.services.gis_integrity.investigation import (
        run_investigation_job as _run_investigation_service,
    )
except ImportError:  # Workstream B module lands asynchronously
    _run_investigation_service = None  # type: ignore[assignment]

try:
    from app.root_admin.services.gis_integrity.clustering import build_and_persist_clusters
except ImportError:
    build_and_persist_clusters = None  # type: ignore[assignment]

from app.job_infra.adaptive_backoff import AdaptiveBackoff
from app.job_infra.dispatch_relay import notify_outbox_relay, outbox_relay_daemon
from app.job_infra.metrics import incr
from app.job_infra.reconciliation import (
    cap_sleep_for_deadline,
    run_maintenance_reconciliation,
    seconds_until_maintenance_deadline,
)
from app.job_infra.settings import get_job_infra_settings
from app.root_admin.services.gis_integrity.job_maintenance import reconcile_exhausted_stale_jobs

from .bullmq_dispatch import start_bullmq_workers, stop_bullmq_workers

BATCH_PARENT_SCOPES = frozenset({"district", "bulk_flagged", "bulk_all"})


class StructuredWorkerLogger:
    def __init__(self, worker_id: str):
        self.worker_id = worker_id
        self._log = logging.getLogger("gis_worker")

    def log(self, level: int, message: str, **fields: Any) -> None:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "worker_id": self.worker_id,
            "message": message,
            **{k: (str(v) if isinstance(v, UUID) else v) for k, v in fields.items() if v is not None},
        }
        self._log.log(level, json.dumps(payload, separators=(",", ":"), default=str))


class GisWorkerOrchestrator:
    """Async orchestrator with bounded DB, spatial ProcessPool, and AI semaphores."""

    def __init__(
        self,
        runtime,
        *,
        config: WorkerConfig | None = None,
        queue: BaseQueueAdapter | None = None,
        ai_factory: AiProviderFactory | None = None,
    ):
        self.runtime = runtime
        self.config = config or WorkerConfig.from_env()
        self.queue = queue or get_queue_adapter()
        self.identity_queue = get_identity_queue()
        self.ai_factory = ai_factory or AiProviderFactory(AiConfig.from_env())
        from collections import OrderedDict
        self.identity_ai_cache = OrderedDict()
        self.process_pool = SpatialProcessPool(max_workers=self.config.process_pool_workers)
        self.spatial_sem = asyncio.Semaphore(self.config.spatial_concurrency)
        self.db_sem = asyncio.Semaphore(self.config.db_concurrency)
        self.stopping = False
        self._shutdown_idle = asyncio.Event()
        self._active_tasks: set[asyncio.Task] = set()
        self._batch_monitors: dict[UUID, asyncio.Task] = {}
        self._process = psutil.Process(os.getpid())
        self._log = StructuredWorkerLogger(self.config.worker_id)

    async def claim_next_job(self, session) -> tuple[str, dict[str, Any]] | tuple[None, None]:
        """
        Domain dispatcher: prefer GIS jobs, then polling_identity jobs.
        Identity handlers never call geometry corrections.
        """
        job = await self.queue.claim(session, worker_id=self.config.worker_id, lease_seconds=self.config.lease_seconds)
        if job is not None:
            return "gis", job
        if await session.scalar(text("SELECT to_regclass('public.gis_integrity_audits') IS NOT NULL")):
            orphan = await one(
                session,
                """
                SELECT a.audit_id, a.ac_no, a.requested_by
                FROM public.gis_integrity_audits a
                WHERE (a.status='queued' OR (a.status='running' AND a.heartbeat_at < now() - interval '90 seconds'))
                  AND NOT EXISTS (SELECT 1 FROM public.gis_jobs j WHERE j.audit_id = a.audit_id)
                ORDER BY a.created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
                """,
            )
            if orphan:
                await self.queue.enqueue(
                    session,
                    requested_by=int(orphan["requested_by"]),
                    scope_type="ac",
                    ac_no=int(orphan["ac_no"]),
                    audit_id=orphan["audit_id"],
                    ai_mode=self.ai_factory.config.mode,
                    ai_provider=self.ai_factory.config.default_provider,
                )
                job = await self.queue.claim(
                    session, worker_id=self.config.worker_id, lease_seconds=self.config.lease_seconds
                )
                if job is not None:
                    return "gis", job
        identity = await self.identity_queue.claim(
            session, worker_id=self.config.worker_id, lease_seconds=self.config.lease_seconds
        )
        if identity is not None:
            return "polling_identity", identity
        return None, None

    async def dispatch_job(self, domain: str, job: dict[str, Any]) -> None:
        if domain == "gis":
            await self.execute_job(job)
            return
        if domain == "polling_identity":
            # Never invoke geometry corrections from identity domain.
            await execute_identity_job(
                self.runtime,
                job,
                queue=self.identity_queue,
                ai_factory=self.ai_factory,
                ai_cache=self.identity_ai_cache,
                lease_seconds=self.config.lease_seconds,
                heartbeat_seconds=self.config.heartbeat_seconds,
                db_sem=self.db_sem,
            )
            return
        raise ValueError(f"unknown worker domain {domain!r}")

    async def upsert_heartbeat(self, status: str = "online") -> None:
        try:
            mem_mb = round(self._process.memory_info().rss / (1024 * 1024), 2)
            cpu_pct = round(self._process.cpu_percent(interval=None), 2)
        except Exception:
            mem_mb, cpu_pct = None, None
        async with self.runtime.transaction() as s:
            if not await s.scalar(text("SELECT to_regclass('public.gis_worker_heartbeats') IS NOT NULL")):
                return
            stmt = pg_insert(WH).values(
                worker_id=self.config.worker_id,
                hostname=self.config.hostname,
                pid=self.config.pid,
                queue_backend=self.queue.backend_name,
                status=status,
                max_spatial_concurrency=self.config.spatial_concurrency,
                max_db_concurrency=self.config.db_concurrency,
                max_ai_concurrency=self.config.ai_concurrency,
                active_jobs=len(self._active_tasks),
                rss_mb=mem_mb,
                cpu_pct=cpu_pct,
                last_heartbeat_at=text("now()"),
                metadata={
                    "job_concurrency": self.config.job_concurrency,
                    "process_pool_workers": self.config.process_pool_workers,
                },
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[WH.c.worker_id],
                set_={
                    "status": stmt.excluded.status,
                    "active_jobs": stmt.excluded.active_jobs,
                    "rss_mb": stmt.excluded.rss_mb,
                    "cpu_pct": stmt.excluded.cpu_pct,
                    "last_heartbeat_at": text("now()"),
                    "metadata": stmt.excluded.metadata,
                },
            )
            await s.execute(stmt)

    async def _compare_audits(self, session, *, prior_audit_id: UUID | None, new_audit_id: UUID) -> dict[str, Any]:
        """Compare issue fingerprints between a prior audit and the new post-correction audit."""
        if prior_audit_id is None:
            return {"prior_audit_id": None, "resolved": [], "persistent": [], "introduced": [], "note": "No prior audit to compare"}
        prior = await rows(
            session,
            "SELECT fingerprint, category, severity, entity_type, entity_id, status "
            "FROM public.gis_integrity_issues WHERE audit_id=:id AND fingerprint IS NOT NULL",
            id=prior_audit_id,
        )
        current = await rows(
            session,
            "SELECT fingerprint, category, severity, entity_type, entity_id, status "
            "FROM public.gis_integrity_issues WHERE audit_id=:id AND fingerprint IS NOT NULL",
            id=new_audit_id,
        )
        prior_fps = {r["fingerprint"]: r for r in prior if r["fingerprint"]}
        current_fps = {r["fingerprint"]: r for r in current if r["fingerprint"]}
        resolved = sorted(set(prior_fps) - set(current_fps))
        introduced = sorted(set(current_fps) - set(prior_fps))
        persistent = sorted(set(prior_fps) & set(current_fps))
        return {
            "prior_audit_id": str(prior_audit_id),
            "new_audit_id": str(new_audit_id),
            "resolved_count": len(resolved),
            "persistent_count": len(persistent),
            "introduced_count": len(introduced),
            "resolved": resolved[:200],
            "persistent": persistent[:200],
            "introduced": introduced[:200],
        }

    async def _run_ac_job(self, job: dict[str, Any]) -> dict[str, Any]:
        job_id = job["job_id"]
        lease_id = job["lease_id"]
        fencing = int(job["fencing_token"])
        ac_no = int(job["ac_no"])
        requested_by = int(job["requested_by"])
        payload = job.get("payload") or {}
        threshold_pct = float(payload.get("threshold_pct") or self.config.mismatch_threshold_pct)
        ai_mode = job.get("ai_mode") or self.ai_factory.config.mode
        ai_provider = job.get("ai_provider")
        ai_model = job.get("ai_model")
        is_post_correction = job.get("scope_type") == "post_correction"
        parent_plan_id = payload.get("parent_plan_id")
        prior_audit_id_raw = payload.get("prior_audit_id")
        prior_audit_id = UUID(str(prior_audit_id_raw)) if prior_audit_id_raw else None
        trigger_source = "post_correction" if is_post_correction else (payload.get("trigger_source") or "job")

        # Ensure linked audit row exists
        audit_id = job.get("audit_id")
        async with self.db_sem, self.runtime.transaction() as s:
            if audit_id is None:
                # Re-use or create gis_integrity_audits row atomically
                existing = await one(
                    s,
                    "SELECT audit_id FROM public.gis_integrity_audits WHERE ac_no=:ac AND status IN ('queued','running') LIMIT 1",
                    ac=ac_no,
                )
                if existing:
                    audit_id = existing["audit_id"]
                    # Stamp post-correction linkage if columns exist
                    await s.execute(
                        text(
                            "UPDATE public.gis_integrity_audits SET trigger_source=:ts, "
                            "parent_plan_id=COALESCE(parent_plan_id, CAST(:pp AS uuid)) "
                            "WHERE audit_id=:id"
                        ),
                        {"ts": trigger_source, "pp": parent_plan_id, "id": audit_id},
                    )
                else:
                    audit_id = uuid4()
                    values = dict(
                        audit_id=audit_id,
                        ac_no=ac_no,
                        requested_by=requested_by,
                        status="running",
                        progress=5,
                        phase="Running via dedicated GIS worker",
                        lease_id=lease_id,
                        heartbeat_at=text("now()"),
                        trigger_source=trigger_source,
                    )
                    if parent_plan_id:
                        values["parent_plan_id"] = UUID(str(parent_plan_id))
                    await s.execute(insert(A).values(**values))
                await s.execute(update(J).where(J.c.job_id == job_id).values(audit_id=audit_id))
            else:
                await s.execute(
                    update(A)
                    .where(A.c.audit_id == audit_id)
                    .values(
                        status="running",
                        lease_id=lease_id,
                        heartbeat_at=text("now()"),
                        progress=5,
                        phase="Claimed by GIS worker",
                        trigger_source=trigger_source,
                        **({"parent_plan_id": UUID(str(parent_plan_id))} if parent_plan_id else {}),
                    )
                )

        async def progress(value: int, phase: str) -> None:
            async with self.db_sem, self.runtime.transaction() as s:
                await self.queue.report_progress(
                    s,
                    job_id=job_id,
                    lease_id=lease_id,
                    fencing_token=fencing,
                    progress=min(75, max(5, int(value * 0.75))),
                    phase=phase,
                )
                await s.execute(
                    update(A)
                    .where(A.c.audit_id == audit_id)
                    .values(progress=min(85, value), phase=phase, heartbeat_at=text("now()"))
                )

        force_full_scan = bool(payload.get("force_full_scan"))
        reuse_enabled = get_job_infra_settings().change_aware_reuse_enabled
        execution_mode = "full"
        manifest: dict[str, Any] = {}
        ai_summary: dict[str, Any] = {}
        reused_issue_count = 0
        async with self.db_sem, self.runtime.transaction() as s:
            manifest = await compute_ac_dependency_manifest(s, ac_no)
            reusable = None
            if reuse_enabled and not force_full_scan and not is_post_correction:
                reusable = await find_reusable_completed_audit(s, ac_no, manifest)
            if reusable and reusable.get("audit_id"):
                prior_audit = reusable["audit_id"]
                prior_row = await one(
                    s,
                    "SELECT summary, baseline FROM public.gis_integrity_audits WHERE audit_id=:id",
                    id=prior_audit,
                )
                reused_issue_count = await clone_issues_to_audit(
                    s, source_audit_id=prior_audit, target_audit_id=audit_id
                )
                n = reused_issue_count
                await progress(70, f"Reused {n} findings (dependencies unchanged)")
                summary = dict(prior_row["summary"] or {})
                summary["execution_mode"] = "reused_findings"
                summary["reused_from_audit_id"] = str(prior_audit)
                summary["reused_from_job_id"] = str(reusable["job_id"])
                summary["dependency_manifest"] = manifest
                before = prior_row.get("baseline") or {}
                issues: list[dict[str, Any]] = []
                local_geom_diag = summary.get("local_geometry_diagnostics") or {}
                execution_mode = "reused"
                await s.execute(
                    update(J)
                    .where(J.c.job_id == job_id)
                    .values(payload={**(payload or {}), "dependency_manifest": manifest, "execution_mode": execution_mode})
                )

        if execution_mode == "reused":
            clusters = []
            ai_summary = {"skipped": True, "reason": "dependency_unchanged"}
        else:
            # Bounded spatial DB pass + Shapely CPU check off the event loop.
            async with self.spatial_sem, self.db_sem:
                async with self.runtime.session() as s:
                    async with s.begin():
                        await s.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
                        await s.execute(text("SET LOCAL row_security=off"))
                        await s.execute(text("SET LOCAL statement_timeout='300s'"))
                        before, summary, issues = await asyncio.wait_for(
                            inspect_ac(s, ac_no, progress, mismatch_threshold_pct=threshold_pct),
                            timeout=900,
                        )
                        ac_geojson = await s.scalar(
                            text("SELECT ST_AsGeoJSON(gis_boundary) FROM public.ac WHERE ac_no=:ac"),
                            {"ac": ac_no},
                        )
                local_geom_diag = await self.process_pool.inspect_geojson(ac_geojson)
            summary = summary or {}
            summary["execution_mode"] = "full"
            summary["dependency_manifest"] = manifest
            async with self.db_sem, self.runtime.transaction() as s:
                await s.execute(
                    update(J)
                    .where(J.c.job_id == job_id)
                    .values(payload={**(payload or {}), "dependency_manifest": manifest, "execution_mode": "full"})
                )

        summary["local_geometry_diagnostics"] = local_geom_diag
        # A failed spatial check must not silently mark an AC as healthy.
        if summary.get("failed_checks"):
            summary["anomaly_checks_healthy"] = False
            summary["health_note"] = "One or more spatial checks failed; AC is not marked healthy."

        clusters: list[dict[str, Any]] = []
        if execution_mode != "reused":
            async with self.db_sem, self.runtime.transaction() as s:
                await self.queue.report_progress(
                    s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, progress=80, phase="Persisting spatial issues"
                )
                await s.execute(text("DELETE FROM public.gis_integrity_issues WHERE audit_id=:id"), {"id": audit_id})
                for offset in range(0, len(issues), 100):
                    batch = issues[offset : offset + 100]
                    if batch:
                        await s.execute(insert(I), [{**i, "audit_id": audit_id} for i in batch])
                if build_and_persist_clusters is not None and issues:
                    await self.queue.report_progress(
                        s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, progress=82, phase="Clustering anomalies"
                    )
                    clusters = await build_and_persist_clusters(
                        s,
                        audit_id=audit_id,
                        ac_no=ac_no,
                        issues=issues,
                    )
            async with self.db_sem, self.runtime.transaction() as s:
                await self.queue.report_progress(
                    s,
                    job_id=job_id,
                    lease_id=lease_id,
                    fencing_token=fencing,
                    progress=85,
                    phase=f"Gathering evidence & AI investigation ({ai_mode})",
                )
            ai_kwargs: dict[str, Any] = dict(
                runtime=self.runtime,
                job_id=job_id,
                audit_id=audit_id,
                ac_no=ac_no,
                issues=issues,
                mode=ai_mode,
                provider=ai_provider,
                model=ai_model,
                max_ai_issues=self.config.max_ai_issues_per_ac,
                factory=self.ai_factory,
            )
            if clusters and len(issues) > int(self.config.max_ai_issues_per_ac or 0):
                ai_kwargs["clusters"] = clusters
            try:
                ai_summary = await execute_ai_investigation(**ai_kwargs)
            except TypeError:
                ai_kwargs.pop("clusters", None)
                ai_summary = await execute_ai_investigation(**ai_kwargs)
        summary["clusters_count"] = len(clusters)
        summary["ai_investigation"] = ai_summary

        comparison: dict[str, Any] = {}
        if is_post_correction:
            async with self.db_sem, self.runtime.transaction() as s:
                comparison = await self._compare_audits(s, prior_audit_id=prior_audit_id, new_audit_id=audit_id)
            summary["post_correction_comparison"] = comparison

        async with self.db_sem, self.runtime.transaction() as s:
            await s.execute(
                update(A)
                .where(A.c.audit_id == audit_id)
                .values(
                    status="completed",
                    progress=100,
                    phase="Audit complete",
                    summary=summary,
                    baseline=before,
                    finished_at=text("now()"),
                    lease_id=None,
                    comparison=comparison or {},
                    trigger_source=trigger_source,
                )
            )
        return {
            "audit_id": str(audit_id),
            "ac_no": ac_no,
            "issues_count": len(issues),
            "outside_km2": summary.get("outside_km2"),
            "outside_pct": summary.get("outside_pct"),
            "ai_investigation": ai_summary,
            "local_geometry_diagnostics": local_geom_diag,
            "check_metrics": summary.get("check_metrics"),
            "failed_checks": summary.get("failed_checks"),
            "anomaly_checks_healthy": summary.get("anomaly_checks_healthy"),
            "comparison": comparison or None,
        }

    async def _fan_out_batch_children(self, job: dict[str, Any]) -> list[int]:
        job_id = job["job_id"]
        scope_type = job["scope_type"]
        threshold_pct = float((job.get("payload") or {}).get("threshold_pct") or self.config.mismatch_threshold_pct)
        requested_by = int(job["requested_by"])

        async with self.db_sem, self.runtime.transaction() as s:
            existing_children = await rows(
                s,
                "SELECT job_id, ac_no, status FROM public.gis_jobs WHERE parent_job_id = :pid ORDER BY ac_no",
                pid=job_id,
            )
            if not existing_children:
                if scope_type == "district":
                    target_acs = [
                        int(r["ac_no"])
                        for r in await rows(
                            s, "SELECT ac_no FROM public.ac WHERE district_code = :dc ORDER BY ac_no", dc=job["district_code"]
                        )
                    ]
                elif scope_type == "bulk_flagged":
                    target_acs = [
                        int(r["ac_no"])
                        for r in await rows(
                            s,
                            """
                            SELECT a.ac_no
                            FROM public.ac a
                            JOIN public.districts d ON d.district_code = a.district_code
                            WHERE a.gis_boundary IS NOT NULL AND d.gis_boundary IS NOT NULL
                              AND (ST_Area(ST_Difference(ST_MakeValid(a.gis_boundary), ST_MakeValid(d.gis_boundary))::geography)
                                   / NULLIF(ST_Area(a.gis_boundary::geography), 0)) * 100.0 >= :thresh
                            ORDER BY a.ac_no
                            """,
                            thresh=threshold_pct,
                        )
                    ]
                else:
                    target_acs = [int(r["ac_no"]) for r in await rows(s, "SELECT ac_no FROM public.ac ORDER BY ac_no")]

                for ac_no in target_acs:
                    await self.queue.enqueue(
                        s,
                        requested_by=requested_by,
                        scope_type="ac",
                        ac_no=ac_no,
                        district_code=job.get("district_code"),
                        parent_job_id=job_id,
                        correlation_id=job["correlation_id"],
                        priority=int(job["priority"]) + 10,
                        ai_mode=job["ai_mode"],
                        ai_provider=job.get("ai_provider"),
                        ai_model=job.get("ai_model"),
                        max_attempts=int(job["max_attempts"]),
                        payload={"threshold_pct": threshold_pct},
                    )
            else:
                target_acs = [int(c["ac_no"]) for c in existing_children if c["ac_no"] is not None]
        return target_acs

    def _schedule_batch_monitor(self, job: dict[str, Any]) -> None:
        job_id = job["job_id"]
        existing = self._batch_monitors.get(job_id)
        if existing is not None and not existing.done():
            return
        task = asyncio.create_task(self._monitor_batch_parent(job), name=f"batch-monitor-{job_id}")
        self._batch_monitors[job_id] = task

        def _done(t: asyncio.Task) -> None:
            self._batch_monitors.pop(job_id, None)
            if not t.cancelled() and (exc := t.exception()) is not None:
                self._log.log(logging.ERROR, "Batch parent monitor failed", job_id=job_id, error=str(exc))

        task.add_done_callback(_done)

    async def _monitor_batch_parent(self, job: dict[str, Any]) -> None:
        """Monitor child jobs without holding a job_concurrency execution slot."""
        job_id = job["job_id"]
        lease_id = job["lease_id"]
        fencing = int(job["fencing_token"])

        async def _beat_loop() -> None:
            interval = max(5.0, min(self.config.heartbeat_seconds, self.config.lease_seconds / 3.0))
            while True:
                await asyncio.sleep(interval)
                async with self.db_sem, self.runtime.transaction() as s:
                    ok = await self.queue.heartbeat(
                        s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, lease_seconds=self.config.lease_seconds
                    )
                    if not ok:
                        return

        beat = asyncio.create_task(_beat_loop())
        try:
            async with self.db_sem, self.runtime.transaction() as s:
                child_rows = await rows(
                    s,
                    "SELECT ac_no FROM public.gis_jobs WHERE parent_job_id = :pid AND ac_no IS NOT NULL ORDER BY ac_no",
                    pid=job_id,
                )
            target_acs = [int(c["ac_no"]) for c in child_rows]

            if not target_acs:
                result = {"child_jobs": 0, "completed": 0, "failed": 0, "cancelled": 0, "target_acs": []}
                async with self.db_sem, self.runtime.transaction() as s:
                    await self.queue.complete(
                        s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, result=result, audit_id=None
                    )
                return

            while not self.stopping:
                async with self.db_sem, self.runtime.transaction() as s:
                    stats = await rows(
                        s,
                        "SELECT status, count(*) AS cnt FROM public.gis_jobs WHERE parent_job_id = :pid GROUP BY status",
                        pid=job_id,
                    )
                    counts = {r["status"]: int(r["cnt"]) for r in stats}
                    total = sum(counts.values())
                    done = counts.get("completed", 0) + counts.get("failed", 0) + counts.get("cancelled", 0)
                    pct = min(98, max(5, int((done / max(1, total)) * 95)))
                    await self.queue.report_progress(
                        s,
                        job_id=job_id,
                        lease_id=lease_id,
                        fencing_token=fencing,
                        progress=pct,
                        phase=f"Processed {done}/{total} constituency jobs",
                    )
                    if done >= total and total > 0:
                        result = {
                            "child_jobs": total,
                            "completed": counts.get("completed", 0),
                            "failed": counts.get("failed", 0),
                            "cancelled": counts.get("cancelled", 0),
                            "target_acs": target_acs,
                        }
                        await self.queue.complete(
                            s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, result=result, audit_id=None
                        )
                        self._log.log(
                            logging.INFO,
                            "Completed batch parent GIS job",
                            job_id=job_id,
                            child_jobs=total,
                            completed=counts.get("completed", 0),
                            failed=counts.get("failed", 0),
                        )
                        return
                await asyncio.sleep(max(5.0, float(os.getenv("GIS_BATCH_PARENT_POLL_SECONDS", "5") or "5")))
        except JobCancelledError as exc:
            async with self.db_sem, self.runtime.transaction() as s:
                await self.queue.mark_cancelled(s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, reason=str(exc))
                await s.execute(
                    text(
                        "UPDATE public.gis_jobs SET cancel_requested=true, "
                        "status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END "
                        "WHERE parent_job_id=:pid AND status IN ('queued','running')"
                    ),
                    {"pid": job_id},
                )
        except LeaseLostError as exc:
            self._log.log(logging.WARNING, "Lost lease on batch parent", job_id=job_id, error=str(exc))
        except asyncio.CancelledError:
            async with self.runtime.transaction() as s:
                await s.execute(
                    text(
                        "UPDATE public.gis_jobs SET status='queued', lease_id=NULL, lease_expires_at=NULL, "
                        "phase='Waiting for worker restart' WHERE job_id=:jid AND lease_id=:lid AND fencing_token=:ft"
                    ),
                    {"jid": job_id, "lid": lease_id, "ft": fencing},
                )
            raise
        except Exception as exc:
            self._log.log(logging.ERROR, "Batch parent monitor failed", job_id=job_id, error=str(exc))
            async with self.runtime.transaction() as s:
                await self.queue.fail_or_retry(
                    s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, error=f"{type(exc).__name__}: {exc}"
                )
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat

    async def _run_investigation_job(self, job: dict[str, Any]) -> dict[str, Any]:
        """Handle investigation / cluster_investigation scopes (Workstream B service)."""
        job_id = job["job_id"]
        lease_id = job["lease_id"]
        fencing = int(job["fencing_token"])
        payload = job.get("payload") or {}
        ac_no = int(job["ac_no"])
        audit_id_raw = job.get("audit_id") or payload.get("audit_id")
        if not audit_id_raw:
            raise ValueError("investigation jobs require audit_id")
        audit_id = UUID(str(audit_id_raw))
        cluster_id = payload.get("cluster_id")
        issue_ids = [UUID(str(i)) for i in (payload.get("issue_ids") or [])]
        path_hint = payload.get("path_hint")
        ai_mode = job.get("ai_mode") or self.ai_factory.config.mode
        ai_provider = job.get("ai_provider")
        ai_model = job.get("ai_model")

        async def progress(value: int, phase: str) -> None:
            async with self.db_sem, self.runtime.transaction() as s:
                await self.queue.report_progress(
                    s,
                    job_id=job_id,
                    lease_id=lease_id,
                    fencing_token=fencing,
                    progress=min(99, max(5, int(value))),
                    phase=phase,
                )

        await progress(10, f"Starting {job['scope_type']}")
        if _run_investigation_service is None:
            raise RuntimeError(
                "gis_integrity.investigation.run_investigation_job is not available yet "
                "(Workstream B). Redeploy worker after investigation.py lands."
            )

        result = await _run_investigation_service(
            runtime=self.runtime,
            job_id=job_id,
            audit_id=audit_id,
            ac_no=ac_no,
            cluster_id=cluster_id,
            issue_ids=issue_ids,
            path_hint=path_hint,
            scope_type=job["scope_type"],
            ai_mode=ai_mode,
            ai_provider=ai_provider,
            ai_model=ai_model,
            factory=self.ai_factory,
            progress=progress,
            db_sem=self.db_sem,
        )
        if not isinstance(result, dict):
            result = {"result": result}
        result.setdefault("audit_id", str(audit_id))
        result.setdefault("ac_no", ac_no)
        result.setdefault("scope_type", job["scope_type"])
        await progress(100, "Investigation complete")
        return result

    async def execute_job(self, job: dict[str, Any]) -> None:
        job_id = job["job_id"]
        lease_id = job["lease_id"]
        fencing = int(job["fencing_token"])
        corr_id = job["correlation_id"]
        self._log.log(
            logging.INFO,
            "Claimed GIS job",
            job_id=job_id,
            correlation_id=corr_id,
            fencing_token=fencing,
            scope_type=job["scope_type"],
            ac_no=job.get("ac_no"),
        )

        async def _beat_loop() -> None:
            interval = max(5.0, min(self.config.heartbeat_seconds, self.config.lease_seconds / 3.0))
            while True:
                await asyncio.sleep(interval)
                async with self.db_sem, self.runtime.transaction() as s:
                    ok = await self.queue.heartbeat(
                        s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, lease_seconds=self.config.lease_seconds
                    )
                    if not ok:
                        return

        beat: asyncio.Task | None = asyncio.create_task(_beat_loop())
        try:
            if job["scope_type"] in ("ac", "post_correction"):
                result = await self._run_ac_job(job)
                audit_id = UUID(result["audit_id"])
            elif job["scope_type"] in ("investigation", "cluster_investigation"):
                result = await self._run_investigation_job(job)
                audit_id = UUID(str(result["audit_id"])) if result.get("audit_id") else None
            elif job["scope_type"] in BATCH_PARENT_SCOPES:
                await self._fan_out_batch_children(job)
                beat.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await beat
                beat = None
                self._schedule_batch_monitor(job)
                return
            else:
                raise ValueError(f"Unsupported GIS job scope_type {job['scope_type']!r}")
            async with self.db_sem, self.runtime.transaction() as s:
                await self.queue.complete(
                    s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, result=result, audit_id=audit_id
                )
            self._log.log(logging.INFO, "Completed GIS job", job_id=job_id, correlation_id=corr_id, fencing_token=fencing)
        except JobCancelledError as exc:
            async with self.db_sem, self.runtime.transaction() as s:
                await self.queue.mark_cancelled(s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, reason=str(exc))
                if job["scope_type"] not in ("ac", "post_correction", "investigation", "cluster_investigation"):
                    await s.execute(
                        text(
                            "UPDATE public.gis_jobs SET cancel_requested=true, "
                            "status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END "
                            "WHERE parent_job_id=:pid AND status IN ('queued','running')"
                        ),
                        {"pid": job_id},
                    )
            self._log.log(logging.WARNING, "Cancelled GIS job", job_id=job_id, correlation_id=corr_id)
        except LeaseLostError as exc:
            self._log.log(logging.WARNING, "Lost lease on GIS job", job_id=job_id, correlation_id=corr_id, error=str(exc))
        except asyncio.CancelledError:
            # Release lease gracefully for recovery
            async with self.runtime.transaction() as s:
                await s.execute(
                    text(
                        "UPDATE public.gis_jobs SET status='queued', lease_id=NULL, lease_expires_at=NULL, "
                        "phase='Waiting for worker restart' WHERE job_id=:jid AND lease_id=:lid AND fencing_token=:ft"
                    ),
                    {"jid": job_id, "lid": lease_id, "ft": fencing},
                )
            raise
        except Exception as exc:
            self._log.log(logging.ERROR, "GIS job failed", job_id=job_id, correlation_id=corr_id, error=str(exc))
            async with self.runtime.transaction() as s:
                outcome = await self.queue.fail_or_retry(
                    s, job_id=job_id, lease_id=lease_id, fencing_token=fencing, error=f"{type(exc).__name__}: {exc}"
                )
                if job.get("audit_id") and outcome == "failed" and job.get("scope_type") in ("ac", "post_correction"):
                    await s.execute(
                        update(A)
                        .where(A.c.audit_id == job["audit_id"])
                        .values(status="failed", progress=100, phase="Audit failed", error=str(exc)[:1000], lease_id=None, finished_at=text("now()"))
                    )
        finally:
            if beat is not None:
                beat.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await beat

    async def _maintenance_daemon(self) -> None:
        settings = get_job_infra_settings()
        backoff = AdaptiveBackoff(
            settings.reconciliation_interval_seconds,
            settings.reconciliation_max_interval_seconds,
        )
        while not self.stopping:
            sleep_for = backoff.min_seconds
            try:
                incr("maintenance_ticks")
                created = 0
                async with self.db_sem, self.runtime.transaction() as s:
                    await reconcile_exhausted_stale_jobs(s, table="gis_jobs")
                    if await s.scalar(text("SELECT to_regclass('public.polling_identity_jobs') IS NOT NULL")):
                        await reconcile_exhausted_stale_jobs(s, table="polling_identity_jobs")
                    if settings.redis_enabled:
                        created = await run_maintenance_reconciliation(s)
                if settings.redis_enabled and created:
                    notify_outbox_relay()
                sleep_for = backoff.on_work() if created else backoff.on_idle()
                async with self.db_sem, self.runtime.transaction() as s_dead:
                    deadline = await seconds_until_maintenance_deadline(s_dead)
                sleep_for = cap_sleep_for_deadline(sleep_for, deadline)
            except Exception:
                self._log.log(logging.WARNING, "Queue maintenance reconcile failed")
                sleep_for = backoff.on_idle()
            await asyncio.sleep(sleep_for)

    async def claim_and_run_once(self) -> bool:
        """Claim one GIS or polling_identity job and run it inline."""
        domain, job = None, None
        async with self.db_sem, self.runtime.transaction() as s:
            domain, job = await self.claim_next_job(s)
        if not job:
            return False
        await self.dispatch_job(domain, job)
        return True

    async def _heartbeat_daemon(self) -> None:
        while not self.stopping:
            try:
                await self.upsert_heartbeat("online")
            except Exception:
                self._log.log(logging.WARNING, "Worker heartbeat upsert failed")
            await asyncio.sleep(self.config.heartbeat_seconds)

    async def run(self) -> None:
        settings = get_job_infra_settings()
        self.process_pool.start()
        hb_task = asyncio.create_task(self._heartbeat_daemon(), name="gis-worker-heartbeat")
        maint_task = asyncio.create_task(self._maintenance_daemon(), name="gis-worker-maintenance")
        relay_stop = asyncio.Event()
        relay_task = None
        if settings.redis_enabled:
            if settings.outbox_relay_owner in ("worker", "both"):
                relay_task = asyncio.create_task(
                    outbox_relay_daemon(self.runtime, stop_event=relay_stop),
                    name="gis-worker-outbox-relay",
                )
            await start_bullmq_workers(self, self.runtime)
        self._log.log(logging.INFO, "Dedicated GIS worker started", queue_backend=self.queue.backend_name)
        idle_poll = self.config.poll_seconds
        try:
            while not self.stopping:
                if settings.redis_enabled:
                    await self._shutdown_idle.wait()
                    break
                claimed_any = False
                while len(self._active_tasks) < self.config.job_concurrency and not self.stopping:
                    domain, job = None, None
                    async with self.db_sem, self.runtime.transaction() as s:
                        domain, job = await self.claim_next_job(s)
                    if job is None:
                        break
                    incr("postgres_claims")
                    claimed_any = True
                    idle_poll = self.config.poll_seconds
                    task = asyncio.create_task(self.dispatch_job(domain, job))
                    self._active_tasks.add(task)
                    task.add_done_callback(self._active_tasks.discard)
                if not claimed_any:
                    idle_poll = min(
                        get_job_infra_settings().postgres_claim_idle_max_seconds,
                        idle_poll * 1.5,
                    )
                await asyncio.sleep(idle_poll)
        finally:
            relay_stop.set()
            if relay_task is not None:
                relay_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await relay_task
            await stop_bullmq_workers()
            await self.shutdown(hb_task, maint_task)

    async def shutdown(self, hb_task: asyncio.Task | None = None, maint_task: asyncio.Task | None = None) -> None:
        self.stopping = True
        self._shutdown_idle.set()
        with contextlib.suppress(Exception):
            await self.upsert_heartbeat("draining")
        for task in list(self._batch_monitors.values()):
            task.cancel()
        if self._batch_monitors:
            await asyncio.gather(*self._batch_monitors.values(), return_exceptions=True)
        self._batch_monitors.clear()
        if self._active_tasks:
            _, pending = await asyncio.wait(self._active_tasks, timeout=self.config.shutdown_timeout_seconds)
            for p in pending:
                p.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        for extra in (hb_task, maint_task):
            if extra is not None:
                extra.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await extra
        with contextlib.suppress(Exception):
            await self.upsert_heartbeat("stopped")
        await self.ai_factory.close()
        self.process_pool.stop()
        self._log.log(logging.INFO, "Dedicated GIS worker stopped")
