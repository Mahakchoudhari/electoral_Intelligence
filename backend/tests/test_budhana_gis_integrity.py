"""Budhana ingestion identity contract; no database or production credentials needed."""
import unittest
from unittest.mock import AsyncMock, Mock, patch

from app.root_admin.services.gis import (
    _guard_budhana_identity, GisConflictError, GisValidationError,
    import_geojson,
)

GEOMETRY = {"type": "Polygon", "coordinates": [[[77,29],[77.01,29],[77.01,29.01],[77,29]]]}


class BudhanaIdentityTests(unittest.IsolatedAsyncioTestCase):
    def session(self, duplicate=None):
        result = Mock()
        result.mappings.return_value.first.return_value = duplicate
        return Mock(execute=AsyncMock(return_value=result))

    async def guard(self, session, **kw):
        args = dict(ac_no=11, name="Reviewed village", geometry=GEOMETRY,
                    source_properties={}, village_id=None)
        args.update(kw)
        await _guard_budhana_identity(session, **args)

    async def test_generated_identity_rejected_before_sql_or_sequence_allocation(self):
        session = self.session()
        for name in ("Locality 588432", "Imported boundary 1", "locality 99"):
            with self.assertRaises(GisValidationError):
                await self.guard(session, name=name)
        session.execute.assert_not_called()

    async def test_default_ac_cannot_override_source_ac(self):
        session = self.session()
        with self.assertRaises(GisValidationError):
            await self.guard(session, source_properties={"ac_nos": [12]})
        session.execute.assert_not_called()

    async def test_renaming_copy_does_not_bypass_exact_geometry_check(self):
        with self.assertRaises(GisConflictError):
            await self.guard(self.session({"objectid": 25476, "ac_no": 12}), name="Baghra renamed")

    async def test_same_ac_copy_requires_reusing_existing_boundary(self):
        with self.assertRaises(GisConflictError):
            await self.guard(self.session({"objectid": 25486, "ac_no": 11}),
                village_id=41498, source_properties={"shared_boundary_review": {"verified": True, "evidence": "review"}})

    async def test_cross_ac_sharing_requires_village_identity_and_evidence(self):
        duplicate = {"objectid": 25476, "ac_no": 12}
        with self.assertRaises(GisConflictError):
            await self.guard(self.session(duplicate), source_properties={"shared_boundary_review": {"verified": True, "evidence": "review"}})
        await self.guard(self.session(duplicate), village_id=41498,
            source_properties={"ac_nos": [12], "shared_boundary_review": {"verified": True, "evidence": "reviewed shared village record"}})

    async def test_other_ac_mutations_keep_existing_contract(self):
        session = self.session()
        await self.guard(session, ac_no=12, name="Locality 123")
        session.execute.assert_not_called()

    async def test_import_rolls_back_earlier_staged_features_if_later_identity_fails(self):
        session = Mock(commit=AsyncMock(), rollback=AsyncMock())
        payload = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"name": name, "ac_no": 11}, "geometry": GEOMETRY}
            for name in ("Source village", "Locality 999")
        ]}
        with patch("app.root_admin.services.gis.create_boundary", AsyncMock(side_effect=[
            {"boundary": {"objectid": 1, "version_no": 1}}, GisValidationError("placeholder")
        ])) as create:
            with self.assertRaises(GisValidationError):
                await import_geojson(session, acting_root_admin={}, geojson=payload, reason="identity test")
            self.assertTrue(all(call.kwargs["_commit"] is False for call in create.call_args_list))
        session.commit.assert_not_called()
        session.rollback.assert_awaited_once()
