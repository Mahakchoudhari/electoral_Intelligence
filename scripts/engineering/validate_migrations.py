#!/usr/bin/env python3
"""Validate canonical Alembic history, manifest, safety guards, and optional local schema."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = ROOT / "packages/electoral_db/alembic.ini"
EXPECTED_HEAD = "legacy_20261211_06"
EXPECTED_BASELINE = "legacy_20261210_01"
SYNTHETIC_URL = "postgresql://localhost/electoral_intelligence"


def run(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, env=env, text=True, capture_output=True)


def check_local_target(value: str) -> bool:
    parsed = urlsplit(value)
    return (
        parsed.scheme.split("+", 1)[0] in {"postgres", "postgresql"}
        and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        and parsed.port == 55434
        and parsed.path.lstrip("/").startswith("legacy_")
    )


def find_startup_ddl(paths: list[Path]) -> list[str]:
    """Return application startup files containing direct schema DDL."""
    pattern = re.compile(
        r"(?i)\b(?:ALTER\s+TABLE|CREATE\s+(?:TABLE|INDEX|SEQUENCE|SCHEMA|TYPE|FUNCTION|TRIGGER|POLICY|EXTENSION)|DROP\s+(?:TABLE|INDEX|SEQUENCE|SCHEMA|TYPE|FUNCTION|TRIGGER|POLICY|EXTENSION))\b"
    )
    return [
        str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)
        for path in paths
        if pattern.search(path.read_text())
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-schema", action="store_true", help="also run the read-only local metadata comparison")
    parser.add_argument("--baseline-only", action="store_true", help="verify baseline revision presence alongside head")
    parser.add_argument("--record", action="store_true", help="append results to TEST_RESULTS.json")
    args = parser.parse_args()
    report = {"observed_at": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="seconds"), "results": []}

    ini = ALEMBIC_INI.read_text()
    has_configured_url = re.search(r"(?im)^\s*sqlalchemy\.url\s*=", ini) is not None
    has_legacy_ini = (ROOT / "alembic-legacy.ini").exists()
    has_legacy_dir = (ROOT / "packages/electoral_db/legacy_migrations").exists()
    report["results"].append({
        "name": "Single credential-free Alembic config",
        "status": "FAILED" if (has_configured_url or has_legacy_ini or has_legacy_dir) else "PASSED",
        "result": "Consolidated packages/electoral_db/alembic.ini and packages/electoral_db/migrations only",
    })

    env = os.environ.copy()
    env["DATABASE_URL"] = SYNTHETIC_URL
    env["PYTHONPATH"] = str(ROOT / "packages/electoral_db/src") + (f":{env['PYTHONPATH']}" if env.get("PYTHONPATH") else "")
    heads = run([sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "heads"], env)
    head_lines = [line.strip() for line in heads.stdout.splitlines() if line.strip()]
    alembic_missing = "No module named alembic" in heads.stderr
    head_ok = heads.returncode == 0 and len(head_lines) == 1 and EXPECTED_HEAD in head_lines[0]
    head_status = "PASSED" if head_ok else "BLOCKED" if alembic_missing else "FAILED"
    report["results"].append({
        "name": "Single Alembic head",
        "status": head_status,
        "head_count": len(head_lines),
        "heads": head_lines,
        "exit_code": heads.returncode,
        "result": "Alembic is not installed in this interpreter; use the migration extra environment." if alembic_missing else None,
    })

    started = time.perf_counter()
    history = run([sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "history"], env)
    history_text = history.stdout
    history_ok = (
        history.returncode == 0
        and EXPECTED_BASELINE in history_text
        and EXPECTED_HEAD in history_text
        and "20261210_08" not in history_text
        and "20261209_03" not in history_text
    )
    artifact_check = run([sys.executable, "-c", "from electoral_db.baseline import verify_artifacts; verify_artifacts()"], env)
    blind_stamp = run([sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "stamp", "head"], env)
    guard_ok = blind_stamp.returncode != 0 and "guarded electoral_db.baseline API" in (blind_stamp.stderr + blind_stamp.stdout)
    lineage_status = "PASSED" if (history_ok and artifact_check.returncode == 0 and guard_ok) else "BLOCKED" if alembic_missing else "FAILED"
    report["results"].append({
        "name": "Lineage history, manifest checksums, and blind-stamp guard",
        "status": lineage_status,
        "duration_seconds": round(time.perf_counter() - started, 3),
        "history_ok": history_ok,
        "manifest_ok": artifact_check.returncode == 0,
        "blind_stamp_refused": guard_ok,
    })

    app_startups = [ROOT / "backend/app/main.py", ROOT / "caller-service/app/main.py"]
    startup_calls = []
    for path in app_startups:
        source = path.read_text()
        if re.search(r"\balembic\b|command\.upgrade\s*\(", source, re.I):
            startup_calls.append(str(path.relative_to(ROOT)))
    report["results"].append({"name": "No app-startup migration invocation", "status": "PASSED" if not startup_calls else "FAILED", "matches": startup_calls})
    startup_ddl = find_startup_ddl(app_startups)
    report["results"].append({"name": "No application startup schema DDL", "status": "PASSED" if not startup_ddl else "FAILED", "matches": startup_ddl})

    if args.local_schema:
        url = os.environ.get("DATABASE_URL", "")
        if not check_local_target(url):
            report["results"].append({"name": "Approved local schema comparison", "status": "FAILED", "result": "DATABASE_URL must target isolated loopback:55434/legacy_*"})
        else:
            local_env = os.environ.copy()
            local_env["DATABASE_URL"] = url
            local_env["PYTHONPATH"] = env["PYTHONPATH"]
            result = run([sys.executable, "-m", "electoral_db.schema_check", "--if-unversioned"], local_env)
            report["results"].append({"name": "Approved local schema comparison", "status": "PASSED" if result.returncode == 0 else "FAILED", "exit_code": result.returncode, "result": result.stdout.strip() or "Read-only metadata comparison failed; inspect stderr locally."})

    statuses = {item["status"] for item in report["results"]}
    report["status"] = "PASSED" if statuses == {"PASSED"} else "FAILED" if "FAILED" in statuses else "BLOCKED"
    print(json.dumps(report, indent=2))
    if args.record:
        path = ROOT / "TEST_RESULTS.json"
        data = (
            json.loads(path.read_text())
            if path.exists()
            else {"schema_version": 1, "results": []}
        )
        test_status = "VERIFIED" if report["status"] == "PASSED" else report["status"]
        data["results"].append({"test_id": f"MIG-{report['observed_at']}", "phase": None, "name": "Migration validation script", "status": test_status, "command": "python scripts/engineering/validate_migrations.py", "target": "local repository; optional loopback DB only", "observed_at": report["observed_at"], "duration_seconds": None, "result": report["status"], "report": None})
        data["updated_at"] = report["observed_at"]
        path.write_text(json.dumps(data, indent=2) + "\n")
    return 0 if report["status"] == "PASSED" else 2 if report["status"] == "BLOCKED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
