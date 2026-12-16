"""Offline tests for village-aware duplicate validation, apply guards, and revalidation."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
DB_SRC = ROOT / "packages" / "electoral_db" / "src"
for p in (BACKEND, DB_SRC):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app.root_admin.dependencies import get_database_session, require_root_admin  # noqa: E402
from app.root_admin.routes import polling_identity as routes  # noqa: E402
from app.root_admin.services.polling_identity import ai, ai_contract, ai_proposals, corrections, revalidation  # noqa: E402
from app.root_admin.services.polling_identity.ai_contract import IdentityResult  # noqa: E402
from app.root_admin.services.polling_identity.duplicate_validation import (  # noqa: E402
    evaluate_station_name_duplicate,
    is_ac_name_unique_violation,
)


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


def _booth(ps_id: int, booth_id: int, booth_no: str, village_id: int | None, election_id: int = 1):
    return {
        "ps_id": ps_id,
        "booth_id": booth_id,
        "election_id": election_id,
        "booth_no": booth_no,
        "booth_name": None,
        "village_id": village_id,
    }


class DuplicateEvaluationTests(unittest.IsolatedAsyncioTestCase):
    async def test_allows_identical_station_name_across_different_verified_villages(self):
        stations = [
            _station(10, "PRIMARY SCHOOL TIDAULI KAMRA 1", 101, "TIDAULI"),
            _station(20, "PRIMARY SCHOOL", 202, "RAMPUR"),
        ]
        booths = [
            _booth(10, 1001, "1", 101),
            _booth(20, 2001, "2", 202),
        ]
        with patch(
            "app.root_admin.services.polling_identity.duplicate_validation.rows",
            new=AsyncMock(side_effect=[stations, booths]),
        ):
            res = await evaluate_station_name_duplicate(
                AsyncMock(), ac_no=11, ps_id=10, proposed_name="Primary School"
            )
        self.assertEqual(res.status, "different_verified_village")
        self.assertFalse(res.has_blocking_conflict)
        self.assertFalse(res.needs_investigation)
        self.assertIsNone(res.primary_collision_ps_id)
        self.assertEqual(len(res.other_village_matches), 1)
        self.assertEqual(res.other_village_matches[0]["ps_id"], 20)

    async def test_flags_same_village_identical_name_for_investigation(self):
        stations = [
            _station(10, "PRIMARY SCHOOL RAMPUR KAMRA 1", 202, "RAMPUR"),
            _station(20, "PRIMARY SCHOOL", 202, "RAMPUR"),
        ]
        booths = [
            _booth(10, 1001, "1", 202, election_id=1),
            _booth(20, 2001, "2", 202, election_id=1),
        ]
        with patch(
            "app.root_admin.services.polling_identity.duplicate_validation.rows",
            new=AsyncMock(side_effect=[stations, booths]),
        ):
            res = await evaluate_station_name_duplicate(
                AsyncMock(), ac_no=11, ps_id=10, proposed_name="PRIMARY SCHOOL"
            )
        self.assertEqual(res.status, "same_village_potential_duplicate")
        self.assertTrue(res.has_blocking_conflict)
        self.assertTrue(res.needs_investigation)
        self.assertEqual(res.primary_collision_ps_id, 20)
        self.assertEqual(res.blocking_matches[0]["overlapping_elections"], [1])

    async def test_flags_missing_village_association_when_name_matches_in_ac(self):
        stations = [
            _station(10, "PRIMARY SCHOOL KAMRA 1", None, None),
            _station(20, "PRIMARY SCHOOL", 202, "RAMPUR"),
        ]
        booths = [_booth(10, 1001, "1", None), _booth(20, 2001, "2", 202)]
        with patch(
            "app.root_admin.services.polling_identity.duplicate_validation.rows",
            new=AsyncMock(side_effect=[stations, booths]),
        ):
            res = await evaluate_station_name_duplicate(
                AsyncMock(), ac_no=11, ps_id=10, proposed_name="PRIMARY SCHOOL"
            )
        self.assertEqual(res.status, "missing_village_association")
        self.assertTrue(res.has_blocking_conflict)
        self.assertTrue(res.needs_investigation)
        self.assertEqual(res.primary_collision_ps_id, 20)

    async def test_flags_ambiguous_village_from_conflicting_booths_or_resolution(self):
        stations = [
            _station(10, "PRIMARY SCHOOL KAMRA 1", 101, "TIDAULI"),
            _station(20, "PRIMARY SCHOOL", 202, "RAMPUR"),
        ]
        # Booths on ps_id=10 disagree with ps_id=10's village_id=101
        booths = [_booth(10, 1001, "1", 101), _booth(10, 1002, "2", 303), _booth(20, 2001, "3", 202)]
        with patch(
            "app.root_admin.services.polling_identity.duplicate_validation.rows",
            new=AsyncMock(side_effect=[stations, booths]),
        ):
            res = await evaluate_station_name_duplicate(
                AsyncMock(), ac_no=11, ps_id=10, proposed_name="PRIMARY SCHOOL"
            )
        self.assertEqual(res.status, "ambiguous_village_association")
        self.assertTrue(res.has_blocking_conflict)
        self.assertTrue(res.needs_investigation)

        # Even when booths agree, a village_resolution conflict flags ambiguity
        booths_clean = [_booth(10, 1001, "1", 101), _booth(20, 2001, "3", 202)]
        with patch(
            "app.root_admin.services.polling_identity.duplicate_validation.rows",
            new=AsyncMock(side_effect=[stations, booths_clean]),
        ):
            res2 = await evaluate_station_name_duplicate(
                AsyncMock(),
                ac_no=11,
                ps_id=10,
                proposed_name="PRIMARY SCHOOL",
                village_resolution={"conflict": True},
            )
        self.assertEqual(res2.status, "ambiguous_village_association")
        self.assertTrue(res2.needs_investigation)

    def test_detects_uq_polling_station_ac_name_violation(self):
        orig = type("PGUnique", (), {"pgcode": "23505", "sqlstate": "23505"})()
        exc = IntegrityError("UPDATE polling_stations", {}, orig)
        exc.orig = orig
        # Simulate postgres constraint message
        orig_msg = type("PGUniqueMsg", (), {"pgcode": "23505", "__str__": lambda self: 'duplicate key value violates unique constraint "uq_polling_station_ac_name"'})()
        exc2 = IntegrityError("UPDATE", {}, orig_msg)
        self.assertTrue(is_ac_name_unique_violation(exc2))
        self.assertFalse(is_ac_name_unique_violation(RuntimeError("unrelated")))


class AiProposalsAndApplyTests(unittest.IsolatedAsyncioTestCase):
    async def test_draft_ai_proposals_allows_cross_village_station_name(self):
        finding = {
            "ps_id": 10,
            "ac_no": 11,
            "station_name": "PRIMARY SCHOOL TIDAULI KAMRA 1",
            "village_id": 101,
            "village_name": "TIDAULI",
            "booths": [],
            "village_resolution": {"conflict": False},
        }
        ai_out = IdentityResult(
            record_id="11:10",
            detected_language="english",
            detected_encoding="unicode",
            encoding_status="valid",
            corrected_hindi=None,
            roman_transliteration=None,
            station_name={"action": "set", "value": "PRIMARY SCHOOL", "confidence": 0.94},
            booth_name={"action": "unknown", "value": None, "confidence": 0.5},
            locality_name={"action": "keep", "value": None, "confidence": 0.9},
            locality_type="village",
            overall_confidence=0.94,
            issues_detected=[],
            requires_review=False,
            rationale="Separated room number while validating village.",
        )
        stations = [
            _station(10, "PRIMARY SCHOOL TIDAULI KAMRA 1", 101, "TIDAULI"),
            _station(20, "PRIMARY SCHOOL", 202, "RAMPUR"),
        ]
        booths = [_booth(10, 1001, "1", 101), _booth(20, 2001, "2", 202)]
        captured = []

        async def fake_insert(session, **kwargs):
            captured.append(kwargs)
            return {"proposal_id": str(uuid4()), **kwargs}

        with (
            patch.object(
                ai_proposals,
                "rows",
                new=AsyncMock(return_value=[{"name": "PRIMARY SCHOOL TIDAULI KAMRA 1", "village_id": 101}]),
            ),
            patch(
                "app.root_admin.services.polling_identity.duplicate_validation.rows",
                new=AsyncMock(side_effect=[stations, booths]),
            ),
            patch.object(ai_proposals, "insert_draft_proposal", side_effect=fake_insert),
        ):
            props = await ai_proposals.draft_ai_proposals(
                AsyncMock(),
                job_id=uuid4(),
                finding=finding,
                output=ai_out,
                created_by=1,
                provider="openai",
                model="gpt-6-luna",
            )
        self.assertEqual(len(props), 1)
        self.assertFalse(captured[0]["preview"]["conflict"])
        self.assertIsNone(captured[0]["preview"]["collision_ps_id"])
        self.assertFalse(captured[0]["evidence"]["needs_review"])
        self.assertEqual(captured[0]["confidence"], 0.94)

    async def test_apply_one_allows_cross_village_and_handles_db_constraint_gracefully(self):
        stations = [
            _station(10, "PRIMARY SCHOOL TIDAULI KAMRA 1", 101, "TIDAULI"),
            _station(20, "PRIMARY SCHOOL", 202, "RAMPUR"),
        ]
        booths = [_booth(10, 1001, "1", 101), _booth(20, 2001, "2", 202)]
        proposal = {
            "proposal_id": uuid4(),
            "ac_no": 11,
            "kind": "normalize_station_name",
            "ps_id": 10,
            "preview": {"before_station_name": "PRIMARY SCHOOL TIDAULI KAMRA 1", "after_station_name": "PRIMARY SCHOOL"},
            "evidence": {},
        }

        class _FakeSession:
            def __init__(self, fail_unique=False):
                self.fail_unique = fail_unique
                self.executed = []

            def begin_nested(self):
                class _Ctx:
                    async def __aenter__(self_inner):
                        return None

                    async def __aexit__(self_inner, exc_type, exc, tb):
                        return False

                return _Ctx()

            async def execute(self, stmt, params=None):
                self.executed.append((str(stmt), params))
                if self.fail_unique:
                    orig = type(
                        "PGUnique",
                        (),
                        {
                            "pgcode": "23505",
                            "sqlstate": "23505",
                            "__str__": lambda s: 'duplicate key value violates unique constraint "uq_polling_station_ac_name"',
                        },
                    )()
                    raise IntegrityError("UPDATE", params, orig)
                return MagicMock()

        # Succeeds when DB constraint is removed
        sess_ok = _FakeSession(fail_unique=False)
        with (
            patch.object(corrections, "one", new=AsyncMock(return_value={"ps_id": 10, "name": "PRIMARY SCHOOL TIDAULI KAMRA 1"})),
            patch(
                "app.root_admin.services.polling_identity.duplicate_validation.rows",
                new=AsyncMock(side_effect=[stations, booths]),
            ),
        ):
            out = await corrections._apply_one(sess_ok, proposal)
        self.assertTrue(out["renamed"])
        self.assertEqual(out["ps_id"], 10)

        # Reports exact DB constraint cleanly when uq_polling_station_ac_name is still present
        sess_blocked = _FakeSession(fail_unique=True)
        with (
            patch.object(corrections, "one", new=AsyncMock(return_value={"ps_id": 10, "name": "PRIMARY SCHOOL TIDAULI KAMRA 1"})),
            patch(
                "app.root_admin.services.polling_identity.duplicate_validation.rows",
                new=AsyncMock(side_effect=[stations, booths]),
            ),
        ):
            with self.assertRaises(HTTPException) as ctx:
                await corrections._apply_one(sess_blocked, proposal)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn("uq_polling_station_ac_name", ctx.exception.detail)

    async def test_apply_ac_flags_potential_duplicate_for_investigation_instead_of_rejecting(self):
        pid = uuid4()
        prop_row = {
            "proposal_id": pid,
            "ac_no": 11,
            "kind": "normalize_station_name",
            "status": "approved",
            "ps_id": 10,
            "booth_id": None,
            "village_id": 202,
            "preview": {"before_station_name": "PRIMARY SCHOOL RAMPUR KAMRA 1", "after_station_name": "PRIMARY SCHOOL"},
            "evidence": {},
            "approved_at": None,
        }
        flag_mock = AsyncMock()
        reject_mock = AsyncMock()
        with (
            patch.object(corrections, "one", new=AsyncMock(return_value=prop_row)),
            patch.object(corrections, "_source_state_matches_preview", new=AsyncMock(return_value=True)),
            patch.object(corrections, "_snapshot_before", new=AsyncMock(return_value={"kind": "normalize_station_name"})),
            patch.object(
                corrections,
                "_apply_one",
                new=AsyncMock(side_effect=HTTPException(409, "Potential duplicate in same village (RAMPUR): manual investigation required.")),
            ),
            patch.object(corrections, "_flag_apply_for_investigation", flag_mock),
            patch.object(corrections, "_reject_apply_conflict", reject_mock),
        ):
            res = await corrections.apply_one_approved_proposal(
                AsyncMock(),
                actor={"root_admin_id": 1, "username": "admin"},
                ac_no=11,
                conflict_policy="reject_and_continue",
            )
        self.assertEqual(res["status"], "draft")
        self.assertTrue(res["needs_review"])
        flag_mock.assert_awaited_once()
        reject_mock.assert_not_awaited()


class RevalidationTests(unittest.IsolatedAsyncioTestCase):
    def test_is_ac_collision_rejection_eligibility(self):
        base = {
            "proposal_id": uuid4(),
            "kind": "normalize_station_name",
            "status": "rejected",
            "ps_id": 10,
            "preview": {"before_station_name": "A", "after_station_name": "B"},
            "evidence": {},
        }
        self.assertTrue(
            revalidation.is_ac_collision_rejection(
                {**base, "reason": "Apply skipped: Station name 'B' already exists on AC 11 as ps_id=20"}
            )
        )
        self.assertTrue(
            revalidation.is_ac_collision_rejection(
                {**base, "preview": {**base["preview"], "collision_ps_id": 20}, "reason": "Rejected by admin"}
            )
        )
        self.assertFalse(
            revalidation.is_ac_collision_rejection(
                {**base, "preview": {**base["preview"], "conflict": True}, "reason": "Apply skipped: Proposal source drift — skip apply"}
            )
        )
        self.assertFalse(
            revalidation.is_ac_collision_rejection(
                {**base, "reason": "Rejected manually due to bad transliteration"}
            )
        )

    async def test_revalidate_rejected_proposals_reopens_cross_village_and_flags_same_village(self):
        pid_cross = uuid4()
        pid_same = uuid4()
        pid_drift = uuid4()
        pid_unrelated = uuid4()
        rejected_rows = [
            {
                "proposal_id": pid_cross,
                "ac_no": 11,
                "kind": "normalize_station_name",
                "status": "rejected",
                "ps_id": 10,
                "village_id": 101,
                "confidence": 0.55,
                "source": "ai",
                "preview": {
                    "before_station_name": "PRIMARY SCHOOL TIDAULI KAMRA 1",
                    "after_station_name": "PRIMARY SCHOOL",
                    "conflict": True,
                    "collision_ps_id": 20,
                },
                "evidence": {
                    "needs_review": True,
                    "ai": {"station_name": {"confidence": 0.93}, "overall_confidence": 0.93, "requires_review": False, "encoding_status": "valid"},
                },
                "reason": "Apply skipped: Station name 'PRIMARY SCHOOL' already exists on AC 11 as ps_id=20",
            },
            {
                "proposal_id": pid_same,
                "ac_no": 11,
                "kind": "normalize_station_name",
                "status": "rejected",
                "ps_id": 30,
                "village_id": 202,
                "confidence": 0.55,
                "source": "ai",
                "preview": {
                    "before_station_name": "PRIMARY SCHOOL RAMPUR KAMRA 2",
                    "after_station_name": "PRIMARY SCHOOL",
                    "conflict": True,
                    "collision_ps_id": 20,
                },
                "evidence": {"needs_review": True},
                "reason": "Apply skipped: Station name 'PRIMARY SCHOOL' already exists on AC 11 as ps_id=20",
            },
            {
                "proposal_id": pid_drift,
                "ac_no": 11,
                "kind": "normalize_station_name",
                "status": "rejected",
                "ps_id": 40,
                "village_id": 404,
                "confidence": 0.55,
                "source": "ai",
                "preview": {
                    "before_station_name": "OLD NAME",
                    "after_station_name": "PRIMARY SCHOOL",
                    "collision_ps_id": 20,
                },
                "evidence": {},
                "reason": "Apply skipped: Station name 'PRIMARY SCHOOL' already exists on AC 11 as ps_id=20",
            },
            {
                "proposal_id": pid_unrelated,
                "ac_no": 11,
                "kind": "normalize_station_name",
                "status": "rejected",
                "ps_id": 50,
                "village_id": 505,
                "confidence": 0.8,
                "source": "ai",
                "preview": {"before_station_name": "X", "after_station_name": "Y"},
                "evidence": {},
                "reason": "Manual reject: wrong school name",
            },
        ]
        stations = [
            _station(10, "PRIMARY SCHOOL TIDAULI KAMRA 1", 101, "TIDAULI"),
            _station(20, "PRIMARY SCHOOL", 202, "RAMPUR"),
            _station(30, "PRIMARY SCHOOL RAMPUR KAMRA 2", 202, "RAMPUR"),
            _station(40, "NEW NAME AFTER DRIFT", 404, "OTHER"),
        ]
        booths = [
            _booth(10, 1001, "1", 101),
            _booth(20, 2001, "2", 202),
            _booth(30, 3001, "3", 202),
            _booth(40, 4001, "4", 404),
        ]

        session = AsyncMock()
        audit_mock = AsyncMock()
        with (
            patch.object(
                revalidation,
                "rows",
                new=AsyncMock(side_effect=[rejected_rows, stations, booths, []]),
            ),
            patch.object(revalidation, "proposals_has_correction_identity", new=AsyncMock(return_value=True)),
            patch.object(revalidation, "record_admin_audit", audit_mock),
        ):
            summary = await revalidation.revalidate_rejected_proposals(
                session,
                ac_no=11,
                actor={"root_admin_id": 1, "username": "admin"},
                dry_run=False,
            )

        self.assertEqual(summary["inspected"], 4)
        self.assertEqual(summary["eligible"], 3)
        self.assertEqual(summary["ineligible"], 1)
        self.assertEqual(summary["reopened_clean"], 1)
        self.assertEqual(summary["reopened_for_investigation"], 1)
        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(session.execute.await_count, 2)
        audit_mock.assert_awaited_once()
        # Cross-village restored confidence to 0.93 and cleared needs_review
        self.assertEqual(summary["items"][0]["outcome"], "reopened_clean")
        self.assertFalse(summary["items"][0]["needs_review"])
        # Same-village reopened for investigation with needs_review=True
        self.assertEqual(summary["items"][1]["outcome"], "reopened_for_investigation")
        self.assertTrue(summary["items"][1]["needs_review"])
        # Stale source drift skipped
        self.assertEqual(summary["items"][2]["outcome"], "skipped_source_drift")

    def test_prompts_preserve_geographical_identity(self):
        self.assertIn("TIDAULI", ai_contract.SYSTEM_PROMPT)
        self.assertIn("TIDAULI", ai._SYSTEM)
        self.assertNotIn("building/school/hall only", ai._SYSTEM)


class RevalidateEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_revalidate_rejected_endpoint_defaults_to_dry_run(self):
        app = FastAPI()
        app.include_router(routes.router)
        session = AsyncMock()
        app.dependency_overrides[require_root_admin] = lambda: {"root_admin_id": 1, "username": "test"}
        app.dependency_overrides[get_database_session] = lambda: session
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://isolated-test") as client:
            mock_rev = AsyncMock(return_value={"dry_run": True, "eligible": 2, "reopened_clean": 1, "reopened_for_investigation": 1})
            with (
                patch.object(routes, "ensure_schema", AsyncMock()),
                patch("app.root_admin.services.polling_identity.revalidation.revalidate_rejected_proposals", mock_rev),
            ):
                resp = await client.post("/polling-identity/proposals/revalidate-rejected", json={"ac_no": 11})
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertTrue(mock_rev.await_args.kwargs["dry_run"])
        session.commit.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
