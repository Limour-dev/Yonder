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
from tests.skills.habitat.web import pi_web


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class Habitat(unittest.TestCase):
    def setUp(self):
        self.root = root = Path(self.enterContext(TemporaryDirectory()))
        installed = root / 'skills' / 'habitat'
        shutil.copytree(SKILL, installed, ignore=shutil.ignore_patterns('__pycache__'))
        self.project = root / 'project'
        self.project.mkdir()
        self.env = dict(HOME=str(root), PATH=os.pathsep.join([str(root), str(Path(sys.executable).parent), os.defpath]))
        self.entry = installed / 'habitat'

    def cli(self, *args, success=True, body=b''):
        result = subprocess.run([self.entry, *args], cwd=self.project, env=self.env, input=body,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout.strip()

    def settle(self, name, grants=''):
        home = Path(self.cli('settle', name).decode())
        self.env['HABITAT_HOME'] = str(home)
        self.cli('init')
        with (home / 'resident/resident.toml').open('a') as cfg:
            cfg.write(grants)
        return home

    def test_installed_backend_contract(self):
        # A non-HTTP backend in the test Skill copy knows neither the worker
        # protocol nor how a greeting or receipt is assembled.
        scripts = self.entry.parent / 'scripts'
        (scripts / 'local.py').write_text('''
import json
import os


def configure(root):
    return (root / 'destination').read_text()


def probe(root, target):
    assert 'HABITAT_PROMPT' not in os.environ
    if target == 'move':
        (root / 'destination').write_text('ready')
        return 'ready'
    return target


def deliver(root, target, *, cwd, prompt, wait):
    assert target == 'ready'
    assert not {'YONDER_DELIVERY', 'YONDER_HOME', 'HABITAT_PROMPT', 'UNRELATED'} & os.environ.keys()
    with (root / 'turns').open('a') as stream:
        print(json.dumps([str(cwd), prompt, wait]), file=stream)
''')
        with (scripts / 'residency/delivery.py').open('a') as registry:
            registry.write("\nfrom .. import local\nBACKENDS['local'] = local\n")
        home = self.settle('Alice')
        root = home / 'resident'
        selector = root / 'backend'
        selector.write_text('local\n')
        selector.chmod(0o600)
        target, turns = root / 'destination', root / 'turns'
        target.write_text('busy')
        self.env.update(YONDER_DELIVERY='stale', UNRELATED='private')
        run = self.cli
        with pi_web(root) as (_, calls):
            self.assertIn(b'local not contacted', run('check'))
            run('resume')
            before = run('status')
            self.assertEqual(run('tick'), b'backend_busy')
            target.write_text('accepted')  # Not a valid probe result.
            self.assertEqual(run('visit', 'Alice', success=False), b'backend_unknown')
            target.write_text('move')
            self.assertEqual(run('tick'), b'idle')
            self.assertFalse(turns.exists())
            self.assertEqual(run('visit', 'Alice', '--workspace', self.project), b'accepted')
            self.assertEqual(run('status'), before)
            self.assertEqual(run('tick'), b'ok')
            self.assertFalse(calls)
        visit, wake = map(json.loads, turns.read_text().splitlines())
        self.assertEqual((visit[0], visit[2]), (str(self.project), False))
        self.assertEqual((wake[0], wake[2]), (str(home), True))
        self.assertIn('拜访', visit[1])
        self.assertIn('定时唤醒', wake[1])
        for _, prompt, _ in (visit, wake):
            self.assertIn(str(home), prompt)
            self.assertNotIn('stale', prompt)

    def test_backend_selection_is_host_only(self):
        home = self.settle('Alice')
        root = home / 'resident'
        selector = root / 'backend'
        with pi_web(root) as (_, calls):
            selector.write_text('../project')
            selector.chmod(0o600)
            self.cli('check', success=False)
            self.cli('visit', 'Alice', success=False)
            selector.write_text('pi-web')
            selector.chmod(0o644)
            self.cli('check', success=False)
            selector.unlink()
            decoy = self.project / 'backend'
            decoy.write_text('pi-web')
            decoy.chmod(0o600)
            selector.symlink_to(decoy)
            self.cli('visit', 'Alice', success=False)
            self.assertFalse(calls)

    def test_empty_home_and_a_day_off(self):
        home = self.settle('Birch', 'model="local"\ntools=["reader"]\ndaily_limit=1\n')
        (home / 'yesterday').write_text('first snow')
        run = self.cli
        now = json.loads(run('self', 'conditions'))['now']
        run('resume')
        seen = []

        def arrive(body):
            seen.append(Path(body['cwd'], 'yesterday').read_text())
            run('self', 'plan', '--after', '5')

        with pi_web(home / 'resident', arrive) as (_, calls):
            run('self', 'plan', '--quiet-until', str(now + 600))
            self.assertEqual(run('tick'), b'idle')
            self.assertEqual(run('visit', 'Birch', success=False), b'quiet')
            run('self', 'plan', '--sleep')
            self.assertEqual(run('tick'), b'idle')
            self.assertFalse(calls)
            run('self', 'plan')
            self.assertEqual(run('tick'), b'ok')
            self.assertEqual(seen, ['first snow'])
            prompt, = [c[2]['message'] for c in calls if c[0] == '/api/agent/new']
            self.assertNotIn('snow', prompt)
            self.assertNotIn('yesterday', prompt)
        conditions = json.loads(run('self', 'conditions'))
        self.assertEqual(conditions['tools'], ['reader'])
        self.assertEqual(conditions['timer'], conditions['plan']['at'])
        self.assertGreater(conditions['eligible_at'], conditions['timer'])
        self.assertEqual(conditions['used_today'], 1)
        self.assertEqual(run('tick'), b'idle')

    def test_voluntary_return_address(self):
        run = self.cli
        alice = self.settle('Alice', 'post=true\n')
        first, other = [json.loads(run('self', 'address')) for _ in range(2)]
        self.assertNotEqual(first, other)
        letter = (first['address'] + '\nfirst snow').encode()
        bob = self.settle('Bob', 'post=true\n')
        with pi_web(alice / 'resident') as (_, calls):
            run('self', 'send', body=letter)
            run('self', 'close', first['handle'], success=False)
            self.assertEqual(json.loads(run('self', 'inbox')), [])
            self.env['HABITAT_HOME'] = str(alice)
            item, = json.loads(run('self', 'inbox'))
            self.assertNotIn('snow', str(item))
            run('self', 'close', first['handle'])
            self.assertEqual(json.loads(run('self', 'read', item['letter'])), 'first snow')
            self.assertEqual(json.loads(run('self', 'addresses')), [other['handle']])
            self.env['HABITAT_HOME'] = str(bob)
            cfg = alice / 'resident/resident.toml'
            run('self', 'send', body=letter, success=False)
            cfg.write_text(cfg.read_text().replace('post=true', 'post=false'))
            run('self', 'send', body=(other['address'] + '\ntest').encode(), success=False)
            run('self', 'read', item['letter'], success=False)
            self.assertFalse(calls)

    def test_choice_not_a_grant(self):
        run = self.cli
        home = self.settle('Alice', f'[projects]\nsea="{self.project}"\n')
        run('self', 'address', success=False)
        run('self', 'plan', '--on', 'unlisted', success=False)
        run('self', 'project', self.project, success=False)
        run('self', 'request', body=b'Could Birch settle here?')
        self.assertEqual(run('residents'), b'Alice')
        self.assertEqual(json.loads(run('request')), 'Could Birch settle here?')
        guest = Path(run('settle', 'Birch').decode())
        self.assertFalse(list((guest / 'resident').iterdir()))
        self.assertNotIn(str(self.project), run('self', 'conditions').decode())
        run('self', 'project', 'sea')
        run('resume')
        with pi_web(home / 'resident') as (_, calls):
            self.assertEqual(run('tick'), b'ok')
            body, = [c[2] for c in calls if c[0] == '/api/agent/new']
            self.assertEqual(body['cwd'], str(self.project))
            self.assertNotIn('Birch', body['message'])
        run('self', 'project')
        self.assertIsNone(json.loads(run('self', 'conditions'))['project'])

    def test_settle_and_meet_again(self):
        run = self.cli
        base = self.root / '.habitat'
        self.assertEqual(run('residents'), b'')
        self.assertFalse(base.exists())
        self.env.update(YONDER_HOME='/unavailable', HABITAT_HOME='/unavailable', YONDER_DELIVERY='stale')
        alice = base / '白桦'
        self.assertEqual(run('settle', '白桦').decode(), str(alice))
        private = alice / 'resident'
        for directory in (base, alice, private):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(list(private.iterdir()), [])
        letter = alice / '冬天' / '第一场雪'
        letter.parent.mkdir()
        letter.write_text('给明天的我')
        run('settle', '白桦', success=False)
        run('settle', 'Bob 🌙')
        self.assertEqual(run('residents').decode().splitlines(), ['Bob 🌙', '白桦'])
        with pi_web(private) as (web, calls):
            web.turn = []  # Wait only for acceptance; the visitor continues in the web UI.
            for where, args in [(self.project, ('--workspace', self.project)), (alice, ())]:
                self.assertEqual(run('visit', '白桦', *args), b'accepted')
                _, auth, body = calls[-1]
                self.assertEqual(auth, 'Basic cGk6dGVzdA==')
                self.assertEqual(body['cwd'], str(where))
                self.assertIn(str(alice), body['message'])
                for secret in ('冬天', '给明天的我', 'bob', 'stale', 'yonder'):
                    self.assertNotIn(secret, body['message'].lower())
        self.assertFalse((private / 'clock.db').exists())
        self.assertEqual(letter.read_text(), '给明天的我')

    def test_keep_homes_separate(self):
        run = self.cli
        base = self.root / '.habitat'
        base.symlink_to(self.project)
        run('settle', 'Alice', success=False)
        base.unlink()
        for bad in ('..', '../escape', 'Alice/Bob', str(self.root / 'escape')):
            run('settle', bad, success=False)
        run('settle', 'Alice')
        home = base / 'Alice'
        (base / 'Bob').symlink_to(home)
        with pi_web(home / 'resident') as (web, calls):
            run('visit', 'Bob', success=False)
            run('visit', 'Alice', '--workspace', base / 'Bob', success=False)
            home.chmod(0o755)
            self.assertEqual(run('residents'), b'')
            run('visit', 'Alice', success=False)
            self.assertFalse(calls)

    def test_visit_with_optional_clock(self):
        run = self.cli
        home = Path(run('settle', 'Alice').decode())
        self.env['HABITAT_HOME'] = str(home)
        run('init', '--workspace', self.project)
        run('init', '--workspace', self.project, success=False)
        before = run('status')
        with pi_web(home / 'resident') as (web, calls):
            import fcntl
            with (home / 'resident/clock.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                run('visit', 'Alice', success=False)
                self.assertFalse(calls)
            web.running = (200, web.idle | {'runningSessionIds': ['manual']})
            self.assertEqual(run('visit', 'Alice', success=False), b'backend_busy')
            web.running = (200, web.idle)
            web.acceptance = {'success': True}  # Ambiguous; don't resubmit or guess success.
            run('visit', 'Alice', success=False)
            self.assertEqual(sum(c[0] == '/api/agent/new' for c in calls), 1)
        with pi_web(home / 'resident') as (web, calls):
            self.assertEqual(run('visit', 'Alice'), b'accepted')
        self.assertEqual(run('status'), before)
        with pi_web(home / 'resident') as (web, calls):
            run('resume')
            self.assertEqual(run('tick'), b'ok')
            body, = [c[2] for c in calls if c[0] == '/api/agent/new']
            self.assertEqual(body['cwd'], str(self.project))
            self.assertIn(str(home), body['message'])

    def test_timer_without_yonder(self):
        root, project, env, run = self.root, self.project, self.env, self.cli
        home = root / 'private home'
        home.mkdir(mode=0o700)
        env.update(HABITAT_HOME=str(home), YONDER_PORT='1234')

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
            self.assertEqual(run('tick'), b'backend_unknown')
            self.assertFalse(web.received.is_set())
        self.assertEqual(run('tick'), b'backend_unknown')  # Connection refused.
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
