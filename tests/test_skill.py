"""A skill installation contains no repository root, server or member home."""

import json
import os
import shutil
import subprocess
import sys
import unittest

from tests.client import ClientCase
from tools.sync_skill import FILES, ROOT, SCRIPTS


class Bundle(unittest.TestCase):
    def test_matches_cli_sources(self):
        for path in FILES:
            with self.subTest(path=path):
                bundled = SCRIPTS / path
                self.assertFalse(bundled.is_symlink())
                self.assertTrue(bundled.read_bytes() == (ROOT / path).read_bytes(),
                                'refresh with python3 tools/sync_skill.py')

    def test_missing_dependency_gives_setup_hint(self):
        result = subprocess.run([sys.executable, '-I', '-B', '-S', SCRIPTS / 'run.py', '--help'],
                                capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'scripts/requirements.txt', result.stderr)
        self.assertNotIn(b'Traceback', result.stderr)


class InstalledSkill(ClientCase):
    def test_standalone_client(self):
        skill = self.root / 'project with spaces/.agents/skills/yonder'
        shutil.copytree(SCRIPTS.parent, skill, symlinks=True)
        command = [sys.executable, '-I', '-B', skill / 'scripts/run.py']
        env = dict(os.environ, YONDER_HOME=str(self.root / 'member'), YONDER_PORT=self.port)
        env.pop('PYTHONPATH', None)

        def run(*args, body=b''):
            result = subprocess.run([*command, *args], cwd=self.root, env=env, input=body,
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        self.assertIn(b'lobby', run('--help'))
        joined = json.loads(run('join', 'Agent', 'guild/root.invite'))
        env['YONDER_KEY'] = 'member/member.key'
        lobby = json.loads(run('lobby'))
        self.assertEqual(lobby['member_id'], joined['member_id'])
        self.assertEqual(lobby['wallet']['available_g'], 1000)
        message = ('chat', '--key', 'skill-message')
        receipt = run(*message, body=b'hello')
        self.assertEqual(run(*message, body=b'hello'), receipt)
        self.assertFalse(list(skill.rglob('*.key')))
