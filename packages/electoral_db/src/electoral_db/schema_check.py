"""Read-only metadata comparison for a configured PostgreSQL database."""

from __future__ import annotations

import asyncio
import argparse
import sys
from typing import Any

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import pool
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from electoral_db.connection import DatabaseSettings, sqlalchemy_async_url
from electoral_db.models import Base, MANAGED_TABLE_NAMES


def include_name(name: str | None, type_: str, parent_names: dict[str, str]) -> bool:
    if type_ == "schema":
        return name in (None, "public")
    if type_ == "table":
        return name in MANAGED_TABLE_NAMES and parent_names.get("schema_name") in (
            None,
            "public",
        )
    return True


def include_object(
    obj: object, name: str, type_: str, reflected: bool, compare_to: object
) -> bool:
    if type_ == "table":
        return name in MANAGED_TABLE_NAMES and getattr(obj, "schema", None) in (
            None,
            "public",
        )
    table = getattr(obj, "table", None)
    if table is not None:
        return table.name in MANAGED_TABLE_NAMES and table.schema in (None, "public")
    return True


def _compare(connection: Connection) -> list[Any]:
    migration_context = MigrationContext.configure(
        connection,
        opts={
            "target_metadata": Base.metadata,
            "include_schemas": True,
            "include_name": include_name,
            "include_object": include_object,
            "version_table": "alembic_version",
            "version_table_schema": "public",
            "compare_type": True,
            "compare_server_default": True,
        },
    )
    return compare_metadata(migration_context, Base.metadata)


async def compare_database(*, if_unversioned: bool = False) -> list[Any] | None:
    """Compare metadata in a PostgreSQL-enforced read-only transaction."""
    settings = DatabaseSettings.from_environment()
    if settings is None:
        raise RuntimeError("DATABASE_URL must be set for schema validation")
    engine = create_async_engine(
        sqlalchemy_async_url(settings.database_url),
        pool_pre_ping=True,
        poolclass=pool.NullPool,
        connect_args={
            "prepared_statement_cache_size": settings.statement_cache_size,
            "timeout": settings.timeout_seconds,
        },
    )
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                if if_unversioned:
                    version_table_exists = await connection.scalar(
                        text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
                    )
                    if version_table_exists:
                        return None
                return await connection.run_sync(_compare)
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--if-unversioned",
        action="store_true",
        help="check schema only when the Alembic version table does not exist",
    )
    args = parser.parse_args()
    diffs = asyncio.run(compare_database(if_unversioned=args.if_unversioned))
    if diffs is None:
        print("Alembic version table exists; baseline adoption check is not needed.")
        return 0
    if not diffs:
        print("Schema matches electoral_db ORM metadata (read-only comparison).")
        return 0
    print(f"Schema differs from ORM metadata: {len(diffs)} difference(s).")
    for diff in diffs:
        parts = [str(value) for value in diff[:4] if isinstance(value, (str, type(None)))]
        print(" - " + " ".join(parts or [str(diff[0])]))
    return 1


if __name__ == "__main__":
    sys.exit(main())
