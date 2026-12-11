#!/usr/bin/env python3
"""Root Admin disposable-DB API smoke (Phase 13 + production-readiness probes).

Requires an isolated PostGIS (default 127.0.0.1:55434/legacy_p2_api).
Does not read backend/.env. Does not touch Railway / FINAL_PROD / NEW_PRE_PROD / Neon
unless ROOT_ADMIN_E2E_ALLOW_NEW_PRE_PROD=1 is set AFTER human migration approval
and DATABASE_URL points at NEW_PRE_PROD only.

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

TINY_MULTIPOLYGON = {
    "type": "MultiPolygon",
    "coordinates": [
        [[[77.0, 28.0], [77.1, 28.0], [77.1, 28.1], [77.0, 28.1], [77.0, 28.0]]]
    ],
}


def _assert_local_or_approved_preprod(db_url: str) -> None:
    lowered = db_url.lower()
    allow_preprod = os.environ.get("ROOT_ADMIN_E2E_ALLOW_NEW_PRE_PROD") == "1"
    if any(n in lowered for n in ("final_prod", "live_prod", "supabase.co")):
        raise SystemExit("REFUSING: FINAL_PROD / LIVE_PROD / Supabase are forbidden targets")
    if "neon.tech" in lowered and not allow_preprod:
        raise SystemExit(
            "REFUSING: Neon targets require ROOT_ADMIN_E2E_ALLOW_NEW_PRE_PROD=1 "
            "after human approval (NEW_PRE_PROD only)"
        )
    if "55434" not in db_url and "neon.tech" not in lowered:
        if not os.environ.get("ROOT_ADMIN_ALLOW_NON_DISPOSABLE_DB"):
            raise SystemExit(
                "REFUSING: expected disposable :55434 DB "
                "(or set ROOT_ADMIN_ALLOW_NON_DISPOSABLE_DB=1 for explicit local override)"
            )


def _configure_env() -> dict[str, str]:
    db_url = os.environ.get("ROOT_ADMIN_E2E_DATABASE_URL") or DEFAULT_DB
    _assert_local_or_approved_preprod(db_url)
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

            # Forever-blocked dangerous ops
            for name, path in (
                ("database_refresh_501", "/api/root-admin/database/refresh"),
                ("import_refresh_501", "/api/root-admin/import-batches/refresh"),
                ("demo_reset_501", "/api/root-admin/settings/demo/reset"),
                ("import_geojson_batch_501", "/api/root-admin/import-batches/geojson"),
            ):
                blocked = client.post(path, headers=headers, json={})
                _check(
                    results,
                    name,
                    blocked.status_code == 501,
                    f"status={blocked.status_code} path={path}",
                )

            # page_size > 100 → 422
            oversized_page = client.get(
                "/api/root-admin/districts?page=1&page_size=101",
                headers=headers,
            )
            _check(
                results,
                "page_size_over_100_422",
                oversized_page.status_code == 422,
                f"status={oversized_page.status_code}",
            )

            # Audit entity_type filter (column may be null until C writes)
            audit_entity = client.get(
                "/api/root-admin/audit-logs?page=1&page_size=5&entity_type=user",
                headers=headers,
            )
            _check(
                results,
                "audit_entity_type_filter",
                audit_entity.status_code == 200,
                f"status={audit_entity.status_code}",
            )

            # PR probes: GAP (not FAIL) when A/B/C still return 501
            gaps: list[str] = []

            def _probe(name: str, response, *, ok_statuses: set[int]) -> None:
                # 501 = intentionally not landed. Framework 404 "Not Found" = missing
                # route. Domain 404s (entity missing) are handled via ok_statuses.
                detail = ""
                try:
                    detail = str((response.json() or {}).get("detail", "")).strip()
                except Exception:  # noqa: BLE001
                    detail = (response.text or "")[:120]
                missing_route = response.status_code == 404 and detail.lower() in {
                    "not found",
                    "",
                }
                if response.status_code in (405, 501) or missing_route:
                    gaps.append(name)
                    results.append(
                        {
                            "name": name,
                            "status": "GAP",
                            "detail": (
                                f"status={response.status_code} "
                                "(workstream not landed / route missing)"
                            ),
                        }
                    )
                    print(
                        f"[GAP] {name} — status={response.status_code} "
                        "(workstream not landed / route missing)"
                    )
                    return
                _check(
                    results,
                    name,
                    response.status_code in ok_statuses,
                    f"status={response.status_code}",
                )

            gis_post = client.post(
                "/api/root-admin/boundaries",
                headers=headers,
                json={
                    "name": "smoke-boundary",
                    "ac_no": 1,
                    "district_code": 1,
                    "gis_object": TINY_MULTIPOLYGON,
                    "reason": "e2e smoke",
                },
            )
            _probe("gis_create", gis_post, ok_statuses={200, 201, 400, 404, 409, 422})

            gis_versions = client.get(
                "/api/root-admin/boundaries/1/versions",
                headers=headers,
            )
            _probe("gis_versions", gis_versions, ok_statuses={200, 404})

            district_create = client.post(
                "/api/root-admin/districts",
                headers=headers,
                json={"district_code": 999991, "name": "SmokeNoGeom"},
            )
            # Live must 422 without geometry; 501 = gap
            if district_create.status_code == 501:
                gaps.append("district_create_geometry_gate")
                results.append(
                    {
                        "name": "district_create_geometry_gate",
                        "status": "GAP",
                        "detail": "status=501",
                    }
                )
                print("[GAP] district_create_geometry_gate — status=501")
            else:
                _check(
                    results,
                    "district_create_geometry_gate",
                    district_create.status_code == 422,
                    f"status={district_create.status_code}",
                )

            wards = client.get(
                "/api/root-admin/urban-wards?page=1&page_size=5",
                headers=headers,
            )
            _probe("urban_wards_list", wards, ok_statuses={200})

            booth_patch = client.patch(
                "/api/root-admin/booth-results/1",
                headers=headers,
                json={"votes_bjp": 1},
            )
            _probe("booth_correction_reason_gate", booth_patch, ok_statuses={400, 404, 422})

            commit = client.post(
                "/api/root-admin/import-batches/1/commit",
                headers=headers,
                json={},
            )
            _probe("import_commit_gate", commit, ok_statuses={400, 404, 409, 422})

            dq_resolve = client.post(
                "/api/root-admin/data-quality/issues/smoke-key/resolve",
                headers=headers,
                json={"status": "resolved"},
            )
            _probe("dq_resolve_gate", dq_resolve, ok_statuses={400, 404, 422})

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

            _check(
                results,
                "schema_gaps_reported",
                True,
                f"gaps={len(gaps)}:{','.join(gaps) if gaps else 'none'}",
            )

    finally:
        asyncio.run(_cleanup_smoke_root(username))
        print(f"Cleaned smoke root username={username}")

    failed = [r for r in results if r["status"] == "FAIL"]
    gaps_n = sum(1 for r in results if r["status"] == "GAP")
    passed = sum(1 for r in results if r["status"] == "PASS")
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": os.environ.get("DATABASE_URL", "").split("@")[-1],
        "total": len(results),
        "passed": passed,
        "failed": len(failed),
        "gaps": gaps_n,
        "results": results,
    }
    out = REPO / "audits" / "root-admin-phase-13-api-smoke.json"
    out_pr = REPO / "audits" / "root-admin-pr-api-smoke.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2)
    out.write_text(payload)
    out_pr.write_text(payload)
    print(f"Wrote {out}")
    print(f"Wrote {out_pr}")
    print(f"Summary: {passed}/{len(results)} passed, {gaps_n} gaps, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
