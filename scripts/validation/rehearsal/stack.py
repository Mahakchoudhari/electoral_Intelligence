"""Phase 5 offline rehearsal stack against a refreshed disposable database."""
from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import time
import uuid
from pathlib import Path

import httpx
import sqlalchemy as sa

from electoral_db.auth import hash_password
from electoral_db.baseline import ROOT, engine, identity, require_target
from electoral_db.models import AuthRoles, CallCentreUser, RootAdmins, UserRoleAssignments

PRIVATE = ROOT / ".phase5-private"
REPORTS = ROOT / "reports/legacy-phase-5"
PRIVATE.mkdir(mode=0o700, exist_ok=True)
os.chmod(PRIVATE, 0o700)
REPORTS.mkdir(parents=True, exist_ok=True)

PORTS = {"analytics": 8350, "caller": 8352, "frontend": 5285}


def _free(port: int) -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))


def main(database: str = "legacy_p5_rehearse_a") -> dict:
    for port in PORTS.values():
        _free(port)
    prefix = "_p5_" + uuid.uuid4().hex[:8]
    password = secrets.token_urlsafe(28)
    secrets_map = {
        "AUTH_JWT_SECRET": secrets.token_urlsafe(48),
        "ROOT_ADMIN_JWT_SECRET": secrets.token_urlsafe(48),
        "CALL_WEBHOOK_SECRET": secrets.token_urlsafe(36),
    }
    e = engine(database)
    users = {}
    with e.begin() as c:
        identity(c, write=True)
        assert c.scalar(sa.text("select count(*) from root_admins")) == 0
        roles = dict(c.execute(sa.select(AuthRoles.role_name, AuthRoles.role_id)).all())
        specs = {
            "analytics": ("admin", [("admin", "analytics")]),
            "admin": ("admin", [("admin", "caller")]),
            "caller": ("caller", [("caller", "caller")]),
            "disabled": ("caller", [("caller", "caller")]),
        }
        for key, (role, assignments) in specs.items():
            salt = secrets.token_bytes(16)
            user = prefix + "_" + key
            pid = c.scalar(
                sa.insert(CallCentreUser)
                .values(
                    username=user,
                    role=role,
                    hashed_password=hash_password(password, salt),
                    salt=salt.hex(),
                    is_active=key != "disabled",
                    is_blocked=False,
                )
                .returning(CallCentreUser.pid)
            )
            users[key] = {"pid": pid, "username": user, "password": password}
            for role_name, portal in assignments:
                c.execute(
                    sa.insert(UserRoleAssignments).values(
                        user_pid=pid,
                        role_id=roles[role_name],
                        portal=portal,
                        assigned_by="isolated_phase5_qa",
                    )
                )
        salt = secrets.token_bytes(16)
        rootname = prefix + "_root"
        rid = c.scalar(
            sa.insert(RootAdmins)
            .values(
                username=rootname,
                hashed_password=hash_password(password, salt),
                salt=salt.hex(),
            )
            .returning(RootAdmins.root_admin_id)
        )
        users["root"] = {"root_admin_id": rid, "username": rootname, "password": password}
    e.dispose()

    settings = {
        "database": database,
        "ports": PORTS,
        "prefix": prefix,
        "password": password,
        "users": users,
        "secrets": secrets_map,
        "pids": {},
    }
    (PRIVATE / "settings.json").write_text(json.dumps(settings, indent=2))
    os.chmod(PRIVATE / "settings.json", 0o600)

    baseenv = {
        k: v
        for k, v in os.environ.items()
        if not any(x in k.upper() for x in ["DATABASE", "NEON", "SUPABASE", "TOKEN", "SECRET", "VITE_"])
    }
    url = sa.URL.create(
        "postgresql+asyncpg",
        username="postgres",
        host="127.0.0.1",
        port=55434,
        database=database,
    )
    require_target(url, write=True)
    env = {
        **baseenv,
        **secrets_map,
        "DATABASE_URL": url.render_as_string(hide_password=False),
        "PYTHON_DOTENV_DISABLED": "1",
        "PYTHONPATH": str(ROOT / "packages/electoral_db/src"),
        "DB_POOL_MIN_SIZE": "2",
        "DB_POOL_MAX_SIZE": "12",
        "FRONTEND_ORIGINS": f"http://127.0.0.1:{PORTS['frontend']}",
        "CALLER_FRONTEND_ORIGINS": f"http://127.0.0.1:{PORTS['frontend']}",
        "GIS_STATES_FILE": str(ROOT / "INDIA/INDIA_STATES.geojson"),
    }
    t0 = time.perf_counter()
    for name, directory in (("analytics", "backend"), ("caller", "caller-service")):
        with (PRIVATE / f"{name}.log").open("w") as log:
            proc = subprocess.Popen(
                [
                    str(ROOT / ".legacy-venv/bin/python"),
                    "-m",
                    "uvicorn",
                    "app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(PORTS[name]),
                    "--no-access-log",
                ],
                cwd=ROOT / directory,
                env=env,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
            settings["pids"][name] = proc.pid

    fedir = PRIVATE / "vite-env"
    fedir.mkdir(exist_ok=True)
    (fedir / ".env.qa").write_text(
        f"VITE_API_URL=http://127.0.0.1:{PORTS['analytics']}\n"
        f"VITE_CALLER_API_URL=http://127.0.0.1:{PORTS['caller']}\n"
    )
    config = PRIVATE / "vite.config.mjs"
    config.write_text(
        "import react from '../frontend/node_modules/@vitejs/plugin-react/dist/index.js';\n"
        "export default {plugins:[react()],envDir:new URL('./vite-env',import.meta.url).pathname};\n"
    )
    with (PRIVATE / "frontend.log").open("w") as log:
        proc = subprocess.Popen(
            [
                "node",
                str(ROOT / "frontend/node_modules/vite/bin/vite.js"),
                "--config",
                str(config),
                "--mode",
                "qa",
                "--host",
                "127.0.0.1",
                "--port",
                str(PORTS["frontend"]),
                "--strictPort",
            ],
            cwd=ROOT / "frontend",
            env=baseenv,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        settings["pids"]["frontend"] = proc.pid
    (PRIVATE / "settings.json").write_text(json.dumps(settings, indent=2))

    for name, port in PORTS.items():
        for _ in range(120):
            try:
                path = "/health" if name != "frontend" else "/"
                if httpx.get(f"http://127.0.0.1:{port}{path}", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError(f"Phase 5 service startup failed: {name}")

    started = round(time.perf_counter() - t0, 3)
    out = {
        "status": "PASS",
        "database": database,
        "ports": PORTS,
        "startup_seconds": started,
        "dotenv": "disabled for backends; isolated envDir for Vite",
    }
    (REPORTS / "stack.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out))
    return out


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--database", default="legacy_p5_rehearse_a")
    a = p.parse_args()
    main(a.database)
