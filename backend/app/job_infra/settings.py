"""Environment configuration for job queue infrastructure."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class JobInfraSettings:
    queue_backend: str
    redis_url: str
    redis_key_prefix: str
    redis_max_connections: int
    outbox_batch_size: int
    outbox_poll_seconds: float
    live_progress_pg_interval_seconds: float
    sse_buffer_max: int
    reconciliation_interval_seconds: float
    reconciliation_max_interval_seconds: float
    outbox_poll_max_seconds: float
    outbox_relay_owner: str
    postgres_claim_idle_max_seconds: float
    live_event_coalesce_seconds: float
    bullmq_gis_queue: str
    bullmq_identity_queue: str
    change_aware_reuse_enabled: bool

    @property
    def redis_enabled(self) -> bool:
        return self.queue_backend == "redis" and bool(self.redis_url)

    def api_runs_outbox_relay(self, *, embedded_worker: bool) -> bool:
        owner = self.outbox_relay_owner
        if owner == "off":
            return False
        if owner == "both":
            return True
        if owner == "api":
            return True
        # default "worker": API relay only when embedded worker (no external gis_worker)
        return embedded_worker

    @classmethod
    def from_environment(cls) -> "JobInfraSettings":
        backend = os.getenv("GIS_QUEUE_BACKEND", "postgres").strip().lower()
        prefix = os.getenv("JOB_REDIS_KEY_PREFIX", "ei:dev").strip().rstrip(":")
        return cls(
            queue_backend=backend,
            redis_url=os.getenv("REDIS_URL", "").strip(),
            redis_key_prefix=prefix,
            redis_max_connections=max(2, min(32, int(os.getenv("JOB_REDIS_MAX_CONNECTIONS", "8") or "8"))),
            outbox_batch_size=max(1, min(100, int(os.getenv("JOB_OUTBOX_BATCH_SIZE", "25") or "25"))),
            outbox_poll_seconds=max(0.5, float(os.getenv("JOB_OUTBOX_POLL_SECONDS", "1.0") or "1.0")),
            outbox_poll_max_seconds=max(5.0, float(os.getenv("JOB_OUTBOX_POLL_MAX_SECONDS", "30") or "30")),
            outbox_relay_owner=os.getenv("JOB_OUTBOX_RELAY_OWNER", "worker").strip().lower(),
            live_progress_pg_interval_seconds=max(
                1.0, float(os.getenv("JOB_LIVE_PROGRESS_PG_INTERVAL_SECONDS", "5.0") or "5.0")
            ),
            sse_buffer_max=max(16, min(512, int(os.getenv("JOB_SSE_BUFFER_MAX", "64") or "64"))),
            reconciliation_interval_seconds=max(
                30.0, float(os.getenv("JOB_RECONCILE_INTERVAL_SECONDS", "120") or "120")
            ),
            reconciliation_max_interval_seconds=max(
                120.0, float(os.getenv("JOB_RECONCILE_MAX_INTERVAL_SECONDS", "600") or "600")
            ),
            postgres_claim_idle_max_seconds=max(
                5.0, float(os.getenv("JOB_POSTGRES_CLAIM_IDLE_MAX_SECONDS", "30") or "30")
            ),
            live_event_coalesce_seconds=max(
                0.15, float(os.getenv("JOB_LIVE_EVENT_COALESCE_SECONDS", "0.35") or "0.35")
            ),
            bullmq_gis_queue=os.getenv("BULLMQ_GIS_QUEUE", "electoral-gis-integrity").strip(),
            bullmq_identity_queue=os.getenv("BULLMQ_IDENTITY_QUEUE", "electoral-polling-identity").strip(),
            change_aware_reuse_enabled=_env_truthy(os.getenv("GIS_CHANGE_AWARE_REUSE", "0")),
        )


def _env_truthy(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on"}


_settings: JobInfraSettings | None = None


def get_job_infra_settings() -> JobInfraSettings:
    global _settings
    if _settings is None:
        _settings = JobInfraSettings.from_environment()
    return _settings