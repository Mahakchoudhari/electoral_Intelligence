"""Alembic environment for the application-owned public schema."""

from __future__ import annotations

import asyncio
import os
from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from electoral_db.connection import DatabaseSettings, sqlalchemy_async_url
from electoral_db.models import Base, MANAGED_TABLE_NAMES

config = context.config
target_metadata = Base.metadata

if config.config_file_name is not None:
    from logging.config import fileConfig

    fileConfig(config.config_file_name)


def database_settings() -> DatabaseSettings:
    settings = DatabaseSettings.from_environment()
    if settings is None:
        raise RuntimeError("DATABASE_URL must be set for Alembic operations")
    return settings


def include_name(name: str | None, type_: str, parent_names: dict[str, str]) -> bool:
    """Limit introspection to the public app tables managed by this package."""
    if type_ == "schema":
        return name in (None, "public")
    if type_ == "table":
        return name in MANAGED_TABLE_NAMES and parent_names.get("schema_name") in (
            None,
            "public",
        )
    return True


def include_object(obj: object, name: str, type_: str, reflected: bool, compare_to: object) -> bool:
    """Defensively exclude external objects even if a caller changes name filters."""
    if type_ == "table":
        return name in MANAGED_TABLE_NAMES and getattr(obj, "schema", None) in (
            None,
            "public",
        )
    table = getattr(obj, "table", None)
    if table is not None:
        return table.name in MANAGED_TABLE_NAMES and table.schema in (None, "public")
    return True


def migration_options() -> dict[str, object]:
    return {
        "target_metadata": target_metadata,
        "include_schemas": True,
        "include_name": include_name,
        "include_object": include_object,
        "version_table": "alembic_version",
        "version_table_schema": "public",
        "compare_type": True,
        "compare_server_default": True,
        "transaction_per_migration": True,
    }


def run_migrations_offline() -> None:
    settings = database_settings()
    context.configure(
        url=sqlalchemy_async_url(settings.database_url).render_as_string(
            hide_password=False
        ),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **migration_options(),
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, **migration_options())
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    settings = database_settings()
    connectable = create_async_engine(
        sqlalchemy_async_url(settings.database_url),
        poolclass=pool.NullPool,
        connect_args={
            "prepared_statement_cache_size": settings.statement_cache_size,
            "timeout": settings.timeout_seconds,
        },
    )
    try:
        async with connectable.connect() as connection:
            if os.environ.get("ELECTORAL_DB_READ_ONLY") == "1":
                await connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
