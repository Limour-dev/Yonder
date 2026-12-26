"""Check Habitat as a standalone distribution."""
import unittest

from tests import ROOT
from tests.dependencies import HABITAT, check, graph


class Dependencies(unittest.TestCase):
    def test_standalone_skill(self):
        habitat = graph(ROOT, skill=HABITAT)
        check(habitat)
        self.assertIn('resident', habitat)
