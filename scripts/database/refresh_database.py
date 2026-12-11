#!/usr/bin/env python3
"""Canonical production refresh for the verified legacy Alembic lineage.

Workflow (offline rehearsal / future authorized refresh):
  1. Verify configuration and registered disposable target identity
  2. Acquire or accept an approved source dump
  3. Verify archive checksum
  4. Restore into a fresh isolated staging database
  5. Install/verify compatible extensions
  6. Verify the exact frozen legacy schema
  7. Record immutable source inventory and row fingerprints
  8. Adopt legacy_20261210_01 via guarded Alembic stamp (no manual marker SQL)
  9. Alembic upgrade to current legacy head (includes future approved revisions)
 10-16. Optional verify/smoke stages via --with-smoke
 17. Write refresh readiness report
 18. Stop for human approval (never auto-cutover)

Never executes improved-schema history ending at 20261210_08.
Never inserts/updates/deletes alembic_version rows directly.
Never connects to LIVE_PROD or NEW_NEON.
Remote mutate is limited to the explicitly authorized NEW_PRE_PROD or
FINAL_PROD endpoints when --production-refresh is combined with the matching
destination approval gates (never interchangeable).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse


@contextlib.contextmanager
def _quiet_stdout():
    """Keep machine-readable report JSON alone on stdout (Alembic is chatty)."""
    with contextlib.redirect_stdout(sys.stderr):
        yield

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/electoral_db/src"))

from electoral_db.baseline import (  # noqa: E402
    AUTHORIZED_REMOTE_APPROVAL,
    AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL,
    AUTHORIZED_REMOTE_FINAL_PROD_DB,
    AUTHORIZED_REMOTE_FINAL_PROD_HOST,
    AUTHORIZED_REMOTE_PREPROD_DB,
    AUTHORIZED_REMOTE_PREPROD_HOST,
    DATABASES,
    PORT,
    REVISION,
    ROOT as LB_ROOT,
    adopt,
    engine,
    fingerprints,
    identity,
    remote_authorization,
    remote_engine,
    remote_final_prod_authorization,
    remote_preprod_authorization,
    require_target,
    schema_signature,
    verify,
    verify_artifacts,
)

assert LB_ROOT == ROOT

CONTAINER = "electoral-legacy-baseline-20261210"
# Historical rehearsal reference only — never used as a default for future dumps.
REFERENCE_REHEARSAL_DUMP_SHA256 = (
    "c3523464e81a0758af29ca3df26eda3a2ec4efc0c7d28c96593bfceaf6c2a0a2"
)
EXPECTED_APP_TABLE_MARKERS = frozenset(
    {
        "TABLE DATA public call ",
        "TABLE DATA public call_centre_user ",
        "TABLE DATA public election_booths ",
        "TABLE DATA public contacts ",
    }
)
ARCHIVE_MAX_AGE_HOURS_DEFAULT = 24
FORBIDDEN_IMPROVED_HEAD = "20261210_08"
BACKUP_ROOT = Path.home() / ".electoral-db-backups"
STRIP_SCHEMAS = frozenset(
    {
        "auth",
        "storage",
        "realtime",
        "supabase_functions",
        "graphql",
        "graphql_public",
        "vault",
        "_realtime",
        "supabase_migrations",
        "pgsodium",
        "pgsodium_masks",
        "pgbouncer",
    }
)
STRIP_EXTENSIONS = frozenset(
    {
        "vector",
        "supabase_vault",
        "pg_cron",
        "pg_net",
        "pgsodium",
        "pgjwt",
        "wrappers",
        "http",
        "pg_graphql",
        "pgmq",
    }
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.digest().hex()


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n")
    os.chmod(path, 0o600)


def redact_url(raw: str) -> str:
    try:
        u = sa.make_url(raw)
        return u.render_as_string(hide_password=True)
    except Exception:
        return "[unparseable-url]"


def legacy_heads() -> list[str]:
    cfg = Config(str(ROOT / "packages/electoral_db/alembic.ini"))
    script = ScriptDirectory.from_config(cfg)
    return list(script.get_heads())


def assert_legacy_lineage() -> dict:
    verify_artifacts()
    heads = legacy_heads()
    if FORBIDDEN_IMPROVED_HEAD in heads:
        raise RuntimeError("Improved-schema head unexpectedly active in packages/electoral_db/alembic.ini")
    if len(heads) != 1:
        raise RuntimeError(f"Expected single legacy head, got {heads}")
    if not heads[0].startswith("legacy_"):
        raise RuntimeError(f"Unrecognized migration environment head: {heads}")
    cfg = Config(str(ROOT / "packages/electoral_db/alembic.ini"))
    script = ScriptDirectory.from_config(cfg)
    baseline = script.get_revision(REVISION)
    if baseline is None or baseline.down_revision is not None:
        raise RuntimeError("Wrong baseline migration lineage")
    # Walk ensures improved-schema revisions are not in this script directory.
    for rev in script.walk_revisions():
        if rev.revision.startswith("20261210_") or rev.revision == FORBIDDEN_IMPROVED_HEAD:
            raise RuntimeError(f"Incompatible migration lineage revision present: {rev.revision}")
        if not rev.revision.startswith("legacy_"):
            raise RuntimeError(f"Unrecognized revision in legacy lineage: {rev.revision}")
    return {"baseline": REVISION, "head": heads[0], "heads": heads}


def docker(*args: str, check: bool = True, **kwargs):
    return subprocess.run(["docker", "exec", *args], check=check, **kwargs)


def database_exists(name: str) -> bool:
    out = docker(
        CONTAINER,
        "psql",
        "-U",
        "postgres",
        "-Atc",
        f"SELECT 1 FROM pg_database WHERE datname = '{name.replace(chr(39), chr(39)+chr(39))}'",
        capture_output=True,
        text=True,
        check=False,
    )
    return out.stdout.strip() == "1"


def ensure_fresh_database(name: str, *, allow_existing: bool) -> None:
    if name not in DATABASES:
        raise RuntimeError("Unregistered disposable database")
    if name == "legacy_source_01":
        raise RuntimeError("Source inventory database cannot be a refresh destination")
    exists = database_exists(name)
    if exists and not allow_existing:
        raise RuntimeError(
            f"Staging database already exists: {name}. "
            "Pass --allow-recreate only after explicit local approval to drop it."
        )
    if exists and allow_existing:
        docker(CONTAINER, "dropdb", "-U", "postgres", "--if-exists", name)
    docker(CONTAINER, "createdb", "-U", "postgres", name)


def filter_restore_toc(toc: str) -> str:
    """Match restore_snapshot.py filtering plus provider schema/extension strips."""
    allowed_lines = []
    for line in toc.splitlines():
        if (
            "SCHEMA - public " in line
            or "COMMENT - SCHEMA public " in line
            or "TABLE DATA public spatial_ref_sys " in line
        ):
            continue
        skip = False
        for ext in STRIP_EXTENSIONS:
            if f"EXTENSION - {ext}" in line or f'EXTENSION - "{ext}"' in line:
                skip = True
                break
            if "COMMENT" in line and (f"EXTENSION {ext}" in line or f'EXTENSION "{ext}"' in line):
                skip = True
                break
        for schema in STRIP_SCHEMAS:
            markers = (
                f"SCHEMA - {schema} ",
                f"TABLE {schema} ",
                f"TABLE DATA {schema} ",
                f"VIEW {schema} ",
                f"FUNCTION {schema} ",
                f"SEQUENCE {schema} ",
                f"TYPE {schema} ",
                f"ACL {schema} ",
                f"COMMENT {schema} ",
                f"INDEX {schema} ",
                f"ROW SECURITY {schema} ",
                f"POLICY {schema} ",
                f"CONSTRAINT {schema} ",
                f"FK CONSTRAINT {schema} ",
                f"TRIGGER {schema} ",
                f"DEFAULT {schema} ",
                f"SEQUENCE SET {schema} ",
                f"SEQUENCE OWNED BY {schema} ",
            )
            if any(m in line for m in markers):
                skip = True
                break
        if "pgbouncer" in line:
            skip = True
        if not skip:
            allowed_lines.append(line)
    return "\n".join(allowed_lines) + "\n"


def _target_engine(*, database: str | None = None, url: str | None = None):
    if url is not None:
        auth = remote_authorization()
        if auth is None:
            raise RuntimeError("Remote engine requires active remote authorization")
        if auth["mode"] not in {"new_pre_prod", "final_prod"}:
            raise RuntimeError(f"Unsupported remote authorization mode: {auth['mode']}")
        return remote_engine(url)
    if database is None:
        raise RuntimeError("Local engine requires --database")
    return engine(database)


def restore_dump(source: Path, database: str) -> dict:
    """Reuse the verified docker pg_restore approach from restore_snapshot.py."""
    t0 = time.perf_counter()
    with source.open("rb") as stream:
        toc = docker(
            "-i",
            CONTAINER,
            "pg_restore",
            "--list",
            stdin=stream,
            capture_output=True,
        ).stdout.decode()
    allowed = filter_restore_toc(toc)
    e = engine(database)
    with e.begin() as c:
        if c.scalar(sa.text("select current_database()")) != database:
            raise RuntimeError("Restore identity mismatch")
        # Frozen legacy signature expects only plpgsql + postgis in public.
        # Extra extensions (uuid-ossp/pgcrypto/pg_trgm) diverge from baseline verify.
        c.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS postgis")
    with e.connect() as c:
        identity(c)
    with tempfile.TemporaryDirectory(prefix="legacy-refresh-") as temp:
        list_path = Path(temp) / "restore.list"
        list_path.write_text(allowed)
        subprocess.run(
            ["docker", "cp", str(list_path), f"{CONTAINER}:/tmp/legacy-refresh.list"],
            check=True,
        )
        with source.open("rb") as stream:
            docker(
                "-i",
                CONTAINER,
                "pg_restore",
                "--no-owner",
                "--no-privileges",
                "--exit-on-error",
                "--use-list=/tmp/legacy-refresh.list",
                "-U",
                "postgres",
                "-d",
                database,
                stdin=stream,
            )
    e.dispose()
    return {"seconds": round(time.perf_counter() - t0, 3)}


def assert_remote_destination_empty(c) -> dict:
    """Fail closed if the authorized remote destination already has app objects."""
    relations = [
        row[0]
        for row in c.exec_driver_sql(
            """
            select c.relname
            from pg_class c
            join pg_namespace n on n.oid=c.relnamespace
            where n.nspname='public'
              and c.relkind in ('r','p','v','m','f','S')
              and c.relname <> 'spatial_ref_sys'
              and not exists (
                select 1 from pg_depend d
                where d.classid='pg_class'::regclass and d.objid=c.oid and d.deptype='e'
              )
            order by 1
            """
        )
    ]
    alembic = c.scalar(sa.text("select to_regclass('public.alembic_version') is not null"))
    if relations or alembic:
        raise RuntimeError(
            "Authorized remote destination is not empty; refusing automatic cleanup. "
            f"relations={relations[:20]} alembic={alembic}"
        )
    return {"relations": relations, "alembic": bool(alembic)}


def restore_dump_remote(source: Path, url: str) -> dict:
    """Host pg_restore into an authorized remote destination (no docker, no remote drop)."""
    t0 = time.perf_counter()
    auth = remote_authorization()
    if auth is None:
        raise RuntimeError("Remote restore requires active remote authorization")
    expected_db = auth["database"]
    # TOC via host pg_restore (compatible with archive format).
    toc = subprocess.run(
        ["pg_restore", "--list", str(source)],
        check=True,
        capture_output=True,
    ).stdout.decode()
    allowed = filter_restore_toc(toc)
    e = remote_engine(url)
    with e.begin() as c:
        db = c.scalar(sa.text("select current_database()"))
        if db != expected_db:
            raise RuntimeError("Remote restore identity mismatch")
        empty = assert_remote_destination_empty(c)
        c.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS postgis")
    with e.connect() as c:
        identity(c)
    with tempfile.TemporaryDirectory(prefix="legacy-refresh-remote-") as temp:
        list_path = Path(temp) / "restore.list"
        list_path.write_text(allowed)
        # Never print the URL; pass via env for libpq.
        env = os.environ.copy()
        env["PGPASSWORD"] = sa.make_url(url).password or ""
        u = sa.make_url(url)
        dest = (
            f"host={u.host} port={u.port or 5432} dbname={u.database} "
            f"user={u.username} sslmode=require"
        )
        with source.open("rb") as stream:
            proc = subprocess.run(
                [
                    "pg_restore",
                    "--no-owner",
                    "--no-privileges",
                    "--exit-on-error",
                    f"--use-list={list_path}",
                    f"--dbname={dest}",
                ],
                stdin=stream,
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
        if proc.returncode != 0:
            # Redact any accidental secret echo from libpq errors.
            err = (proc.stderr or proc.stdout or "pg_restore failed").split("\n")[0][:300]
            raise RuntimeError(f"Remote pg_restore failed: {err}")
    e.dispose()
    return {
        "seconds": round(time.perf_counter() - t0, 3),
        "method": "host_pg_restore",
        "empty_before_restore": empty,
    }


def _source_special_inventory(c) -> dict:
    """Capture source DQ inventory dynamically (never hardcode prior dump counts)."""
    return {
        "alphanumeric_booths": c.scalar(
            sa.text("select count(*) from election_booths where booth_no ~ '[A-Za-z]'")
        ),
        "null_station_links": c.scalar(
            sa.text("select count(*) from election_booths where ps_id is null")
        ),
        "admins": c.scalar(
            sa.text("select count(*) from call_centre_user where role='admin'")
        ),
        "callers": c.scalar(
            sa.text("select count(*) from call_centre_user where role='caller'")
        ),
    }


def inventory_and_fingerprints(*, database: str | None = None, url: str | None = None) -> dict:
    t0 = time.perf_counter()
    e = _target_engine(database=database, url=url)
    with e.connect() as c:
        c.exec_driver_sql("SET TRANSACTION READ ONLY")
        identity(c)
        verify(c)
        fp = fingerprints(c)
        sig = schema_signature(c)
        special = _source_special_inventory(c)
        extensions = [
            list(row)
            for row in c.exec_driver_sql(
                "select extname, extversion, n.nspname from pg_extension e "
                "join pg_namespace n on n.oid=e.extnamespace order by 1"
            )
        ]
        pg = c.scalar(sa.text("show server_version"))
        postgis = c.scalar(sa.text("select postgis_lib_version()"))
    e.dispose()
    return {
        "seconds": round(time.perf_counter() - t0, 3),
        "postgresql": pg,
        "postgis": postgis,
        "extensions": extensions,
        "fingerprints": fp,
        "schema_groups": {k: len(v) for k, v in sig.items()},
        "table_rows": {k: v["rows"] for k, v in fp["tables"].items()},
        "special": special,
    }


def adopt_baseline(*, database: str | None = None, url: str | None = None) -> dict:
    t0 = time.perf_counter()
    e = _target_engine(database=database, url=url)
    with e.begin() as c:
        identity(c, write=True)
        with _quiet_stdout():
            adopt(c)
        version = c.scalar(sa.text("select version_num from alembic_version"))
        if version != REVISION:
            raise RuntimeError(f"Unexpected Alembic revision after adopt: {version}")
    e.dispose()
    return {"seconds": round(time.perf_counter() - t0, 3), "revision": REVISION}


def upgrade_to_head(*, database: str | None = None, url: str | None = None) -> dict:
    t0 = time.perf_counter()
    lineage = assert_legacy_lineage()
    e = _target_engine(database=database, url=url)
    with e.begin() as c:
        identity(c, write=True)
        cfg = Config(str(ROOT / "packages/electoral_db/alembic.ini"))
        cfg.attributes["connection"] = c
        cfg.attributes["operation"] = "upgrade"
        # 'head' automatically includes future approved legacy revisions.
        with _quiet_stdout():
            command.upgrade(cfg, "head")
        version = c.scalar(sa.text("select version_num from alembic_version"))
        if version != lineage["head"]:
            raise RuntimeError(
                f"Unexpected Alembic revision after upgrade: {version} != {lineage['head']}"
            )
        if version == FORBIDDEN_IMPROVED_HEAD or version.startswith("20261210_"):
            raise RuntimeError("Refusing improved-schema revision marker")
    e.dispose()
    return {
        "seconds": round(time.perf_counter() - t0, 3),
        "revision": lineage["head"],
        "baseline": lineage["baseline"],
    }


def _projected_original_fingerprints(c, sequence_names: list[str] | None = None) -> dict:
    """Hash each frozen baseline table using only original catalog columns/order.

    Additive auth columns (lifecycle fields) and new RBAC tables must not change
    the preservation contract for historical source rows.
    """
    from electoral_db.legacy_catalog import metadata as baseline

    tables = {}
    for name in sorted(baseline.tables):
        cols = ",".join(f'"{col.name}"' for col in baseline.tables[name].c)
        query = (
            "select encode(sha256(convert_to(row_to_json(t)::text,'UTF8')),'hex') "
            f'from (select {cols} from public."{name}") t order by 1'
        )
        digest = hashlib.sha256()
        count = 0
        for row in c.exec_driver_sql(query):
            digest.update(row[0].encode())
            count += 1
        tables[name] = {"rows": count, "sha256": digest.hexdigest()}
    sequences = {}
    names = sequence_names
    if names is None:
        names = [
            row[0]
            for row in c.exec_driver_sql(
                "select c.relname from pg_class c "
                "join pg_namespace n on n.oid=c.relnamespace "
                "where n.nspname='public' and c.relkind='S' order by 1"
            )
        ]
    for name in names:
        sequences[name] = list(
            c.exec_driver_sql(
                f'select last_value, is_called from public."{name}"'
            ).one()
        )
    return {"tables": tables, "sequence_state": sequences}


def compare_preservation(
    source_fp: dict,
    *,
    database: str | None = None,
    url: str | None = None,
    source_special: dict | None = None,
) -> dict:
    """Compare original managed-table fingerprints with migrated destination.

    Additive auth tables/columns introduced by incremental migrations are excluded
    from source-row hashing by projecting original frozen-catalog columns only.
    """
    t0 = time.perf_counter()
    expected = source_fp
    e = _target_engine(database=database, url=url)
    rows = {}
    with e.begin() as c:
        c.exec_driver_sql("SET TRANSACTION READ ONLY")
        identity(c)
        version = c.scalar(sa.text("select version_num from alembic_version"))
        actual = _projected_original_fingerprints(
            c, sequence_names=sorted(expected.get("sequence_state", {}))
        )
        for name, meta in expected["tables"].items():
            got = actual["tables"].get(name)
            if got is None:
                raise RuntimeError(f"Missing managed table after refresh: {name}")
            if got["rows"] != meta["rows"] or got["sha256"] != meta["sha256"]:
                raise RuntimeError(
                    f"Preservation mismatch on {name}: "
                    f"rows {got['rows']}!={meta['rows']} or hash drift"
                )
            rows[name] = {"status": "PASS", "rows": got["rows"]}
        for name, meta in expected.get("sequence_state", {}).items():
            got = actual["sequence_state"].get(name)
            if got is None:
                raise RuntimeError(f"Missing original sequence after refresh: {name}")
            if list(got) != list(meta):
                raise RuntimeError(
                    f"Sequence state drift on {name}: {got}!={meta}"
                )
        # Sequences must remain beyond existing keys for identity/serial columns.
        seq_checks = []
        links = c.exec_driver_sql(
            """
            select seq.relname, t.relname, a.attname
            from pg_class seq
            join pg_depend d on d.objid=seq.oid and d.classid='pg_class'::regclass
              and d.deptype in ('a','i')
            join pg_class t on t.oid=d.refobjid
            join pg_attribute a on a.attrelid=t.oid and a.attnum=d.refobjsubid
            join pg_namespace n on n.oid=seq.relnamespace
            where n.nspname='public' and seq.relkind='S'
            """
        ).all()
        for sequence, table, col in links:
            maximum = c.scalar(sa.text(f'select max("{col}") from public."{table}"'))
            value = c.scalar(sa.text(f'select last_value from public."{sequence}"'))
            if maximum is not None and value < maximum:
                raise RuntimeError(f"Sequence {sequence} behind max({table}.{col})")
            seq_checks.append(
                {
                    "sequence": sequence,
                    "table": table,
                    "column": col,
                    "status": "PASS",
                }
            )
        special = {
            "alphanumeric_booths": c.scalar(
                sa.text("select count(*) from election_booths where booth_no ~ '[A-Za-z]'")
            ),
            "null_station_links": c.scalar(
                sa.text("select count(*) from election_booths where ps_id is null")
            ),
            "admins": c.scalar(
                sa.text("select count(*) from call_centre_user where role='admin'")
            ),
            "callers": c.scalar(
                sa.text("select count(*) from call_centre_user where role='caller'")
            ),
            "analytics_assignments": c.scalar(
                sa.text(
                    "select count(*) from user_role_assignments where portal='analytics' and is_active"
                )
            ),
            "root_admins": c.scalar(sa.text("select count(*) from root_admins")),
            "caller_portal_assignments": c.scalar(
                sa.text(
                    "select count(*) from user_role_assignments "
                    "where portal='caller' and is_active"
                )
            ),
        }
    e.dispose()
    # Compare source-captured DQ inventory (dynamic per dump — never hardcoded priors).
    if source_special is not None:
        for key in ("alphanumeric_booths", "null_station_links", "admins", "callers"):
            if special[key] != source_special[key]:
                raise RuntimeError(
                    f"Source inventory drift on {key}: "
                    f"{special[key]}!={source_special[key]}"
                )
    # Conservative RBAC policy after incremental migrations (independent of dump counts).
    expected_caller_assignments = (
        int(source_special["admins"]) + int(source_special["callers"])
        if source_special is not None
        else None
    )
    if expected_caller_assignments is not None:
        if special["caller_portal_assignments"] != expected_caller_assignments:
            raise RuntimeError(
                "Unexpected caller-portal assignments: "
                f"{special['caller_portal_assignments']}!={expected_caller_assignments}"
            )
    if special["analytics_assignments"] != 0:
        raise RuntimeError("Analytics assignments were granted automatically — refusing")
    if special["root_admins"] != 0:
        raise RuntimeError("Root Admin accounts were provisioned automatically — refusing")
    return {
        "seconds": round(time.perf_counter() - t0, 3),
        "status": "PASS",
        "alembic_version": version,
        "tables": rows,
        "sequence_checks": seq_checks,
        "special": special,
        "source_special": source_special,
        "method": "original_column_projection",
        "expected_migration_effects": [
            "legacy_20261210_02: additive call_centre_user lifecycle columns",
            "legacy_20261210_03: auth_roles + user_role_assignments with conservative caller-portal mapping",
            "legacy_20261210_04: empty root_admins + root_admin_audit_logs foundations",
            "legacy_20261210_05: GIS versions, urban wards, import lifecycle, corrections, DQ resolutions, audit entity keys",
            "legacy_20261211_06: guarded removal of empty urban_wards; unified Villages",
            "No Analytics portal grants; no Root Admin rows; original hashes/salts/IDs preserved",
        ],
    }


def orm_check(*, database: str | None = None, url: str | None = None) -> dict:
    t0 = time.perf_counter()
    e = _target_engine(database=database, url=url)
    with e.begin() as c:
        c.exec_driver_sql("SET TRANSACTION READ ONLY")
        identity(c)
        cfg = Config(str(ROOT / "packages/electoral_db/alembic.ini"))
        cfg.attributes["connection"] = c
        cfg.attributes["operation"] = "check"
        with _quiet_stdout():
            command.check(cfg)
        version = c.scalar(sa.text("select version_num from alembic_version"))
    e.dispose()
    return {
        "seconds": round(time.perf_counter() - t0, 3),
        "status": "PASS",
        "alembic_version": version,
        "alembic_check": "PASS",
    }


def require_tools(*, remote: bool = False) -> None:
    for bin_name in ("pg_restore", "psql", "sha256sum"):
        if shutil.which(bin_name) is None:
            raise RuntimeError(f"Required tool missing: {bin_name}")
    if remote:
        return
    if shutil.which("docker") is None:
        raise RuntimeError("Required tool missing: docker")
    probe = subprocess.run(
        ["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.stdout.strip() != "true":
        raise RuntimeError(f"Isolated container not running: {CONTAINER}")


def _load_env_url(key: str) -> str | None:
    raw = os.environ.get(key)
    if raw:
        return raw
    env_path = Path("/home/mayank/Projects/electoral_Intelligence/backend/.env")
    if not env_path.is_file():
        return None
    for line in env_path.read_text().splitlines():
        if not line or line.strip().startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip() == key:
            return value.strip().strip('"').strip("'")
    return None


def load_new_pre_prod_url() -> str:
    """Load NEW_PRE_PROD from process env or the original backend/.env (never print)."""
    raw = _load_env_url("NEW_PRE_PROD")
    if not raw:
        raise RuntimeError("NEW_PRE_PROD connection string is required for pre-prod refresh")
    return raw


def load_final_prod_url() -> str:
    """Load FINAL_PROD_DIRECT_URL from process env or backend/.env (never print)."""
    raw = _load_env_url("FINAL_PROD_DIRECT_URL")
    if not raw:
        raise RuntimeError(
            "FINAL_PROD_DIRECT_URL connection string is required for final-prod refresh"
        )
    return raw


def _env_host(raw: str | None) -> str | None:
    if not raw:
        return None
    normalized = (
        raw.replace("postgresql+psycopg://", "postgresql://")
        .replace("postgres://", "postgresql://")
    )
    return urlparse(normalized).hostname


def parse_remote_identity(url: str, *, mode: str) -> dict:
    """Validate destination URL against one authorized remote mode."""
    u = sa.make_url(url)
    host = u.host or ""
    database = u.database or ""
    if "-pooler" in host.lower():
        raise RuntimeError("Pooled destination URLs are refused; use the direct endpoint")
    if mode == "new_pre_prod":
        if host != AUTHORIZED_REMOTE_PREPROD_HOST:
            raise RuntimeError("destination-url host is not the authorized NEW_PRE_PROD endpoint")
        if database != AUTHORIZED_REMOTE_PREPROD_DB:
            raise RuntimeError(
                "destination-url database is not the authorized NEW_PRE_PROD database"
            )
        if host == AUTHORIZED_REMOTE_FINAL_PROD_HOST:
            raise RuntimeError("FINAL_PROD host refused for NEW_PRE_PROD authorization")
    elif mode == "final_prod":
        if host != AUTHORIZED_REMOTE_FINAL_PROD_HOST:
            raise RuntimeError("destination-url host is not the authorized FINAL_PROD endpoint")
        if database != AUTHORIZED_REMOTE_FINAL_PROD_DB:
            raise RuntimeError(
                "destination-url database is not the authorized FINAL_PROD database"
            )
        if host == AUTHORIZED_REMOTE_PREPROD_HOST:
            raise RuntimeError("NEW_PRE_PROD host refused for FINAL_PROD authorization")
    else:
        raise RuntimeError(f"Unsupported remote identity mode: {mode}")

    # Cross-check against forbidden / protected env identities without printing secrets.
    env_path = Path("/home/mayank/Projects/electoral_Intelligence/backend/.env")
    if env_path.is_file():
        keys = {}
        for line in env_path.read_text().splitlines():
            if not line or line.strip().startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            keys[k.strip()] = v.strip().strip('"').strip("'")
        protected = {
            "NEW_NEON": _env_host(keys.get("NEW_NEON")),
            "LIVE_PROD_DATABASE_URL": _env_host(keys.get("LIVE_PROD_DATABASE_URL")),
            "NEON_DEV_DATABASE_URL": _env_host(keys.get("NEON_DEV_DATABASE_URL")),
            "DATABASE_URL": _env_host(keys.get("DATABASE_URL")),
            "NEW_PRE_PROD": _env_host(keys.get("NEW_PRE_PROD")),
            "FINAL_PROD_DIRECT_URL": _env_host(keys.get("FINAL_PROD_DIRECT_URL")),
        }
        if mode == "final_prod":
            for name in (
                "NEW_NEON",
                "LIVE_PROD_DATABASE_URL",
                "NEON_DEV_DATABASE_URL",
                "NEW_PRE_PROD",
            ):
                other = protected.get(name)
                if other and other == host:
                    raise RuntimeError(f"destination-url collides with protected {name} host")
            final_env = protected.get("FINAL_PROD_DIRECT_URL")
            if final_env and final_env != host:
                raise RuntimeError(
                    "destination-url host differs from configured FINAL_PROD_DIRECT_URL"
                )
        else:
            for name in (
                "NEW_NEON",
                "LIVE_PROD_DATABASE_URL",
                "NEON_DEV_DATABASE_URL",
                "FINAL_PROD_DIRECT_URL",
            ):
                other = protected.get(name)
                if other and other == host:
                    raise RuntimeError(f"destination-url collides with protected {name} host")
            pre_env = protected.get("NEW_PRE_PROD")
            if pre_env and pre_env != host:
                raise RuntimeError(
                    "destination-url host differs from configured NEW_PRE_PROD"
                )
    return {
        "mode": mode,
        "host": host,
        "database": database,
        "port": u.port or 5432,
        "user_prefix": (u.username or "")[:6],
        "redacted": redact_url(url),
    }


def verify_offline_archive(
    dump_path: Path,
    *,
    expected_sha256: str | None,
    max_age_hours: int,
) -> dict:
    """Verify a timestamped offline source archive without database writes."""
    if not dump_path.is_file():
        raise RuntimeError(f"Source dump not found: {dump_path}")
    digest = sha256_file(dump_path)
    if expected_sha256 and digest != expected_sha256:
        raise RuntimeError(
            f"Checksum verification failed: got {digest}, expected {expected_sha256}"
        )
    age_hours = (time.time() - dump_path.stat().st_mtime) / 3600.0
    freshness = "PASS" if age_hours <= max_age_hours else "STALE"
    toc = subprocess.run(
        ["pg_restore", "--list", str(dump_path)],
        check=True,
        capture_output=True,
    ).stdout.decode()
    filtered = filter_restore_toc(toc)
    missing_markers = sorted(
        marker for marker in EXPECTED_APP_TABLE_MARKERS if marker not in toc
    )
    if missing_markers:
        raise RuntimeError(
            "Archive missing expected application objects: " + ", ".join(missing_markers)
        )
    # Count TABLE DATA rows in public schema from filtered TOC (inventory proxy).
    table_data = [
        line
        for line in filtered.splitlines()
        if "TABLE DATA public " in line and "spatial_ref_sys" not in line
    ]
    if not table_data:
        raise RuntimeError("Archive contains no public application TABLE DATA entries")
    # Custom-format header probe: refuse plain SQL dumps.
    magic = dump_path.read_bytes()[:5]
    if magic != b"PGDMP":
        raise RuntimeError("Archive is not a PostgreSQL custom-format dump (PGDMP)")
    return {
        "path": str(dump_path),
        "bytes": dump_path.stat().st_size,
        "sha256": digest,
        "checksum_verified": bool(expected_sha256),
        "mtime_utc": datetime.fromtimestamp(
            dump_path.stat().st_mtime, timezone.utc
        ).isoformat(),
        "age_hours": round(age_hours, 3),
        "freshness": freshness,
        "max_age_hours": max_age_hours,
        "format": "custom",
        "integrity": "PASS",
        "schema_compatibility": "PASS" if not missing_markers else "FAIL",
        "expected_app_objects": "PASS",
        "public_table_data_entries": len(table_data),
        "filtered_toc_lines": len(filtered.splitlines()),
        "notes": [
            "Actual source row inventory is captured after restore via fingerprints.",
            "Prior rehearsal dump SHA/row counts are not used as defaults.",
        ],
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="refresh_database.py",
        description="Canonical legacy-lineage production DB refresh (offline-safe).",
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true", help="Tools + lineage only; no DB writes")
    mode.add_argument(
        "--verify-archive",
        action="store_true",
        help="Offline source archive integrity/freshness/schema checks; no DB writes",
    )
    mode.add_argument("--dry-run", action="store_true", help="Checksum + TOC filter; no DB writes")
    mode.add_argument(
        "--offline-rehearse",
        action="store_true",
        help="Full restore/adopt/upgrade on a registered local disposable DB",
    )
    mode.add_argument(
        "--report-only",
        action="store_true",
        help="Re-validate an existing refreshed disposable DB (read-mostly)",
    )
    mode.add_argument(
        "--production-refresh",
        action="store_true",
        help="Authorized remote refresh for NEW_PRE_PROD or FINAL_PROD (explicit approvals)",
    )
    p.add_argument("--source-dump", type=Path, help="Approved offline archive path")
    p.add_argument(
        "--expected-sha256",
        default=None,
        help="Expected dump digest for this archive (required for production-refresh)",
    )
    p.add_argument(
        "--max-archive-age-hours",
        type=int,
        default=ARCHIVE_MAX_AGE_HOURS_DEFAULT,
        help="Freshness threshold for --verify-archive (default 24)",
    )
    p.add_argument(
        "--database",
        choices=sorted(DATABASES),
        help="Registered disposable destination database",
    )
    p.add_argument(
        "--allow-recreate",
        action="store_true",
        help="Drop existing local disposable destination before restore",
    )
    p.add_argument(
        "--work-dir",
        type=Path,
        help="Optional report/work directory (default ~/.electoral-db-backups/refresh-*)",
    )
    p.add_argument(
        "--i-approve-replace-destination",
        action="store_true",
        help="Required for authorized remote restore into an empty authorized destination",
    )
    p.add_argument(
        "--destination-url",
        help="Remote destination URL (must match authorized NEW_PRE_PROD or FINAL_PROD)",
    )
    p.add_argument(
        "--authorize-preprod",
        default=None,
        help=f"Must equal {AUTHORIZED_REMOTE_APPROVAL} for NEW_PRE_PROD refresh",
    )
    p.add_argument(
        "--authorize-final-prod",
        default=None,
        help=f"Must equal {AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL} for FINAL_PROD refresh",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    timings: dict[str, float] = {}
    total_t0 = time.perf_counter()
    report: dict = {
        "status": "RUNNING",
        "started_at": utc_now(),
        "mode": None,
        "lineage": None,
        "safety": {
            "improved_schema_path": "INACCESSIBLE",
            "manual_alembic_markers": "FORBIDDEN",
            "live_prod": "NOT_CONNECTED",
            "new_neon": "NOT_CONNECTED",
            "neon_dev": "NOT_CONNECTED",
            "remote_replace": "EMPTY_DESTINATION_ONLY",
        },
    }

    try:
        remote_mode = bool(args.production_refresh)
        # verify-archive / dry-run use host pg_restore only; no disposable container required.
        require_tools(remote=remote_mode or bool(args.verify_archive or args.dry_run))
        lineage = assert_legacy_lineage()
        report["lineage"] = lineage

        if args.preflight:
            report["mode"] = "preflight"
            report["status"] = "PASS"
            report["notes"] = [
                "Local tools and legacy lineage verified.",
                "No remote I/O and no database writes.",
                f"Upgrade target is Alembic head ({lineage['head']}), not a hardcoded final revision.",
                "FINAL_PROD authorization token is I_AUTHORIZE_FINAL_PROD_ONLY (separate from NEW_PRE_PROD).",
            ]
            print(json.dumps(report, indent=2))
            return 0

        if args.destination_url and not args.production_refresh:
            raise RuntimeError(
                "--destination-url requires --production-refresh with explicit remote authorization"
            )

        if args.authorize_preprod and args.authorize_final_prod:
            raise RuntimeError(
                "Provide exactly one of --authorize-preprod or --authorize-final-prod"
            )

        if not args.source_dump and not args.report_only:
            raise RuntimeError(
                "--source-dump is required for verify-archive, dry-run, offline-rehearse, and production-refresh"
            )

        work_dir = args.work_dir or (
            BACKUP_ROOT / f"refresh-legacy-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        )
        work_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(work_dir, 0o700)
        report["work_dir"] = str(work_dir)

        dump_path = None
        digest = None
        if args.source_dump:
            dump_path = args.source_dump.resolve(strict=True)
            t0 = time.perf_counter()
            digest = sha256_file(dump_path)
            timings["checksum"] = round(time.perf_counter() - t0, 3)
            if args.production_refresh and not args.expected_sha256:
                raise RuntimeError(
                    "--expected-sha256 is required for production-refresh "
                    "(do not reuse a hardcoded prior dump digest)"
                )
            if args.expected_sha256 and digest != args.expected_sha256:
                raise RuntimeError(
                    f"Checksum verification failed: got {digest}, expected {args.expected_sha256}"
                )
            # Copy into work dir for audit trail (offline archives may be reused).
            archived = work_dir / "source.dump"
            if dump_path != archived:
                t_copy = time.perf_counter()
                shutil.copy2(dump_path, archived)
                timings["archive_transfer"] = round(time.perf_counter() - t_copy, 3)
                os.chmod(archived, 0o600)
            else:
                timings["archive_transfer"] = 0.0
            (work_dir / "source.dump.sha256").write_text(f"{digest}  source.dump\n")
            os.chmod(work_dir / "source.dump.sha256", 0o600)
            report["dump"] = {
                "path": str(dump_path),
                "sha256": digest,
                "bytes": dump_path.stat().st_size,
                "checksum_enforced": bool(args.expected_sha256),
                "reference_rehearsal_sha256_unused": REFERENCE_REHEARSAL_DUMP_SHA256,
            }

            # TOC prepare (no DB writes)
            t0 = time.perf_counter()
            if remote_mode or args.verify_archive or args.dry_run:
                toc = subprocess.run(
                    ["pg_restore", "--list", str(dump_path)],
                    check=True,
                    capture_output=True,
                ).stdout.decode()
            else:
                with dump_path.open("rb") as stream:
                    toc = docker(
                        "-i",
                        CONTAINER,
                        "pg_restore",
                        "--list",
                        stdin=stream,
                        capture_output=True,
                    ).stdout.decode()
            (work_dir / "restore.list.raw").write_text(toc)
            filtered = filter_restore_toc(toc)
            (work_dir / "restore.list").write_text(filtered)
            timings["toc_filter"] = round(time.perf_counter() - t0, 3)

        if args.verify_archive:
            report["mode"] = "verify-archive"
            archive = verify_offline_archive(
                dump_path,
                expected_sha256=args.expected_sha256,
                max_age_hours=args.max_archive_age_hours,
            )
            report["archive"] = archive
            report["timings"] = timings
            report["status"] = "PASS" if archive["freshness"] == "PASS" else "PASS_WITH_STALE_WARNING"
            report["notes"] = [
                "Offline archive verification completed; no database was mutated.",
                "Row-level inventory requires restore into an authorized empty target.",
            ]
            write_json(work_dir / "verify-archive.json", report)
            print(json.dumps(report, indent=2))
            return 0

        if args.dry_run:
            report["mode"] = "dry-run"
            report["status"] = "PASS"
            report["timings"] = timings
            report["notes"] = [
                "Checksum + filtered TOC ready.",
                "No database was mutated.",
                "Prior rehearsal dump SHA is not applied unless --expected-sha256 is supplied.",
            ]
            write_json(work_dir / "dry-run.json", report)
            print(json.dumps(report, indent=2))
            return 0

        # --- authorized remote production refresh (NEW_PRE_PROD or FINAL_PROD) ---
        if args.production_refresh:
            report["mode"] = "production-refresh"
            if args.allow_recreate:
                raise RuntimeError(
                    "Remote database recreate/drop is forbidden; destination must already be empty"
                )
            if not args.i_approve_replace_destination:
                raise RuntimeError(
                    "Missing --i-approve-replace-destination for authorized remote restore"
                )
            if args.database:
                raise RuntimeError(
                    "--database is a local disposable target; use --destination-url for production-refresh"
                )

            use_final = args.authorize_final_prod is not None
            use_preprod = args.authorize_preprod is not None
            if use_final == use_preprod:
                raise RuntimeError(
                    "Provide exactly one of --authorize-preprod or --authorize-final-prod"
                )

            if use_final:
                if args.authorize_final_prod != AUTHORIZED_REMOTE_FINAL_PROD_APPROVAL:
                    raise RuntimeError(
                        "Missing/invalid --authorize-final-prod approval for FINAL_PROD"
                    )
                dest_url = args.destination_url or load_final_prod_url()
                identity_meta = parse_remote_identity(dest_url, mode="final_prod")
                report["destination"] = identity_meta
                report["safety"]["final_prod"] = "AUTHORIZED_EMPTY_RESTORE"
                report["safety"]["new_pre_prod"] = "PROTECTED_NOT_TARGETED"
                auth_cm = remote_final_prod_authorization(
                    host=identity_meta["host"],
                    database=identity_meta["database"],
                    approval=args.authorize_final_prod,
                )
                success_notes = [
                    "Authorized FINAL_PROD remote refresh completed.",
                    "NEW_PRE_PROD / LIVE_PROD / NEW_NEON / Neon DEV were not targeted.",
                    "Stop for human approval before application cutover.",
                ]
                report_subdir = ROOT / "reports/legacy-phase-7/final-prod-refresh"
            else:
                if args.authorize_preprod != AUTHORIZED_REMOTE_APPROVAL:
                    raise RuntimeError(
                        "Missing/invalid --authorize-preprod approval for NEW_PRE_PROD"
                    )
                dest_url = args.destination_url or load_new_pre_prod_url()
                identity_meta = parse_remote_identity(dest_url, mode="new_pre_prod")
                report["destination"] = identity_meta
                report["safety"]["new_pre_prod"] = "AUTHORIZED_EMPTY_RESTORE"
                report["safety"]["final_prod"] = "PROTECTED_NOT_TARGETED"
                auth_cm = remote_preprod_authorization(
                    host=identity_meta["host"],
                    database=identity_meta["database"],
                    approval=args.authorize_preprod,
                )
                success_notes = [
                    "Authorized NEW_PRE_PROD remote refresh completed.",
                    "FINAL_PROD / LIVE_PROD / NEW_NEON / Neon DEV were not targeted.",
                    "Stop for human approval before final production refresh or cutover.",
                ]
                report_subdir = ROOT / "reports/legacy-phase-6/pre-production"

            with auth_cm:
                restore_meta = restore_dump_remote(dump_path, dest_url)
                timings["restore"] = restore_meta["seconds"]
                timings["extension_setup"] = restore_meta.get("extension_seconds", 0.0)
                report["restore"] = restore_meta

                inv = inventory_and_fingerprints(url=dest_url)
                timings["schema_verify_and_inventory"] = inv["seconds"]
                report["source_inventory"] = {
                    "postgresql": inv["postgresql"],
                    "postgis": inv["postgis"],
                    "extensions": inv["extensions"],
                    "table_rows": inv["table_rows"],
                    "schema_groups": inv["schema_groups"],
                    "special": inv["special"],
                }
                write_json(work_dir / "source-fingerprints.json", inv["fingerprints"])
                write_json(work_dir / "source-special-inventory.json", inv["special"])

                adopt_meta = adopt_baseline(url=dest_url)
                timings["baseline_adoption"] = adopt_meta["seconds"]
                report["adopt"] = adopt_meta

                upgrade_meta = upgrade_to_head(url=dest_url)
                timings["incremental_migrations"] = upgrade_meta["seconds"]
                report["upgrade"] = upgrade_meta

                orm = orm_check(url=dest_url)
                timings["orm_check"] = orm["seconds"]
                report["orm"] = orm

                preservation = compare_preservation(
                    inv["fingerprints"],
                    url=dest_url,
                    source_special=inv["special"],
                )
                timings["data_preservation"] = preservation["seconds"]
                report["preservation"] = preservation

            timings["total"] = round(time.perf_counter() - total_t0, 3)
            report["timings"] = timings
            report["status"] = "PASS"
            report["human_approval_required"] = True
            report["notes"] = success_notes
            write_json(work_dir / "migration-report.json", report)
            report_subdir.mkdir(parents=True, exist_ok=True)
            write_json(report_subdir / "remote-migration-report.json", report)
            print(json.dumps(report, indent=2))
            return 0

        if not args.database:
            raise RuntimeError("--database is required for offline-rehearse and report-only")
        require_target(
            f"postgresql://postgres@127.0.0.1:{PORT}/{args.database}",
            write=args.offline_rehearse,
        )

        if args.report_only:
            report["mode"] = "report-only"
            e = engine(args.database)
            with e.connect() as c:
                c.exec_driver_sql("SET TRANSACTION READ ONLY")
                identity(c)
                version = c.scalar(sa.text("select version_num from alembic_version"))
                fp = fingerprints(c)
            e.dispose()
            orm = orm_check(database=args.database)
            report["alembic_version"] = version
            report["orm"] = orm
            report["table_rows"] = {k: v["rows"] for k, v in fp["tables"].items()}
            report["status"] = "PASS"
            write_json(work_dir / "report-only.json", report)
            print(json.dumps(report, indent=2))
            return 0

        # --- offline rehearse ---
        report["mode"] = "offline-rehearse"
        report["database"] = args.database

        ensure_fresh_database(args.database, allow_existing=args.allow_recreate)

        restore_meta = restore_dump(dump_path, args.database)
        timings["restore"] = restore_meta["seconds"]
        report["restore"] = restore_meta

        inv = inventory_and_fingerprints(database=args.database)
        timings["schema_verify_and_inventory"] = inv["seconds"]
        report["source_inventory"] = {
            "postgresql": inv["postgresql"],
            "postgis": inv["postgis"],
            "extensions": inv["extensions"],
            "table_rows": inv["table_rows"],
            "schema_groups": inv["schema_groups"],
            "special": inv["special"],
        }
        write_json(work_dir / "source-fingerprints.json", inv["fingerprints"])
        write_json(work_dir / "source-special-inventory.json", inv["special"])

        adopt_meta = adopt_baseline(database=args.database)
        timings["baseline_adoption"] = adopt_meta["seconds"]
        report["adopt"] = adopt_meta

        upgrade_meta = upgrade_to_head(database=args.database)
        timings["incremental_migrations"] = upgrade_meta["seconds"]
        report["upgrade"] = upgrade_meta

        orm = orm_check(database=args.database)
        timings["orm_check"] = orm["seconds"]
        report["orm"] = orm

        preservation = compare_preservation(
            inv["fingerprints"],
            database=args.database,
            source_special=inv["special"],
        )
        timings["data_preservation"] = preservation["seconds"]
        report["preservation"] = preservation

        timings["total"] = round(time.perf_counter() - total_t0, 3)
        report["timings"] = timings
        report["status"] = "PASS"
        report["human_approval_required"] = True
        report["notes"] = [
            "Offline rehearsal completed on an isolated disposable database.",
            "Stop for human approval before any remote Neon validation or cutover.",
            "Application smoke tests are orchestrated by scripts/validation/rehearsal/.",
        ]
        write_json(work_dir / "migration-report.json", report)
        write_json(
            ROOT / "reports/legacy-phase-5" / f"refresh-{args.database}.json",
            report,
        )
        print(json.dumps(report, indent=2))
        return 0

    except Exception as exc:
        report["status"] = "FAIL"
        report["error"] = str(exc).split("\n")[0]
        report["finished_at"] = utc_now()
        report["timings"] = timings
        print(json.dumps(report, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
