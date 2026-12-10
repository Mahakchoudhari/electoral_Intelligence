#!/usr/bin/env python3
"""Concurrent authenticated GraphQL load probe for SQLAlchemy pool health.

Usage:
  ANALYTICS_BASE_URL=https://... AUTH_TOKEN=... \\
    python scripts/validation/load_test_graphql_pool.py --concurrency 5,10,20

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


QUERY = {
    "query": "{ electionYears }",
}


def _request(url: str, *, token: str | None = None, body: dict | None = None, method: str = "GET") -> tuple[int, dict, float]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "{}")
            return resp.status, payload, (time.perf_counter() - started) * 1000.0
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw else {"detail": str(exc)}
        except json.JSONDecodeError:
            payload = {"detail": raw or str(exc)}
        return exc.code, payload, (time.perf_counter() - started) * 1000.0


async def _one(url: str, token: str) -> dict:
    loop = asyncio.get_running_loop()
    status, payload, latency_ms = await loop.run_in_executor(
        None, lambda: _request(url, token=token, body=QUERY, method="POST")
    )
    graphql_errors = payload.get("errors") if isinstance(payload, dict) else None
    ok = status == 200 and not graphql_errors
    return {
        "ok": ok,
        "http_status": status,
        "graphql_errors": len(graphql_errors or []),
        "latency_ms": latency_ms,
        "error_sample": (graphql_errors or [payload.get("detail")])[:1],
    }


async def run_wave(base_url: str, token: str, concurrency: int) -> dict:
    graphql_url = base_url.rstrip("/") + "/graphql"
    health_url = base_url.rstrip("/") + "/health"
    loop = asyncio.get_running_loop()
    before = await loop.run_in_executor(None, lambda: _request(health_url)[1])
    started = time.perf_counter()
    results = await asyncio.gather(*[_one(graphql_url, token) for _ in range(concurrency)])
    wall_ms = (time.perf_counter() - started) * 1000.0
    # Brief pause so releases settle, then sample pool again.
    await asyncio.sleep(0.5)
    after = await loop.run_in_executor(None, lambda: _request(health_url)[1])
    latencies = [r["latency_ms"] for r in results]
    return {
        "concurrency": concurrency,
        "successful": sum(1 for r in results if r["ok"]),
        "http_errors": sum(1 for r in results if r["http_status"] != 200),
        "graphql_error_responses": sum(1 for r in results if r["graphql_errors"]),
        "wall_ms": round(wall_ms, 1),
        "latency_ms": {
            "p50": round(statistics.median(latencies), 1),
            "p95": round(sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)], 1),
            "max": round(max(latencies), 1),
        },
        "pool_before": before.get("database_pool"),
        "pool_after": after.get("database_pool"),
        "leak_suspect": bool(
            after.get("database_pool")
            and after["database_pool"].get("checked_out", 0) > 0
        ),
        "error_samples": [r["error_sample"] for r in results if not r["ok"]][:3],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.environ.get("ANALYTICS_BASE_URL", "http://127.0.0.1:8000"),
    )
    parser.add_argument("--token", default=os.environ.get("AUTH_TOKEN", ""))
    parser.add_argument("--concurrency", default="5,10,20")
    args = parser.parse_args()
    if not args.token:
        print("AUTH_TOKEN (or --token) is required for authenticated GraphQL", file=sys.stderr)
        return 2
    levels = [int(x.strip()) for x in args.concurrency.split(",") if x.strip()]
    report = {"base_url": args.base_url, "waves": []}
    for n in levels:
        wave = asyncio.run(run_wave(args.base_url, args.token, n))
        report["waves"].append(wave)
        print(json.dumps(wave, indent=2))
    failed = [
        w
        for w in report["waves"]
        if w["successful"] != w["concurrency"] or w.get("leak_suspect")
    ]
    report["passed"] = not failed
    print(json.dumps({"passed": report["passed"], "waves": len(report["waves"])}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
