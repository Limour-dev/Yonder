"""Bridge runs as a standalone client of the exported JSON API."""
import unittest

from tests import ROOT
from tests.dependencies import check, graph


class Dependencies(unittest.TestCase):
    def test_standalone_bridge(self):
        check(graph(ROOT, 'bridge'))

    def test_transport_uses_published_paths(self):
        for path in (ROOT / 'bridge').rglob('*.py'):
            if path.name != 'api.py':
                self.assertNotRegex(path.read_text(), r'''['"]/(?:v1/|rpc\b)''', str(path))
