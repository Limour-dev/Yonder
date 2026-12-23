"""Check the server's production import graph and its allowed interfaces."""

import unittest

from tests import __main__ as runner
from tests.dependencies import PORTS, check, graph


class Dependencies(unittest.TestCase):
    def test_production_graph(self):
        server = graph(runner.ROOT)
        check(server)
        self.assertNotIn('yonder.__main__', server)
        # Don't accumulate stale permissions when a consumer drops an import.
        for caller, ports in PORTS.items():
            edges = server['yonder.' + caller]
            for owner, permitted in ports.items():
                with self.subTest(caller=caller, owner=owner):
                    self.assertEqual(edges.get('yonder.' + owner), set(permitted.split()))
