"""Logical shapes only: the installed client has no node implementation."""
from pathlib import Path
from random import Random
import shutil
import subprocess
import sys
import tempfile
from time import monotonic
from unittest import TestCase, skipUnless
from unittest.mock import patch

from skills.yonder.scripts.client import cli_cq, cq_native


class LocalSearch(TestCase):
    def setUp(self):
        self.entries = {}

    def cache(self, key, value=None):
        if value is None:
            return self.entries.get(key)
        self.entries[key] = value

    @patch.object(cq_native, 'library', lambda: None)
    def test_timeout_keeps_verified_steps_and_resumes(self):
        node = dict(sources=['r'] * 3, widths=[2] * 3, equal=[[0, 2], [0, 4]], parts=[], head=[0], kinds=['U'])
        with patch.object(cli_cq, 'monotonic', side_effect=[0, 0, 0, cli_cq.SECONDS, cli_cq.SECONDS]):
            partial = cli_cq.plan((1, 2), [node], self.cache)
        self.assertEqual(partial.reductions, [[0, 1, 0]])
        self.assertIsNone(partial.mathematical_id)
        self.assertIsNone(partial.certificate)
        plan = cli_cq.plan((1, 2), [node], self.cache)
        self.assertEqual(plan.reductions, [[0, 0, 0]])
        self.assertTrue(plan.mathematical_id)
        with patch.object(cli_cq, 'reduce_graph', side_effect=AssertionError('already complete')):
            self.assertEqual(cli_cq.plan((1, 2), [node], self.cache), plan)

    @patch.object(cq_native, 'library', lambda: None)
    def test_slow_dependency_leaves_time_to_fold_the_parent(self):
        child = dict(sources=['r', 'r'], widths=[1, 1], equal=[[0, 1]], parts=[], head=[0], kinds=['U'])
        parent = child | dict(sources=[0] * 70, widths=[1] * 70, equal=[[0, i] for i in range(1, 70)])
        # Both clocks start together. The first check is past the child's share only.
        times = iter([0, 0])
        with patch.object(cli_cq, 'monotonic', side_effect=lambda: next(times, cli_cq.SECONDS * .75)):
            plan = cli_cq.plan((1, 2), [child, parent], self.cache)
        # The child timed out before folding its pair; the parent still folded all 140 leaves.
        self.assertEqual(plan.reductions, [[], [0] * 140])
        self.assertEqual(plan.mathematical_id, cli_cq.plan((1, 2), [child], self.cache).mathematical_id)

    def test_joint_fold_and_label_do_not_recurse_through_unrelated_leaves(self):
        tail = [f't{i}' for i in range(1020)]
        node = dict(sources=['r', 's', 'r', 's', *tail], widths=[1] * 1024,
                    equal=[[0, 1], [2, 3]], parts=[], head=[0], kinds=['U'])
        plan = cli_cq.plan((1, 2), [node], self.cache)
        self.assertEqual(plan.reductions, [[0, 1, 0, 1, *range(4, 1024)]])
        self.assertTrue(plan.mathematical_id)

    def test_joint_fold_preserves_directed_part_tests(self):
        node = dict(sources=['r', 's', 'r', 's'], widths=[2, 1, 2, 1], equal=[[0, 3]],
                    parts=[[1, 2], [4, 5]], head=[0], kinds=['U'])
        plan = cli_cq.plan((1, 2), [node], self.cache)
        self.assertEqual(plan.reductions, [[0, 1, 0, 1]])
        node['parts'][1].reverse()
        reverse = cli_cq.plan((1, 2), [node], self.cache)
        self.assertIsNone(reverse.reductions)
        self.assertNotEqual(reverse.mathematical_id, plan.mathematical_id)

    def test_provenance_anchor_is_not_a_mathematical_constraint(self):
        node = dict(sources=['r', 'r'], widths=[2, 2], equal=[[0, 2], [3, '1']], parts=[], head=[0], kinds=['U'])
        simple = node | dict(sources=['r'], widths=[2], equal=[[1, '1']])
        plan = cli_cq.plan((1, 2), [node], self.cache)
        self.assertIsNone(plan.reductions)
        self.assertEqual(plan.certificate, dict(reductions=[[1, 1]], order=[0]))
        self.assertTrue(plan.mathematical_id)
        self.assertEqual(cli_cq.plan((1, 2), [simple], self.cache).mathematical_id, plan.mathematical_id)

    def test_missing_or_incompatible_library_is_optional(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'libcq.so'
            self.assertIsNone(cq_native.load(path))
            path.write_bytes(b'not a library')
            self.assertIsNone(cq_native.load(path))


@skipUnless(sys.platform == 'linux' and shutil.which('cc'), 'Linux C compiler required')
class NativeSearch(TestCase):
    @classmethod
    def setUpClass(cls):
        # Exercise the checked-out C code even when no release binary is installed.
        temp = cls.enterClassContext(tempfile.TemporaryDirectory())
        path = Path(temp) / 'libcq.so'
        source = Path(cq_native.__file__).parents[1] / 'cq' / 'cq.c'
        subprocess.run(['cc', '-std=c17', '-O2', '-shared', '-fPIC', '-o', path, source], check=True)
        cls.lib = cq_native.load(path)
        if cls.lib is None:
            raise AssertionError('cannot load freshly built CQ library')
        cls.enterClassContext(patch.object(cq_native, 'library', lambda: cls.lib))

    def test_native_matches_python_on_shared_variables_constants_and_ties(self):
        rng = Random(42)
        symbols = [0, 4, 7, 9, 12, 'a', '字']
        for _ in range(100):
            head = tuple(rng.choices(symbols, k=2))
            rows = tuple((rng.choice(('r', 's', 'part')), tuple(rng.choices(symbols, k=2))) for _ in range(12))
            graph = cli_cq.Graph(head, rows, False)
            deadline = monotonic() + 5
            targets = list(range(len(rows)))
            expected = targets.copy()
            for execution in (True, False):
                with patch.object(cq_native, 'library', lambda: None):
                    cli_cq.reduce_graph(graph, expected, deadline, execution=execution)
                self.assertIsNotNone(cq_native.search(head, rows, deadline, targets=targets, execution=execution))
                self.assertEqual(targets, expected)
            with patch.object(cq_native, 'library', lambda: None):
                form = cli_cq.canonical(head, rows, deadline)
            self.assertEqual(cli_cq.canonical(head, rows, deadline), form)

    def test_expired_budget_does_not_restart_or_discard_cached_folds(self):
        rows = (('r', (0,)),) * 8
        targets = [0, 1, 2, 3, 4, 5, 6, 0]
        with self.assertRaises(TimeoutError):
            cq_native.search((0,), rows, monotonic() - .01, targets=targets, execution=True)
        self.assertEqual(targets, [0, 1, 2, 3, 4, 5, 6, 0])
        cq_native.search((0,), rows, monotonic() + 5, targets=targets, execution=True)
        self.assertEqual(targets, [0] * 8)

    def test_invalid_row_shape_or_target_is_rejected(self):
        rows = [('r', (0,))] * 8
        self.assertIsNone(cq_native.search((), rows, monotonic() + 5, targets=[8] * 8))
        rows[-1] = ('r', (0, 1))
        self.assertIsNone(cq_native.search((), rows, monotonic() + 5))
