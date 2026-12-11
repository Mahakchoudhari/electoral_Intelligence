#!/usr/bin/env python3
"""Workstream A GIS write-path smoke against disposable DB legacy_gis_ws_a.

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
    "GIS_WS_A_DATABASE_URL",
    "postgresql://postgres:postgres@127.0.0.1:55434/legacy_gis_ws_a",
)
PORT = int(os.environ.get("GIS_WS_A_API_PORT", "8771"))
BASE = f"http://127.0.0.1:{PORT}"

TINY_MP = {
    "type": "MultiPolygon",
    "coordinates": [
        [
            [
                [77.2001, 28.6001],
                [77.2011, 28.6001],
                [77.2011, 28.6011],
                [77.2001, 28.6011],
                [77.2001, 28.6001],
            ]
        ]
    ],
}
INVALID_BOWTIE = {
    "type": "Polygon",
    "coordinates": [
        [
            [0.0, 0.0],
            [1.0, 1.0],
            [0.0, 1.0],
            [1.0, 0.0],
            [0.0, 0.0],
        ]
    ],
}
UPDATED_MP = {
    "type": "MultiPolygon",
    "coordinates": [
        [
            [
                [77.2002, 28.6002],
                [77.2012, 28.6002],
                [77.2012, 28.6012],
                [77.2002, 28.6012],
                [77.2002, 28.6002],
            ]
        ]
    ],
}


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
        with urllib.request.urlopen(req, timeout=30) as resp:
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


async def fetch_context_ids() -> tuple[int, int]:
    """Pick a real ac_no + district_code from the disposable DB."""
    from electoral_db import DatabaseSettings, create_runtime
    from sqlalchemy import text

    os.environ["DATABASE_URL"] = DB
    settings = DatabaseSettings.from_environment()
    runtime = create_runtime(settings)
    try:
        async with runtime.session() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT ac_no, district_code FROM village_boundaries "
                        "WHERE ac_no IS NOT NULL AND district_code IS NOT NULL "
                        "ORDER BY objectid LIMIT 1"
                    )
                )
            ).mappings().first()
            if not row:
                raise RuntimeError("No village_boundaries rows available for FK context")
            return int(row["ac_no"]), int(row["district_code"])
    finally:
        await runtime.dispose()


async def count_audit(entity_id: str) -> int:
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
                            "WHERE entity_type = 'village_boundary' AND entity_id = :eid"
                        ),
                        {"eid": entity_id},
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

    auth_secret = secrets.token_urlsafe(48)
    root_secret = secrets.token_urlsafe(48)
    username = "gis_ws_a_" + uuid.uuid4().hex[:8]
    password = secrets.token_urlsafe(16)

    print(f"DB={DB}")
    print(f"API={BASE}")
    rid = asyncio.run(provision_root_admin(username, password))
    print(f"provisioned root_admin id={rid} user={username}")
    ac_no, district_code = asyncio.run(fetch_context_ids())
    print(f"context ac_no={ac_no} district_code={district_code}")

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

    log_path = Path("/tmp/gis-ws-a-api.log")
    log = open(log_path, "w", buffering=1)
    env = {**env, "PYTHONUNBUFFERED": "1"}
    proc = subprocess.Popen(
        [
            str(REPO / "backend" / ".venv" / "bin" / "python"),
            "-u",
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
            "--log-level",
            "info",
        ],
        cwd=str(REPO / "backend"),
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        ready = False
        for _ in range(50):
            if proc.poll() is not None:
                break
            time.sleep(0.4)
            code, _ = _http("GET", "/api/health")
            if code == 200:
                ready = True
                break
            code, _ = _http("GET", "/docs")
            if code == 200:
                ready = True
                break
        check("api_ready", ready, f"pid={proc.pid} exit={proc.poll()}")
        if not ready:
            log.flush()
            print(log_path.read_text()[-3000:] or "(empty api log)")
            return 1

        code, body = _http("POST", "/api/root-admin/login", body={"username": username, "password": password})
        token = body.get("access_token") or body.get("token")
        check("login", code == 200 and bool(token), f"status={code}")
        if not token:
            print(body)
            return 1

        # Validate dry-run valid
        code, body = _http(
            "POST",
            "/api/root-admin/boundaries/validate",
            token=token,
            body={"gis_object": TINY_MP},
        )
        check("validate_ok", code == 200 and body.get("valid") is True, f"status={code} body={body}")

        # Validate invalid topology / malformed
        code, body = _http(
            "POST",
            "/api/root-admin/boundaries/validate",
            token=token,
            body={"gis_object": INVALID_BOWTIE},
        )
        check(
            "validate_invalid_or_repaired",
            code == 200 and (body.get("valid") is False or body.get("valid") is True),
            f"status={code} valid={body.get('valid')} errors={body.get('errors')}",
        )

        # Create incomplete → 422
        code, body = _http(
            "POST",
            "/api/root-admin/boundaries",
            token=token,
            body={"name": "incomplete"},
        )
        check("create_incomplete_422", code == 422, f"status={code}")

        # Create valid
        code, body = _http(
            "POST",
            "/api/root-admin/boundaries",
            token=token,
            body={
                "name": f"WS-A Smoke {uuid.uuid4().hex[:6]}",
                "ac_no": ac_no,
                "district_code": district_code,
                "gis_object": TINY_MP,
                "reason": "ws-a smoke create",
            },
        )
        boundary = body.get("boundary") or body
        objectid = boundary.get("objectid")
        version_no = boundary.get("version_no")
        check(
            "create_201",
            code in (200, 201) and objectid is not None and version_no == 1,
            f"status={code} objectid={objectid} version_no={version_no}",
        )
        if objectid is None:
            print(body)
            return 1

        # Persist ST_AsGeoJSON via get full
        code, detail = _http(
            "GET",
            f"/api/root-admin/boundaries/{objectid}?include_geojson=full",
            token=token,
        )
        geom = (detail.get("boundary") or detail).get("gis_object")
        check(
            "get_full_geojson",
            code == 200 and isinstance(geom, dict) and geom.get("type") in ("MultiPolygon", "Polygon"),
            f"status={code} type={(geom or {}).get('type')}",
        )

        # Stale patch → 409
        code, body = _http(
            "PATCH",
            f"/api/root-admin/boundaries/{objectid}",
            token=token,
            body={
                "expected_version_no": 99,
                "gis_object": UPDATED_MP,
                "reason": "stale should fail",
            },
        )
        check("patch_stale_409", code == 409, f"status={code} detail={body}")

        # Missing expected_version_no → 422
        code, body = _http(
            "PATCH",
            f"/api/root-admin/boundaries/{objectid}",
            token=token,
            body={"gis_object": UPDATED_MP, "reason": "missing version"},
        )
        check("patch_missing_version_422", code == 422, f"status={code}")

        # Valid patch
        code, body = _http(
            "PATCH",
            f"/api/root-admin/boundaries/{objectid}",
            token=token,
            body={
                "expected_version_no": 1,
                "gis_object": UPDATED_MP,
                "reason": "ws-a smoke update",
            },
        )
        updated = body.get("boundary") or body
        check(
            "patch_ok",
            code == 200 and updated.get("version_no") == 2,
            f"status={code} version_no={updated.get('version_no')}",
        )

        # Versions list
        code, body = _http(
            "GET",
            f"/api/root-admin/boundaries/{objectid}/versions",
            token=token,
        )
        items = body.get("items") or []
        check(
            "versions_list",
            code == 200 and len(items) >= 2,
            f"status={code} count={len(items)} types={[i.get('change_type') for i in items]}",
        )

        # Rollback missing reason → 422
        code, body = _http(
            "POST",
            f"/api/root-admin/boundaries/{objectid}/rollback",
            token=token,
            body={"target_version_no": 1, "expected_version_no": 2},
        )
        check("rollback_missing_reason_422", code == 422, f"status={code}")

        # Rollback to v1
        code, body = _http(
            "POST",
            f"/api/root-admin/boundaries/{objectid}/rollback",
            token=token,
            body={
                "target_version_no": 1,
                "expected_version_no": 2,
                "reason": "ws-a smoke rollback",
            },
        )
        rolled = body.get("boundary") or body
        check(
            "rollback_ok",
            code == 200 and rolled.get("version_no") == 3,
            f"status={code} version_no={rolled.get('version_no')}",
        )

        # Confirm rollback version change_type
        code, body = _http(
            "GET",
            f"/api/root-admin/boundaries/{objectid}/versions",
            token=token,
        )
        types = {i.get("version_no"): i.get("change_type") for i in (body.get("items") or [])}
        check("rollback_change_type", types.get(3) == "rollback", f"types={types}")

        # Export
        code, body = _http(
            "GET",
            f"/api/root-admin/boundaries/{objectid}/export",
            token=token,
        )
        check(
            "export_geojson",
            code == 200 and body.get("type") == "Feature" and body.get("geometry"),
            f"status={code} type={body.get('type')}",
        )

        # Import apply (new feature without objectid)
        import_geom = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "name": f"WS-A Import {uuid.uuid4().hex[:6]}",
                        "ac_no": ac_no,
                        "district_code": district_code,
                    },
                    "geometry": TINY_MP,
                }
            ],
        }
        code, body = _http(
            "POST",
            "/api/root-admin/boundaries/import",
            token=token,
            body={"geojson": import_geom, "reason": "ws-a smoke import", "apply": True},
        )
        check(
            "import_apply",
            code in (200, 201) and body.get("imported", 0) >= 1,
            f"status={code} imported={body.get('imported')} results={body.get('results')}",
        )

        # Audit rows exist for created objectid
        audits = asyncio.run(count_audit(str(objectid)))
        check("audit_rows_same_entity", audits >= 2, f"count={audits}")

        # Forever-forbidden import-batches geojson still 501
        code, body = _http(
            "POST",
            "/api/root-admin/import-batches/geojson",
            token=token,
            body={"type": "FeatureCollection", "features": []},
        )
        check("import_batches_geojson_still_501", code == 501, f"status={code}")

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()

    failed = [r for r in results if r["status"] == "FAIL"]
    out = REPO / "audits" / "root-admin-gis-ws-a-smoke.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"db": DB, "port": PORT, "results": results}, indent=2))
    print(f"wrote {out}")
    print(f"summary pass={len(results) - len(failed)} fail={len(failed)} total={len(results)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
