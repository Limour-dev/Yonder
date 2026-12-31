"""Regression checks for static impact selection, without executing the sources."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests import ROOT, __main__ as runner
from tests.dependencies import SCRIPTS, callers
from tests.plan import partition, shards


class Selection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reverse = callers(ROOT)

    def test_bridge_is_an_independent_test_area(self):
        area = self.select('tests/bridge')
        self.assertIn('tests.bridge.test_runtime', area)
        self.assertIn('tests.bridge.test_calculator', area)
        self.assertIn('tests.bridge.test_calculator', self.select('bridge/protocol.py'))
        self.assertNotIn('tests.bridge.test_runtime', self.select('yonder/social.py'))

    def select(self, path):
        return runner.selection(path, path, self.reverse)

    def test_new_package_and_lazy_imports(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            sources = {
                'yonder/__init__.py': '',
                'yonder/data.py': 'raise AssertionError()',
                f'{SCRIPTS}/__init__.py': '',
                f'{SCRIPTS}/data.py': 'raise AssertionError()',
                f'{SCRIPTS}/views/__init__.py': 'from .page import draw',
                f'{SCRIPTS}/views/page.py': 'def draw():\n    from .. import data as source',
                f'{SCRIPTS}/entry.py': 'from scripts.views import draw',
                'tests/helper.py': 'from skills.yonder.scripts import entry',
                'tests/api/test_view.py': 'from .. import helper',
                'tests/api/test_server.py': 'import yonder.data',
            }
            for name, text in sources.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            reverse = callers(root)
            self.assertEqual(reverse['yonder/data.py'], {'tests/api/test_server.py'})
            self.assertEqual(reverse[f'{SCRIPTS}/data.py'], {f'{SCRIPTS}/views/page.py'})
            self.assertIn(f'{SCRIPTS}/views/page.py', reverse[f'{SCRIPTS}/views/__init__.py'])
            with patch.object(runner, 'MODULES', {'tests/api/test_view.py': 'tests.api.test_view'}):
                result = runner.selection(f'{SCRIPTS}/data.py', 'change', reverse)
            self.assertEqual(result['tests.api.test_view'], ' -> '.join([
                'change', f'{SCRIPTS}/views/page.py', f'{SCRIPTS}/views/__init__.py',
                f'{SCRIPTS}/entry.py', 'tests/helper.py', 'tests/api/test_view.py']))

    def test_skill_renderer_does_not_reach_plain_cli(self):
        presentation = self.select(f'{SCRIPTS}/scene/home.py')
        self.assertIn('scene/__init__.py', presentation['tests.skills.yonder.test_cli_objects'])
        self.assertIn('tests.skills.habitat.test_resident', presentation)
        self.assertNotIn('tests.skills.yonder.test_cli', presentation)
        self.assertNotIn('tests.integration.test_restart', presentation)
        self.assertIn('tests.skills.habitat.test_agent_cooperation',
                      self.select('tests/skills/habitat/test_resident.py'))

    def test_skill_areas_and_nested_targets(self):
        yonder = self.select('tests/skills/yonder')
        habitat = self.select('tests/skills/habitat')
        self.assertIn('tests.skills.yonder.test_cli', yonder)
        self.assertIn('tests.skills.habitat.test_resident', habitat)
        self.assertEqual(yonder.keys() | habitat.keys(), self.select('tests/skills').keys())
        self.assertEqual(set(partition(yonder | habitat, 'fast')), {
            'tests.skills.yonder.test_dependencies.Dependencies',
            'tests.skills.habitat.test_dependencies.Dependencies',
        })

    def test_shared_and_unresolved_changes(self):
        for path in ('yonder/store.py', 'yonder/objects.py', 'yonder/access.py', 'yonder/transitions.py',
                     'yonder/audit_execution.py', 'unknown.file'):
            with self.subTest(path=path):
                self.assertEqual(self.select(path).keys(), runner.ALL)
        with patch.object(runner, 'callers', side_effect=SyntaxError('broken')):
            self.assertEqual(runner.affected(['yonder/broken.py']), runner.ALL)

    def test_rename_keeps_old_boundary(self):
        with patch.object(runner.subprocess, 'check_output', side_effect=[b'yonder/removed.py\0', b'new.py\0']) as git:
            paths = runner.changed('HEAD')
        self.assertIn('--no-renames', git.call_args_list[0].args[0])
        self.assertEqual(paths, {'yonder/removed.py', 'new.py'})
        self.assertEqual(self.select('yonder/removed.py').keys(), runner.ALL)

    def test_domain_layers_and_parent_folding(self):
        module = 'tests.integration.test_openapi'
        with patch.object(runner, 'callers', return_value=self.reverse):
            selected = runner.reasons([module], ['runner'])
        self.assertNotIn(module + '.Contract', selected)
        self.assertIn('domain:runner -> ' + module + '.Contract', selected[module])
        fast = partition(selected, 'fast')
        self.assertIn('tests.integration.test_selection.Selection', fast)
        integration = partition(selected, 'integration')
        self.assertIn((module,), shards(integration))
        self.assertTrue(fast.keys().isdisjoint(integration))
