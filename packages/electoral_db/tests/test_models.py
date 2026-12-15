import unittest

from geoalchemy2 import Geometry

from electoral_db.legacy_models import Base as LegacyBase
from electoral_db.models import (
    APP_PUBLIC_TABLE_NAMES,
    EXCLUDED_PUBLIC_TABLE_NAMES,
    MANAGED_TABLE_NAMES,
    Ac,
    AuthRoles,
    Base,
    BoothResults,
    Call,
    CallCentreUser,
    RootAdminAuditLogs,
    RootAdmins,
    SamparkSutra,
    SamparkSutraAuditLog,
    UserRoleAssignments,
)


class SchemaMetadataTests(unittest.TestCase):
    def test_application_scope_matches_active_legacy_plus_auth_tables(self) -> None:
        self.assertEqual(len(APP_PUBLIC_TABLE_NAMES), 40)
        self.assertEqual(len(MANAGED_TABLE_NAMES), 40)
        self.assertEqual(len(Base.metadata.tables), 40)
        self.assertEqual(len(LegacyBase.metadata.tables), 19)
        self.assertIn("sampark_sutra_audit_log", APP_PUBLIC_TABLE_NAMES)
        for table_name in ("auth_roles", "user_role_assignments", "root_admins", "root_admin_audit_logs"):
            self.assertIn(table_name, APP_PUBLIC_TABLE_NAMES)
            self.assertNotIn(table_name, LegacyBase.metadata.tables)
        for table_name in (
            "village_boundary_versions",
            "booth_result_corrections",
            "data_quality_resolutions",
            "gis_integrity_audits",
            "gis_integrity_issues",
            "gis_integrity_plans",
            "ac_boundary_versions",
            "polling_identity_jobs",
            "polling_identity_proposals",
        ):
            self.assertIn(table_name, APP_PUBLIC_TABLE_NAMES)
            self.assertNotIn(table_name, LegacyBase.metadata.tables)
        self.assertIn("booth_name", Base.metadata.tables["election_booths"].c)
        self.assertEqual(EXCLUDED_PUBLIC_TABLE_NAMES, {"spatial_ref_sys", "alembic_version"})

    def test_catalog_constraint_and_index_counts_match_canonical_registry(self) -> None:
        tables = list(Base.metadata.tables.values())
        self.assertEqual(sum(len(table.columns) for table in tables), 535)
        self.assertEqual(sum(len(table.constraints) for table in tables), 214)
        self.assertEqual(sum(len(table.indexes) for table in tables), 64)
        self.assertEqual(
            sum(1 for table in tables for column in table.columns if isinstance(column.type, Geometry)),
            10,
        )

    def test_spatial_indexes_match_canonical_legacy_schema(self) -> None:
        self.assertFalse(Ac.__table__.c.gis_boundary.type.spatial_index)
        names = {index.name for index in Ac.__table__.indexes}
        self.assertEqual(names, {"idx_ac_boundary", "ac_gis_boundary_gix"})
        self.assertEqual(
            sum(
                1
                for table in Base.metadata.tables.values()
                for index in table.indexes
                if index.dialect_options["postgresql"].get("using") == "gist"
            ),
            8,
        )

    def test_legacy_fields_and_identity_modes_match(self) -> None:
        self.assertIn("EPIC_ID", SamparkSutra.__table__.c)
        self.assertIn("votes_bsp", BoothResults.__table__.c)
        self.assertIn("votes_bjp", BoothResults.__table__.c)
        booths = Base.metadata.tables["election_booths"]
        self.assertEqual(str(booths.c.booth_no.type), "TEXT")
        self.assertTrue(booths.c.ps_id.nullable)
        self.assertFalse(Call.__table__.c.cid.identity.always)
        self.assertTrue(CallCentreUser.__table__.c.pid.identity.always)
        for col in (
            "is_active",
            "is_blocked",
            "blocked_at",
            "blocked_reason",
            "must_change_password",
            "password_changed_at",
            "last_login_at",
            "token_version",
            "created_at",
            "updated_at",
        ):
            self.assertIn(col, CallCentreUser.__table__.c)

    def test_sampark_sutra_audit_log_is_append_only_without_sid_fk(self) -> None:
        table = SamparkSutraAuditLog.__table__
        self.assertEqual(table.name, "sampark_sutra_audit_log")
        self.assertIn("sid", table.c)
        self.assertIn("action", table.c)
        self.assertFalse(any(fk.parent.name == "sid" for fk in table.foreign_keys))
        self.assertEqual(
            {index.name for index in table.indexes},
            {"idx_ss_audit_sid", "idx_ss_audit_action", "idx_ss_audit_created"},
        )

    def test_call_provider_idempotency_partial_unique_index(self) -> None:
        index = next(
            idx for idx in Call.__table__.indexes if idx.name == "call_provider_call_id_key"
        )
        self.assertTrue(index.unique)
        self.assertEqual([column.name for column in index.columns], ["provider", "provider_call_id"])
        self.assertIn("provider_call_id IS NOT NULL", str(index.dialect_options["postgresql"]["where"]))

    def test_caller_operational_and_auth_indexes_are_declared(self) -> None:
        call_index_names = {index.name for index in Call.__table__.indexes}
        self.assertTrue(
            {"idx_call_caller_created_at", "idx_call_sid_created_at", "idx_call_response_status"}
            <= call_index_names
        )
        self.assertIn("idx_user_role_assignments_user_pid", {i.name for i in UserRoleAssignments.__table__.indexes})
        self.assertIn("idx_root_admin_audit_logs_created_at", {i.name for i in RootAdminAuditLogs.__table__.indexes})
        self.assertIn("idx_root_admin_audit_logs_entity", {i.name for i in RootAdminAuditLogs.__table__.indexes})
        self.assertIn("entity_type", RootAdminAuditLogs.__table__.c)
        self.assertIn("entity_id", RootAdminAuditLogs.__table__.c)
        self.assertEqual(AuthRoles.__table__.name, "auth_roles")
        self.assertEqual(RootAdmins.__table__.name, "root_admins")
        self.assertIn("source_filename", Base.metadata.tables["import_batches"].c)
        self.assertIn("committed_at", Base.metadata.tables["import_batches"].c)
        self.assertEqual(Base.metadata.tables["village_boundary_versions"].name, "village_boundary_versions")
        self.assertNotIn("urban_wards", Base.metadata.tables)
        self.assertEqual(Base.metadata.tables["booth_result_corrections"].name, "booth_result_corrections")
        self.assertEqual(Base.metadata.tables["data_quality_resolutions"].name, "data_quality_resolutions")
        villages = Base.metadata.tables["villages"]
        self.assertIn("locality_type", villages.c)
        self.assertFalse(villages.c.locality_type.nullable)
        stations = Base.metadata.tables["polling_stations"]
        self.assertIn("village_id", stations.c)
        self.assertTrue(stations.c.village_id.nullable)
        self.assertIn("idx_stations_village", {index.name for index in stations.indexes})


if __name__ == "__main__":
    unittest.main()
