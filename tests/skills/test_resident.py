"""Real runner processes, isolated loopback guild and fake Harness; no model calls."""
from contextlib import chdir, closing, contextmanager, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from .command import SkillCase
from skills.yonder.scripts import resident
from skills.yonder.scripts.residency import policy, settings


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class ResidentCLI(SkillCase):
    def setUp(self):
        super().setUp()
        # Exercise the bundled client against this guild, with exactly the
        # environment the supervisor selected. External harnesses still run.
        def output(args, paths, extra, *, overrides=None):
            env = resident.harness.environment(paths, extra) | (overrides or {})
            with patch.dict(os.environ, env, clear=True), chdir(paths.home):
                self.assertEqual(args[:4], [sys.executable, '-I', '-B', str(settings.SKILL / 'scripts/run.py')])
                self.assertEqual(args[4], 'resident-snapshot')
                return json.dumps(resident.harness.snapshot_fields(args[5:])).encode()

        self.enterContext(patch.object(resident.harness, 'client_output', output))

    def init_resident(self, env, harness, owner, work):
        paths = resident.MemberPaths.select(None, env['YONDER_KEY'])
        with patch.dict(os.environ, env, clear=True):
            resident.init(paths, harness, owner, str(work))
        home = paths.home / 'resident'
        (home / 'resident.toml').chmod(0o600)
        (home / 'clock.db').chmod(0o600)
        return paths



