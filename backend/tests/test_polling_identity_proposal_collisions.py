"""Offline same-AC proposal collision and approval-gate tests."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.root_admin.services.polling_identity import corrections
from app.root_admin.services.polling_identity.duplicate_validation import _v2_proposal_review_map


def proposal(ps_id, name, *, contract="v2", ac_no=11, status="draft"):
    return {"proposal_id": uuid4(), "job_id": uuid4(), "ps_id": ps_id,
            "ac_no": ac_no, "kind": "normalize_station_name", "status": status,
            "confidence": .9, "preview": {"after_station_name": name},
            "evidence": {"validation": {"contract": contract}}}


class CollisionAnalysisTests(unittest.TestCase):
    def test_same_village_proposals_and_current_name_are_reviewed(self):
        stations = [
            {"ps_id": 1, "name": "D A V COLLEGE ROOM 1", "village_id": 7, "village_ac_no": 11},
            {"ps_id": 2, "name": "D A V COLLEGE ROOM 2", "village_id": 7, "village_ac_no": 11},
            {"ps_id": 3, "name": "OTHER SCHOOL", "village_id": 8, "village_ac_no": 11},
            {"ps_id": 4, "name": "Primary School Jaula", "village_id": 7, "village_ac_no": 11},
        ]
        booths = [{"ps_id": i, "booth_id": 100 + i, "booth_no": str(i),
                   "village_id": stations[i - 1]["village_id"]} for i in range(1, 5)]
        a, b, cross, current = (
            proposal(1, "D.A.V. College"), proposal(2, "D A V College"),
            proposal(3, "D.A.V. College"), proposal(4, "Primary School Jaula"),
        )
        reviewed = _v2_proposal_review_map(ac_no=11, proposals=[a, b, cross, current],
                                            stations=stations, booths=booths)
        self.assertEqual(reviewed[str(a["proposal_id"])]["peer_ps_ids"], [2])
        self.assertEqual(reviewed[str(b["proposal_id"])]["peer_ps_ids"], [1])
        self.assertNotIn(str(cross["proposal_id"]), reviewed)  # different verified village
        self.assertNotIn(str(current["proposal_id"]), reviewed)  # own current name only

    def test_missing_or_conflicting_village_is_unresolved_and_v1_is_untouched(self):
        stations = [
            {"ps_id": 1, "name": "School", "village_id": None, "village_ac_no": None},
            {"ps_id": 2, "name": "School", "village_id": 7, "village_ac_no": 11},
        ]
        a, old = proposal(1, "Primary School"), proposal(2, "Primary School", contract="v1")
        reviewed = _v2_proposal_review_map(ac_no=11, proposals=[a, old],
                                            stations=stations, booths=[])
        self.assertEqual(reviewed[str(a["proposal_id"])]["status"], "village_unresolved")
        self.assertNotIn(str(old["proposal_id"]), reviewed)
        stations[1]["village_id"] = 7
        conflict = proposal(2, "Primary School")
        reviewed = _v2_proposal_review_map(ac_no=11, proposals=[conflict], stations=stations,
            booths=[{"ps_id": 2, "booth_id": 12, "village_id": 8}])
        self.assertEqual(reviewed[str(conflict["proposal_id"])]["status"], "village_unresolved")

    def test_existing_same_village_name_is_reviewed(self):
        a = proposal(1, "Primary School Khijarpur")
        stations = [
            {"ps_id": 1, "name": "Encoded original", "village_id": 7, "village_ac_no": 11},
            {"ps_id": 2, "name": "PRIMARY SCHOOL KHIJARPUR", "village_id": 7,
             "village_ac_no": 11},
        ]
        reviewed = _v2_proposal_review_map(ac_no=11, proposals=[a], stations=stations, booths=[])
        self.assertEqual(reviewed[str(a["proposal_id"])]["current_ps_ids"], [2])


class ApprovalGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_individual_approve_and_apply_block_collision(self):
        p = proposal(1, "D.A.V. College")
        collision = {str(p["proposal_id"]): {"status": "same_village_proposal_collision",
            "village_id": 7, "peer_ps_ids": [2], "peer_proposal_ids": [str(uuid4())],
            "current_ps_ids": []}}
        session = SimpleNamespace(execute=AsyncMock())
        with patch.object(corrections, "one", AsyncMock(return_value=p)), \
             patch.object(corrections, "load_v2_proposal_review", AsyncMock(return_value=collision)):
            with self.assertRaises(HTTPException) as caught:
                await corrections.approve(session, actor={"root_admin_id": 1},
                    proposal_ids=[p["proposal_id"]], ac_no=11,
                    confirmation="APPLY AC 11", reason="Reviewed source records")
        self.assertEqual(caught.exception.status_code, 409)
        session.execute.assert_not_awaited()

        approved = {**p, "status": "approved"}
        with patch.object(corrections, "one", AsyncMock(return_value=approved)), \
             patch.object(corrections, "load_v2_proposal_review", AsyncMock(return_value=collision)):
            with self.assertRaises(HTTPException) as caught:
                await corrections.apply(session, actor={"root_admin_id": 1},
                    proposal_ids=[p["proposal_id"]], ac_no=11,
                    confirmation="APPLY AC 11", reason="Reviewed source records")
        self.assertEqual(caught.exception.status_code, 409)
        session.execute.assert_not_awaited()

    async def test_bulk_approval_skips_collision_and_public_response_shows_review(self):
        p = proposal(1, "D.A.V. College")
        collision = {str(p["proposal_id"]): {"status": "same_village_proposal_collision",
            "village_id": 7, "peer_ps_ids": [2], "peer_proposal_ids": [str(uuid4())],
            "current_ps_ids": []}}
        session = SimpleNamespace(execute=AsyncMock())
        with patch.object(corrections, "rows", AsyncMock(return_value=[p])), \
             patch.object(corrections, "load_v2_proposal_review", AsyncMock(return_value=collision)):
            count = await corrections.approve_all_drafts_for_ac(session,
                actor={"root_admin_id": 1}, ac_no=11, confirmation="APPLY AC 11",
                reason="Reviewed source records")
        self.assertEqual(count, 0)
        session.execute.assert_not_awaited()
        public = corrections.public_proposal(p, collision[str(p["proposal_id"])])
        self.assertTrue(public["needs_review"])
        self.assertEqual(public["cross_proposal_review"]["peer_ps_ids"], [2])

    async def test_worker_apply_flags_v2_collision_and_unresolved_for_investigation(self):
        for status_name, review_entry in (
            (
                "same_village_proposal_collision",
                {"status": "same_village_proposal_collision", "village_id": 7,
                 "peer_ps_ids": [2], "peer_proposal_ids": [str(uuid4())], "current_ps_ids": []},
            ),
            (
                "village_unresolved",
                {"status": "village_unresolved", "village_id": None,
                 "peer_ps_ids": [], "peer_proposal_ids": [], "current_ps_ids": []},
            ),
        ):
            with self.subTest(status=status_name):
                approved = {**proposal(1, "D.A.V. College", status="approved"), "approved_at": None}
                review_map = {str(approved["proposal_id"]): review_entry}
                flag_mock = AsyncMock()
                reject_mock = AsyncMock()
                apply_one_mock = AsyncMock()
                with patch.object(corrections, "one", AsyncMock(return_value=approved)), \
                     patch.object(corrections, "load_v2_proposal_review", AsyncMock(return_value=review_map)), \
                     patch.object(corrections, "_apply_one", apply_one_mock), \
                     patch.object(corrections, "_flag_apply_for_investigation", flag_mock), \
                     patch.object(corrections, "_reject_apply_conflict", reject_mock):
                    res = await corrections.apply_one_approved_proposal(
                        AsyncMock(),
                        actor={"root_admin_id": 1, "username": "admin"},
                        ac_no=11,
                        conflict_policy="reject_and_continue",
                        enforce_approval_ttl=False,
                    )
                self.assertEqual(res["status"], "draft")
                self.assertTrue(res["needs_review"])
                self.assertTrue(res["skipped"])
                self.assertIn(status_name, res["detail"])
                flag_mock.assert_awaited_once()
                reject_mock.assert_not_awaited()
                apply_one_mock.assert_not_awaited()

    async def test_get_proposal_skips_v2_review_for_non_active_status(self):
        for status_name in ("applied", "rejected"):
            with self.subTest(status=status_name):
                prop = proposal(1, "D.A.V. College", status=status_name)
                loader = AsyncMock()
                with patch.object(corrections, "one", AsyncMock(return_value=prop)), \
                     patch.object(corrections, "load_v2_proposal_review", loader):
                    out = await corrections.get_proposal(AsyncMock(), prop["proposal_id"])
                loader.assert_not_awaited()
                self.assertNotIn("cross_proposal_review", out)
                self.assertFalse(out["needs_review"])

    async def test_list_proposals_filters_needs_review_including_cross_proposal_review(self):
        colliding = proposal(1, "D.A.V. College")
        clear = proposal(3, "Unique School")
        review_map = {
            str(colliding["proposal_id"]): {
                "status": "same_village_proposal_collision",
                "village_id": 7,
                "peer_ps_ids": [2],
                "peer_proposal_ids": [str(uuid4())],
                "current_ps_ids": [],
            }
        }
        with patch.object(corrections, "rows", AsyncMock(return_value=[colliding, clear])), \
             patch.object(corrections, "load_v2_proposal_review", AsyncMock(return_value=review_map)):
            flagged = await corrections.list_proposals(AsyncMock(), ac_no=11, needs_review=True)
            only_clear = await corrections.list_proposals(AsyncMock(), ac_no=11, needs_review=False)
        self.assertEqual(flagged["total"], 1)
        self.assertEqual(flagged["items"][0]["proposal_id"], str(colliding["proposal_id"]))
        self.assertTrue(flagged["items"][0]["needs_review"])
        self.assertEqual(only_clear["total"], 1)
        self.assertEqual(only_clear["items"][0]["proposal_id"], str(clear["proposal_id"]))
        self.assertFalse(only_clear["items"][0]["needs_review"])

    async def test_acknowledge_collision_clears_verified_rooms_but_blocks_unresolved_village(self):
        stations = [
            {"ps_id": 1, "name": "SCHOOL ROOM 1", "village_id": 7, "village_ac_no": 11},
            {"ps_id": 2, "name": "SCHOOL ROOM 2", "village_id": 7, "village_ac_no": 11},
            {"ps_id": 3, "name": "SCHOOL ROOM 3", "village_id": None, "village_ac_no": None},
        ]
        a = proposal(1, "Upper Primary School")
        b = proposal(2, "Upper Primary School")
        unresolved = proposal(3, "Upper Primary School")
        a_ack = {**a, "evidence": {**a["evidence"], "collision_acknowledged": True}}
        u_ack = {**unresolved, "evidence": {**unresolved["evidence"], "collision_acknowledged": True}}

        reviewed = _v2_proposal_review_map(
            ac_no=11, proposals=[a_ack, b, u_ack], stations=stations, booths=[]
        )
        self.assertNotIn(str(a["proposal_id"]), reviewed)
        self.assertEqual(reviewed[str(b["proposal_id"])]["peer_ps_ids"], [1])
        self.assertEqual(reviewed[str(unresolved["proposal_id"])]["status"], "village_unresolved")

        session = SimpleNamespace(execute=AsyncMock())
        with patch.object(corrections, "one", AsyncMock(return_value=a)), \
             patch.object(corrections, "load_v2_proposal_review", AsyncMock(return_value={
                 str(a["proposal_id"]): {"status": "same_village_proposal_collision", "village_id": 7,
                                         "peer_ps_ids": [2], "peer_proposal_ids": [str(b["proposal_id"])],
                                         "current_ps_ids": []}
             })), \
             patch.object(corrections, "record_admin_audit", AsyncMock()):
            res = await corrections.acknowledge_collision(
                session,
                actor={"root_admin_id": 1, "username": "admin"},
                proposal_ids=[a["proposal_id"]],
                ac_no=11,
                reason="Verified separate rooms in same school",
            )
        self.assertEqual(res["acknowledged"], [str(a["proposal_id"])])
        session.execute.assert_awaited_once()

        session_bad = SimpleNamespace(execute=AsyncMock())
        with patch.object(corrections, "one", AsyncMock(return_value=unresolved)), \
             patch.object(corrections, "load_v2_proposal_review", AsyncMock(return_value={
                 str(unresolved["proposal_id"]): {"status": "village_unresolved", "village_id": None,
                                                  "peer_ps_ids": [], "peer_proposal_ids": [],
                                                  "current_ps_ids": []}
             })):
            with self.assertRaises(HTTPException) as caught:
                await corrections.acknowledge_collision(
                    session_bad,
                    actor={"root_admin_id": 1, "username": "admin"},
                    proposal_ids=[unresolved["proposal_id"]],
                    ac_no=11,
                    reason="Verified separate rooms in same school",
                )
        self.assertEqual(caught.exception.status_code, 409)
        session_bad.execute.assert_not_awaited()

    async def test_apply_one_allows_acknowledged_same_village_collision(self):
        from contextlib import asynccontextmanager

        class _Sess:
            def __init__(self):
                self.execute = AsyncMock()

            @asynccontextmanager
            async def begin_nested(self):
                yield

        prop = {
            **proposal(1, "Upper Primary School", status="approved"),
            "evidence": {"validation": {"contract": "v2"}, "collision_acknowledged": True},
        }
        dup_same = SimpleNamespace(
            needs_investigation=True,
            status="same_village_potential_duplicate",
            blocking_message="Potential duplicate in same village",
        )
        sess = _Sess()
        with patch.object(corrections, "one", AsyncMock(return_value={"ps_id": 1, "name": "SCHOOL ROOM 1"})), \
             patch.object(corrections, "evaluate_station_name_duplicate", AsyncMock(return_value=dup_same)):
            out = await corrections._apply_one(sess, prop)
        self.assertTrue(out["renamed"])
        self.assertEqual(out["name"], "Upper Primary School")
        sess.execute.assert_awaited_once()

        dup_missing = SimpleNamespace(
            needs_investigation=True,
            status="missing_village_association",
            blocking_message="Village association is missing",
        )
        with patch.object(corrections, "one", AsyncMock(return_value={"ps_id": 1, "name": "SCHOOL ROOM 1"})), \
             patch.object(corrections, "evaluate_station_name_duplicate", AsyncMock(return_value=dup_missing)):
            with self.assertRaises(HTTPException) as caught:
                await corrections._apply_one(sess, prop)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_manual_approve_allows_low_confidence_link_station_locality_but_blocks_conflicts(self):
        link_prop = {
            "proposal_id": uuid4(),
            "job_id": uuid4(),
            "ps_id": 1701,
            "ac_no": 1,
            "kind": "link_station_locality",
            "status": "draft",
            "confidence": 0.82,
            "preview": {"after_village_id": 1657},
            "evidence": {"needs_review": True},
        }
        sess = SimpleNamespace(execute=AsyncMock())
        with patch.object(corrections, "one", AsyncMock(return_value=link_prop)), \
             patch.object(corrections, "record_admin_audit", AsyncMock()):
            res = await corrections.approve(
                sess,
                actor={"root_admin_id": 1, "username": "admin"},
                proposal_ids=[link_prop["proposal_id"]],
                ac_no=1,
                confirmation="APPLY AC 1",
                reason="Verified village match",
            )
        self.assertEqual(res["approved"], [str(link_prop["proposal_id"])])
        sess.execute.assert_awaited_once()

        conflict_prop = {
            **link_prop,
            "kind": "investigate_village_conflict",
        }
        with patch.object(corrections, "one", AsyncMock(return_value=conflict_prop)):
            with self.assertRaises(HTTPException) as caught:
                await corrections.approve(
                    sess,
                    actor={"root_admin_id": 1, "username": "admin"},
                    proposal_ids=[conflict_prop["proposal_id"]],
                    ac_no=1,
                    confirmation="APPLY AC 1",
                    reason="Verified village match",
                )
        self.assertEqual(caught.exception.status_code, 409)

    async def test_list_proposals_filters_by_needs_review_including_cross_proposal_review(self):
        flagged = proposal(1, "D.A.V. College")
        clean = proposal(2, "Primary School Unique")
        collision = {str(flagged["proposal_id"]): {"status": "same_village_proposal_collision",
            "village_id": 7, "peer_ps_ids": [3], "peer_proposal_ids": [str(uuid4())],
            "current_ps_ids": []}}
        with patch.object(corrections, "rows", AsyncMock(return_value=[flagged, clean])), \
             patch.object(corrections, "load_v2_proposal_review", AsyncMock(return_value=collision)):
            only_flagged = await corrections.list_proposals(AsyncMock(), ac_no=11, needs_review=True)
            only_clear = await corrections.list_proposals(AsyncMock(), ac_no=11, needs_review=False)
        self.assertEqual(only_flagged["total"], 1)
        self.assertEqual(only_flagged["items"][0]["proposal_id"], str(flagged["proposal_id"]))
        self.assertEqual(only_clear["total"], 1)
        self.assertEqual(only_clear["items"][0]["proposal_id"], str(clean["proposal_id"]))
