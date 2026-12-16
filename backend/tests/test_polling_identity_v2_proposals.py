"""Focused offline tests for Polling Identity V2 proposal persistence & integrity."""
from __future__ import annotations

import sys
import unittest
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
DB_SRC = ROOT / "packages" / "electoral_db" / "src"
for p in (BACKEND, DB_SRC):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app.root_admin.services.polling_identity import (  # noqa: E402
    ai_proposals,
    corrections,
    village_resolve,
)
from app.root_admin.services.polling_identity.ai_contract import (  # noqa: E402
    V2BoothResult,
    V2IdentityResult,
)


class _FakeRowMapping(Mapping):
    def __init__(self, data: dict):
        self._data = data

    def __getitem__(self, key):
        return self._data[key]

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)


def _station(ps_id: int, name: str, village_id: int | None, village_name: str | None, *, ac_no: int = 11):
    return {
        "ps_id": ps_id,
        "ac_no": ac_no,
        "name": name,
        "village_id": village_id,
        "village_name": village_name,
        "village_ac_no": ac_no if village_id is not None else None,
        "has_location": False,
    }


def _booth(
    ps_id: int,
    booth_id: int,
    booth_no: str,
    village_id: int | None,
    *,
    booth_name: str | None = None,
    ac_no: int = 11,
    election_id: int = 1,
):
    return {
        "ps_id": ps_id,
        "ac_no": ac_no,
        "booth_id": booth_id,
        "election_id": election_id,
        "booth_no": booth_no,
        "booth_name": booth_name,
        "village_id": village_id,
    }


class VillageResolveV2Tests(unittest.IsolatedAsyncioTestCase):
    async def test_ac_scoped_catalog_ignores_other_ac_and_flags_ambiguous_ties(self):
        catalog = [
            _FakeRowMapping({"village_id": 101, "ac_no": 11, "name": "RAMPUR"}),
            _FakeRowMapping({"village_id": 102, "ac_no": 11, "name": "RAMPUR."}),
            _FakeRowMapping({"village_id": 999, "ac_no": 99, "name": "SAIDPURA"}),
        ]
        # Cross-AC village_id=999 must not validate for AC 11
        self.assertIsNone(
            village_resolve.validate_village_id_in_catalog(999, ac_no=11, catalog=catalog)
        )
        self.assertIsNotNone(
            village_resolve.validate_village_id_in_catalog(101, ac_no=11, catalog=catalog)
        )

        # Tied exact/transliterated candidates must set conflict=True for investigation
        with (
            patch.object(village_resolve, "_spatial_village_candidates", new=AsyncMock(return_value=[])),
            patch.object(village_resolve, "_booth_consensus", new=AsyncMock(return_value=(None, []))),
        ):
            res = await village_resolve.resolve_locality(
                AsyncMock(),
                ac_no=11,
                locality_token="Rampur",
                ps_id=10,
                village_catalog=catalog,
            )
        self.assertTrue(res.conflict)
        self.assertEqual(res.conflict_detail["reason"], "ambiguous_village_candidates")

    async def test_unverified_linked_name_not_promoted_when_token_missing(self):
        catalog = [{"village_id": 101, "ac_no": 11, "name": "TIDAULI"}]
        with (
            patch.object(village_resolve, "_spatial_village_candidates", new=AsyncMock(return_value=[])),
            patch.object(village_resolve, "_booth_consensus", new=AsyncMock(return_value=(None, []))),
        ):
            res = await village_resolve.resolve_locality(
                AsyncMock(),
                ac_no=11,
                locality_token=None,
                ps_id=10,
                linked_village_id=101,
                linked_village_name="TIDAULI",
                village_catalog=catalog,
            )
        self.assertIsNone(res.best)
        self.assertFalse(res.conflict)


