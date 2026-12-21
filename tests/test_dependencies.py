"""Check the production import graph and the corresponding regression boundaries."""

import unittest

from tests import __main__ as runner
from tests.dependencies import PORTS, check, imports, sources


class Dependencies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = {name: imports(name, text) for name, text in sources(runner.ROOT)}
        cls.shipped = {path[:-3].replace('/', '.') for path in runner.SKILL_FILES if path.endswith('.py')}

    def test_production_graph(self):
        check(self.graph, self.shipped)
        self.assertLessEqual(self.shipped, self.graph.keys())
        # Don't accumulate stale permissions when a consumer drops an import.
        for caller, ports in PORTS.items():
            edges = self.graph['yonder.' + caller]
            for owner, permitted in ports.items():
                with self.subTest(caller=caller, owner=owner):
                    self.assertEqual(edges.get('yonder.' + owner), set(permitted.split()))

    def test_forbidden_edges_and_cycles(self):
        for expected, files in (
            ('forbidden dependency', {'yonder.kernel': 'from . import library', 'yonder.library': ''}),
            ('forbidden dependency', {'yonder.memory': 'from yonder.service import execute', 'yonder.service': ''}),
            ('forbidden dependency', {'yonder.audit': 'from .settlement import allocation', 'yonder.settlement': ''}),
            ('outside interface', {'yonder.audit_execution': 'from .transitions import advance as x', 'yonder.transitions': ''}),
            ('outside interface', {'yonder.dashboard': 'import yonder.library as lib\nlib.mutate()', 'yonder.library': ''}),
            ('private', {'yonder.library': 'from .discussion_inbox import _hidden', 'yonder.discussion_inbox': ''}),
            ('cycle', {'yonder.store': 'def snapshot():\n    from . import audit', 'yonder.audit': 'from .store import wallet'}),
            ('cycle', {'residency.clock': 'from . import harness', 'residency.harness': 'from .clock import state'}),
            ('non-policy', {'residency.policy': 'def decide():\n    import time'}),
            ('reverse import', {'residency.listener': 'from resident import main', 'resident': ''}),
            ('not shipped', {'yonder.cli_tasks': 'from .contracts import validate', 'yonder.contracts': ''}),
            ('forbidden dependency', {'yonder.transport': 'from .cli_output import summary', 'yonder.cli_output': ''}),
            ('unclassified', {'yonder.new': ''}),
        ):
            with self.subTest(files=files), self.assertRaisesRegex(ValueError, expected):
                check({name: imports(name, text) for name, text in files.items()}, self.shipped)

    def test_consumers_have_regression_coverage(self):
        # Require the actual edge and the consumer's scenario, not an unrelated
        # top-level suite or an exact spelling of a folded parent test target.
        for caller, provider, required, unrelated in (
            ('social', 'attempts', 'social', 'memory'),
            ('dashboard', 'library', 'members', 'backup'),
            ('dashboard', 'handoffs', 'service', 'archive'),
            ('wait_sources', 'spaces', 'resident.Listener', 'recovery'),
            ('delegation', 'moderation', 'delegation', 'archive'),
            ('board', 'disputes', 'opportunities', 'memory'),
            ('history', 'attempts', 'income', 'memory'),
            ('economy', 'history', 'collective.ReadingPack', 'archive'),
            ('inspection', 'attempts', 'recovery.NodeRecovery', 'archive'),
            ('transitions', 'bounties', 'recovery.EncryptedRecovery.test_restore_node_key_before_bounty_refund', 'skill'),
            ('cli_pages', 'cli_tasks', 'cli_units.Pages', 'memory'),
        ):
            with self.subTest(caller=caller, provider=provider):
                self.assertIn('yonder.' + provider, self.graph['yonder.' + caller])
                selected = runner.affected([f'yonder/{provider}.py'])
                self.assertIn('tests.test_dependencies', selected)
                target = 'tests.test_' + required
                self.assertTrue(any(target == t or target.startswith(t + '.') for t in selected), target)
                self.assertFalse(any(t.split('.')[1] == 'test_' + unrelated for t in selected), unrelated)

    def test_shared_and_unclassified_sources_stay_conservative(self):
        for module in ('kernel', 'store', 'snapshots', 'genesis', 'audit', 'unknown'):
            self.assertEqual(runner.affected([f'yonder/{module}.py']), runner.ALL)
