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
    def test_timer_and_appointment_without_yonder(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        installed = root / 'skills' / 'habitat'
        shutil.copytree(SKILL, installed, ignore=shutil.ignore_patterns('__pycache__'))
        home, project = root / 'private home', root / 'project'
        home.mkdir(mode=0o700)
        project.mkdir()
        harness = root / 'pi'
        harness.write_text('''#!/bin/sh
set -eu
test -z "${YONDER_KEY-}${YONDER_PORT-}${YONDER_HOME-}"
"$HABITAT_SKILL/habitat" schedule 900
printf '%s' "$*" > prompt
''')
        harness.chmod(0o700)
        env = dict(HOME=str(root), HABITAT_HOME=str(home), PATH=os.pathsep.join(
            [str(root), str(Path(sys.executable).parent), os.defpath]), YONDER_PORT='1234')

        def run(*args, success=True):
            result = subprocess.run([installed / 'habitat', *args], cwd=project, env=env,
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode == 0, success, result.stderr)
            return result.stdout.strip()

        run('init', '--workspace', project, '--harness', 'pi')
        run('check')
        self.assertEqual(run('tick'), b'idle')
        run('resume')
        self.assertEqual(run('tick'), b'ok')
        self.assertNotIn('yonder', (project / 'prompt').read_text().lower())
        status = json.loads(run('status'))
        self.assertEqual((status['used'], status['early']), (1, 1))
        run('cancel', success=False)
        run('listen', success=False)
        env['YONDER_HOME'] = str(home)
        run('tick', success=False)
        del env['HABITAT_HOME']
        run('init', '--workspace', project, '--harness', 'pi', success=False)
        self.assertFalse((root / '.yonder').exists())