class AiProposalsV2Tests(unittest.IsolatedAsyncioTestCase):
    async def test_v2_multi_booth_station_and_village_link_and_locality_type(self):
        finding = {
            "ps_id": 10,
            "ac_no": 11,
            "original_name": "PRATHMIK VIDHALAYA TIDAULI",
            "existing_village_id": None,
            "existing_village_name": None,
            "booths": [
                {"booth_id": 1001, "booth_no": "1", "original_name": None, "village_id": None},
                {"booth_id": 1002, "booth_no": "2", "original_name": None, "village_id": None},
            ],
        }
        v2_out = V2IdentityResult(
            ps_id=10,
            station_name="Prathmik Vidyalaya Tidauli",
            locality_name="Tidauli",
            locality_type="village",
            matched_village_id=101,
            confidence=0.92,
            booths=[
                V2BoothResult(booth_id=1001, booth_name="ROOM NO 1"),
                V2BoothResult(booth_id=1002, booth_name="ROOM NO 2"),
            ],
        )
        live_station = [_FakeRowMapping({"ps_id": 10, "ac_no": 11, "name": "PRATHMIK VIDHALAYA TIDAULI", "village_id": None})]
        live_booths = [
            _FakeRowMapping(_booth(10, 1001, "1", None)),
            _FakeRowMapping(_booth(10, 1002, "2", None)),
        ]
        catalog = [_FakeRowMapping({"village_id": 101, "ac_no": 11, "name": "TIDAULI", "locality_type": "unknown"})]
        stations_in_ac = [_station(10, "PRATHMIK VIDHALAYA TIDAULI", None, None)]
        captured = []

        async def fake_insert(session, **kwargs):
            captured.append(kwargs)
            return {"proposal_id": str(uuid4()), **kwargs}

        with (
            patch.object(ai_proposals, "rows", new=AsyncMock(side_effect=[live_station, live_booths])),
            patch(
                "app.root_admin.services.polling_identity.duplicate_validation.rows",
                new=AsyncMock(side_effect=[stations_in_ac, live_booths]),
            ),
            patch.object(ai_proposals, "insert_draft_proposal", side_effect=fake_insert),
        ):
            props = await ai_proposals.draft_ai_proposals(
                AsyncMock(),
                job_id=uuid4(),
                finding=finding,
                output=v2_out,
                created_by=1,
                provider="openai",
                model="gpt-6-luna",
                village_catalog=catalog,
            )

        self.assertEqual(len(props), 5)
        kinds = [c["kind"] for c in captured]
        self.assertEqual(
            kinds,
            [
                "link_station_locality",
                "set_locality_type",
                "normalize_station_name",
                "set_booth_name",
                "set_booth_name",
            ],
        )
        # Validate booth_id & booth_no preservation on each booth proposal
        booth_props = [c for c in captured if c["kind"] == "set_booth_name"]
        self.assertEqual([(p["booth_id"], p["preview"]["booth_no"], p["preview"]["after_booth_name"]) for p in booth_props], [
            (1001, "1", "ROOM NO 1"),
            (1002, "2", "ROOM NO 2"),
        ])
        self.assertFalse(any(c["evidence"]["needs_review"] for c in captured))

    async def test_v2_rejects_invalid_matched_village_id_outside_catalog(self):
        finding = {
            "ps_id": 10,
            "ac_no": 11,
            "station_name": "PRIMARY SCHOOL",
            "village_id": None,
            "village_name": None,
            "booths": [],
        }
        v2_out = V2IdentityResult(
            ps_id=10,
            station_name="PRIMARY SCHOOL",
            locality_name="Phantom Village",
            locality_type="village",
            matched_village_id=9999,
            confidence=0.95,
            booths=[],
        )
        live_station = [{"ps_id": 10, "ac_no": 11, "name": "PRIMARY SCHOOL", "village_id": None}]
        catalog = [{"village_id": 101, "ac_no": 11, "name": "TIDAULI"}]
        captured = []

        async def fake_insert(session, **kwargs):
            captured.append(kwargs)
            return {"proposal_id": str(uuid4()), **kwargs}

        with (
            patch.object(ai_proposals, "rows", new=AsyncMock(return_value=live_station)),
            patch.object(ai_proposals, "insert_draft_proposal", side_effect=fake_insert),
        ):
            props = await ai_proposals.draft_ai_proposals(
                AsyncMock(),
                job_id=uuid4(),
                finding=finding,
                output=v2_out,
                created_by=1,
                provider="openai",
                model="gpt-6-luna",
                village_catalog=catalog,
            )

        self.assertEqual(len(props), 1)
        self.assertEqual(captured[0]["kind"], "investigate_village_conflict")
        self.assertIsNone(captured[0]["village_id"])
        self.assertEqual(captured[0]["preview"]["invalid_matched_village_id"], 9999)
        self.assertTrue(captured[0]["evidence"]["needs_review"])

    async def test_v2_flags_same_village_multiple_stations_without_merging(self):
        finding = {
            "ps_id": 10,
            "ac_no": 11,
            "station_name": "PRIMARY SCHOOL TIDAULI KAMRA 1",
            "village_id": 101,
            "village_name": "TIDAULI",
            "booths": [{"booth_id": 1001, "booth_no": "1", "booth_name": None, "village_id": 101}],
        }
        v2_out = V2IdentityResult(
            ps_id=10,
            station_name="PRIMARY SCHOOL",
            locality_name="TIDAULI",
            locality_type="village",
            matched_village_id=101,
            confidence=0.93,
            booths=[V2BoothResult(booth_id=1001, booth_name="1")],  # copied booth_no!
        )
        live_station = [{"ps_id": 10, "ac_no": 11, "name": "PRIMARY SCHOOL TIDAULI KAMRA 1", "village_id": 101}]
        live_booths = [_booth(10, 1001, "1", 101)]
        stations_in_ac = [
            _station(10, "PRIMARY SCHOOL TIDAULI KAMRA 1", 101, "TIDAULI"),
            _station(12, "PRIMARY SCHOOL", 101, "TIDAULI"),
        ]
        all_booths = [_booth(10, 1001, "1", 101), _booth(12, 1201, "2", 101)]
        catalog = [{"village_id": 101, "ac_no": 11, "name": "TIDAULI", "locality_type": "village"}]
        captured = []

        async def fake_insert(session, **kwargs):
            captured.append(kwargs)
            return {"proposal_id": str(uuid4()), **kwargs}

        with (
            patch.object(ai_proposals, "rows", new=AsyncMock(side_effect=[live_station, live_booths])),
            patch(
                "app.root_admin.services.polling_identity.duplicate_validation.rows",
                new=AsyncMock(side_effect=[stations_in_ac, all_booths]),
            ),
            patch.object(ai_proposals, "insert_draft_proposal", side_effect=fake_insert),
        ):
            await ai_proposals.draft_ai_proposals(
                AsyncMock(),
                job_id=uuid4(),
                finding=finding,
                output=v2_out,
                created_by=1,
                provider="openai",
                model="gpt-6-luna",
                village_catalog=catalog,
            )

        kinds = [c["kind"] for c in captured]
        self.assertNotIn("merge_duplicate_station", kinds)
        rename = next(c for c in captured if c["kind"] == "normalize_station_name")
        self.assertEqual(rename["preview"]["duplicate_status"], "same_village_potential_duplicate")
        self.assertEqual(rename["preview"]["collision_ps_id"], 12)
        self.assertTrue(rename["preview"]["requires_investigation"])
        self.assertTrue(rename["evidence"]["needs_review"])
        self.assertEqual(rename["confidence"], 0.55)
        booth_prop = next(c for c in captured if c["kind"] == "set_booth_name")
        self.assertTrue(booth_prop["evidence"]["needs_review"])  # copied ECI booth_no flagged

    async def test_v2_flags_booth_correlation_mismatch(self):
        finding = {
            "ps_id": 10,
            "ac_no": 11,
            "station_name": "PRIMARY SCHOOL",
            "village_id": 101,
            "village_name": "TIDAULI",
            "booths": [{"booth_id": 1001, "booth_no": "1", "booth_name": None, "village_id": 101}],
        }
        v2_out = V2IdentityResult(
            ps_id=10,
            station_name="PRIMARY SCHOOL",
            locality_name="TIDAULI",
            locality_type="village",
            matched_village_id=101,
            confidence=0.9,
            booths=[V2BoothResult(booth_id=8888, booth_name="ROOM 1")],
        )
        live_station = [{"ps_id": 10, "ac_no": 11, "name": "PRIMARY SCHOOL", "village_id": 101}]
        live_booths = [_booth(10, 1001, "1", 101)]
        catalog = [{"village_id": 101, "ac_no": 11, "name": "TIDAULI", "locality_type": "village"}]
        captured = []

        async def fake_insert(session, **kwargs):
            captured.append(kwargs)
            return {"proposal_id": str(uuid4()), **kwargs}

        with (
            patch.object(ai_proposals, "rows", new=AsyncMock(side_effect=[live_station, live_booths])),
            patch.object(ai_proposals, "insert_draft_proposal", side_effect=fake_insert),
        ):
            await ai_proposals.draft_ai_proposals(
                AsyncMock(),
                job_id=uuid4(),
                finding=finding,
                output=v2_out,
                created_by=1,
                provider="openai",
                model="gpt-6-luna",
                village_catalog=catalog,
            )

        self.assertEqual([c["kind"] for c in captured], ["investigate_village_conflict"])
        self.assertEqual(captured[0]["preview"]["unknown_booth_ids"], [8888])
        self.assertEqual(captured[0]["preview"]["missing_booth_ids"], [1001])


class CorrectionsPersistenceAndRollbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_insert_draft_reuses_peer_before_mutating_other_peers(self):
        pid_existing = uuid4()
        pid_other = uuid4()
        preview = {"before_station_name": "OLD", "after_station_name": "NEW"}
        ident = corrections.correction_identity(
            ac_no=11,
            kind="normalize_station_name",
            ps_id=10,
            booth_id=None,
            village_id=None,
            preview=preview,
        )
        peer_other = {
            "proposal_id": pid_other,
            "correction_identity": "other-ident",
            "status": "draft",
            "preview": {"before_station_name": "OLD", "after_station_name": "DIFFERENT"},
            "evidence": {},
        }
        peer_reuse = {
            "proposal_id": pid_existing,
            "correction_identity": ident,
            "status": "approved",
            "ps_id": 10,
            "preview": preview,
            "evidence": {},
        }
        append_mock = AsyncMock()
        supersede_mock = AsyncMock()
        with (
            patch.object(corrections, "correction_already_satisfied", new=AsyncMock(return_value=False)),
            patch.object(corrections, "one", new=AsyncMock(return_value=None)),
            patch.object(corrections, "rows", new=AsyncMock(return_value=[peer_other, peer_reuse])),
            patch.object(corrections, "_current_field_value", new=AsyncMock(return_value="OLD")),
            patch.object(corrections, "_source_state_matches_preview", new=AsyncMock(return_value=True)),
            patch.object(corrections, "_append_conflict_evidence", append_mock),
            patch.object(corrections, "_supersede_draft", supersede_mock),
        ):
            reused = await corrections.insert_draft_proposal(
                AsyncMock(),
                job_id=uuid4(),
                ac_no=11,
                kind="normalize_station_name",
                created_by=1,
                confidence=0.9,
                source="ai",
                evidence={},
                preview=preview,
                reason="retry",
                ps_id=10,
            )

        self.assertEqual(reused["proposal_id"], str(pid_existing))
        append_mock.assert_not_awaited()
        supersede_mock.assert_not_awaited()

    async def test_apply_and_rollback_preserve_booth_no_and_ac_guards(self):
        session = AsyncMock()
        session.execute = AsyncMock(return_value=MagicMock())
        # set_booth_name blocks mismatched ps_id relationship
        with patch.object(
            corrections,
            "one",
            new=AsyncMock(return_value={"booth_id": 1001, "ac_no": 11, "ps_id": 99, "booth_no": "1"}),
        ):
            with self.assertRaises(HTTPException) as ctx:
                await corrections._apply_one(
                    session,
                    {
                        "kind": "set_booth_name",
                        "ac_no": 11,
                        "ps_id": 10,
                        "booth_id": 1001,
                        "preview": {"after_booth_name": "ROOM 1", "booth_no": "1"},
                    },
                )
        self.assertEqual(ctx.exception.status_code, 409)

        # link_station_locality blocks when booths on station belong to conflicting village
        with (
            patch.object(
                corrections,
                "one",
                new=AsyncMock(
                    side_effect=[
                        {"ps_id": 10, "ac_no": 11, "village_id": None},
                        {"village_id": 101, "ac_no": 11, "name": "TIDAULI"},
                    ]
                ),
            ),
            patch.object(corrections, "rows", new=AsyncMock(return_value=[{"village_id": 202}])),
        ):
            with self.assertRaises(HTTPException) as ctx2:
                await corrections._apply_one(
                    session,
                    {
                        "kind": "link_station_locality",
                        "ac_no": 11,
                        "ps_id": 10,
                        "village_id": 101,
                        "preview": {"before_village_id": None, "after_village_id": 101},
                    },
                )
        self.assertEqual(ctx2.exception.status_code, 409)
        self.assertTrue(corrections.is_investigation_conflict_detail(ctx2.exception.detail))

        # merge_duplicate_station remains blocked
        with self.assertRaises(HTTPException) as ctx3:
            await corrections._apply_one(
                session,
                {"kind": "merge_duplicate_station", "ac_no": 11, "ps_id": 10, "preview": {}},
            )
        self.assertEqual(ctx3.exception.status_code, 501)


if __name__ == "__main__":
    unittest.main()
