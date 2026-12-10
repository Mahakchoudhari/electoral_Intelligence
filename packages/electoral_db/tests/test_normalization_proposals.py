"""Relational proofs for the proposed vote-context decomposition.

These proofs concern stated FDs, not certification of unapproved business keys.
"""
import unittest


def closure(attributes, dependencies):
    result = set(attributes)
    while True:
        expanded = set(result)
        for determinant, dependent in dependencies:
            if set(determinant) <= result:
                expanded.update(dependent)
        if expanded == result:
            return result
        result = expanded


class VoteDecompositionTests(unittest.TestCase):
    def setUp(self):
        self.fds = [
            ({"booth"}, {"election", "ac"}),
            ({"nomination"}, {"election", "ac"}),
            ({"booth", "nomination"}, {"votes"}),
        ]

    def test_original_vote_key_has_partial_context_dependencies(self):
        self.assertTrue({"election", "ac"} <= closure({"booth"}, self.fds))
        self.assertNotIn("votes", closure({"booth"}, self.fds))
        self.assertNotIn("votes", closure({"nomination"}, self.fds))
        self.assertIn("votes", closure({"booth", "nomination"}, self.fds))

    def test_context_projection_join_is_lossless_through_booth_key(self):
        fact = {"booth", "nomination", "votes"}
        booth_context = {"booth", "election", "ac"}
        self.assertTrue(booth_context <= closure(fact & booth_context, self.fds))

    def test_cross_parent_scope_agreement_needs_separate_enforcement(self):
        # Each parent satisfies its own FDs, but independent foreign keys alone
        # would accept a booth/nomination pair from different constituencies.
        booth = {"booth": 1, "election": 1, "ac": 10}
        nomination = {"nomination": 2, "election": 1, "ac": 11}
        self.assertEqual(booth["election"], nomination["election"])
        self.assertNotEqual(booth["ac"], nomination["ac"])
        # A filtered read can hide the bad pair, but cannot enforce storage.
        self.assertFalse(all(booth[k] == nomination[k] for k in ("election", "ac")))
