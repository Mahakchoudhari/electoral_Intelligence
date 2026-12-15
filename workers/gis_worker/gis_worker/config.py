"""Worker configuration from environment variables with bounded resource limits."""
from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from uuid import uuid4


@dataclass(frozen=True)
class WorkerConfig:
    worker_id: str
    hostname: str
    pid: int
    job_concurrency: int
    spatial_concurrency: int
    db_concurrency: int
    ai_concurrency: int
    process_pool_workers: int
    lease_seconds: int
    heartbeat_seconds: float
    poll_seconds: float
    shutdown_timeout_seconds: float
    mismatch_threshold_pct: float
    max_ai_issues_per_ac: int

    @classmethod
    def from_env(cls, worker_id: str | None = None) -> "WorkerConfig":
        host = socket.gethostname()
        pid = os.getpid()
        wid = worker_id or os.getenv("GIS_WORKER_ID", "").strip() or f"{host}-{pid}-{uuid4().hex[:6]}"
        return cls(
            worker_id=wid,
            hostname=host,
            pid=pid,
            job_concurrency=max(1, min(8, int(os.getenv("GIS_WORKER_JOB_CONCURRENCY", "2") or "2"))),
            spatial_concurrency=max(1, min(8, int(os.getenv("GIS_WORKER_SPATIAL_CONCURRENCY", "2") or "2"))),
            db_concurrency=max(1, min(12, int(os.getenv("GIS_WORKER_DB_CONCURRENCY", "4") or "4"))),
            ai_concurrency=max(1, min(16, int(os.getenv("GIS_AI_MAX_CONCURRENCY", "3") or "3"))),
            process_pool_workers=max(1, min(4, int(os.getenv("GIS_WORKER_PROCESS_POOL_WORKERS", "2") or "2"))),
            lease_seconds=max(30, min(600, int(os.getenv("GIS_WORKER_LEASE_SECONDS", "90") or "90"))),
            heartbeat_seconds=max(5.0, min(60.0, float(os.getenv("GIS_WORKER_HEARTBEAT_SECONDS", "15") or "15"))),
            poll_seconds=max(0.25, min(10.0, float(os.getenv("GIS_WORKER_POLL_SECONDS", "1.5") or "1.5"))),
            shutdown_timeout_seconds=max(5.0, min(60.0, float(os.getenv("GIS_WORKER_SHUTDOWN_SECONDS", "20") or "20"))),
            mismatch_threshold_pct=max(0.1, float(os.getenv("GIS_AC_MISMATCH_THRESHOLD_PCT", "5.0") or "5.0")),
            max_ai_issues_per_ac=max(1, min(100, int(os.getenv("GIS_AI_MAX_ISSUES_PER_AC", "25") or "25"))),
        )
