"""Reconstruct the canonical public schema or validate an adopted schema.

Revision ID: 20261208_02
Revises: 20261208_01

The SQL resource is a schema-only snapshot of the approved local canonical
database. It contains no application rows. The preceding revision remains the
single adoption baseline for databases that already have this schema.
"""

from __future__ import annotations

from pathlib import Path

import sqlparse
from alembic import context, op
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from electoral_db.models import Base, MANAGED_TABLE_NAMES

revision = "20261208_02"
down_revision = "20261208_01"
branch_labels = None
depends_on = None


def _include_name(name: str | None, type_: str, parent_names: dict[str, str]) -> bool:
    if type_ == "schema":
        return name in (None, "public")
    if type_ == "table":
        return name in MANAGED_TABLE_NAMES and parent_names.get("schema_name") in (
            None,
            "public",
        )
    return True


def _include_object(
    obj: object, name: str, type_: str, reflected: bool, compare_to: object
) -> bool:
    if type_ == "table":
        return name in MANAGED_TABLE_NAMES and getattr(obj, "schema", None) in (
            None,
            "public",
        )
    table = getattr(obj, "table", None)
    return table is None or (
        table.name in MANAGED_TABLE_NAMES and table.schema in (None, "public")
    )


def _validate_existing_schema(connection: object) -> None:
    migration_context = MigrationContext.configure(
        connection,
        opts={
            "target_metadata": Base.metadata,
            "include_schemas": True,
            "include_name": _include_name,
            "include_object": _include_object,
            "compare_type": True,
            "compare_server_default": True,
        },
    )
    differences = compare_metadata(migration_context, Base.metadata)
    if differences:
        raise RuntimeError(
            "Refusing adoption: existing managed tables differ from electoral_db metadata. "
            f"Detected {len(differences)} schema difference(s)."
        )


def upgrade() -> None:
    connection = op.get_bind()
    if not context.is_offline_mode():
        inspector = inspect(connection)
        existing_tables = set(inspector.get_table_names(schema="public"))
        managed_tables = existing_tables.intersection(MANAGED_TABLE_NAMES)
        if managed_tables:
            if managed_tables != set(MANAGED_TABLE_NAMES):
                raise RuntimeError(
                    "Refusing partial adoption: public schema contains only some "
                    "electoral_db managed tables."
                )
            _validate_existing_schema(connection)
            return

    # PostGIS is an explicit prerequisite to the geometry DDL below. This is
    # idempotent where the database provider preinstalls the extension.
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public")
    sql_path = Path(__file__).resolve().parents[1] / "bootstrap_public.sql"
    dump = sql_path.read_text(encoding="utf-8")
    for statement in sqlparse.split(dump):
        statement = statement.strip()
        if statement:
            op.execute(statement)


def downgrade() -> None:
    raise RuntimeError(
        "The canonical schema bootstrap is not safely reversible. "
        "Create a reviewed forward migration instead."
    )
