"""Optional in-process counters for local efficiency benchmarking."""
from __future__ import annotations

import os
import threading
from typing import Any

_lock = threading.Lock()
_counters: dict[str, int] = {}


def metrics_enabled() -> bool:
    return os.getenv("JOB_INFRA_METRICS", "").strip().lower() in ("1", "true", "yes")


def incr(name: str, delta: int = 1) -> None:
    if not metrics_enabled():
        return
    with _lock:
        _counters[name] = _counters.get(name, 0) + delta


def snapshot() -> dict[str, Any]:
    with _lock:
        return dict(_counters)