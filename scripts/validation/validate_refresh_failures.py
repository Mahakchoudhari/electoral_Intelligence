"""Safe failure-handling verification for the Phase 5 refresh orchestrator."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from electoral_db.baseline import DATABASES, ROOT

REPORTS = ROOT / "reports/legacy-phase-5"
PYTHON = ROOT / ".legacy-venv/bin/python"
ORCH = ROOT / "scripts/database/refresh_database.py"
DUMP = Path("/home/mayank/db-backups/production.dump")
GOOD_SHA = "c3523464e81a0758af29ca3df26eda3a2ec4efc0c7d28c96593bfceaf6c2a0a2"


def run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(PYTHON), str(ORCH), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={
            **dict(**{k: v for k, v in __import__("os").environ.items()}),
            "PYTHONPATH": str(ROOT / "packages/electoral_db/src"),
        },
    )


def expect_fail(name: str, args: list[str], needle: str) -> dict:
    proc = run(args)
    ok = proc.returncode != 0 and needle.lower() in (proc.stderr + proc.stdout).lower()
    return {
        "name": name,
        "status": "PASS" if ok else "FAIL",
        "exit_code": proc.returncode,
        "needle": needle,
        "stderr_sample": (proc.stderr or proc.stdout)[:400],
    }


def main() -> dict:
    assert "legacy_p5_failtest" in DATABASES
    cases = []

    cases.append(
        expect_fail(
            "bad_checksum",
            [
                "--dry-run",
                "--source-dump",
                str(DUMP),
                "--expected-sha256",
                "0" * 64,
            ],
            "checksum",
        )
    )

    cases.append(
        expect_fail(
            "source_inventory_destination_forbidden",
            [
                "--offline-rehearse",
                "--database",
                "legacy_source_01",  # registered but forbidden write destination
                "--source-dump",
                str(DUMP),
            ],
            "rejected target",
        )
    )
    unknown = subprocess.run(
        [
            str(PYTHON),
            str(ORCH),
            "--offline-rehearse",
            "--database",
            "not_a_registered_db",
            "--source-dump",
            str(DUMP),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={
            **dict(**{k: v for k, v in __import__("os").environ.items()}),
            "PYTHONPATH": str(ROOT / "packages/electoral_db/src"),
        },
    )
    cases.append(
        {
            "name": "unrecognized_database_cli",
            "status": "PASS"
            if unknown.returncode != 0
            and (
                "invalid choice" in (unknown.stderr + unknown.stdout).lower()
                or "unrecognized" in (unknown.stderr + unknown.stdout).lower()
            )
            else "FAIL",
            "exit_code": unknown.returncode,
            "stderr_sample": (unknown.stderr or unknown.stdout)[:300],
        }
    )

    # Existing destination without --allow-recreate
    # Ensure failtest DB exists first via a tiny createdb if needed.
    subprocess.run(
        [
            "docker",
            "exec",
            "electoral-legacy-baseline-20261210",
            "psql",
            "-U",
            "postgres",
            "-c",
            "SELECT 1",
        ],
        check=True,
        capture_output=True,
    )
    # Create empty DB if missing so the refusal path is exercised when present.
    exists = subprocess.run(
        [
            "docker",
            "exec",
            "electoral-legacy-baseline-20261210",
            "psql",
            "-U",
            "postgres",
            "-Atc",
            "SELECT 1 FROM pg_database WHERE datname='legacy_p5_failtest'",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if exists.stdout.strip() != "1":
        subprocess.run(
            [
                "docker",
                "exec",
                "electoral-legacy-baseline-20261210",
                "createdb",
                "-U",
                "postgres",
                "legacy_p5_failtest",
            ],
            check=True,
        )
    cases.append(
        expect_fail(
            "existing_destination_without_recreate",
            [
                "--offline-rehearse",
                "--database",
                "legacy_p5_failtest",
                "--source-dump",
                str(DUMP),
            ],
            "already exists",
        )
    )

    cases.append(
        expect_fail(
            "remote_production_refresh_refused",
            ["--production-refresh", "--source-dump", str(DUMP), "--database", "legacy_p5_failtest"],
            "--expected-sha256 is required for production-refresh",
        )
    )

    cases.append(
        expect_fail(
            "remote_production_refresh_without_replace_approval_refused",
            [
                "--production-refresh",
                "--source-dump",
                str(DUMP),
                "--expected-sha256",
                GOOD_SHA,
                "--database",
                "legacy_p5_failtest",
            ],
            "missing --i-approve-replace-destination",
        )
    )

    cases.append(
        expect_fail(
            "remote_production_refresh_without_destination_or_auth_refused",
            [
                "--production-refresh",
                "--source-dump",
                str(DUMP),
                "--expected-sha256",
                GOOD_SHA,
                "--i-approve-replace-destination",
                "--destination-url",
                "postgresql://postgres@unauthorized.invalid:5432/neondb",
            ],
            "provide exactly one of --authorize-preprod or --authorize-final-prod",
        )
    )

    cases.append(
        expect_fail(
            "destination_url_refused",
            [
                "--offline-rehearse",
                "--database",
                "legacy_p5_failtest",
                "--source-dump",
                str(DUMP),
                "--destination-url",
                "postgresql://postgres@127.0.0.1:5432/somewhere",
            ],
            "--destination-url requires --production-refresh",
        )
    )

    # Node wrapper refuses improved-schema flags
    node = subprocess.run(
        [
            "node",
            str(ROOT / "scripts/refresh-production-db.mjs"),
            "--stamp-alembic",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    cases.append(
        {
            "name": "node_forbids_stamp_alembic",
            "status": "PASS" if node.returncode != 0 and "forbidden" in node.stderr.lower() else "FAIL",
            "exit_code": node.returncode,
            "stderr_sample": node.stderr[:300],
        }
    )

    node2 = subprocess.run(
        [
            "node",
            str(ROOT / "scripts/refresh-production-db.mjs"),
            "--local-pg36",
            "--rehearse",
            "--source-dump",
            str(DUMP),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    cases.append(
        {
            "name": "node_forbids_local_pg36_improved_path",
            "status": "PASS" if node2.returncode != 0 and "local-pg36" in node2.stderr.lower() else "FAIL",
            "exit_code": node2.returncode,
            "stderr_sample": node2.stderr[:300],
        }
    )

    # Dry-run must not create databases
    before = subprocess.run(
        [
            "docker",
            "exec",
            "electoral-legacy-baseline-20261210",
            "psql",
            "-U",
            "postgres",
            "-Atc",
            "SELECT datname FROM pg_database ORDER BY 1",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    dry = run(["--dry-run", "--source-dump", str(DUMP), "--expected-sha256", GOOD_SHA])
    after = subprocess.run(
        [
            "docker",
            "exec",
            "electoral-legacy-baseline-20261210",
            "psql",
            "-U",
            "postgres",
            "-Atc",
            "SELECT datname FROM pg_database ORDER BY 1",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    cases.append(
        {
            "name": "dry_run_no_db_writes",
            "status": "PASS" if dry.returncode == 0 and before == after else "FAIL",
            "exit_code": dry.returncode,
        }
    )

    status = "PASS" if all(c["status"] == "PASS" for c in cases) else "FAIL"
    out = {"status": status, "cases": cases}
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "failure-tests.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    if status != "PASS":
        raise SystemExit(1)
    return out


if __name__ == "__main__":
    main()
