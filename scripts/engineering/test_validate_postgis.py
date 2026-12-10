"""Unit tests for validate_postgis.py without database or network access."""

from __future__ import annotations

import unittest

from sqlalchemy import Column, Index, Integer, MetaData, String, Table
from sqlalchemy.types import UserDefinedType

from validate_postgis import (
    GeometryColumnSpec,
    extract_geometry_specs,
    validate_database_url,
)


class FakeGeometry(UserDefinedType):
    """Minimal Geometry type stand-in for offline metadata extraction tests."""

    def __init__(
        self,
        geometry_type: str = "GEOMETRY",
        srid: int = 4326,
        dimension: int = 2,
    ) -> None:
        self.geometry_type = geometry_type
        self.srid = srid
        self.dimension = dimension

    def get_col_spec(self, **kw: object) -> str:
        return f"geometry({self.geometry_type},{self.srid})"


class TestValidateDatabaseUrl(unittest.TestCase):
    """Tests for the fail-closed local DATABASE_URL guard."""

    def test_accepts_loopback_hosts(self) -> None:
        for host in ("localhost", "127.0.0.1", "[::1]"):
            url = f"postgresql+asyncpg://user:secret@{host}:55432/electoral_intelligence"
            self.assertEqual(validate_database_url(url), url)

    def test_accepts_explicit_local_disposable_copy(self) -> None:
        url = "postgresql+asyncpg://user:secret@127.0.0.1:55432/electoral_intelligence_live_copy_20261208"
        self.assertEqual(validate_database_url(url), url)

    def test_ci_target_requires_explicit_flag_and_exact_database(self) -> None:
        url = "postgresql+asyncpg://user:secret@127.0.0.1:55432/electoral_intelligence_ci"
        with self.assertRaises(ValueError):
            validate_database_url(url)
        self.assertEqual(validate_database_url(url, ci_target=True), url)

    def test_ci_target_rejects_other_databases(self) -> None:
        url = "postgresql+asyncpg://user:secret@127.0.0.1:55432/electoral_intelligence"
        with self.assertRaises(ValueError):
            validate_database_url(url, ci_target=True)

    def test_accepts_phase5_schema_only_database(self) -> None:
        url = "postgresql+asyncpg://user:secret@127.0.0.1:55432/ei_phase5_schemaonly_20261208"
        self.assertEqual(validate_database_url(url), url)

    def test_rejects_missing_or_empty_url(self) -> None:
        for bad in (None, ""):
            with self.assertRaises(ValueError):
                validate_database_url(bad)

    def test_rejects_non_loopback_host_without_leaking_credentials(self) -> None:
        secret_url = "postgresql+asyncpg://admin:supersecret@10.0.0.5:55432/electoral_intelligence"
        with self.assertRaises(ValueError) as ctx:
            validate_database_url(secret_url)
        self.assertNotIn("supersecret", str(ctx.exception))
        self.assertNotIn("10.0.0.5", str(ctx.exception))

    def test_rejects_wrong_port(self) -> None:
        url = "postgresql+asyncpg://user:pass@localhost:5432/electoral_intelligence"
        with self.assertRaises(ValueError):
            validate_database_url(url)

    def test_rejects_wrong_database(self) -> None:
        url = "postgresql+asyncpg://user:pass@127.0.0.1:55432/other_db"
        with self.assertRaises(ValueError):
            validate_database_url(url)

    def test_rejects_non_postgresql_scheme(self) -> None:
        with self.assertRaises(ValueError):
            validate_database_url("http://localhost:55432/electoral_intelligence")


class TestExtractGeometrySpecs(unittest.TestCase):
    """Tests for offline SQLAlchemy MetaData geometry extraction."""

    def test_extracts_geometry_columns_and_indexes(self) -> None:
        metadata = MetaData()
        ac_table = Table(
            "ac",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("name", String),
            Column("gis_boundary", FakeGeometry("MULTIPOLYGON", 4326, 2), nullable=True),
            Column("location", FakeGeometry("POINT", 4326, 2), nullable=True),
            Index("idx_ac_name", "name"),
            Index("idx_ac_boundary", "gis_boundary", postgresql_using="gist"),
            Index("ac_gis_boundary_gix", "gis_boundary", postgresql_using="gist"),
        )
        Table(
            "polling_stations",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("location", FakeGeometry("POINT", 4326, 2), nullable=True),
        )
        _ = ac_table

        specs = extract_geometry_specs(metadata)
        self.assertEqual(len(specs), 3)
        self.assertEqual(
            specs[0],
            GeometryColumnSpec(
                table="ac",
                column="gis_boundary",
                geometry_type="MULTIPOLYGON",
                srid=4326,
                dimensions=2,
                nullable=True,
                indexes=["ac_gis_boundary_gix", "idx_ac_boundary"],
            ),
        )
        self.assertEqual(specs[1].table, "ac")
        self.assertEqual(specs[1].column, "location")
        self.assertEqual(specs[1].geometry_type, "POINT")
        self.assertEqual(specs[2].table, "polling_stations")
        self.assertEqual(specs[2].indexes, [])


if __name__ == "__main__":
    unittest.main()
