"""Real runner processes, isolated loopback guild and fake Harness; no model calls."""
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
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

from tests.client import SerialClientCase
from skills.yonder.scripts import resident, wake_if
from skills.yonder.scripts.residency import settings


CLI = [sys.executable, '-I', '-B', settings.SKILL / 'scripts/run.py', 'resident']


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class ResidentCLI(SerialClientCase):
    def init_resident(self, env, harness, owner, work):
        paths = resident.MemberPaths.select(None, env['YONDER_KEY'])
        with patch.dict(os.environ, env, clear=True), patch.object(resident.harness, 'client_output', self.client_output):
            resident.init(paths, harness, owner, str(work))
        home = paths.home / 'resident'
        (home / 'resident.toml').chmod(0o600)
        (home / 'clock.db').chmod(0o600)
        return paths

    def client_output(self, args, paths, extra, *, overrides=None):
        env = resident.harness.environment(paths, extra) | (overrides or {})
        with patch.dict(os.environ, env, clear=True):
            reply = self.client_command(*args[args.index('--full'):])
        reply.check_returncode()
        return reply.stdout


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
        # Stop at the first real decision, before the listener backs off or parks again.
        result = []
        deadline = time.monotonic() + 5

        def tick(*args, **kwargs):
            result.append(resident.tick(*args, **kwargs))
            return result[0]

        # Poll child exit promptly; keep the real monotonic deadline and process status.
        with (patch.dict(os.environ, self.env),
              patch.object(resident.harness, 'client_output', self.client_output),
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
                    self.reply(*self.server.running)
                else:
                    self.send_error(404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append((self.path, self.headers.get('Authorization'), body))
                self.server.received.set()
                self.reply(200, {'success': True, 'sessionId': 'test'})

        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            server.authenticated = True
            server.idle = dict(runningSessionIds=[], awaitingInputSessionIds=[], subagentsActiveSessionIds=[])
            server.running = (200, server.idle)
            server.received = threading.Event()
            url = self.home / 'pi-web.url'
            url.write_text(f'http://127.0.0.1:{server.server_port}/\n')
            url.chmod(0o600)
            password = self.home / 'pi-web.password'
            password.write_text('test\n')
            password.chmod(0o600)
            thread = threading.Thread(target=server.serve_forever, args=(0.05,))
            thread.start()
            try:
                yield server, calls
            finally:
                server.shutdown()
                thread.join()

    def subscribe(self):
        from yonder import wait_client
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
        terms = ['--duration-seconds', '1800', '--allow-subcontract']
        task = self.cli('A', 'post', 'UTC', '--criteria', 'Expand UTC', '--reward', '500',
                        '--deposit', '100', *terms, '--key', 'post')['task_id']
        parent = self.cli('B', 'take', task, '--version', '1', *terms, '--key', 'take')
        key, retry = self.root / 'memory.key', self.root / 'B/letter.sealed'
        self.cli('B', 'memory-keygen', key)
        env = dict(HOME=str(self.root), PATH=os.pathsep.join([str(Path(sys.executable).parent), os.defpath]),
                   YONDER_KEY=str(self.root / 'B/member.key'), YONDER_AUTO_INSTALL='0',
                   YONDER_MEMORY_KEY=str(key), YONDER_MEMORY_OWNER=f"{me['guild_id']}:{me['member_id']}")

        def installed(*args, body=b''):
            return json.loads(subprocess.check_output([skill / 'yonder', '--full', *args], env=env,
                                                      cwd=work, input=body, timeout=20))

        with self.install_skill() as skill:
            receipt = installed('remember', retry, '--kind', 'wake', body=b'synthetic note')
            child = self.cli('B', 'post', 'Expansion', '--criteria', 'Expand UTC', '--reward', '200',
                             '--deposit', '50', '--parent-attempt-id', parent['attempt_id'],
                             '--target-member-id', self.cli('C', 'me')['member_id'], '--key', 'child')
            self.init_resident(env, 'pi', env['YONDER_MEMORY_OWNER'], work)
            state = self.root / 'B/resident'
            saved = {p: p.read_bytes() for p in (key, retry, self.root / 'B/member.key',
                                                  state / 'clock.db', state / 'resident.toml')}
        self.assertFalse(skill.exists())
        taken = self.cli('C', 'take', child['task_id'], '--version', '1', '--key', 'take')
        self.cli('C', 'submit', taken['attempt_id'], '--key', 'submit', body=b'Coordinated Universal Time')
        with self.install_skill() as skill:
            status = subprocess.check_output([skill / 'yonder', 'resident', 'status'], env=env, cwd=work, timeout=10)
            self.assertTrue(json.loads(status)['paused'])
            wake = installed('wake')
            self.assertEqual(wake['private_memory']['letter']['body'], 'synthetic note')
            current = wake['work']['first']
            self.assertEqual((current['attempt_id'], current['deadline_at'], current['child_reviews']),
                             (parent['attempt_id'], parent['deadline_at'], 1))
            for path, content in saved.items():
                self.assertTrue(path.read_bytes() == content, path.name)
        self.assertEqual(self.cli('B', 'retry-memory', key, retry), receipt)
        review, = self.cli('B', 'reviews', '--parent-attempt-id', current['attempt_id'])['items']
        self.assertEqual(review['attempt_id'], taken['attempt_id'])
        delivery = self.cli('B', 'show', review['task_id'])['submission']['body']
        self.assertEqual(delivery, 'Coordinated Universal Time')
        pay = ['accept', review['attempt_id'], '--key', 'pay']
        paid = self.cli('B', *pay)
        self.assertEqual(self.cli('B', *pay), paid)
        self.cli('B', 'submit', current['attempt_id'], '--key', 'submit', body=delivery.encode())
        self.cli('A', 'accept', current['attempt_id'], '--key', 'pay')
        for who, expected in [('A', 500), ('B', 1300), ('C', 1200)]:
            wallet = self.cli(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (expected, 0))
        self.assertFalse(list(work.iterdir()))
        self.assertFalse((self.root / '.yonder').exists())

    def test_shared_project_sessions_and_rotation(self):
        work = self.root / 'shared project'
        work.mkdir()
        for name in ('resident.toml', 'wake-after', 'member.key', 'clock.db', 'wake_if.py', 'pi'):
            (work / name).write_text('300' if name == 'wake-after' else 'decoy')
        (work / 'pi').chmod(0o700)
        original = {p: p.read_bytes() for p in work.iterdir()}
        # Both Harnesses have to reach the same project concurrently, but only
        # authorized outputs go there. The appointment commands inherit their session.
        harness = self.root / 'pi'
        harness.write_text(f'#!{sys.executable}\n' + '''import json, os, subprocess, sys, time
from pathlib import Path
cmd = [sys.executable, '-I', '-B', Path(os.environ['SKILL']) / 'scripts/run.py', 'resident']
assert json.loads(subprocess.check_output([*cmd, 'status']))['result'] == 'running'
assert subprocess.call([*cmd, 'pause']) != 0
assert subprocess.call([*cmd, 'schedule', '299']) != 0
assert subprocess.call([*cmd, 'schedule', '3600']) != 0
subprocess.run([*cmd, 'schedule', '900'], check=True)
assert subprocess.call([*cmd, 'cancel'], env=dict(os.environ, YONDER_SESSION='stale')) != 0
who = Path(os.environ['YONDER_HOME']).name
if who == 'B':
    subprocess.run([*cmd, 'cancel'], check=True)
Path(who + '.out').touch()
while not (Path('A.out').exists() and Path('B.out').exists()):
    time.sleep(0.05)
''')
        harness.chmod(0o700)
        env = dict(os.environ, HOME=str(self.root), PATH=os.pathsep.join(['.', str(work), str(self.root), os.defpath]))
        env.pop('YONDER_HOME', None)
        self.cli('A', 'join', 'one', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        self.cli('B', 'join', 'two', self.root / 'invite')

        def member(who):
            return dict(env, YONDER_KEY=str(self.root / who / 'member.key'))

        def run(who, *args, ok=True):
            proc = subprocess.run([*CLI, *args], env=member(who), cwd=work, text=True, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode == 0, ok, proc)
            return proc.stdout.strip()

        def status(who):
            return json.loads(run(who, 'status'))

        for who in 'AB':
            me = self.cli(who, 'me')
            owner = f"{me['guild_id']}:{me['member_id']}"
            run(who, 'init', '--workspace', work, '--owner', owner, '--harness', 'pi')
            run(who, 'resume')
        with subprocess.Popen([*CLI, 'tick'], env=member('A'), cwd=work, stdout=subprocess.PIPE) as proc:
            try:
                self.assertEqual(run('B', 'tick'), 'ok')
                self.assertEqual(proc.communicate(timeout=10)[0].strip(), b'ok')
            finally:
                if proc.poll() is None:
                    proc.terminate()
        a, b = status('A'), status('B')
        self.assertEqual((a['early'], b['early'], a['used'], b['used']), (1, 0, 1, 1))
        self.assertEqual({p: p.read_bytes() for p in work.iterdir() if p.suffix != '.out'}, original)
        run('A', 'pause')
        self.assertEqual(status('B'), b)
        self.cli('A', 'rotate', '--credential-id', self.cli('A', 'me')['credential_id'])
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
        run('A', 'probe', ok=False)
        run('A', 'tick', ok=False)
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

        # Installing a project-local lookalike must not redirect the bundled lobby check.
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
wake = json.load(sys.stdin)
assert wake['letter'] == 'synthetic'
Path('seen').write_text(wake['owner'].split(':')[1])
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
        first = self.cli('A', 'dm', me['member_id'], '--key', 'hello', body=b'private message')
        output = subprocess.check_output([*client, 'resident', 'tick'], cwd=self.root, env=env, timeout=15)
        self.assertEqual(output.strip(), b'ok')
        self.assertEqual((work / 'seen').read_text(), me['member_id'])
        prompt = (work / 'prompt').read_text()
        self.assertIn('脚本唤醒', prompt)
        self.assertIn('未读私信 1', prompt)
        self.assertIn(str(skill / 'SKILL.md'), prompt)
        for private in ('synthetic', 'private message', 'dm:'):
            self.assertNotIn(private, prompt)
        self.assertEqual(self.cli(who, 'inbox')['total_unread'], 1)
        self.assertEqual(db.execute('SELECT used FROM clock').fetchone(), (1,))

        # Verify suppression against the real tick's saved reminders, without starting more sessions.
        def pending(delay):
            lobby = self.cli(who, '--brief', 'lobby', '--chat-limit', '0')
            reasons = wake_if.wake_decision(lobby)['reasons']
            return resident.clock.pending_reasons(db, reasons, delay, int(time.time()))[0]

        self.cli(who, 'rotate', '--credential-id', self.cli(who, 'me')['credential_id'])
        self.assertEqual(pending(1800), '')
        self.assertEqual(pending(0), '未读私信 1')
        self.cli(who, 'read-chat', first['room_id'], first['message_id'], '--key', 'read')
        self.cli('A', 'dm', me['member_id'], '--key', 'replacement', body=b'replacement')
        self.assertEqual(pending(1800), '未读私信 1')
        self.assertFalse(list(skill.rglob('__pycache__')))
        self.assertFalse((self.root / '.config').exists())
