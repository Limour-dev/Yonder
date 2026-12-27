"""A standalone Habitat installation does not require a guild or third-party packages."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from skills.habitat.scripts.residency.settings import SKILL


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class Habitat(unittest.TestCase):
    def test_timer_without_yonder(self):
        from tests.skills.habitat.web import pi_web
        root = Path(self.enterContext(TemporaryDirectory()))
        installed = root / 'skills' / 'habitat'
        shutil.copytree(SKILL, installed, ignore=shutil.ignore_patterns('__pycache__'))
        home, project = root / 'private home', root / 'project'
        home.mkdir(mode=0o700)
        project.mkdir()
        env = dict(HOME=str(root), HABITAT_HOME=str(home), PATH=os.pathsep.join(
            [str(root), str(Path(sys.executable).parent), os.defpath]), YONDER_PORT='1234')

        def run(*args, success=True):
            result = subprocess.run([installed / 'habitat', *args], cwd=project, env=env,
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode == 0, success, result.stderr)
            return result.stdout.strip()

        run('init', '--workspace', project)
        private = home / 'resident'
        cfg = private / 'resident.toml'
        original = cfg.read_text()
        cfg.write_text(original.replace('format = 3', 'format = 2') + 'command = ["pi"]\n')
        run('resume', success=False)
        cfg.write_text(original)
        run('check')
        self.assertEqual(run('tick'), b'idle')
        run('resume')
        with pi_web(private) as (web, calls):
            web.authenticated = False
            self.assertEqual(run('tick'), b'web_unknown')
            self.assertFalse(web.received.is_set())
        self.assertEqual(run('tick'), b'web_unknown')  # Connection refused.
        self.assertEqual(json.loads(run('status'))['used'], 0)
        with pi_web(private) as (web, calls):
            self.assertEqual(run('tick'), b'ok')
            body, = [c[2] for c in calls if c[0] == '/api/agent/new']
            self.assertEqual(body['cwd'], str(project))
            self.assertNotIn('yonder', body['message'].lower())
            self.assertEqual(json.loads(run('status'))['used'], 1)
        run('listen', success=False)
        env['YONDER_HOME'] = str(home)
        run('tick', success=False)
        del env['HABITAT_HOME']
        run('init', '--workspace', project, success=False)
        self.assertFalse((root / '.yonder').exists())
