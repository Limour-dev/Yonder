"""Check the standalone Skill's import graph."""

import unittest

from tests import ROOT
from tests.dependencies import HABITAT, check, graph


class Dependencies(unittest.TestCase):
    def test_standalone_skill(self):
        skill = graph(ROOT, skill=True)
        check(skill)
        self.assertIn('client.__main__', skill)
        self.assertNotIn('client.server', skill)

        habitat = graph(ROOT, skill=HABITAT)
        check(habitat)
        self.assertIn('resident', habitat)
        self.assertNotIn('resident', skill)

    def test_transport_uses_published_paths(self):
        for path in (ROOT / 'skills/yonder/scripts').rglob('*.py'):
            if path.name != 'api_generated.py':
                self.assertNotRegex(path.read_text(), r'''['"]/(?:v1/|rpc\b)''', str(path))
