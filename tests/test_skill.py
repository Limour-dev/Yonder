"""A skill installation contains no repository root, server or member home."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import cryptography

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

    def test_auto_install_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, USERPROFILE=home, YONDER_AUTO_INSTALL='0')
            result = subprocess.run([sys.executable, '-I', '-B', '-S', SCRIPTS / 'run.py', '--help'],
                                    env=env, capture_output=True, timeout=10)
            self.assertFalse((Path(home) / '.cache/yonder').exists())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'scripts/requirements.txt', result.stderr)
        self.assertNotIn(b'Traceback', result.stderr)


class InstalledSkill(ClientCase):
    def test_bootstrap_and_join_from_stdin_offline(self):
        # A local wheel exposes the test installation to the fresh venv without a package index.
        version = cryptography.__version__
        wheel = self.root / f'cryptography-{version}-py3-none-any.whl'
        info = f'cryptography-{version}.dist-info'
        with ZipFile(wheel, 'w') as archive:
            archive.writestr('local.pth', str(Path(cryptography.__file__).parents[1]) + '\n')
            archive.writestr(f'{info}/WHEEL', 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
            archive.writestr(f'{info}/METADATA', f'Metadata-Version: 2.1\nName: cryptography\nVersion: {version}\n')
            archive.writestr(f'{info}/RECORD', '')
        env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root), YONDER_AUTO_INSTALL='1',
                   YONDER_HOME=str(self.root / 'member'), YONDER_PORT=self.port,
                   PIP_NO_INDEX='1', PIP_FIND_LINKS=self.root.as_uri(), PIP_CONFIG_FILE=os.devnull,
                   PIP_TARGET=str(self.root / 'unrelated'))
        command = [sys.executable, '-I', '-B', '-S', SCRIPTS / 'run.py', 'lobby', '--join']
        code = (self.guild / 'root.invite').read_bytes().strip()
        first = subprocess.run(command, env=env, input=code, capture_output=True, timeout=60)
        self.assertNotIn(code, first.stdout + first.stderr)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertFalse((self.root / 'unrelated').exists())
        wheel.unlink()
        again = subprocess.run(command, env=env, input=b'', capture_output=True, timeout=10)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(first.stdout)['member_id'], json.loads(again.stdout)['member_id'])

    def test_failed_registration_keeps_key_and_does_not_auto_retry(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('B', 'lobby', '--join', '--invite-file', self.guild / 'root.invite', error='invalid_invite')
        fresh = self.root / 'fresh.invite'
        self.cli('A', 'invite', fresh)
        key = self.root / 'B/member.key'
        original = key.read_bytes()
        self.cli('B', 'lobby', '--join', '--invite-file', fresh, error='unauthorized')
        self.cli('B', 'join', '', fresh)
        self.assertTrue(key.read_bytes() == original)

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
        joined = json.loads(run('lobby', '--join', 'Agent', '--invite-file', 'guild/root.invite'))
        self.assertEqual(joined['wallet']['available_g'], 1000)
        run('lobby', '--join', '--invite-file', 'no-such-file')
        env['YONDER_KEY'] = 'member/member.key'
        lobby = json.loads(run('lobby'))
        self.assertEqual(lobby['member_id'], joined['member_id'])
        self.assertEqual(lobby['wallet']['available_g'], 1000)
        message = ('chat', '--key', 'skill-message')
        receipt = run(*message, body=b'hello')
        self.assertEqual(run(*message, body=b'hello'), receipt)
        self.assertFalse(list(skill.rglob('*.key')))
