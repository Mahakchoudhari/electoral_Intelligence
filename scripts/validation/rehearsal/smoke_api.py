"""Authenticated API smoke against the Phase 5 refreshed stack."""
from __future__ import annotations

import json
import time

import httpx

from electoral_db.baseline import ROOT

PRIVATE = ROOT / ".phase5-private"
REPORTS = ROOT / "reports/legacy-phase-5"


def main() -> dict:
    settings = json.loads((PRIVATE / "settings.json").read_text())
    ports = settings["ports"]
    users = settings["users"]
    password = settings["password"]
    t0 = time.perf_counter()
    checks = []

    def ok(name: str, cond: bool, detail=None):
        checks.append({"name": name, "status": "PASS" if cond else "FAIL", "detail": detail})
        if not cond:
            raise AssertionError(f"{name} failed: {detail}")

    a = f"http://127.0.0.1:{ports['analytics']}"
    c = f"http://127.0.0.1:{ports['caller']}"

    with httpx.Client(timeout=30.0) as client:
        for svc, base in (("analytics", a), ("caller", c)):
            r = client.get(f"{base}/health")
            ok(f"{svc}_health", r.status_code == 200, r.status_code)

        def login(username: str) -> str:
            r = client.post(f"{a}/api/auth/login", json={"username": username, "password": password})
            ok(f"login_{username}", r.status_code == 200, r.status_code)
            return r.json()["access_token"]

        analytics_token = login(users["analytics"]["username"])
        admin_token = login(users["admin"]["username"])
        caller_token = login(users["caller"]["username"])

        r = client.post(
            f"{a}/api/root-admin/login",
            json={"username": users["root"]["username"], "password": password},
        )
        ok("root_login", r.status_code == 200, r.status_code)
        root_token = r.json()["access_token"]

        # Analytics GraphQL electionYears — requires analytics portal
        q = {"query": "{ electionYears }"}
        r = client.post(
            f"{a}/graphql",
            headers={"Authorization": f"Bearer {analytics_token}"},
            json=q,
        )
        body = r.json()
        ok("analytics_graphql", r.status_code == 200 and not body.get("errors"), body.get("errors"))

        r = client.post(
            f"{a}/graphql",
            headers={"Authorization": f"Bearer {admin_token}"},
            json=q,
        )
        body = r.json()
        denied = r.status_code in {401, 403} or bool(body.get("errors"))
        ok("admin_without_analytics_denied", denied, {"status": r.status_code, "errors": body.get("errors")})

        r = client.get(
            f"{c}/api/caller/sampark-sutras?limit=1",
            headers={"Authorization": f"Bearer {caller_token}"},
        )
        ok("caller_contacts", r.status_code == 200, r.status_code)

        r = client.get(
            f"{c}/api/caller/admin/activity",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        ok("caller_admin_activity", r.status_code == 200, r.status_code)

        r = client.get(
            f"{c}/api/caller/admin/activity",
            headers={"Authorization": f"Bearer {caller_token}"},
        )
        ok("caller_cannot_admin", r.status_code in {401, 403}, r.status_code)

        r = client.get(
            f"{a}/api/root-admin/me",
            headers={"Authorization": f"Bearer {root_token}"},
        )
        ok("root_me", r.status_code == 200, r.status_code)

        r = client.get(
            f"{c}/api/caller/me",
            headers={"Authorization": f"Bearer {root_token}"},
        )
        ok("root_token_rejected_by_caller", r.status_code in {401, 403}, r.status_code)

        r = client.post(
            f"{a}/api/auth/login",
            json={"username": users["disabled"]["username"], "password": password},
        )
        ok("disabled_login_rejected", r.status_code in {401, 403}, r.status_code)

    out = {
        "status": "PASS",
        "seconds": round(time.perf_counter() - t0, 3),
        "checks": checks,
        "ports": ports,
        "database": settings["database"],
    }
    (REPORTS / "api-smoke.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out))
    return out


if __name__ == "__main__":
    main()
