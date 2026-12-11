#!/usr/bin/env python3
"""Workstream C smoke — import commit, DQ resolve, audit entity filters.

Disposable DB only (default legacy_ws_c @ 127.0.0.1:55434).
Does not touch FINAL_PROD / NEW_PRE_PROD / Neon. No migrations applied.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "packages" / "electoral_db" / "src"))

DB = os.environ.get(
    "WS_C_DATABASE_URL",
    "postgresql://postgres:postgres@127.0.0.1:55434/legacy_ws_c",
)
PORT = int(os.environ.get("WS_C_API_PORT", "8772"))
BASE = f"http://127.0.0.1:{PORT}"


def _http(method: str, path: str, *, token: str | None = None, body: dict | None = None):
    import urllib.error
    import urllib.request

    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode()
            if not raw:
                return resp.status, {}
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, {"raw": raw[:200]}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {"raw": raw[:500]}
        return exc.code, payload
    except urllib.error.URLError as exc:
        return 0, {"error": str(exc)}


async def provision_root_admin(username: str, password: str) -> int:
    from electoral_db import DatabaseSettings, create_runtime
    from electoral_db.auth import hash_password_with_new_salt
    from electoral_db.models import RootAdmins
    from sqlalchemy import select

    os.environ["DATABASE_URL"] = DB
    settings = DatabaseSettings.from_environment()
    runtime = create_runtime(settings)
    try:
        async with runtime.session() as session:
            hashed, salt = hash_password_with_new_salt(password)
            now = datetime.now(timezone.utc)
            existing = (
                await session.execute(select(RootAdmins).where(RootAdmins.username == username))
            ).scalar_one_or_none()
            if existing:
                existing.hashed_password = hashed
                existing.salt = salt
                existing.is_active = True
                existing.is_blocked = False
                existing.must_change_password = False
                existing.token_version = int(existing.token_version or 1) + 1
                await session.commit()
                return int(existing.root_admin_id)
            row = RootAdmins(
                username=username,
                hashed_password=hashed,
                salt=salt,
                is_active=True,
                is_blocked=False,
                must_change_password=False,
                password_changed_at=now,
                token_version=1,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return int(row.root_admin_id)
    finally:
        await runtime.dispose()


async def fetch_election_and_ac() -> tuple[int, int]:
    from electoral_db import DatabaseSettings, create_runtime
    from sqlalchemy import text

    os.environ["DATABASE_URL"] = DB
    settings = DatabaseSettings.from_environment()
    runtime = create_runtime(settings)
    try:
        async with runtime.session() as session:
            election_id = (
                await session.execute(text("SELECT election_id FROM elections ORDER BY election_id LIMIT 1"))
            ).scalar_one()
            ac_no = (
                await session.execute(text("SELECT ac_no FROM ac ORDER BY ac_no LIMIT 1"))
            ).scalar_one()
            return int(election_id), int(ac_no)
    finally:
        await runtime.dispose()


async def count_audit(*, entity_type: str, entity_id: str) -> int:
    from electoral_db import DatabaseSettings, create_runtime
    from sqlalchemy import text

    os.environ["DATABASE_URL"] = DB
    settings = DatabaseSettings.from_environment()
    runtime = create_runtime(settings)
    try:
        async with runtime.session() as session:
            return int(
                (
                    await session.execute(
                        text(
                            "SELECT COUNT(*) FROM root_admin_audit_logs "
                            "WHERE entity_type = :et AND entity_id = :eid"
                        ),
                        {"et": entity_type, "eid": entity_id},
                    )
                ).scalar_one()
            )
    finally:
        await runtime.dispose()


async def count_booths(election_id: int, ac_no: int, booth_no: str) -> int:
    from electoral_db import DatabaseSettings, create_runtime
    from sqlalchemy import text

    os.environ["DATABASE_URL"] = DB
    settings = DatabaseSettings.from_environment()
    runtime = create_runtime(settings)
    try:
        async with runtime.session() as session:
            return int(
                (
                    await session.execute(
                        text(
                            "SELECT COUNT(*) FROM election_booths "
                            "WHERE election_id = :eid AND ac_no = :ac AND booth_no = :bn"
                        ),
                        {"eid": election_id, "ac": ac_no, "bn": booth_no},
                    )
                ).scalar_one()
            )
    finally:
        await runtime.dispose()


def main() -> int:
    results: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        status = "PASS" if ok else "FAIL"
        results.append({"name": name, "status": status, "detail": detail})
        print(f"[{status}] {name}" + (f" — {detail}" if detail else ""))

    if "55434" not in DB:
        print(f"REFUSING non-disposable DB: {DB}")
        return 2

    auth_secret = secrets.token_urlsafe(48)
    root_secret = secrets.token_urlsafe(48)
    username = "ws_c_" + uuid.uuid4().hex[:8]
    password = secrets.token_urlsafe(16)
    # booth_no must parse as a positive integer for validate/commit.
    booth_marker = str(900000 + (int(uuid.uuid4().hex[:6], 16) % 90000))

    print(f"DB={DB}")
    print(f"API={BASE}")
    rid = asyncio.run(provision_root_admin(username, password))
    print(f"provisioned root_admin id={rid} user={username}")
    election_id, ac_no = asyncio.run(fetch_election_and_ac())
    print(f"context election_id={election_id} ac_no={ac_no} booth={booth_marker}")

    env = {
        **{
            k: v
            for k, v in os.environ.items()
            if not any(x in k.upper() for x in ["DATABASE", "NEON", "SUPABASE", "TOKEN", "SECRET", "VITE_"])
        },
        "DATABASE_URL": DB,
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "4",
        "DB_STATEMENT_CACHE_SIZE": "0",
        "DB_CONNECT_TIMEOUT": "10",
        "DB_POOL_TIMEOUT": "5",
        "AUTH_JWT_SECRET": auth_secret,
        "ROOT_ADMIN_JWT_SECRET": root_secret,
        "ENVIRONMENT": "development",
        "FRONTEND_ORIGINS": "http://127.0.0.1:5173",
        "TRUST_PROXY": "false",
        "CALL_WEBHOOK_SECRET": secrets.token_urlsafe(24),
    }

    log_path = Path("/tmp/ws-c-api.log")
    log = open(log_path, "w")
    proc = subprocess.Popen(
        [
            str(REPO / "backend" / ".venv" / "bin" / "python"),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
        ],
        cwd=str(REPO / "backend"),
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        ready = False
        for _ in range(50):
            time.sleep(0.4)
            code, _ = _http("GET", "/api/health")
            if code == 200:
                ready = True
                break
            code, _ = _http("GET", "/docs")
            if code == 200:
                ready = True
                break
        check("api_ready", ready, f"log={log_path}")
        if not ready:
            print(log_path.read_text()[-2000:])
            return 1

        # Login
        code, login = _http("POST", "/api/root-admin/login", body={"username": username, "password": password})
        token = login.get("access_token") or (login.get("data") or {}).get("access_token")
        check("login", code == 200 and bool(token), f"status={code}")
        if not token:
            print(login)
            return 1

        # Capabilities
        code, caps = _http("GET", "/api/root-admin/settings/capabilities", token=token)
        mods = (caps.get("capabilities") or {}).get("modules") or {}
        check(
            "caps_import_commit",
            code == 200 and mods.get("imports", {}).get("commit") is True,
            f"status={code} commit={mods.get('imports', {}).get('commit')}",
        )
        check(
            "caps_dq_resolve",
            code == 200 and mods.get("data_quality", {}).get("resolve_persistent") is True,
            f"status={code}",
        )
        check(
            "caps_audit_entity_filters",
            code == 200 and mods.get("audit_logs", {}).get("entity_filters") is True,
            f"status={code}",
        )
        check(
            "caps_refresh_blocked",
            mods.get("imports", {}).get("production_refresh") is False,
            str(mods.get("imports", {}).get("production_refresh")),
        )

        # Forever-forbidden endpoints stay 501
        code, _ = _http("POST", "/api/root-admin/import-batches/refresh", token=token, body={})
        check("refresh_501", code == 501, f"status={code}")
        code, _ = _http("POST", "/api/root-admin/database/refresh", token=token, body={})
        check("database_refresh_501", code == 501, f"status={code}")
        code, _ = _http("POST", "/api/root-admin/import-batches/geojson", token=token, body={})
        check("geojson_501", code == 501, f"status={code}")

        # Create staging batch with unique booth
        create_body = {
            "election_id": election_id,
            "source_file": f"ws_c_smoke_{booth_marker}.csv",
            "rows": [
                {
                    "ac_no": str(ac_no),
                    "booth_no": booth_marker,
                    "station_name_raw": f"WS-C Smoke Booth {booth_marker}",
                    "electors": "100",
                    "votes_polled": "80",
                    "valid_votes": "75",
                    "votes_bjp": "40",
                    "votes_rld": "30",
                    "votes_other_nota": "5",
                    "source_line": 1,
                }
            ],
        }
        code, created = _http("POST", "/api/root-admin/import-batches", token=token, body=create_body)
        batch = created.get("batch") or created
        batch_id = batch.get("batch_id")
        check("import_create", code in {200, 201} and batch_id, f"status={code} batch={batch_id}")
        if not batch_id:
            print(created)
            return 1

        # Commit without reason/confirm → 422/400
        code, _ = _http(
            "POST",
            f"/api/root-admin/import-batches/{batch_id}/commit",
            token=token,
            body={"reason": "x", "confirm": False},
        )
        check("commit_gate_reason_confirm", code in {400, 422}, f"status={code}")

        # Validate
        code, validated = _http(
            "POST",
            f"/api/root-admin/import-batches/{batch_id}/validate",
            token=token,
            body={},
        )
        v_status = (validated.get("batch") or validated).get("status")
        check("import_validate", code == 200 and v_status == "validated", f"status={code} batch_status={v_status}")

        before_booths = asyncio.run(count_booths(election_id, ac_no, booth_marker))

        # Commit success
        code, committed = _http(
            "POST",
            f"/api/root-admin/import-batches/{batch_id}/commit",
            token=token,
            body={
                "reason": "Workstream C smoke commit — promote staging to electoral tables",
                "confirm": True,
                "notes": "smoke_ws_c",
            },
        )
        c_batch = committed.get("batch") or {}
        summary = committed.get("summary") or {}
        check(
            "import_commit",
            code == 200 and c_batch.get("status") == "committed",
            f"status={code} batch={c_batch.get('status')} summary={summary}",
        )
        after_booths = asyncio.run(count_booths(election_id, ac_no, booth_marker))
        check(
            "import_commit_wrote_booth",
            after_booths >= max(1, before_booths),
            f"before={before_booths} after={after_booths}",
        )

        # Idempotent re-commit
        code, again = _http(
            "POST",
            f"/api/root-admin/import-batches/{batch_id}/commit",
            token=token,
            body={"reason": "idempotent re-commit smoke", "confirm": True},
        )
        again_summary = again.get("summary") or {}
        check(
            "import_commit_idempotent",
            code == 200 and again_summary.get("idempotent") is True,
            f"status={code} summary={again_summary}",
        )

        audit_commit = asyncio.run(count_audit(entity_type="import_batch", entity_id=str(batch_id)))
        check("audit_commit_entity", audit_commit >= 1, f"count={audit_commit}")

        # Abort path on a fresh batch
        code, abort_batch = _http(
            "POST",
            "/api/root-admin/import-batches",
            token=token,
            body={
                "election_id": election_id,
                "source_file": f"ws_c_abort_{booth_marker}.csv",
                "rows": [
                    {
                        "ac_no": str(ac_no),
                        "booth_no": f"{booth_marker}A",
                        "electors": "10",
                        "source_line": 1,
                    }
                ],
            },
        )
        abort_id = (abort_batch.get("batch") or abort_batch).get("batch_id")
        code, aborted = _http(
            "POST",
            f"/api/root-admin/import-batches/{abort_id}/abort?delete_staging=true",
            token=token,
            body={},
        )
        a_status = (aborted.get("batch") or aborted).get("status")
        check("import_abort", code == 200 and a_status == "aborted", f"status={code} batch={a_status}")

        # DQ resolve — pick a live issue or synthesize a key from catalog
        code, dq_list = _http(
            "GET",
            "/api/root-admin/data-quality/issues?page=1&page_size=5&include_resolved=false",
            token=token,
        )
        items = dq_list.get("items") or []
        if items:
            issue = items[0]
            issue_key = issue.get("issue_key") or issue.get("id")
        else:
            issue_key = f"BOOTH_MISSING_PS_LINK:election_booth:smoke-{booth_marker}"
        check("dq_list", code == 200, f"status={code} open_items={len(items)} key={issue_key}")

        code, _ = _http(
            "POST",
            f"/api/root-admin/data-quality/issues/{issue_key}/resolve",
            token=token,
            body={"status": "resolved", "reason": "x", "confirm": False},
        )
        check("dq_resolve_gate", code in {400, 422}, f"status={code}")

        code, resolved = _http(
            "POST",
            f"/api/root-admin/data-quality/issues/{issue_key}/resolve",
            token=token,
            body={
                "status": "resolved",
                "reason": "Workstream C smoke persistent resolve",
                "confirm": True,
            },
        )
        check(
            "dq_resolve",
            code == 200
            and (resolved.get("resolution") or {}).get("status") == "resolved",
            f"status={code} body_keys={list(resolved)[:8]}",
        )

        code, resolutions = _http(
            "GET",
            f"/api/root-admin/data-quality/resolutions?q={issue_key.split(':')[0]}&page=1&page_size=20",
            token=token,
        )
        res_items = resolutions.get("items") or []
        check(
            "dq_resolutions_list",
            code == 200 and any(str(r.get("issue_key")) == issue_key for r in res_items),
            f"status={code} n={len(res_items)}",
        )

        # Reopened then resolved again
        code, reopened = _http(
            "POST",
            "/api/root-admin/data-quality/resolve",
            token=token,
            body={
                "issue_key": issue_key,
                "status": "reopened",
                "reason": "Workstream C smoke reopen",
                "confirm": True,
            },
        )
        check(
            "dq_reopen",
            code == 200 and (reopened.get("resolution") or {}).get("status") == "reopened",
            f"status={code}",
        )

        # Audit entity filters
        code, audit_filt = _http(
            "GET",
            f"/api/root-admin/audit-logs?entity_type=import_batch&entity_id={batch_id}&page=1&page_size=20",
            token=token,
        )
        audit_items = audit_filt.get("items") or []
        check(
            "audit_entity_filter",
            code == 200 and len(audit_items) >= 1,
            f"status={code} n={len(audit_items)}",
        )
        check(
            "audit_entity_filter_match",
            all(
                str(i.get("entity_type")) == "import_batch"
                and str(i.get("entity_id")) == str(batch_id)
                for i in audit_items
            ),
            f"sample={[ (i.get('entity_type'), i.get('entity_id')) for i in audit_items[:3] ]}",
        )

        # Audit mutations remain forbidden
        if audit_items:
            aid = audit_items[0].get("audit_id")
            code, _ = _http("DELETE", f"/api/root-admin/audit-logs/{aid}", token=token)
            check("audit_delete_forbidden", code in {404, 405, 501}, f"status={code}")

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()

    failed = [r for r in results if r["status"] != "PASS"]
    out = REPO / "audits" / "root-admin-ws-c-smoke.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"db": DB, "port": PORT, "results": results, "failed": len(failed)}, indent=2))
    print(f"\nWrote {out} — {len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
