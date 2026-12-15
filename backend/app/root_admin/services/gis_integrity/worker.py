"""Database-backed audit queue with leases, restart recovery and bounded execution."""
import asyncio
import contextlib
import logging
from uuid import uuid4

from sqlalchemy import insert, text, update
from electoral_db.models import GIS_INTEGRITY_AUDITS_TABLE as A, GIS_INTEGRITY_ISSUES_TABLE as I
from .audit import inspect_ac
from .common import one

logger = logging.getLogger(__name__)


class IntegrityWorker:
    def __init__(self, runtime):
        self.runtime = runtime
        self.task = None
        self.stopping = False

    def start(self):
        self.task = asyncio.create_task(self.run(), name="gis-integrity-audits")

    async def stop(self):
        self.stopping = True
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task

    async def claim(self):
        async with self.runtime.transaction() as s:
            if not await s.scalar(text("SELECT to_regclass('public.gis_integrity_audits') IS NOT NULL")):
                return None
            has_jobs = await s.scalar(text("SELECT to_regclass('public.gis_jobs') IS NOT NULL"))
            lease = uuid4()
            not_owned = (
                " AND NOT EXISTS (SELECT 1 FROM public.gis_jobs j WHERE j.audit_id = public.gis_integrity_audits.audit_id)"
                if has_jobs
                else ""
            )
            return await one(s, f"""WITH chosen AS (
              SELECT audit_id FROM public.gis_integrity_audits
              WHERE (status='queued' OR (status='running' AND heartbeat_at<now()-interval '90 seconds'))
              {not_owned}
              ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
              UPDATE public.gis_integrity_audits a SET status='running',lease_id=:lease,
                heartbeat_at=now(),progress=2,phase='Reading consistent AC snapshot',error=NULL
              FROM chosen c WHERE a.audit_id=c.audit_id RETURNING a.*""", lease=lease)

    async def execute(self, job):
        async def progress(value, phase):
            async with self.runtime.transaction() as s:
                changed = await s.execute(update(A).where(A.c.audit_id==job["audit_id"],A.c.lease_id==job["lease_id"],A.c.status=="running")
                    .values(progress=value,phase=phase,heartbeat_at=text("now()")))
                if changed.rowcount != 1:
                    raise RuntimeError("Audit lease no longer owned")

        async def heartbeat():
            while True:
                await asyncio.sleep(20)
                async with self.runtime.transaction() as s:
                    changed = await s.execute(update(A).where(A.c.audit_id==job["audit_id"],A.c.lease_id==job["lease_id"])
                        .values(heartbeat_at=text("now()")))
                    if changed.rowcount != 1:
                        return

        beat = asyncio.create_task(heartbeat())
        try:
            async with self.runtime.session() as s:
                async with s.begin():
                    await s.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
                    await s.execute(text("SET LOCAL row_security=off"))
                    await s.execute(text("SET LOCAL statement_timeout='300s'"))
                    before, summary, issues = await asyncio.wait_for(inspect_ac(s,job["ac_no"],progress),900)
                    if summary.get("failed_checks"):
                        summary = {
                            **summary,
                            "anomaly_checks_healthy": False,
                            "health_note": "One or more spatial checks failed; AC is not marked healthy.",
                        }
            async with self.runtime.transaction() as s:
                current = await one(s,"SELECT lease_id,status FROM public.gis_integrity_audits WHERE audit_id=:id FOR UPDATE",id=job["audit_id"])
                if current["lease_id"] != job["lease_id"] or current["status"] != "running":
                    return
                # Idempotent persistence: lease recovery / re-execute must not double-insert issues.
                await s.execute(text("DELETE FROM public.gis_integrity_issues WHERE audit_id=:id"), {"id": job["audit_id"]})
                for offset in range(0,len(issues),100):
                    await s.execute(insert(I),[{**i,"audit_id":job["audit_id"]} for i in issues[offset:offset+100]])
                await s.execute(update(A).where(A.c.audit_id==job["audit_id"]).values(status="completed",progress=100,
                    phase="Audit complete",summary=summary,baseline=before,finished_at=text("now()"),lease_id=None))
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat

    async def run(self):
        while not self.stopping:
            job = None
            try:
                job = await self.claim()
                if job:
                    await self.execute(job)
                else:
                    await asyncio.sleep(2)
            except asyncio.CancelledError:
                if job:
                    async with self.runtime.transaction() as s:
                        await s.execute(update(A).where(A.c.audit_id==job["audit_id"],A.c.lease_id==job["lease_id"])
                            .values(status="queued",lease_id=None,phase="Waiting for worker restart"))
                raise
            except Exception:
                logger.exception("GIS integrity audit failed audit_id=%s",job["audit_id"] if job else None)
                if job:
                    async with self.runtime.transaction() as s:
                        await s.execute(update(A).where(A.c.audit_id==job["audit_id"],A.c.lease_id==job["lease_id"])
                            .values(status="failed",progress=100,phase="Audit failed",error="Audit could not complete. Check server logs and retry after correcting the source or connection issue.",lease_id=None,finished_at=text("now()")))
                await asyncio.sleep(2)
