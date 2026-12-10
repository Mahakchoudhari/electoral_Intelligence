#!/usr/bin/env python3
"""Concurrent health checker for Backend and Caller Service endpoints."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
import os
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ALLOWED_SCHEMES = {"http", "https"}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
DEFAULT_TIMEOUT_SECONDS = 5.0


class _NoRedirect(HTTPRedirectHandler):
    """Treat redirects as unhealthy; never follow a loopback endpoint off-host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_health_url(raw_url: str, label: str) -> str:
    """Validate that a health URL is http(s), loopback-only, credential-free, and /health."""
    if not raw_url or not raw_url.strip():
        raise ValueError(f"{label} URL is required")

    parsed = urlparse(raw_url.strip())

    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError(f"{label} URL must use http or https scheme")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError(f"{label} URL must not contain credentials")

    hostname = (parsed.hostname or "").lower()
    if hostname not in LOOPBACK_HOSTS:
        raise ValueError(f"{label} URL host must be a loopback address")

    if parsed.path != "/health":
        raise ValueError(f"{label} URL path must be /health")
    if parsed.query or parsed.fragment:
        raise ValueError(f"{label} URL must not contain query parameters or fragments")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError(f"{label} URL port is invalid") from exc

    return raw_url.strip()


def check_endpoint(label: str, url: str, timeout: float) -> dict[str, Any]:
    """Perform a single GET /health check without retries or body/header output."""
    start = time.monotonic()
    req = Request(url, method="GET")
    try:
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        with opener.open(req, timeout=timeout) as resp:
            status_code = resp.getcode()
            ok = status_code == 200
            status = "ok" if ok else "unhealthy"
            result: dict[str, Any] = {
                "label": label,
                "status": status,
                "http_status": status_code,
            }
    except HTTPError as exc:
        result = {
            "label": label,
            "status": "unhealthy",
            "http_status": exc.code,
        }
        exc.close()
    except (URLError, TimeoutError, OSError):
        result = {
            "label": label,
            "status": "error",
            "http_status": None,
        }

    elapsed_ms = round((time.monotonic() - start) * 1000, 2)
    result["elapsed_ms"] = elapsed_ms
    return result


def run_health_checks(
    backend_url: str,
    caller_url: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[dict[str, Any], int]:
    """Validate URLs, run health checks concurrently, and return payload and exit code."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a finite positive number")

    validated_backend = validate_health_url(backend_url, "backend")
    validated_caller = validate_health_url(caller_url, "caller")

    with ThreadPoolExecutor(max_workers=2) as executor:
        backend_future = executor.submit(check_endpoint, "backend", validated_backend, timeout)
        caller_future = executor.submit(check_endpoint, "caller", validated_caller, timeout)
        results = [backend_future.result(), caller_future.result()]

    all_ok = all(item["status"] == "ok" and item["http_status"] == 200 for item in results)
    exit_status = 0 if all_ok else 1

    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "exit_status": exit_status,
        "endpoints": results,
    }
    return payload, exit_status


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Check Backend and Caller Service /health endpoints.")
    parser.add_argument(
        "--backend-url",
        default=os.environ.get("BACKEND_HEALTH_URL", ""),
        help="Backend /health URL (or set BACKEND_HEALTH_URL)",
    )
    parser.add_argument(
        "--caller-url",
        default=os.environ.get("CALLER_HEALTH_URL", ""),
        help="Caller Service /health URL (or set CALLER_HEALTH_URL)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Request timeout in seconds (default: 5.0)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    args = parse_args(argv)
    try:
        payload, exit_status = run_health_checks(
            backend_url=args.backend_url,
            caller_url=args.caller_url,
            timeout=args.timeout,
        )
    except ValueError as exc:
        error_payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "exit_status": 2,
            "error": str(exc),
            "endpoints": [],
        }
        print(json.dumps(error_payload, separators=(",", ":")))
        return 2

    print(json.dumps(payload, separators=(",", ":")))
    return exit_status


if __name__ == "__main__":
    sys.exit(main())
