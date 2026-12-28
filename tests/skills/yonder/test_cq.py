"""Logical shapes only: the installed client has no node implementation."""
from unittest import TestCase
from unittest.mock import patch

from skills.yonder.scripts.client import cli_cq


class LocalSearch(TestCase):
    def setUp(self):
        self.entries = {}

    def cache(self, key, value=None):
        if value is None:
            return self.entries.get(key)
        self.entries[key] = value

    def test_timeout_keeps_verified_steps_and_resumes(self):
        node = dict(sources=['r'] * 3, widths=[2] * 3, equal=[[0, 2], [0, 4]], parts=[], head=[0], kinds=['U'])
        with patch.object(cli_cq, 'monotonic', side_effect=[0, 0, 0, 3, 3]):
            proof, identity = cli_cq.plan((1, 2), [node], self.cache)
        self.assertEqual(proof, [[0, 1, 0]])
        self.assertIsNone(identity)
        proof, identity = cli_cq.plan((1, 2), [node], self.cache)
        self.assertEqual(proof, [[0, 0, 0]])
        self.assertTrue(identity)
        with patch.object(cli_cq, 'reduce_graph', side_effect=AssertionError('already complete')):
            self.assertEqual(cli_cq.plan((1, 2), [node], self.cache), (proof, identity))

    def test_joint_fold_preserves_directed_part_tests(self):
        node = dict(sources=['r', 's', 'r', 's'], widths=[2, 1, 2, 1], equal=[[0, 3]],
                    parts=[[1, 2], [4, 5]], head=[0], kinds=['U'])
        proof, identity = cli_cq.plan((1, 2), [node], self.cache)
        self.assertEqual(proof, [[0, 1, 0, 1]])
        node['parts'][1].reverse()
        proof, reversed_identity = cli_cq.plan((1, 2), [node], self.cache)
        self.assertIsNone(proof)
        self.assertNotEqual(reversed_identity, identity)

    def test_provenance_anchor_is_not_a_mathematical_constraint(self):
        node = dict(sources=['r', 'r'], widths=[2, 2], equal=[[0, 2], [3, '1']], parts=[], head=[0], kinds=['U'])
        simple = node | dict(sources=['r'], widths=[2], equal=[[1, '1']])
        proof, identity = cli_cq.plan((1, 2), [node], self.cache)
        self.assertIsNone(proof)
        self.assertTrue(identity)
        self.assertEqual(cli_cq.plan((1, 2), [simple], self.cache)[1], identity)
