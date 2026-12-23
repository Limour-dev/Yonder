"""Check the standalone Skill's import graph."""

import unittest

from tests import __main__ as runner
from tests.dependencies import check, graph


class Dependencies(unittest.TestCase):
    def test_standalone_skill(self):
        skill = graph(runner.ROOT, skill=True)
        check(skill)
        self.assertIn('yonder.__main__', skill)
        self.assertNotIn('yonder.server', skill)
