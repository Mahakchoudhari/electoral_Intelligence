import unittest

from geoalchemy2 import Geometry

from electoral_db.models import (
    APP_PUBLIC_TABLE_NAMES,
    Base,
    EXCLUDED_PUBLIC_TABLE_NAMES,
    MANAGED_TABLE_NAMES,
    Ac,
    BoothResults,
    Call,
    CallCentreUser,
    SamparkSutra,
)


class SchemaMetadataTests(unittest.TestCase):
    def test_application_scope_excludes_external_legacy_ledger(self) -> None:
        self.assertEqual(len(APP_PUBLIC_TABLE_NAMES), 25)
        self.assertEqual(len(MANAGED_TABLE_NAMES), 24)
        self.assertEqual(len(Base.metadata.tables), 24)
        self.assertEqual(EXCLUDED_PUBLIC_TABLE_NAMES, {"locality_schema_migrations"})
        self.assertNotIn("public.locality_schema_migrations", Base.metadata.tables)

    def test_catalog_constraint_and_index_counts_are_preserved(self) -> None:
        tables = list(Base.metadata.tables.values())
        self.assertEqual(sum(len(table.columns) for table in tables), 225)
        self.assertEqual(sum(len(table.constraints) for table in tables), 98)
        # Indexes attached directly to tables; PK/unique constraints own their indexes.
        self.assertEqual(sum(len(table.indexes) for table in tables), 35)
        self.assertEqual(
            sum(1 for table in tables for column in table.columns if isinstance(column.type, Geometry)),
            10,
        )

    def test_spatial_indexes_are_explicit_and_duplicate_ac_indexes_are_kept(self) -> None:
        self.assertFalse(Ac.__table__.c.gis_boundary.type.spatial_index)
        names = {index.name for index in Ac.__table__.indexes}
        self.assertEqual(names, {"ac_gis_boundary_gix", "idx_ac_boundary"})
        self.assertEqual(
            sum(1 for table in Base.metadata.tables.values() for index in table.indexes
                if index.dialect_options["postgresql"].get("using") == "gist"),
            9,
        )

    def test_legacy_names_defaults_and_identity_modes_are_retained(self) -> None:
        self.assertIn("EPIC_ID", SamparkSutra.__table__.c)
        self.assertEqual(str(BoothResults.__table__.c.votes_bsp.server_default.arg), "0")
        self.assertFalse(Call.__table__.c.cid.identity.always)
        self.assertTrue(CallCentreUser.__table__.c.pid.identity.always)


if __name__ == "__main__":
    unittest.main()
