"""Read-only PostGIS schema and spatial index validator."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import Column, Integer, MetaData, Table, insert, pool, select, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from geoalchemy2 import Geometry
from geoalchemy2.elements import WKBElement, WKTElement

ALLOWED_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
REQUIRED_PORT = 55432
APPROVED_DATABASES = frozenset({
    "electoral_intelligence",
    "electoral_intelligence_live_copy_20261208",
    "ei_phase5_schemaonly_20261208",
})
CI_DATABASE = "electoral_intelligence_ci"
REQUIRED_SRID = 4326
REQUIRED_DIMENSIONS = 2


@dataclass(frozen=True, slots=True)
class GeometryColumnSpec:
    """Expected PostGIS geometry column specification from SQLAlchemy metadata."""

    table: str
    column: str
    geometry_type: str
    srid: int
    dimensions: int
    nullable: bool
    indexes: list[str]


def validate_database_url(database_url: str | None, *, ci_target: bool = False) -> str:
    """Validate that DATABASE_URL points to an explicitly approved local database.

    Fails closed unless the URL parses to a loopback host (localhost, 127.0.0.1,
    ::1), port 55432, and an explicitly approved local database. Never includes
    the URL or credentials in raised error messages.
    """
    if not database_url or not isinstance(database_url, str):
        raise ValueError("DATABASE_URL is missing or empty.")

    try:
        parsed = urlparse(database_url)
    except Exception as exc:
        raise ValueError("DATABASE_URL could not be parsed.") from exc

    if parsed.scheme.split("+", 1)[0] not in {"postgres", "postgresql"}:
        raise ValueError("DATABASE_URL must use a PostgreSQL scheme.")

    host = parsed.hostname
    if not host or host.lower() not in ALLOWED_HOSTS:
        raise ValueError("DATABASE_URL host must be a loopback address.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("DATABASE_URL port is invalid.") from exc

    if port != REQUIRED_PORT:
        raise ValueError(f"DATABASE_URL port must be {REQUIRED_PORT}.")

    db_name = parsed.path.lstrip("/")
    if ci_target:
        if db_name != CI_DATABASE:
            raise ValueError("CI validation requires the disposable CI database name.")
    elif db_name not in APPROVED_DATABASES:
        raise ValueError("DATABASE_URL database is not an approved local audit target.")

    return database_url


def extract_geometry_specs(metadata: MetaData) -> list[GeometryColumnSpec]:
    """Extract Geometry column specs and associated index names from MetaData."""
    specs: list[GeometryColumnSpec] = []

    for table_name, table in sorted(metadata.tables.items()):
        for column in table.columns:
            col_type = column.type
            type_cls_name = type(col_type).__name__.upper()
            if "GEOMETRY" not in type_cls_name and not hasattr(col_type, "geometry_type"):
                continue

            geom_type = str(getattr(col_type, "geometry_type", "GEOMETRY")).upper()
            srid = int(getattr(col_type, "srid", REQUIRED_SRID))
            dimension = int(getattr(col_type, "dimension", REQUIRED_DIMENSIONS))

            specs.append(
                GeometryColumnSpec(
                    table=table_name,
                    column=column.name,
                    geometry_type=geom_type,
                    srid=srid,
                    dimensions=dimension,
                    nullable=bool(column.nullable),
                    indexes=sorted(
                        idx.name
                        for idx in table.indexes
                        if idx.name is not None
                        and idx.dialect_options["postgresql"].get("using") == "gist"
                        and any(getattr(expr, "name", None) == column.name for expr in idx.expressions)
                    ),
                )
            )

    return specs


def _get_runtime_metadata_and_url(*, ci_target: bool = False) -> tuple[MetaData, URL]:
    """Import electoral_db runtime modules and resolve DATABASE_URL."""
    from electoral_db import connection as db_connection  # type: ignore[import-not-found]
    from electoral_db.models import Base  # type: ignore[import-not-found]

    raw_url = os.environ.get("DATABASE_URL")
    validated_url = validate_database_url(raw_url, ci_target=ci_target)
    return Base.metadata, db_connection.sqlalchemy_async_url(validated_url)


async def inspect_postgis(
    engine: AsyncEngine, specs: list[GeometryColumnSpec], metadata: MetaData
) -> dict[str, Any]:
    """Run read-only PostGIS metadata, GiST index, and synthetic smoke checks."""
    column_results: list[dict[str, Any]] = []
    index_results: list[dict[str, Any]] = []
    data_results: list[dict[str, Any]] = []
    all_passed = True

    async with engine.connect() as conn:
        async with conn.begin():
            await conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            geom_rows = (await conn.execute(text("""
                SELECT f_table_name, f_geometry_column, coord_dimension, srid, type
                FROM public.geometry_columns WHERE f_table_schema = 'public'
            """))).mappings().all()
            geom_map = {
                (str(row["f_table_name"]), str(row["f_geometry_column"])): dict(row)
                for row in geom_rows
            }
            idx_rows = (await conn.execute(text("""
                SELECT tablename, indexname, indexdef
                FROM pg_indexes WHERE schemaname = 'public'
            """))).mappings().all()
            gist_indexes = {
                (str(row["tablename"]), str(row["indexname"]))
                for row in idx_rows if "using gist" in str(row["indexdef"]).lower()
            }
            null_rows = (await conn.execute(text("""
                SELECT table_name, column_name, is_nullable
                FROM information_schema.columns WHERE table_schema = 'public'
            """))).mappings().all()
            nullable_map = {
                (str(row["table_name"]), str(row["column_name"])): row["is_nullable"] == "YES"
                for row in null_rows
            }
            postgis_version = await conn.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname = 'postgis'")
            )
            postgres_version = await conn.scalar(text("SHOW server_version"))
            if not postgis_version:
                all_passed = False

            for spec in specs:
                key = (spec.table, spec.column)
                actual = geom_map.get(key)
                if actual is None:
                    all_passed = False
                    column_results.append({
                        "table": spec.table, "column": spec.column,
                        "passed": False, "reason": "missing_in_geometry_columns",
                    })
                    # Continue with other mapped columns; a stale/disposable clone can
                    # lack a table or spatial column and should be reported, not crash.
                    for index_name in spec.indexes:
                        index_ok = (spec.table, index_name) in gist_indexes
                        all_passed = all_passed and index_ok
                        index_results.append({"table": spec.table, "index": index_name, "passed": index_ok})
                    continue
                else:
                    actual_type = str(actual["type"]).upper()
                    actual_srid = int(actual["srid"])
                    actual_dims = int(actual["coord_dimension"])
                    actual_nullable = nullable_map.get(key)
                    col_ok = (
                        actual_type == spec.geometry_type.upper()
                        and actual_srid == REQUIRED_SRID
                        and actual_dims == REQUIRED_DIMENSIONS
                        and actual_nullable == spec.nullable
                    )
                    all_passed = all_passed and col_ok
                    column_results.append({
                        "table": spec.table, "column": spec.column, "passed": col_ok,
                        "expected": {"geometry_type": spec.geometry_type, "srid": REQUIRED_SRID,
                                     "dimensions": REQUIRED_DIMENSIONS, "nullable": spec.nullable},
                        "actual": {"geometry_type": actual_type, "srid": actual_srid,
                                   "dimensions": actual_dims, "nullable": actual_nullable},
                    })
                for index_name in spec.indexes:
                    index_ok = (spec.table, index_name) in gist_indexes
                    all_passed = all_passed and index_ok
                    index_results.append({"table": spec.table, "index": index_name, "passed": index_ok})

                # Inspect aggregate geometry health and serialize one existing geometry
                # without returning coordinates, identifiers, or feature properties.
                quote = conn.dialect.identifier_preparer.quote
                table_sql = quote(spec.table)
                column_sql = quote(spec.column)
                aggregate = (await conn.execute(text(f"""
                    SELECT count(*) AS row_count,
                           count({column_sql}) AS non_null_count,
                           count(*) FILTER (WHERE {column_sql} IS NOT NULL AND NOT ST_IsValid({column_sql})) AS invalid_count,
                           count(*) FILTER (WHERE {column_sql} IS NOT NULL AND ST_IsEmpty({column_sql})) AS empty_count,
                           count(*) FILTER (WHERE {column_sql} IS NOT NULL AND NOT ST_IsEmpty({column_sql})
                               AND ST_Intersects({column_sql}, {column_sql})) AS self_intersection_count
                    FROM {table_sql}
                """))).mappings().one()
                sample = (await conn.execute(text(f"""
                    SELECT GeometryType({column_sql}) AS geometry_type,
                           ST_SRID({column_sql}) AS srid,
                           ST_NDims({column_sql}) AS dimensions,
                           ST_AsGeoJSON(ST_Force2D({column_sql})) AS geojson
                    FROM {table_sql}
                    WHERE {column_sql} IS NOT NULL
                    LIMIT 1
                """))).mappings().first()
                mapped_column = metadata.tables[spec.table].columns[spec.column]
                mapped_value = (await conn.execute(
                    select(mapped_column).where(mapped_column.is_not(None)).limit(1)
                )).scalar_one_or_none()
                mapped_read_ok = mapped_value is None or (
                    isinstance(mapped_value, WKBElement)
                    and int(mapped_value.srid) == REQUIRED_SRID
                )
                expected_json_type = {"POINT": "Point", "MULTIPOLYGON": "MultiPolygon"}.get(spec.geometry_type.upper())
                serialized_type = json.loads(str(sample["geojson"])).get("type") if sample else None
                read_ok = sample is None or (
                    str(sample["geometry_type"]).upper() == spec.geometry_type.upper()
                    and int(sample["srid"]) == REQUIRED_SRID
                    and int(sample["dimensions"]) == REQUIRED_DIMENSIONS
                    and serialized_type == expected_json_type
                )
                count_ok = (
                    int(aggregate["self_intersection_count"])
                    == int(aggregate["non_null_count"]) - int(aggregate["empty_count"])
                )
                all_passed = all_passed and read_ok and count_ok and mapped_read_ok
                data_results.append({
                    "table": spec.table, "column": spec.column,
                    "row_count": int(aggregate["row_count"]),
                    "non_null_count": int(aggregate["non_null_count"]),
                    "invalid_count": int(aggregate["invalid_count"]),
                    "empty_count": int(aggregate["empty_count"]),
                    "self_intersection_count": int(aggregate["self_intersection_count"]),
                    "sample_read_passed": read_ok,
                    "geoalchemy_mapped_read_passed": mapped_read_ok,
                    "sample_geojson_type": serialized_type,
                })

            smoke = await conn.scalar(text(
                "SELECT ST_AsGeoJSON(ST_SetSRID(ST_MakePoint(0, 0), 4326))"
            ))
            smoke_geojson = json.loads(str(smoke))
            smoke_ok = smoke_geojson.get("type") == "Point" and smoke_geojson.get("coordinates") == [0, 0]
            all_passed = all_passed and smoke_ok

    expected_keys = {(spec.table, spec.column) for spec in specs}
    unmapped_columns = sorted(set(geom_map) - expected_keys)
    all_passed = all_passed and not unmapped_columns

    return {
        "status": "pass" if all_passed else "fail",
        "columns_checked": len(specs),
        "postgis_extension_version": str(postgis_version) if postgis_version else None,
        "postgres_version": str(postgres_version) if postgres_version else None,
        "columns": column_results,
        "unmapped_geometry_columns": [list(key) for key in unmapped_columns],
        "indexes": index_results,
        "data_checks": data_results,
        "smoke_check": {"passed": smoke_ok, "geojson_type": smoke_geojson.get("type")},
        "specs": [asdict(spec) for spec in specs],
    }


async def rollback_geometry_write_probe(engine: AsyncEngine) -> dict[str, Any]:
    """Exercise GeoAlchemy2 bind/result handling in a temporary, rolled-back table."""
    metadata = MetaData()
    probe = Table(
        "ei_phase5_geometry_probe", metadata,
        Column("id", Integer, primary_key=True),
        Column("point_geom", Geometry(geometry_type="POINT", srid=4326, spatial_index=False), nullable=False),
        Column("multipolygon_geom", Geometry(geometry_type="MULTIPOLYGON", srid=4326, spatial_index=False), nullable=False),
        prefixes=["TEMPORARY"],
    )
    rolled_back = False
    async with engine.connect() as conn:
        transaction = await conn.begin()
        try:
            await conn.execute(text("SET TRANSACTION READ WRITE"))
            await conn.run_sync(lambda sync_conn: probe.create(sync_conn))
            await conn.execute(insert(probe).values(
                id=1,
                point_geom=WKTElement("POINT(0 0)", srid=4326),
                multipolygon_geom=WKTElement(
                    "MULTIPOLYGON(((0 0,1 0,1 1,0 1,0 0)))", srid=4326
                ),
            ))
            row = (await conn.execute(select(probe.c.point_geom, probe.c.multipolygon_geom))).one()
            if row.point_geom.srid != 4326 or row.multipolygon_geom.srid != 4326:
                raise ValueError("GeoAlchemy2 result SRID did not round-trip")
            serialized = (await conn.execute(text("""
                SELECT ST_AsGeoJSON(point_geom)::jsonb->>'type' AS point_type,
                       ST_AsGeoJSON(multipolygon_geom)::jsonb->>'type' AS multipolygon_type,
                       ST_Intersects(point_geom, point_geom) AS point_intersects,
                       ST_Intersects(multipolygon_geom, multipolygon_geom) AS multipolygon_intersects
                FROM ei_phase5_geometry_probe WHERE id = 1
            """))).mappings().one()
            if serialized["point_type"] != "Point" or serialized["multipolygon_type"] != "MultiPolygon":
                raise ValueError("GeoJSON geometry type did not round-trip")
            if not serialized["point_intersects"] or not serialized["multipolygon_intersects"]:
                raise ValueError("Representative spatial predicate returned false")
            await transaction.rollback()
            rolled_back = True
        except BaseException:
            if transaction.is_active:
                await transaction.rollback()
            raise
        async with conn.begin():
            temp_table_exists = await conn.scalar(text(
                "SELECT to_regclass('pg_temp.ei_phase5_geometry_probe') IS NOT NULL"
            ))
    return {
        "passed": rolled_back and not temp_table_exists,
        "point_srid": 4326,
        "multipolygon_srid": 4326,
        "geojson_types": ["Point", "MultiPolygon"],
        "spatial_predicates_passed": True,
        "rolled_back": rolled_back,
        "temporary_table_absent_after_rollback": not temp_table_exists,
    }


async def run_validation(*, ci_target: bool = False) -> dict[str, Any]:
    """Load runtime metadata, validate local DATABASE_URL, and inspect PostGIS."""
    metadata, database_url = _get_runtime_metadata_and_url(ci_target=ci_target)
    specs = extract_geometry_specs(metadata)
    engine = create_async_engine(
        database_url,
        echo=False,
        poolclass=pool.NullPool,
        connect_args={"prepared_statement_cache_size": 0},
    )
    try:
        result = await inspect_postgis(engine, specs, metadata)
        result["rollback_write_probe"] = await rollback_geometry_write_probe(engine)
        if not result["rollback_write_probe"]["passed"]:
            result["status"] = "fail"
        return result
    finally:
        await engine.dispose()


def main() -> int:
    """CLI entrypoint emitting compact JSON validation output."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ci-target",
        action="store_true",
        help=f"allow only loopback:55432/{CI_DATABASE}, the disposable CI database",
    )
    args = parser.parse_args()
    try:
        result = asyncio.run(run_validation(ci_target=args.ci_target))
    except Exception as exc:
        print(json.dumps({"status": "fail", "error_type": type(exc).__name__}, separators=(",", ":")))
        return 1

    print(json.dumps(result, separators=(",", ":")))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