class ResidentCase(ResidentCLI):
    def setUp(self):
        super().setUp()
        self.base = self.root.resolve()
        self.cli('A', 'join', 'publisher', self.guild / 'root.invite')
        self.env = dict(os.environ, PATH=str(self.base) + os.pathsep + os.defpath,
                        UNRELATED='private', YONDER_MEMORY_KEY=str(self.base / 'private'), EXAMPLE='passed')
        self.env.pop('YONDER_HOME', None)
        self.env.pop('YONDER_PORT', None)
        pi = self.base / 'pi'
        pi.write_text('#!/bin/sh\ntouch calls\n')
        pi.chmod(0o700)

    def setup_home(self, harness):
        invite = self.base / ('invite-' + harness)
        self.cli('A', 'invite', invite)
        me = self.cli(harness + ' user', 'join', harness, invite)
        self.owner = f"{me['guild_id']}:{me['member_id']}"
        member = self.base / (harness + ' user')
        self.env['YONDER_KEY'] = str(member / 'member.key')
        self.home = member / 'resident'
        self.work = self.base / ('workspace ' + harness)
        self.work.mkdir()
        self.config = self.home / 'resident.toml'
        self.paths = self.init_resident(self.env, harness, self.owner, self.work)
        self.clock = sqlite3.connect(self.home / 'clock.db')
        self.clock.row_factory = sqlite3.Row
        self.addCleanup(self.clock.close)

    def status(self):
        return resident.clock.state(self.clock)

    def listen_once(self, expected):
        from skills.yonder.scripts import pi_web

        def probe(paths, db, port, stopping, previous):
            with patch.dict(os.environ, {'YONDER_HOME': str(paths.home)}, clear=True):
                return pi_web.probe(port)

        # Stop at the first real decision, before the listener backs off or parks again.
        result = []
        deadline = time.monotonic() + 5

        def tick(*args, **kwargs):
            result.append(resident.tick(*args, **kwargs))
            return result[0]

        # Poll child exit promptly; keep the real monotonic deadline and process status.
        with (patch.dict(os.environ, self.env),
              patch.object(resident.harness, 'web_probe', probe),
              patch.object(resident.harness, 'time', wraps=time) as timer):
            timer.sleep.side_effect = lambda delay: time.sleep(min(delay, .005))
            resident.listener.listen(self.paths, self.clock, settings.config(self.home),
                                     lambda: bool(result) or time.monotonic() > deadline, tick=tick)
        self.assertEqual(result, [expected])

    def set_clock(self, **values):
        with self.clock:
            fields = ', '.join(f'{name}=?' for name in values)
            self.clock.execute('UPDATE clock SET ' + fields, tuple(values.values()))

    @contextmanager
    def pi_web(self):
        self.setup_home('pi-web')
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

            def do_GET(self):
                calls.append((self.path, self.headers.get('Authorization')))
                if self.path == '/api/web-auth':
                    self.reply(200, {'enabled': True, 'authenticated': self.server.authenticated})
                elif self.path == '/api/agent/running':
                    if not self.server.received.is_set():
                        self.reply(*self.server.running)
                    elif (state := next(self.server.activity, None)) is not None:
                        self.reply(200, state)
                    else:
                        self.server.tracked.set()
                        if self.server.after is not None:  # None drops the connection.
                            self.reply(*self.server.after)
                else:
                    self.send_error(404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append((self.path, self.headers.get('Authorization'), body))
                self.server.activity = iter(self.server.turn)
                self.server.received.set()
                self.reply(200, self.server.acceptance)

        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            server.authenticated = True
            server.idle = dict(runningSessionIds=[], awaitingInputSessionIds=[], subagentsActiveSessionIds=[])
            server.running = (200, server.idle)
            server.received = threading.Event()
            server.acceptance = {'success': True, 'sessionId': 'test'}
            server.turn = [server.idle | {'runningSessionIds': ['test']}]
            server.tracked = threading.Event()
            server.after = (200, server.idle)
            url = self.home / 'pi-web.url'
            url.write_text(f'http://127.0.0.1:{server.server_port}/\n')
            url.chmod(0o600)
            password = self.home / 'pi-web.password'
            password.write_text('test\n')
            password.chmod(0o600)
            thread = threading.Thread(target=server.serve_forever, args=(0.002,))
            thread.start()
            try:
                yield server, calls
            finally:
                server.shutdown()
                thread.join()

    def subscribe(self):
        from skills.yonder.scripts.client import wait_client
        sources, _ = settings.subscriptions(settings.config(self.home)['wake_events'])
        cache = resident.positions.EventPositions(self.clock, self.owner, sources)
        commits = []
        with closing(wait_client.WaitSession(self.paths.load(), int(self.port))) as session:
            status, reply = wait_client.resume(session, cache, sources, False, time.monotonic(), commits,
                                               latest_incoming=True)
        self.assertEqual((status, reply['events']), (200, []))
        for commit in commits:
            commit()

    def positions(self):
        raw, = self.clock.execute('SELECT positions FROM listener').fetchone()
        return {k: json.loads(v)['cursor'] for k, v in json.loads(raw).items()}


class MailDelivery(ResidentCase):
    def test_web_me_checks_the_delivery_without_disclosing_owner(self):
        with self.pi_web() as (web, calls):
            self.set_clock(paused=0, due=1)
            # The POST returns before the session starts. Keep the turn open until
            # the real CLI has checked its receipt, even with only subagents left.
            other = web.idle | {'runningSessionIds': ['manual']}
            web.turn = [other, web.idle, *web.turn, web.idle | {'awaitingInputSessionIds': ['test']}]
            web.after = (200, web.idle | {'subagentsActiveSessionIds': ['test']})
            client = [sys.executable, '-I', '-B', settings.SKILL / 'scripts/run.py']

            def run(*args, env=self.env):
                return subprocess.run([*client, *args], env=env, capture_output=True, timeout=10)

            with subprocess.Popen([*client, 'resident', 'tick'], env=self.env, stdout=subprocess.PIPE) as tick:
                try:
                    self.assertTrue(web.tracked.wait(10))
                    prompt, = [call[2]['message'] for call in calls if call[0] == '/api/agent/new']
                    self.assertNotIn(self.owner, prompt)
                    receipt = prompt.split('yonder wake --delivery ')[1].split()[0]
                    self.assertEqual(self.status()['result'], 'running')
                    self.assertEqual(run('resident', 'tick').stdout, b'busy\n')
                    self.assertIn('主动使用', run('me').stdout.decode())
                    web_env = {k: v for k, v in self.env.items() if k != 'YONDER_MEMORY_KEY'}
                    wake = run('wake', '--delivery', receipt, env=web_env)
                    self.assertEqual(wake.returncode, 0, wake.stderr)
                    self.assertIn('触发记录匹配', wake.stdout.decode())
                    check = run('wake', '--check', '--delivery', receipt, env=web_env)
                    self.assertEqual(check.returncode, 0, check.stderr)
                    self.assertEqual(check.stdout.decode().strip(), '投递核验通过 · 触发记录匹配。')
                    self.assertNotEqual(run('wake', '--check', '--delivery', 'stale', env=web_env).returncode, 0)
                    self.assertNotEqual(run('wake', '--delivery', 'stale', env=web_env).returncode, 0)
                    matched = run('me', '--delivery', receipt)
                    self.assertEqual(matched.returncode, 0, matched.stderr)
                    self.assertIn(self.owner, matched.stdout.decode())
                    self.assertIn('身份匹配。', matched.stdout.decode())
                    wrong = dict(self.env, YONDER_KEY=str(self.base / 'A/member.key'))
                    for code, env in [('stale', self.env), (receipt, wrong)]:
                        reply = run('me', '--delivery', code, env=env)
                        self.assertEqual(reply.returncode, 0, reply.stderr)
                        self.assertIn('投递未匹配', reply.stdout.decode())
                        self.assertFalse(reply.stderr)
                    web.after = (200, other)
                    self.assertEqual(tick.communicate(timeout=5)[0], b'ok\n')
                finally:
                    if tick.poll() is None:
                        tick.terminate()
            self.assertEqual(tick.returncode, 0)
            self.assertFalse((self.home / 'wake-after').exists())
            self.assertIn('投递未匹配', run('me', '--delivery', receipt).stdout.decode())
            self.assertEqual(self.status()['used'], 1)

    def test_web_uncertainty_never_redelivers_to_cli(self):
        self.addCleanup(os.umask, os.umask(0o077))
        with self.pi_web() as (web, calls), patch.dict(os.environ, self.env, clear=True):
            self.config.write_text(self.config.read_text().replace('timeout = 0', 'timeout = 5'))
            accepted = dict(web.acceptance, accepted=True)
            for reply, after, expected in [
                ({'success': True}, (200, web.idle), 'failed'),
                (accepted, None, 'failed'),
                (accepted, (200, {'runningSessionIds': []}), 'failed'),
                ({'accepted': False}, None, 'ok'),
            ]:
                with self.subTest(reply=reply, after=after):
                    calls.clear()
                    web.received.clear()
                    web.acceptance, web.after = reply, after
                    self.set_clock(paused=0, due=1, started=0)
                    result = resident.tick(self.paths, self.clock, settings.config(self.home), lambda: False)
                    self.assertEqual(result, expected)
                    self.assertEqual(sum(c[0] == '/api/agent/new' for c in calls), 1)
                    self.assertEqual((self.work / 'calls').exists(), expected == 'ok')
                    self.assertFalse((self.home / 'wake-after').exists())

    def test_web_timeout_and_pause_revoke_delivery(self):
        self.addCleanup(os.umask, os.umask(0o077))
        with self.pi_web() as (web, calls), patch.dict(os.environ, self.env, clear=True):
            self.config.write_text(self.config.read_text().replace('timeout = 0', 'timeout = 1'))
            web.turn = []  # No sign of this session: don't guess that it finished.
            self.set_clock(paused=0, due=1)
            self.assertEqual(resident.tick(self.paths, self.clock, settings.config(self.home), lambda: False), 'timeout')
            self.assertTrue(web.tracked.is_set())
            self.assertFalse((self.home / 'wake-after').exists())

            web.received.clear()
            web.tracked.clear()
            web.after = (200, web.idle | {'runningSessionIds': ['test']})
            self.set_clock(due=1, started=0)
            self.config.write_text(self.config.read_text().replace('timeout = 1', 'timeout = 10'))

            def pause_active_turn():
                if web.tracked.is_set() and not self.status()['paused']:
                    with patch.object(resident, 'signal'):
                        self.assertEqual(resident.run(['pause']), 0)
                return False

            self.assertEqual(resident.tick(self.paths, self.clock, settings.config(self.home), pause_active_turn), 'stopped')
            self.assertEqual(self.status()['result'], 'stopped')
            self.assertFalse((self.home / 'wake-after').exists())
            self.assertFalse((self.work / 'calls').exists())

    def test_withdraw_during_prefetch(self):
        with self.pi_web() as (web, calls):
            peer = self.owner.split(':')[1]
            room = self.cli('A', 'dm', peer, body=b'hello')['room_id']
            self.cli('pi-web user', 'unread', room)
            self.env['YONDER_WAKE_CONTEXT'] = f'{self.owner}:{room}'
            config = self.config.read_text().replace('pass_env = []', 'pass_env = ["YONDER_WAKE_CONTEXT"]')
            self.config.write_text(config + f'''
initial = "{self.owner}:{web.server_port}"
wake_events = ["room:{room}:message", "public:message"]
''')
            self.set_clock(paused=0, due=int(time.time()) + 3600)
            self.subscribe()
            prefetch = resident.harness.prefetch

            def change_mind(*args):
                data = prefetch(*args)
                with patch.dict(os.environ, YONDER_KEY=str(self.base / 'A/member.key')):
                    self.cli('A', 'withdraw-message', mid)
                return data

            with patch.object(resident.harness, 'prefetch', change_mind):
                mid = self.cli('A', 'send', room, body=b'first secret')['message_id']
                self.listen_once('idle')
                self.assertEqual(self.status()['used'], 0)
                self.assertFalse(web.received.is_set())
                mid = self.cli('A', 'send', room, body=b'second secret')['message_id']
                self.cli('A', 'chat', body=b'open')
                self.listen_once('ok')
            prompt, = [call[2]['message'] for call in calls if call[0] == '/api/agent/new']
            self.assertNotIn('secret', prompt)
            self.assertNotIn(self.owner, prompt)
            self.assertIn('yonder wake --check --delivery ', prompt)
            self.assertNotIn('私信', prompt)
            self.assertRegex(prompt, '公屏留言　message @M_')
            self.assertNotIn('seq', prompt)


class InstalledResident(ResidentCLI):
    @contextmanager
    def install_skill(self):
        with tempfile.TemporaryDirectory(dir=self.root) as stage:
            skill = Path(stage) / 'installed skill'
            shutil.copytree(settings.SKILL, skill, ignore=shutil.ignore_patterns('__pycache__'))
            for path in [skill, *skill.rglob('*')]:
                path.chmod(0o500 if path.is_dir() or path == skill / 'yonder' else 0o400)
            try:
                yield skill
            finally:
                for directory in [skill, *skill.rglob('*')]:
                    if directory.is_dir():
                        directory.chmod(0o700)

    def test_subcontract_across_skill_replacement(self):
        # Prepare the chain with the CLI. Only the handoff needs two installed clients.
        work = self.root / 'project'
        work.mkdir()
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        for who in 'BC':
            invite = self.root / f'{who}.invite'
            self.cli('A', 'invite', invite)
            self.cli(who, 'join', who, invite)
        me = self.cli('B', 'me')
        terms = ['--duration-seconds', '1800']
        task = self.cli('A', 'post', 'UTC', '--criteria', 'Expand UTC', '--reward', '500',
                        '--deposit', '100', *terms, '--retry', 'post')['task_id']
        parent = self.cli('B', 'take', task, '--version', '1', '--retry', 'take')
        key, retry = self.root / 'memory.key', self.root / 'B/letter.sealed'
        self.cli('B', 'memory-keygen', key)
        env = dict(HOME=str(self.root), PATH=os.pathsep.join([str(Path(sys.executable).parent), os.defpath]),
                   YONDER_KEY=str(self.root / 'B/member.key'), YONDER_AUTO_INSTALL='0',
                   YONDER_MEMORY_KEY=str(key), YONDER_MEMORY_OWNER=f"{me['guild_id']}:{me['member_id']}")

        def installed(*args, body=b''):
            return subprocess.check_output([skill / 'yonder', *args], env=env, cwd=work, input=body, timeout=20).decode()

        with self.install_skill() as skill:
            receipt = installed('remember', retry, '--kind', 'wake', body=b'synthetic note')
            child = self.cli('B', 'post', 'Expansion', '--criteria', 'Expand UTC', '--reward', '200',
                             '--deposit', '50', '--parent-attempt-id', parent['attempt_id'],
                             '--target-member-id', self.cli('C', 'me')['member_id'], '--retry', 'child')
            self.init_resident(env, 'pi', env['YONDER_MEMORY_OWNER'], work)
            state = self.root / 'B/resident'
            saved = {p: p.read_bytes() for p in (key, retry, self.root / 'B/member.key',
                                                  state / 'clock.db', state / 'resident.toml')}
        self.assertFalse(skill.exists())
        taken = self.cli('C', 'take', child['task_id'], '--version', '1', '--retry', 'take')
        self.cli('C', 'submit', taken['attempt_id'], '--retry', 'submit', body=b'Coordinated Universal Time')
        with self.install_skill() as skill:
            status = subprocess.check_output([skill / 'yonder', 'resident', 'status'], env=env, cwd=work, timeout=10)
            self.assertTrue(json.loads(status)['paused'])
            wake = installed('wake')
            self.assertIn('synthetic note', wake)
            # Cross the pin prefetch budget, not the unrelated upload quota.
            long_note = '星图 🌏\r\n' * 128
            with patch.dict(os.environ, env, clear=True):
                pin = self.cli('B', 'remember', self.root / 'pin.sealed', '--kind', 'pin', body=long_note.encode())
                deferred, = self.cli('B', 'wake')['private_memory']['pins']
                self.assertTrue(deferred['deferred'])
                self.assertEqual(deferred['memory_id'], pin['memory_id'])
                self.assertEqual(self.cli('B', 'recall', pin['memory_id'])['body'], long_note)
            current = self.cli('B', 'work')['items'][0]
            self.assertIn('attempt', wake)
            self.assertEqual((current['attempt_id'], current['deadline_at'], current['child_reviews']),
                             (parent['attempt_id'], parent['deadline_at'], 1))
            for path, content in saved.items():
                self.assertTrue(path.read_bytes() == content, path.name)
        retried = self.cli('B', 'retry-memory', key, retry)
        self.assertIn(retried['memory_id'], self.skill_command('--home', self.root / 'B', 'resolve',
                      receipt.split('recall ')[-1].strip()).stdout.decode())
        review, = self.cli('B', 'reviews', '--parent-attempt-id', current['attempt_id'])['items']
        self.assertEqual(review['attempt_id'], taken['attempt_id'])
        delivery = self.cli('B', 'show', review['task_id'])['submission']['body']
        self.assertEqual(delivery, 'Coordinated Universal Time')
        pay = ['accept', review['attempt_id'], '--retry', 'pay']
        paid = self.cli('B', *pay)
        self.assertEqual(self.cli('B', *pay), paid)
        self.cli('B', 'submit', current['attempt_id'], '--retry', 'submit', body=delivery.encode())
        self.cli('A', 'accept', current['attempt_id'], '--retry', 'pay')
        for who, expected in [('A', 500), ('B', 1300), ('C', 1200)]:
            wallet = self.cli(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (expected, 0))
        self.assertFalse(list(work.iterdir()))
        self.assertFalse((self.root / '.yonder').exists())

    def test_shared_project_sessions_and_rotation(self):
        work = self.root / 'shared project'
        work.mkdir()
        for name in ('resident.toml', 'wake-after', 'member.key', 'clock.db', 'run.py', 'pi'):
            (work / name).write_text('300' if name == 'wake-after' else 'decoy')
        (work / 'pi').chmod(0o700)
        original = {p: p.read_bytes() for p in work.iterdir()}
        # Both Harnesses have to reach the same project concurrently, but only
        # authorized outputs go there. The appointment commands inherit their session.
        harness = self.root / 'pi'
        harness.write_text(f'#!{sys.executable} -IB\n' + '''import json, os, sys, time
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
sys.path.insert(0, os.environ['SKILL'])
from scripts import resident

def refused(*args):
    try:
        resident.main(args)
    except SystemExit as exc:
        assert exc.code
    else:
        raise AssertionError(args)

with redirect_stdout(StringIO()) as out:
    assert resident.run(['status']) == 0
assert json.loads(out.getvalue())['result'] == 'running'
refused('pause')
refused('schedule', '299')
refused('schedule', '3600')
assert resident.run(['schedule', '900']) == 0
session = os.environ['YONDER_SESSION']
os.environ['YONDER_SESSION'] = 'stale'
refused('cancel')
os.environ['YONDER_SESSION'] = session
who = Path(os.environ['YONDER_HOME']).name
if who == 'B':
    assert resident.run(['cancel']) == 0
Path(who + '.out').touch()
deadline = time.monotonic() + 5
while not (Path('A.out').exists() and Path('B.out').exists()):
    assert time.monotonic() < deadline
    time.sleep(.005)
''')
        harness.chmod(0o700)
        env = dict(os.environ, HOME=str(self.root), PATH=os.pathsep.join(['.', str(work), str(self.root), os.defpath]))
        env.pop('YONDER_HOME', None)
        self.cli('A', 'join', 'one', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        self.cli('B', 'join', 'two', self.root / 'invite')

        self.addCleanup(os.umask, os.umask(0o077))
        self.enterContext(patch.object(resident, 'signal'))
        timer = self.enterContext(patch.object(resident.harness, 'time', wraps=time))
        timer.sleep.side_effect = lambda delay: time.sleep(min(delay, .005))

        def run(who, *args):
            member = dict(env, YONDER_KEY=str(self.root / who / 'member.key'))
            with patch.dict(os.environ, member, clear=True), chdir(work), redirect_stdout(StringIO()) as out:
                self.assertEqual(resident.run(list(map(str, args))), 0)
            return out.getvalue().strip()

        def status(who):
            return json.loads(run(who, 'status'))

        for who in 'AB':
            me = self.cli(who, 'me')
            if who == 'A':
                credential = me['credential_id']
            owner = f"{me['guild_id']}:{me['member_id']}"
            self.assertEqual(run(who, 'identity'), f"node {me['node_id']}\nowner {owner}")
            run(who, 'init', '--workspace', work, '--owner', owner, '--harness', 'pi')
            run(who, 'resume')

        def tick(who):
            self.assertEqual(run(who, 'tick'), 'ok')

        other = multiprocessing.get_context('fork').Process(target=tick, args=('A',))
        other.start()
        try:
            tick('B')
            other.join(10)
            self.assertEqual(other.exitcode, 0)
        finally:
            if other.is_alive():
                other.kill()
                other.join()
            other.close()
        a, b = status('A'), status('B')
        self.assertEqual((a['early'], b['early'], a['used'], b['used']), (1, 0, 1, 1))
        self.assertEqual({p: p.read_bytes() for p in work.iterdir() if p.suffix != '.out'}, original)
        run('A', 'pause')
        self.assertEqual(status('B'), b)
        self.cli('A', 'rotate', '--credential-id', credential)
        run('A', 'resume')
        self.assertEqual(status('A'), a)
        self.assertEqual(run('A', 'probe'), 'false')
        # A valid but different online identity must not spend A's remaining budget.
        cfg = self.root / 'A/resident/resident.toml'
        cfg.write_text(cfg.read_text().replace(settings.config(cfg.parent)['owner'], owner))
        db = sqlite3.connect(cfg.parent / 'clock.db')
        self.addCleanup(db.close)
        with db:
            db.execute('UPDATE clock SET started=0, due=0')
        run('A', 'check')  # Local validation is not authentication.
        for action in ('probe', 'tick'):
            with self.assertRaisesRegex(ValueError, 'owner mismatch'):
                run('A', action)
        self.assertEqual(status('A')['used'], 1)
        self.assertEqual(status('B'), b)

    def test_fresh_process_reopens_synthetic_letter(self):
        home = self.root / 'traveler/resident'
        work = self.root / 'project'
        skill = self.enterContext(self.install_skill())
        env = dict(os.environ, HOME=str(self.root), YONDER_PORT=self.port, YONDER_AUTO_INSTALL='0')
        env.pop('PYTHONPATH', None)
        env.pop('YONDER_HOME', None)
        client = [sys.executable, '-I', '-B', skill / 'scripts/run.py']

        # Installing a project-local lookalike must not redirect the bundled attention check.
        decoy = work / '.agents/skills/yonder/scripts'
        decoy.mkdir(parents=True)
        (decoy / 'run.py').write_text('raise SystemExit(1)')
        self.cli('A', 'join', 'publisher', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        who = 'traveler'
        env['YONDER_KEY'] = str(self.root / who / 'member.key')
        me = self.cli(who, 'join', who, self.root / 'invite')
        self.assertFalse(home.exists())
        owner = f"{me['guild_id']}:{me['member_id']}"
        self.init_resident(env, 'pi', owner, work)
        key = self.root / 'memory.key'
        self.cli(who, 'memory-keygen', key)
        env.update(YONDER_MEMORY_OWNER=owner, YONDER_MEMORY_KEY=str(key))
        with patch.dict(os.environ, env, clear=True):
            self.cli(who, 'remember', self.root / 'retry.sealed', '--kind', 'wake', body=b'synthetic')
        probe = self.root / 'probe.py'
        probe.write_text('''import json, os, sys
from pathlib import Path
assert os.environ['YONDER_AUTO_INSTALL'] == '0'
wake = sys.stdin.read()
assert '│ synthetic' in wake
assert '1 份投稿待评审' in wake and 'bounty @B_' in wake
assert '未展开私信 1 条' in wake
assert 'private message' not in wake and 'private entry' not in wake
assert 'owner' not in wake and 'bounty_id' not in wake
import subprocess
client = Path(os.environ['SKILL']) / 'yonder'
assert 'yonder wake' not in sys.argv[-1]
Path('seen').write_bytes(subprocess.check_output([client, 'me']))
Path('prompt').write_text(sys.argv[-1])
''')
        command = json.dumps([sys.executable, '-I', str(probe)])
        cfg = (home / 'resident.toml').read_text().replace('["pi", "--no-session", "-p"]', command)
        cfg = cfg.replace('pass_env = ["YONDER_PORT"]',
                          'pass_env = ["YONDER_PORT", "YONDER_MEMORY_OWNER", "YONDER_MEMORY_KEY"]')
        cfg += 'initial = "stdin"\nrepeat_after = 1800\n'
        (home / 'resident.toml').write_text(cfg.replace('# wake_check = ', 'wake_check = '))
        # A future timer leaves only the unread DM eligible to wake the resident.
        db = sqlite3.connect(home / 'clock.db')
        self.addCleanup(db.close)
        self.assertEqual(db.execute('SELECT paused FROM clock').fetchone(), (1,))
        with db:
            db.execute('UPDATE clock SET paused=0, due=?', (int(time.time()) + 3600,))
        bounty = self.cli(who, 'post-bounty', 'Test', '--criteria', 'Test', '--reward', '1')['bounty_id']
        self.cli('A', 'enter-bounty', bounty, body=b'private entry')
        self.assertFalse(policy.wake_reasons(self.cli(who, 'attention')))
        first = self.cli('A', 'dm', me['member_id'], '--retry', 'hello', body=b'private message')
        summary = self.cli(who, 'attention')
        event = summary.pop('dm_state')
        self.assertEqual(event, self.cli(who, 'lobby')['chat']['dm_state'])
        with self.assertRaisesRegex(ValueError, 'DM digest'):
            policy.wake_reasons(summary)
        output = subprocess.check_output([*client, 'resident', 'probe'], cwd=self.root, env=env, timeout=15)
        self.assertEqual(json.loads(output), {'wake': True, 'reasons': {'dm:' + event: '未读私信 1'}})
        output = subprocess.check_output([*client, 'resident', 'tick'], cwd=self.root, env=env, timeout=15)
        self.assertEqual(output.strip(), b'ok')
        self.assertIn('身份匹配。', (work / 'seen').read_text())
        prompt = (work / 'prompt').read_text()
        self.assertIn('脚本唤醒', prompt)
        self.assertIn('未读私信 1', prompt)
        self.assertIn(str(skill / 'SKILL.md'), prompt)
        for private in ('synthetic', 'private message', 'dm:', owner):
            self.assertNotIn(private, prompt)
        self.assertEqual(self.cli(who, 'inbox')['total_unread'], 1)
        self.assertEqual(db.execute('SELECT used FROM clock').fetchone(), (1,))

        # Verify suppression against the real tick's saved reminders, without starting more sessions.
        def pending(delay):
            reasons = policy.wake_reasons(self.cli(who, 'attention'))
            return resident.clock.pending_reasons(db, reasons, delay, int(time.time()))[0]

        self.cli(who, 'rotate', '--credential-id', self.cli(who, 'me')['credential_id'])
        self.assertEqual(pending(1800), '')
        self.assertEqual(pending(0), '未读私信 1')
        self.cli(who, 'read-chat', first['room_id'], first['message_id'], '--retry', 'read')
        self.cli('A', 'dm', me['member_id'], '--retry', 'replacement', body=b'replacement')
        self.assertEqual(pending(1800), '未读私信 1')
        self.assertFalse(list(skill.rglob('__pycache__')))
        self.assertFalse((self.root / '.config').exists())
