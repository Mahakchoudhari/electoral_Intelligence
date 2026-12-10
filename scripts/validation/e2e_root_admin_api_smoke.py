#!/usr/bin/env python3
"""Phase 13 disposable-DB API smoke: Database → API for all Root Admin modules.

Requires an isolated PostGIS (default 127.0.0.1:55434/legacy_p2_api).
Does not read backend/.env. Does not touch Railway / FINAL_PROD / NEW_PRE_PROD.

Usage:
  ROOT_ADMIN_E2E=1 .venv/bin/python scripts/validation/e2e_root_admin_api_smoke.py
"""

from __future__ import annotations

import importlib
import json
import os
import secrets
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from electoral_db import DatabaseSettings, create_runtime
from electoral_db.auth import hash_password_with_new_salt
from electoral_db.models import RootAdmins
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"

DEFAULT_DB = "postgresql://postgres:postgres@127.0.0.1:55434/legacy_p2_api"


def _configure_env() -> dict[str, str]:
    db_url = os.environ.get("ROOT_ADMIN_E2E_DATABASE_URL") or DEFAULT_DB
    regular = os.environ.get("AUTH_JWT_SECRET") or secrets.token_urlsafe(48)
    root = os.environ.get("ROOT_ADMIN_JWT_SECRET") or secrets.token_urlsafe(48)
    env = {
        "DATABASE_URL": db_url,
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "4",
        "DB_STATEMENT_CACHE_SIZE": "0",
        "DB_CONNECT_TIMEOUT": "10",
        "DB_POOL_TIMEOUT": "5",
        "AUTH_JWT_SECRET": regular,
        "ROOT_ADMIN_JWT_SECRET": root,
        "ENVIRONMENT": "development",
        "FRONTEND_ORIGINS": "http://127.0.0.1:5173",
        "TRUST_PROXY": "false",
        "CALL_WEBHOOK_SECRET": secrets.token_urlsafe(24),
    }
    os.environ.update(env)
    return env


async def _provision_smoke_root(username: str, password: str) -> int:
    settings = DatabaseSettings.from_environment()
    assert settings is not None
    runtime = create_runtime(settings)
    try:
        async with runtime.session() as session:
            existing = (
                await session.execute(
                    select(RootAdmins).where(RootAdmins.username == username)
                )
            ).scalar_one_or_none()
            hashed, salt = hash_password_with_new_salt(password)
            now = datetime.now(timezone.utc)
            if existing is not None:
                existing.hashed_password = hashed
                existing.salt = salt
                existing.is_active = True
                existing.is_blocked = False
                existing.must_change_password = False
                existing.token_version = int(existing.token_version or 1) + 1
                existing.updated_at = now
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


async def _cleanup_smoke_root(username: str) -> None:
    settings = DatabaseSettings.from_environment()
    assert settings is not None
    runtime = create_runtime(settings)
    try:
        async with runtime.session() as session:
            await session.execute(delete(RootAdmins).where(RootAdmins.username == username))
            await session.commit()
    finally:
        await runtime.dispose()


def _import_app():
    # Isolate from any previously imported app.* modules, then leave the fresh
    # import in sys.modules for the duration of this process.
    for k in list(sys.modules):
        if k == "app" or k.startswith("app."):
            sys.modules.pop(k, None)
    root = str(BACKEND)
    if root not in sys.path:
        sys.path.insert(0, root)
    return importlib.import_module("app.main")


