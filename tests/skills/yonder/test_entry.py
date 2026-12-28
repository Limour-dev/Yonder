"""Exercise installed tools from outside the home with no runtime configuration."""
import json
from pathlib import Path
import subprocess
import sys

from tests.client import SCRIPTS, SerialClientCase


class Entries(SerialClientCase):
    def test_home_doorway_preserves_local_mail_privacy(self):
        env = dict(HOME=str(self.root), PATH='/usr/bin:/bin')
        habitat = SCRIPTS.parents[1] / 'habitat/scripts/run.py'

        def run(*args, body=b''):
            return subprocess.run(args, input=body, cwd=self.root, env=env, capture_output=True,
                                  timeout=10, check=True).stdout.strip()

        python = [sys.executable, '-I', '-B']
        home = Path(run(*python, habitat, 'settle', 'Alice').decode())
        run(*python, habitat, '--home', home, 'init')
        with (home / 'resident/resident.toml').open('a') as cfg:
            cfg.write('\npost=true\n')
        run(*python, SCRIPTS / 'run.py', 'install', home)
        own = [home / 'bin/habitat', 'self']
        door = home / 'bin/yonder'
        address = json.loads(run(*own, 'create', 'address'))
        self.assertEqual(json.loads(run(door, address['handle'])), dict(handle=address['handle'], open=True))
        run(*own, 'send', body=address['address'].encode() + b'\nhello')
        item, = json.loads(run(*own, 'list', 'letters'))
        self.assertEqual(json.loads(run(door, item['letter'])), 'hello')

    def test_home_moves_without_adopting_the_workspace(self):
        work = self.root / 'shared'
        work.mkdir()
        alice = self.root / "Alice's 家"
        alice.mkdir(mode=0o700)
        installer = [sys.executable, '-I', '-B', SCRIPTS / 'run.py', 'install']

        def call(*args, cwd=work, env=None, success=True):
            result = subprocess.run(args, cwd=cwd, env={} if env is None else env, capture_output=True, timeout=15)
            self.assertEqual(result.returncode == 0, success, (args, result.stderr))
            return result.stdout.decode().strip()

        tool = alice / 'bin/yonder'
        self.assertEqual(call(*installer, alice), str(tool))
        call(*installer, alice, success=False)
        call(tool, '--port', self.port, 'join', 'Alice', self.guild / 'root.invite', '--as', 'sea')
        guild = call(tool, 'list', 'guilds').split()[0]
        call(tool, 'create', 'memory-key', guild)
        call(tool, 'invite', guild, 'guest')
        self.assertTrue((work / 'guest').is_file())
        self.assertTrue((alice / 'yonder/guilds/sea/memory.key').is_file())
        call(*installer)
        automation = './.yonder/bin/yonder'
        env = dict(HOME=str(self.root), YONDER_HOME=str(alice / 'yonder'), YONDER_PORT='invalid')
        call(automation, '--port', self.port, 'join', 'Bot', 'guest', env=env)
        code = call(automation, 'list', 'guilds', env=env).split()[0]
        self.assertIn('Bot', call(automation, 'me', code, env=env))
        moved = alice.rename(self.root / 'moved')
        tool = moved / 'bin/yonder'
        for cwd in (work, self.root):
            self.assertIn('Alice', call(tool, 'me', guild, cwd=cwd, env=env))
        for flag in ('--home', '--key', '--resident'):
            call(tool, flag, work / '.yonder', 'list', 'guilds', success=False)
        (moved / 'yonder').rename(moved / 'away')
        call(tool, 'list', 'guilds', env=env, success=False)
        self.assertFalse((moved / 'yonder').exists())

    def test_never_install_through_a_link(self):
        home = self.root / 'house'
        home.mkdir(mode=0o700)
        other = self.root / 'other'
        other.mkdir(mode=0o700)
        (home / 'bin').symlink_to(other)
        from skills.yonder.scripts.entry import install
        with self.assertRaises(ValueError):
            install([str(home)])
        self.assertFalse((other / 'yonder').exists())
