"""Offline V2 source-peer and prompt-version checks; no provider or DB calls."""
import json
import unittest

from app.root_admin.services.polling_identity.ai_context import build_context
from app.root_admin.services.polling_identity.ai_contract import (
    V2_LEGACY_PROMPT_VERSION, V2_PROMPT_VERSION, v2_system_prompt, v2_user_prompt,
)
from app.root_admin.services.polling_identity.ai_peer_context import build_source_peer_hints
from app.root_admin.services.polling_identity.ai_batch import V2BatchInterpreter
from app.root_admin.services.polling_identity.job_runner import _v2_source_key
from types import SimpleNamespace


class SourcePeerTests(unittest.TestCase):
    def test_room_peers_preserve_ids_and_separate_villages(self):
        stations = [
            {"ps_id": 1, "name": "D A V INTER COLLEGE ROOM NO 1 BUDHANA", "village_id": 7},
            {"ps_id": 2, "name": "D A V INTER COLLEGE ROOM NO 2 BUDHANA", "village_id": 7},
            {"ps_id": 3, "name": "D A V INTER COLLEGE ROOM NO 3 BUDHANA", "village_id": 8},
            {"ps_id": 4, "name": "PRIMARY SCHOOL ROOM NO 1", "village_id": None},
            {"ps_id": 5, "name": "PRIMARY SCHOOL ROOM NO 2", "village_id": None},
        ]
        booths = [
            {"ps_id": 2, "booth_id": 20, "booth_no": "91", "booth_name": None},
            {"ps_id": 2, "booth_id": 21, "booth_no": "92", "booth_name": None},
        ]
        hints = build_source_peer_hints(stations, booths)
        self.assertEqual([peer["ps_id"] for peer in hints[1]], [2])
        self.assertEqual([b["booth_id"] for b in hints[1][0]["booths"]], [20, 21])
        self.assertNotIn(3, hints)
        self.assertNotIn(4, hints)  # a generic building type is not site evidence

    def test_v22_context_and_legacy_prompt_are_isolated(self):
        hints = build_source_peer_hints([
            {"ps_id": 1, "name": "PRIMARY SCHOOL JAULA ROOM 1", "village_id": None},
            {"ps_id": 2, "name": "PRIMARY SCHOOL JAULA ROOM 2", "village_id": None},
        ])
        context = build_context(
            ac_no=11, ac_name="AC 11",
            stations=[{"ps_id": 1, "original_name": "PRIMARY SCHOOL JAULA ROOM 1",
                       "village_id": None, "village_name": None,
                       "booths": [{"booth_id": 10, "booth_no": "4", "original_name": None,
                                   "village_id": None, "village_name": None}],
                       "related_stations": hints[1]}],
            village_catalogue=[{"village_id": 7, "name": "JAULA", "locality_type": "village"}],
        )
        new_payload = json.loads(v2_user_prompt(context))
        old_payload = json.loads(v2_user_prompt(context, version=V2_LEGACY_PROMPT_VERSION))
        self.assertEqual(new_payload["stations"][0]["related_stations"][0][0], 2)
        self.assertNotIn("related_stations", old_payload["stations"][0])
        self.assertEqual(new_payload["village_catalogue"], [[7, "JAULA", "village"]])
        self.assertIn(V2_PROMPT_VERSION, v2_system_prompt())
        self.assertIn(V2_LEGACY_PROMPT_VERSION, v2_system_prompt(V2_LEGACY_PROMPT_VERSION))

    def test_reject_duplicate_peer_id(self):
        with self.assertRaises(ValueError):
            build_context(
                ac_no=1, ac_name=None,
                stations=[{"ps_id": 1, "original_name": "School", "booths": [],
                           "related_stations": [
                               {"ps_id": 2, "original_name": "Other"},
                               {"ps_id": 2, "original_name": "Other"},
                           ]}],
                village_catalogue=[],
            )

    def test_v21_job_keeps_its_prompt_and_checkpoint_key(self):
        factory = SimpleNamespace(config=SimpleNamespace(default_provider="openai",
                                                          openai_model="gpt-6-luna"))
        interpreter = V2BatchInterpreter(factory, prompt_version=V2_LEGACY_PROMPT_VERSION)
        self.assertEqual(interpreter.system_prompt, v2_system_prompt(V2_LEGACY_PROMPT_VERSION))
        context = build_context(ac_no=11, ac_name="AC 11",
            stations=[{"ps_id": 1, "original_name": "School", "booths": []}],
            village_catalogue=[])
        key = _v2_source_key(context, context["stations"][0], "openai", "gpt-6-luna",
                             prompt_version=V2_LEGACY_PROMPT_VERSION)
        self.assertNotEqual(key, _v2_source_key(context, context["stations"][0],
                                                 "openai", "gpt-6-luna"))
