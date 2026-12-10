#!/usr/bin/env python3
"""P11 offline migration rehearsal: refresh → stack → API smoke → build → browser smoke."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

from electoral_db.baseline import ROOT

REPORTS = ROOT / "reports/legacy-phase-5"
PRIVATE = ROOT / ".phase5-private"
PYTHON = ROOT / ".legacy-venv/bin/python"
DUMP = Path("/home/mayank/db-backups/production.dump")
GOOD_SHA = "c3523464e81a0758af29ca3df26eda3a2ec4efc0c7d28c96593bfceaf6c2a0a2"


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=ROOT, check=True, **kwargs)


def main() -> dict:
    p = argparse.ArgumentParser()
    p.add_argument("--database", required=True)
    p.add_argument("--allow-recreate", action="store_true")
    p.add_argument("--skip-browser", action="store_true")
    p.add_argument("--skip-build", action="store_true")
    args = p.parse_args()

    REPORTS.mkdir(parents=True, exist_ok=True)
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    os.chmod(PRIVATE, 0o700)

    timings = {}
    total_t0 = time.perf_counter()
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "packages/electoral_db/src"),
        "PYTHON_DOTENV_DISABLED": "1",
    }

    # 1) Refresh
    t0 = time.perf_counter()
    refresh_cmd = [
        str(PYTHON),
        "scripts/database/refresh_database.py",
        "--offline-rehearse",
        "--database",
        args.database,
        "--source-dump",
        str(DUMP),
        "--expected-sha256",
        GOOD_SHA,
    ]
    if args.allow_recreate:
        refresh_cmd.append("--allow-recreate")
    proc = subprocess.run(refresh_cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    (REPORTS / f"refresh-{args.database}.stdout.json").write_text(combined)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or proc.stdout)
    # Report JSON is the last top-level object on stdout (Alembic chatter redirected).
    payload = proc.stdout.strip()
    start = payload.rfind("\n{")
    if start == -1:
        start = payload.find("{")
    else:
        start += 1
    if start < 0:
        raise RuntimeError("Refresh produced no JSON report on stdout")
    refresh = json.loads(payload[start:])
    timings["refresh_total"] = refresh.get("timings", {}).get("total")
    timings["restore"] = refresh.get("timings", {}).get("restore")
    timings["schema_verify_and_inventory"] = refresh.get("timings", {}).get("schema_verify_and_inventory")
    timings["baseline_adoption"] = refresh.get("timings", {}).get("baseline_adoption")
    timings["incremental_migrations"] = refresh.get("timings", {}).get("incremental_migrations")
    timings["data_preservation"] = refresh.get("timings", {}).get("data_preservation")
    timings["refresh_wall"] = round(time.perf_counter() - t0, 3)

    # 2) Start stack
    t0 = time.perf_counter()
    stack = json.loads(
        subprocess.check_output(
            [str(PYTHON), "scripts/validation/rehearsal/stack.py", "--database", args.database],
            cwd=ROOT,
            env=env,
            text=True,
        )
    )
    timings["application_startup"] = round(time.perf_counter() - t0, 3)

    try:
        # 3) API smoke
        t0 = time.perf_counter()
        api = json.loads(
            subprocess.check_output(
                [str(PYTHON), "scripts/validation/rehearsal/smoke_api.py"],
                cwd=ROOT,
                env=env,
                text=True,
            )
        )
        timings["api_validation"] = round(time.perf_counter() - t0, 3)

        # 4) Production frontend build
        build = {"status": "SKIPPED"}
        if not args.skip_build:
            t0 = time.perf_counter()
            out_dir = PRIVATE / "frontend-dist"
            config = PRIVATE / "vite.config.mjs"
            if not config.exists():
                raise RuntimeError("vite.config.mjs missing; stack.py should have created it")
            run(
                [
                    "npm",
                    "--prefix",
                    "frontend",
                    "run",
                    "build",
                    "--",
                    "--config",
                    str(config),
                    "--mode",
                    "qa",
                    "--outDir",
                    str(out_dir),
                ],
                env={k: v for k, v in env.items() if not k.startswith("VITE_")},
            )
            timings["frontend_build"] = round(time.perf_counter() - t0, 3)
            build = {"status": "PASS", "outDir": str(out_dir)}

        # 5) Browser smoke
        browser = {"status": "SKIPPED"}
        if not args.skip_browser:
            t0 = time.perf_counter()
            browser = json.loads(
                subprocess.check_output(
                    ["node", "scripts/validation/rehearsal/smoke_browser.mjs"],
                    cwd=ROOT,
                    env=env,
                    text=True,
                )
            )
            timings["browser_smoke"] = round(time.perf_counter() - t0, 3)
    finally:
        subprocess.run(
            [str(PYTHON), "scripts/validation/rehearsal/stop_stack.py"],
            cwd=ROOT,
            env=env,
            check=False,
        )

    timings["total_rehearsal"] = round(time.perf_counter() - total_t0, 3)
    out = {
        "status": "PASS",
        "database": args.database,
        "refresh_status": refresh.get("status"),
        "alembic_version": refresh.get("upgrade", {}).get("revision"),
        "preservation": refresh.get("preservation", {}).get("status"),
        "stack": stack.get("status"),
        "api_smoke": api.get("status"),
        "frontend_build": build,
        "browser_smoke": browser.get("status"),
        "timings": timings,
        "human_approval_required": True,
    }
    (REPORTS / f"rehearsal-{args.database}.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    return out


if __name__ == "__main__":
    main()
