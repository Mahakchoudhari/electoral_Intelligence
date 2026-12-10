#!/usr/bin/env python3
"""Unit tests for check_api_health.py."""

from __future__ import annotations

from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

import check_api_health


class _MockHealthHandler(BaseHTTPRequestHandler):
    """Mock HTTP handler for /health endpoints."""

    status_code = 200
    response_body = b'{"secret":"should_never_be_printed"}'
    delay_seconds = 0.0
    redirect_to: str | None = None

    def do_GET(self) -> None:  # noqa: N802
        if self.delay_seconds > 0:
            time.sleep(self.delay_seconds)
        if self.path.split("?", 1)[0] != "/health":
            self.send_response(404)
            self.end_headers()
            return
        if self.redirect_to:
            self.send_response(302)
            self.send_header("Location", self.redirect_to)
            self.end_headers()
            return
        self.send_response(self.status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Secret-Header", "sensitive_header_value")
        self.end_headers()
        try:
            self.wfile.write(self.response_body)
        except BrokenPipeError:
            # Expected when the client enforces its timeout.
            pass

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


def _start_server(
    status_code: int = 200,
    delay_seconds: float = 0.0,
    redirect_to: str | None = None,
) -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    """Start a local mock HTTP server on 127.0.0.1 with an ephemeral port."""

    class Handler(_MockHealthHandler):
        pass

    Handler.status_code = status_code
    Handler.delay_seconds = delay_seconds
    Handler.redirect_to = redirect_to

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, thread, f"http://127.0.0.1:{port}/health"


class TestUrlValidation(unittest.TestCase):
    """Tests for URL validation rules."""

    def test_accepts_loopback_hosts(self) -> None:
        for url in (
            "http://localhost:8000/health",
            "https://127.0.0.1:8443/health",
            "http://[::1]:9000/health",
        ):
            self.assertEqual(check_api_health.validate_health_url(url, "backend"), url)

    def test_rejects_remote_hosts(self) -> None:
        for url in (
            "http://example.com/health",
            "https://api.internal:8000/health",
            "http://10.0.0.1:8000/health",
            "http://192.168.1.10/health",
        ):
            with self.assertRaises(ValueError):
                check_api_health.validate_health_url(url, "backend")

    def test_rejects_credential_bearing_urls(self) -> None:
        for url in (
            "http://user:pass@127.0.0.1:8000/health",
            "http://token@localhost:8000/health",
            "https://user:@[::1]:8000/health",
        ):
            with self.assertRaises(ValueError):
                check_api_health.validate_health_url(url, "caller")

    def test_rejects_invalid_scheme_or_path_or_empty(self) -> None:
        for url in (
            "",
            "   ",
            "ftp://127.0.0.1:8000/health",
            "http://127.0.0.1:8000/status",
            "http://127.0.0.1:8000/health?token=secret",
            "http://127.0.0.1:8000/health#fragment",
            "http://127.0.0.1:8000",
        ):
            with self.assertRaises(ValueError):
                check_api_health.validate_health_url(url, "backend")


class TestHealthChecks(unittest.TestCase):
    """Tests for concurrent health checking and CLI output."""

    def test_both_healthy_returns_zero_and_compact_json(self) -> None:
        s1, t1, url1 = _start_server(status_code=200)
        s2, t2, url2 = _start_server(status_code=200)
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = check_api_health.main(
                    ["--backend-url", url1, "--caller-url", url2]
                )
            self.assertEqual(code, 0)
            raw = buf.getvalue().strip()
            self.assertNotIn(" ", raw)
            self.assertNotIn("should_never_be_printed", raw)
            self.assertNotIn("sensitive_header_value", raw)
            self.assertNotIn("secret=abc", raw)

            data = json.loads(raw)
            self.assertEqual(data["exit_status"], 0)
            self.assertIn("timestamp", data)
            self.assertEqual(len(data["endpoints"]), 2)
            labels = {ep["label"]: ep for ep in data["endpoints"]}
            self.assertEqual(labels["backend"]["status"], "ok")
            self.assertEqual(labels["backend"]["http_status"], 200)
            self.assertIsInstance(labels["backend"]["elapsed_ms"], float)
            self.assertEqual(labels["caller"]["status"], "ok")
            self.assertEqual(labels["caller"]["http_status"], 200)
        finally:
            s1.shutdown()
            s1.server_close()
            t1.join(timeout=2)
            s2.shutdown()
            s2.server_close()
            t2.join(timeout=2)

    def test_unhealthy_endpoint_returns_one(self) -> None:
        s1, t1, url1 = _start_server(status_code=200)
        s2, t2, url2 = _start_server(status_code=503)
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = check_api_health.main(["--backend-url", url1, "--caller-url", url2])
            self.assertEqual(code, 1)
            data = json.loads(buf.getvalue().strip())
            self.assertEqual(data["exit_status"], 1)
            labels = {ep["label"]: ep for ep in data["endpoints"]}
            self.assertEqual(labels["backend"]["status"], "ok")
            self.assertEqual(labels["caller"]["status"], "unhealthy")
            self.assertEqual(labels["caller"]["http_status"], 503)
        finally:
            s1.shutdown()
            s1.server_close()
            t1.join(timeout=2)
            s2.shutdown()
            s2.server_close()
            t2.join(timeout=2)

    def test_timeout_returns_error_and_exit_one(self) -> None:
        s1, t1, url1 = _start_server(status_code=200, delay_seconds=0.3)
        s2, t2, url2 = _start_server(status_code=200)
        try:
            payload, code = check_api_health.run_health_checks(url1, url2, timeout=0.05)
            self.assertEqual(code, 1)
            labels = {ep["label"]: ep for ep in payload["endpoints"]}
            self.assertEqual(labels["backend"]["status"], "error")
            self.assertIsNone(labels["backend"]["http_status"])
            self.assertEqual(labels["caller"]["status"], "ok")
        finally:
            s1.shutdown()
            s1.server_close()
            t1.join(timeout=2)
            s2.shutdown()
            s2.server_close()
            t2.join(timeout=2)

    def test_redirect_is_not_followed(self) -> None:
        s1, t1, url1 = _start_server(redirect_to="http://example.com/health")
        s2, t2, url2 = _start_server()
        try:
            payload, code = check_api_health.run_health_checks(url1, url2)
            self.assertEqual(code, 1)
            backend = next(ep for ep in payload["endpoints"] if ep["label"] == "backend")
            self.assertEqual(backend["http_status"], 302)
        finally:
            s1.shutdown()
            s1.server_close()
            t1.join(timeout=2)
            s2.shutdown()
            s2.server_close()
            t2.join(timeout=2)

    def test_env_vars_used_when_cli_args_omitted(self) -> None:
        s1, t1, url1 = _start_server(status_code=200)
        s2, t2, url2 = _start_server(status_code=200)
        try:
            with patch.dict(
                os.environ,
                {"BACKEND_HEALTH_URL": url1, "CALLER_HEALTH_URL": url2},
                clear=False,
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    code = check_api_health.main([])
                self.assertEqual(code, 0)
        finally:
            s1.shutdown()
            s1.server_close()
            t1.join(timeout=2)
            s2.shutdown()
            s2.server_close()
            t2.join(timeout=2)

    def test_missing_urls_returns_exit_two(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = check_api_health.main([])
            self.assertEqual(code, 2)
            data = json.loads(buf.getvalue().strip())
            self.assertEqual(data["exit_status"], 2)


if __name__ == "__main__":
    unittest.main()
