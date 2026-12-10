#!/usr/bin/env python3
"""Concurrent authenticated Root Admin load probe for SQLAlchemy pool health.

Usage:
  ANALYTICS_BASE_URL=http://127.0.0.1:8000 ROOT_ADMIN_TOKEN=... \\
    python scripts/validation/load_test_root_admin_pool.py --concurrency 5,10,20

Measures success/error counts, latency, and /health database_pool before/after.
Does not mutate the database schema.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request

PATHS = (
    "/api/root-admin/dashboard/summary",
    "/api/root-admin/districts?page=1&page_size=20",
    "/api/root-admin/boundaries?page=1&page_size=20",
)


def _request(url: str, *, token: str | None = None, method: str = "GET") -> tuple[int, dict, float]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "{}")
            return resp.status, payload, (time.perf_counter() - started) * 1000.0
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw else {"detail": str(exc)}
        except json.JSONDecodeError:
            payload = {"detail": raw or str(exc)}
        return exc.code, payload, (time.perf_counter() - started) * 1000.0


async def _one(base_url: str, token: str, path: str) -> dict:
    url = base_url.rstrip("/") + path
    loop = asyncio.get_running_loop()
    status, payload, latency_ms = await loop.run_in_executor(
        None, lambda: _request(url, token=token)
    )
    # 200 with a body is success; FastAPI error bodies are typically {"detail": ...}.
    ok = status == 200 and isinstance(payload, dict)
    if ok and set(payload.keys()) == {"detail"}:
        ok = False
    return {
        "ok": ok,
        "http_status": status,
        "path": path,
        "latency_ms": latency_ms,
        "error_sample": [payload.get("detail")] if not ok else [],
    }


async def run_wave(base_url: str, token: str, concurrency: int) -> dict:
    health_url = base_url.rstrip("/") + "/health"
    loop = asyncio.get_running_loop()
    before = await loop.run_in_executor(None, lambda: _request(health_url)[1])
    paths = [PATHS[i % len(PATHS)] for i in range(concurrency)]
    started = time.perf_counter()
    results = await asyncio.gather(*[_one(base_url, token, path) for path in paths])
    wall_ms = (time.perf_counter() - started) * 1000.0
    await asyncio.sleep(0.5)
    after = await loop.run_in_executor(None, lambda: _request(health_url)[1])
    latencies = [r["latency_ms"] for r in results]
    ok_count = sum(1 for r in results if r["ok"])
    err_count = concurrency - ok_count
    pool_before = before.get("database_pool") if isinstance(before, dict) else None
    pool_after = after.get("database_pool") if isinstance(after, dict) else None
    checked_after = (pool_after or {}).get("checked_out")
    leak_suspect = isinstance(checked_after, int) and checked_after > 0
    return {
        "concurrency": concurrency,
        "success": ok_count,
        "errors": err_count,
        "wall_ms": round(wall_ms, 2),
        "p50_ms": round(statistics.median(latencies), 2) if latencies else None,
        "p95_ms": round(sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)], 2)
        if latencies
        else None,
        "max_ms": round(max(latencies), 2) if latencies else None,
        "pool_before": pool_before,
        "pool_after": pool_after,
        "leak_suspect": leak_suspect,
        "error_samples": [r["error_sample"] for r in results if not r["ok"]][:3],
    }


async def main_async(base_url: str, token: str, levels: list[int]) -> int:
    report = {"base_url": base_url, "waves": []}
    failed = False
    for level in levels:
        wave = await run_wave(base_url, token, level)
        report["waves"].append(wave)
        print(json.dumps(wave, indent=2))
        if wave["errors"] or wave["leak_suspect"]:
            failed = True
    print(json.dumps({"summary": report}, indent=2))
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--concurrency",
        default="5,10,20",
        help="Comma-separated concurrency levels (default: 5,10,20)",
    )
    args = parser.parse_args()
    base_url = os.environ.get("ANALYTICS_BASE_URL", "").strip()
    token = os.environ.get("ROOT_ADMIN_TOKEN", "").strip()
    if not base_url or not token:
        print("ANALYTICS_BASE_URL and ROOT_ADMIN_TOKEN are required", file=sys.stderr)
        return 2
    levels = [int(x.strip()) for x in args.concurrency.split(",") if x.strip()]
    return asyncio.run(main_async(base_url, token, levels))


if __name__ == "__main__":
    raise SystemExit(main())