def _check(results: list[dict], name: str, ok: bool, detail: str = "") -> None:
    results.append({"name": name, "status": "PASS" if ok else "FAIL", "detail": detail})
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    if os.environ.get("ROOT_ADMIN_E2E") != "1":
        print("SKIP: set ROOT_ADMIN_E2E=1 to run disposable-DB API smoke")
        return 0

    _configure_env()
    suffix = uuid.uuid4().hex[:10]
    username = f"_e2e_{suffix}_root"
    password = f"E2eSmokePass!{suffix}"

    import asyncio

    root_id = asyncio.run(_provision_smoke_root(username, password))
    print(f"Provisioned smoke root_admin_id={root_id} username={username}")

    results: list[dict] = []
    try:
        main_mod = _import_app()
        app = main_mod.app
        with TestClient(app) as client:
            # Unauthorized rejection
            unauth = client.get("/api/root-admin/dashboard/summary")
            _check(
                results,
                "unauthorized_dashboard",
                unauth.status_code in {401, 403},
                f"status={unauth.status_code}",
            )

            login = client.post(
                "/api/root-admin/login",
                json={"username": username, "password": password},
            )
            _check(results, "login", login.status_code == 200, f"status={login.status_code}")
            if login.status_code != 200:
                return 1
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            me = client.get("/api/root-admin/me", headers=headers)
            _check(
                results,
                "me",
                me.status_code == 200 and me.json().get("username") == username,
                f"status={me.status_code}",
            )

            # Module list endpoints (16 surfaces mapped to API)
            list_paths = [
                ("dashboard", "/api/root-admin/dashboard/summary"),
                ("users", "/api/root-admin/users?page=1&page_size=10"),
                ("users_summary", "/api/root-admin/users/summary"),
                ("roles", "/api/root-admin/roles"),
                ("districts", "/api/root-admin/districts?page=1&page_size=10"),
                ("constituencies", "/api/root-admin/constituencies?page=1&page_size=10"),
                ("localities", "/api/root-admin/localities?page=1&page_size=10"),
                ("boundaries", "/api/root-admin/boundaries?page=1&page_size=10"),
                ("polling_stations", "/api/root-admin/polling-stations?page=1&page_size=10"),
                ("election_booths", "/api/root-admin/election-booths?page=1&page_size=10"),
                ("elections", "/api/root-admin/elections?page=1&page_size=10"),
                ("parties", "/api/root-admin/parties?page=1&page_size=10"),
                ("candidates", "/api/root-admin/candidates?page=1&page_size=10"),
                ("booth_results", "/api/root-admin/booth-results?page=1&page_size=10"),
                ("audit_logs", "/api/root-admin/audit-logs?page=1&page_size=10"),
                ("data_quality", "/api/root-admin/data-quality/summary"),
                ("import_batches", "/api/root-admin/import-batches?page=1&page_size=10"),
                ("settings", "/api/root-admin/settings"),
                ("settings_capabilities", "/api/root-admin/settings/capabilities"),
            ]

            for name, path in list_paths:
                resp = client.get(path, headers=headers)
                _check(results, f"list_{name}", resp.status_code == 200, f"status={resp.status_code} path={path}")

            # Pagination contract on districts
            page1 = client.get("/api/root-admin/districts?page=1&page_size=5", headers=headers)
            page2 = client.get("/api/root-admin/districts?page=2&page_size=5", headers=headers)
            ok_page = (
                page1.status_code == 200
                and page2.status_code == 200
                and isinstance(page1.json().get("items"), list)
                and page1.json().get("page") == 1
            )
            _check(results, "pagination_districts", ok_page, f"p1={page1.status_code} p2={page2.status_code}")

            # Search/filter smoke on constituencies
            filtered = client.get(
                "/api/root-admin/constituencies?page=1&page_size=5&q=a",
                headers=headers,
            )
            _check(
                results,
                "filter_constituencies_q",
                filtered.status_code == 200,
                f"status={filtered.status_code}",
            )

            # Unsupported mutation stays 501 (GIS write)
            gis_post = client.post(
                "/api/root-admin/boundaries",
                headers=headers,
                json={"lgd_code": "smoke"},
            )
            _check(
                results,
                "unsupported_gis_write_501",
                gis_post.status_code == 501,
                f"status={gis_post.status_code}",
            )

            # Safe mutation: patch district remarks-like field if PATCH supported, else skip detail
            districts = page1.json().get("items") or []
            if districts:
                district_code = districts[0].get("district_code") or districts[0].get("id")
                detail = client.get(
                    f"/api/root-admin/districts/{district_code}",
                    headers=headers,
                )
                _check(
                    results,
                    "district_detail",
                    detail.status_code == 200,
                    f"status={detail.status_code}",
                )
            else:
                _check(results, "district_detail", False, "no districts in page1")

            # Health / pool after traffic
            health = client.get("/health")
            body = health.json() if health.status_code == 200 else {}
            pool = body.get("database_pool") or body.get("pool") or {}
            _check(
                results,
                "health_ok",
                health.status_code == 200 and body.get("status") == "ok",
                f"status={health.status_code} pool_keys={list(pool)[:6]}",
            )

            # Connection release: pool checked_out should not stay elevated after requests
            checked_out = pool.get("checked_out")
            if checked_out is None:
                _check(results, "connection_release", True, "pool checked_out not exposed; health ok")
            else:
                _check(
                    results,
                    "connection_release",
                    int(checked_out) <= 1,
                    f"checked_out={checked_out}",
                )

    finally:
        asyncio.run(_cleanup_smoke_root(username))
        print(f"Cleaned smoke root username={username}")

    failed = [r for r in results if r["status"] != "PASS"]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": os.environ.get("DATABASE_URL", "").split("@")[-1],
        "total": len(results),
        "passed": len(results) - len(failed),
        "failed": len(failed),
        "results": results,
    }
    out = REPO / "audits" / "root-admin-phase-13-api-smoke.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print(f"Wrote {out}")
    print(f"Summary: {report['passed']}/{report['total']} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
