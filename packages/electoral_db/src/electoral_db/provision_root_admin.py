"""CLI provisioning helper for initial Root Admin creation without hardcoded credentials."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import getpass
import os
import sys

from sqlalchemy import func, select

from electoral_db import DatabaseSettings, create_runtime
from electoral_db.auth import hash_password_with_new_salt
from electoral_db.models import RootAdmins


async def provision_root_admin(
    *,
    username: str,
    password: str,
    must_change_password: bool = True,
    update_existing: bool = False,
) -> int:
    cleaned = username.strip()
    if len(cleaned) < 3:
        raise ValueError("Root Admin username must be at least 3 characters.")
    if len(password) < 12:
        raise ValueError("Root Admin password must be at least 12 characters.")

    settings = DatabaseSettings.from_environment()
    if settings is None:
        raise RuntimeError("Database environment is not configured.")

    runtime = create_runtime(settings)
    try:
        async with runtime.sessions() as session:
            existing = (
                await session.execute(
                    select(RootAdmins).where(func.lower(RootAdmins.username) == cleaned.lower())
                )
            ).scalar_one_or_none()
            hashed_password, salt_hex = hash_password_with_new_salt(password)
            now_dt = datetime.now(timezone.utc)
            if existing is not None:
                if not update_existing:
                    raise RuntimeError(
                        f"Root Admin '{cleaned}' already exists. Re-run with --update-existing to rotate credentials."
                    )
                existing.hashed_password = hashed_password
                existing.salt = salt_hex
                existing.is_active = True
                existing.is_blocked = False
                existing.must_change_password = must_change_password
                existing.password_changed_at = now_dt
                existing.token_version = int(existing.token_version) + 1
                existing.updated_at = now_dt
                await session.commit()
                return int(existing.root_admin_id)

            row = RootAdmins(
                username=cleaned,
                hashed_password=hashed_password,
                salt=salt_hex,
                is_active=True,
                is_blocked=False,
                must_change_password=must_change_password,
                password_changed_at=now_dt,
                token_version=1,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return int(row.root_admin_id)
    finally:
        await runtime.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Provision or update an initial Root Admin account securely via stdin/env."
    )
    parser.add_argument("--username", required=True, help="Root Admin username")
    parser.add_argument(
        "--password-env",
        default="ROOT_ADMIN_BOOTSTRAP_PASSWORD",
        help="Environment variable containing password (prompts interactively if unset).",
    )
    parser.add_argument(
        "--no-force-password-change",
        action="store_true",
        help="Do not flag the provisioned Root Admin as must_change_password.",
    )
    parser.add_argument(
        "--update-existing",
        action="store_true",
        help="Rotate credentials if username already exists.",
    )
    args = parser.parse_args(argv)

    password = os.getenv(args.password_env, "")
    if not password:
        if sys.stdin.isatty():
            password = getpass.getpass("Root Admin password (min 12 chars): ")
            confirm = getpass.getpass("Confirm Root Admin password: ")
            if password != confirm:
                print("Error: passwords do not match.", file=sys.stderr)
                return 2
        else:
            password = sys.stdin.read().rstrip("\r\n")

    root_admin_id = asyncio.run(
        provision_root_admin(
            username=args.username,
            password=password,
            must_change_password=not args.no_force_password_change,
            update_existing=args.update_existing,
        )
    )
    print(f"Provisioned root_admin_id={root_admin_id} username={args.username.strip()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
