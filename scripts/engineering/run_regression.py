#!/usr/bin/env python3
"""Run the existing targeted Python checks; optional frontend builds are opt-in."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]


def run_command(name: str, command: list[str], cwd: Path, extra_env: dict[str, str] | None = None) -> dict:
    started = time.perf_counter()
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    result = subprocess.run(command, cwd=cwd, env=env, text=True, capture_output=True)
    summary = next((line.strip() for line in (result.stdout + "\n" + result.stderr).splitlines()
                    if re.fullmatch(r"Ran \d+ tests? in [0-9.]+s", line.strip())), None)
    return {
        "name": name,
        "status": "PASSED" if result.returncode == 0 else "FAILED",
        "command": command,
        "duration_seconds": round(time.perf_counter() - started, 3),
        "exit_code": result.returncode,
        "output_summary": summary,
    }


def python_syntax_check() -> dict:
    started = time.perf_counter()
    roots = [ROOT / "backend/app", ROOT / "caller-service/app", ROOT / "packages/electoral_db/src", ROOT / "packages/electoral_db/migrations"]
    files = sorted(p for root in roots for p in root.rglob("*.py") if "__pycache__" not in p.parts)
    failures = []
    for path in files:
        try:
            compile(path.read_text(), str(path), "exec")
        except (SyntaxError, UnicodeDecodeError) as exc:
            failures.append({"file": str(path.relative_to(ROOT)), "error": str(exc)})
    return {
        "name": "Python syntax",
        "status": "PASSED" if not failures else "FAILED",
        "command": "compile() over backend/app, caller-service/app, package src and migrations",
        "duration_seconds": round(time.perf_counter() - started, 3),
        "files_checked": len(files),
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", action="store_true", help="also run existing frontend build scripts")
    parser.add_argument("--record", action="store_true", help="append actual results to TEST_RESULTS.json")
    args = parser.parse_args()

    results = [
        run_command(
            "Shared package unit tests",
            [sys.executable, "-m", "unittest", "discover", "-s", "packages/electoral_db/tests", "-v"],
            ROOT,
            {"PYTHONPATH": str(ROOT / "packages/electoral_db/src")},
        ),
        run_command(
            "Engineering validator unit tests",
            [sys.executable, "-m", "unittest", "discover", "-s", "scripts/engineering", "-p", "test_*.py", "-v"],
            ROOT,
        ),
        python_syntax_check(),
    ]
    if args.frontend:
        for package in ("frontend", "caller-frontend"):
            manifest = ROOT / package / "package.json"
            if manifest.exists():
                results.append(run_command(f"{package} build", ["npm", "run", "build"], ROOT / package))

    stamp = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="seconds")
    report = {"observed_at": stamp, "results": results, "status": "PASSED" if all(r["status"] == "PASSED" for r in results) else "FAILED"}
    print(json.dumps(report, indent=2))

    if args.record:
        path = ROOT / "TEST_RESULTS.json"
        data = json.loads(path.read_text()) if path.exists() else {"schema_version": 1, "results": []}
        for result in results:
            data["results"].append({
                "test_id": f"REG-{uuid.uuid4().hex[:12]}",
                "phase": None,
                "name": result["name"],
                "status": "VERIFIED" if result["status"] == "PASSED" else "FAILED",
                "command": result["command"],
                "target": "local repository only",
                "observed_at": stamp,
                "duration_seconds": result["duration_seconds"],
                "result": result.get("output_summary") or result.get("failures") or result["status"],
                "report": None,
            })
        data["updated_at"] = stamp
        path.write_text(json.dumps(data, indent=2) + "\n")

    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
