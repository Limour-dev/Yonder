"""The static site must load on its own, without cyclic page initialization."""

from graphlib import TopologicalSorter
import re
import unittest

from tests import ROOT
from tests.web.browser import browser_checks


class Dependencies(unittest.TestCase):
    def test_browser_preview(self):
        chat, = browser_checks(['web/live-chat.js'])
        self.assertIn('tests/web/realtime.mjs', chat)
        self.assertIn('tests/web/journey.mjs', chat)
        static, = browser_checks(['tests/web/static.mjs'])
        self.assertIn('tests/web/static.mjs', static)
        self.assertNotIn('tests/web/journey.mjs', static)
        shared, = browser_checks(['web/unknown.js'])
        self.assertIn('tests/web/smoke.mjs', shared)
        self.assertFalse(list(browser_checks(['yonder/server.py'])))

    def test_page_targets(self):
        web = ROOT / 'web'
        for page in ('index', 'guest'):
            markup = (web / f'{page}.html').read_text(encoding='utf-8')
            ids = re.findall(r'\bid="([^"]+)"', markup)
            self.assertEqual(len(ids), len(set(ids)), page)
            for file in web.glob('*.js'):
                if (file.stem == 'guest') != (page == 'guest'):
                    continue
                source = file.read_text(encoding='utf-8')
                targets = set(re.findall(r"\$\('([\w-]+)'\)", source))
                self.assertEqual(targets.difference(ids), set(), file.name)
        for file in [*web.glob('*.html'), *web.glob('*.css')]:
            source = file.read_text(encoding='utf-8')
            for name in re.findall(r'''["']\./([\w.-]+)(?:#[\w-]+)?["']''', source):
                self.assertTrue((web / name).is_file(), (file.name, name))

    def test_static_modules(self):
        web = ROOT / 'web'
        imports = re.compile(r'''^(?:import|export)\s+(?:[^;]*?\sfrom\s+)?['"]([^'"]+)['"]''', re.M)
        graph = {}
        for file in web.glob('*.js'):
            source = file.read_text(encoding='utf-8')
            if file.name != 'api-generated.js':
                self.assertNotRegex(source, r'''['"`]/(?:v1/|rpc\b)''', file.name)
            targets = imports.findall(source)
            for name in targets:
                self.assertRegex(name, r'^\./[a-z0-9-]+\.js$', file.name)
            graph[file.name] = {name[2:] for name in targets}
        order = list(TopologicalSorter(graph).static_order())
        self.assertEqual(set(order), graph.keys())
        seen = set()

        def visit(module):
            if module not in seen:
                seen.add(module)
                for target in graph[module]:
                    visit(target)

        visit('guest.js')
        self.assertTrue(seen.isdisjoint({'identity.js', 'transport.js', 'runtime.js', 'mldsa.js'}))
        visit('app.js')
        self.assertEqual(seen, graph.keys())
