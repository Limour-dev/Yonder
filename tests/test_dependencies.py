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
