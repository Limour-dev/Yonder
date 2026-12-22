"""Real runner processes, isolated loopback guild and fake Harness; no model calls."""
from contextlib import contextmanager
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

from tests.client import ClientCase
from skills.yonder.scripts.residency import settings


CLI = [sys.executable, '-I', '-B', settings.SKILL / 'scripts/run.py', 'resident']
FAKE = '''import json, os, sys, time
from pathlib import Path
data = sys.stdin.buffer.read()
if data:
    assert os.fstat(0).st_nlink == 0
    if sys.argv[-1] == '-':
        prompt, data = data.split(b'\\n', 1)
        assert '定时唤醒' in prompt.decode()
    snapshot = json.loads(data)
    if Path('expected').exists():
        assert snapshot == json.loads(Path('expected').read_text())
    Path('initial-received').touch()
with open('calls', 'a') as f:
    print(json.dumps([sys.argv[1:], os.getenv('YONDER_KEY'), os.getenv('YONDER_MEMORY_KEY'),
                      os.getenv('UNRELATED'), os.getenv('EXAMPLE')]), file=f)
print('private output', flush=True)
print('private error', file=sys.stderr)
if Path('request').exists():
    import subprocess
    command = [sys.executable, '-I', '-B', Path(os.environ['SKILL']) / 'scripts/run.py', 'resident']
    subprocess.run([*command, 'schedule', Path('request').read_text().strip()], check=True)
if Path('sleep').exists():
    time.sleep(20)
if Path('fail').exists():
    sys.exit(7)
'''


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class ResidentCase(ClientCase):
    def setUp(self):
        super().setUp()
        self.base = self.root.resolve()
        self.cli('A', 'join', 'publisher', self.guild / 'root.invite')
        self.env = dict(os.environ, PATH=str(self.base) + os.pathsep + os.defpath,
                        UNRELATED='private', YONDER_MEMORY_KEY=str(self.base / 'private'), EXAMPLE='passed')
        self.env.pop('YONDER_HOME', None)
        self.env.pop('YONDER_PORT', None)
        for name in ('pi', 'codex', 'agy'):
            path = self.base / name
            path.write_text(f'#!{sys.executable}\n' + FAKE)
            path.chmod(0o700)
        self.setup_home('pi')

    def setup_home(self, harness):
        invite = self.base / ('invite-' + harness)
        self.cli('A', 'invite', invite)
        self.cli(harness + ' user', 'join', harness, invite)
        me = self.cli(harness + ' user', 'me')
        self.owner = f"{me['guild_id']}:{me['member_id']}"
        member = self.base / (harness + ' user')
        self.env['YONDER_KEY'] = str(member / 'member.key')
        self.home = member / 'resident'
        self.work = self.base / ('workspace ' + harness)
        self.work.mkdir()
        self.config = self.home / 'resident.toml'
        self.invoke('init', '--harness', harness, '--owner', self.owner, '--workspace', self.work)

    def invoke(self, action, *args, ok=True):
        result = subprocess.run([*CLI, action, *args], text=True, env=self.env,
                                capture_output=True, timeout=6)
        self.assertNotIn('private output', result.stdout)
        self.assertNotIn('private error', result.stderr)
        self.assertEqual(result.returncode == 0, ok, result)
        return result.stdout.strip()

    def status(self):
        return json.loads(self.invoke('status'))

    def set_clock(self, **values):
        db = sqlite3.connect(self.home / 'clock.db')
        with db:
            fields = ', '.join(f'{name}=?' for name in values)
            db.execute('UPDATE clock SET ' + fields, tuple(values.values()))
        db.close()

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
                    self.server.probe_done.clear()
                    self.server.probed.set()
                    if self.server.block_probe:
                        self.server.release.wait(5)
                    if self.server.running is not None:
                        self.reply(*self.server.running)
                    self.server.probe_done.set()
                else:
                    self.send_error(404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append((self.path, self.headers.get('Authorization'), body))
                self.server.received.set()
                if self.server.hold:
                    self.server.release.wait(6)
                if self.server.result is not None:
                    self.reply(*self.server.result)

        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            server.authenticated = True
            server.idle = dict(runningSessionIds=[], awaitingInputSessionIds=[], subagentsActiveSessionIds=[])
            server.running = (200, server.idle)
            server.probed = threading.Event()
            server.probe_done = threading.Event()
            server.block_probe = False
            server.hold = False
            server.received = threading.Event()
            server.release = threading.Event()
            server.result = (200, {'success': True, 'sessionId': 'test'})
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
                server.release.set()
                server.shutdown()
                thread.join()

    def listener_helpers(self):
        db = sqlite3.connect(self.home / 'clock.db')
        self.addCleanup(db.close)

        def positions():
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='listener'").fetchone():
                return {}
            row = db.execute('SELECT positions FROM listener').fetchone()
            return {k: json.loads(v)['cursor'] for k, v in json.loads(row[0]).items()} if row else {}

        def until(test):
            for _ in range(160):
                if test():
                    return
                time.sleep(0.05)
            self.fail('listener did not reach expected state')

        def start():
            proc = subprocess.Popen([*CLI, 'listen'], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            def cleanup():
                if proc.poll() is None:
                    proc.kill()
                proc.communicate()
            self.addCleanup(cleanup)
            return proc

        return start, positions, until


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class InstalledResident(ClientCase):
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
        # Only the server runs from source. Every member starts in the same empty project.
        home, work = self.root / 'home', self.root / 'project'
        home.mkdir(mode=0o700)
        work.mkdir()
        path = os.pathsep.join([str(Path(sys.executable).parent), os.defpath])
        env = {who: dict(HOME=str(home), PATH=path, YONDER_AUTO_INSTALL='0',
                         YONDER_KEY=str(home / who / 'member.key')) for who in 'ABC'}

        def call(who, *args, body=b''):
            return subprocess.check_output([skill / 'yonder', *args], env=env[who], cwd=work,
                                           input=body, timeout=20).decode().strip()

        def member(who, *args, body=b''):
            return json.loads(call(who, '--full', *args, body=body))

        def clock(action, *args):
            return call('B', 'resident', action, *args)

        with self.install_skill() as skill:
            for who in 'ABC':
                invite = self.guild / 'root.invite' if who == 'A' else home / 'A' / f'{who}.invite'
                if who != 'A':
                    member('A', 'invite', invite)
                member(who, '--port', self.port, 'lobby', '--join', who, '--invite-file', invite)
            identities = {who: member(who, 'me') for who in 'ABC'}
            terms = ['--duration-seconds', '1800', '--allow-subcontract']
            task = member('A', 'post', 'UTC', '--criteria', 'Expand UTC and explain its use',
                          '--reward', '500', '--deposit', '100', *terms, '--key', 'post')['task_id']
            offer, = member('B', 'list')['items']
            self.assertEqual(offer['task_id'], task)
            self.assertIn('Expand UTC', call('B', '--detail', 'show', task))
            parent = member('B', 'take', task, '--version', '1', *terms, '--key', 'take')
            child = member('B', 'post', 'Expansion', '--criteria', 'Expand UTC', '--reward', '200',
                           '--deposit', '50', '--parent-attempt-id', parent['attempt_id'],
                           '--target-member-id', identities['C']['member_id'], '--key', 'child')
            self.assertFalse(list(work.iterdir()))
            self.assertFalse(member('B', 'wake')['private_memory']['enabled'])
            self.assertFalse((home / 'B/resident').exists())

            # Opt in only B. The fake Harness gets no task IDs or conversation history.
            me = identities['B']
            owner = f"{me['guild_id']}:{me['member_id']}"
            key, retry = home / 'memory.key', home / 'B/letter.sealed'
            member('B', 'memory-keygen', key)
            env['B'].update(YONDER_MEMORY_KEY=str(key), YONDER_MEMORY_OWNER=owner)
            receipt = member('B', 'remember', retry, '--kind', 'wake', body=b'synthetic note')
            harness = home / 'harness.py'
            harness.write_text('''import json, os, subprocess, sys
from pathlib import Path
cmd = [sys.executable, '-I', '-B', Path(os.environ['SKILL']) / 'scripts/run.py']
wake = json.loads(subprocess.check_output([*cmd, '--full', 'wake']))
assert wake['private_memory']['letter']['body'] == 'synthetic note'
Path('draft.txt').write_text('used to coordinate clocks')
subprocess.run([*cmd, 'resident', 'schedule', '900'], check=True)
''')
            clock('init', '--harness', 'pi', '--owner', owner, '--workspace', work)
            config = home / 'B/resident/resident.toml'
            command = json.dumps([sys.executable, '-I', '-B', str(harness)])
            text = config.read_text().replace('["pi", "--no-session", "-p"]', command)
            config.write_text(text.replace('pass_env = []', 'pass_env = ["YONDER_MEMORY_OWNER", "YONDER_MEMORY_KEY"]'))
            clock('check')
            clock('resume')
            self.assertEqual(clock('tick'), 'ok')
            clock('pause')
            before = json.loads(clock('status'))
            self.assertEqual((before['paused'], before['early'], before['used']), (1, 1, 1))
            draft = work / 'draft.txt'
            files = [key, retry, draft, config, home / 'B/resident/clock.db',
                     *(Path(e['YONDER_KEY']) for e in env.values())]
            original = {p: p.read_bytes() for p in files}

        self.assertFalse(skill.exists())
        skill = self.enterContext(self.install_skill())
        self.assertEqual({who: member(who, 'me') for who in 'ABC'}, identities)
        clock('check')
        self.assertEqual(clock('tick'), 'idle')
        after = json.loads(clock('status'))
        for field in ('paused', 'early', 'started', 'due', 'used', 'result'):
            self.assertEqual(after[field], before[field], field)
        for path, content in original.items():
            self.assertTrue(path.read_bytes() == content, path.name)
        alert, = member('C', 'opportunities', '--reason', 'target')['items']
        self.assertEqual(alert['task_id'], child['task_id'])
        self.assertIn(parent['attempt_id'], call('C', '--detail', 'show', alert['task_id']))
        taken = member('C', 'take', alert['task_id'], '--version', '1', '--key', 'take')
        self.assertIn(taken['attempt_id'], call('C', '--detail', 'show', child['task_id']))
        member('C', 'submit', taken['attempt_id'], '--key', 'submit', body=b'Coordinated Universal Time')
        self.assertIn('submitted:1', json.loads(clock('probe'))['reasons'])

        # Resume from live data alone; old receipts are only the test oracle.
        wake = member('B', 'wake')
        self.assertEqual(wake['private_memory']['letter']['body'], 'synthetic note')
        current = wake['work']['first']
        for field in ('attempt_id', 'deadline_at'):
            self.assertEqual(current[field], parent[field])
        self.assertEqual((current['task_id'], current['child_reviews'], current['total_deposit_g']), (task, 1, 100))
        review, = member('B', 'reviews', '--parent-attempt-id', current['attempt_id'])['items']
        self.assertEqual(review['attempt_id'], taken['attempt_id'])
        delivery = member('B', 'show', review['task_id'])['submission']['body']
        self.assertEqual(delivery, 'Coordinated Universal Time')
        self.assertIn(delivery, call('B', '--detail', 'show', review['task_id']))
        self.assertEqual(member('B', 'retry-memory', key, retry), receipt)
        pay = ['accept', review['attempt_id'], '--key', 'pay']
        paid = member('B', *pay)
        self.assertEqual(member('B', *pay), paid)
        answer = delivery + ': ' + draft.read_text()
        self.assertIn(current['attempt_id'], call('B', '--detail', 'show', task))
        member('B', 'submit', current['attempt_id'], '--key', 'submit', body=answer.encode())
        final, = member('A', 'reviews')['items']
        self.assertIn(answer, call('A', '--detail', 'show', final['task_id']))
        member('A', 'accept', final['attempt_id'], '--key', 'pay')
        for who, expected in [('A', 500), ('B', 1300), ('C', 1200)]:
            wallet = member(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (expected, 0))
        self.assertEqual(list(work.iterdir()), [draft])
        self.assertFalse((home / '.yonder').exists())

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

        def run(action, *args):
            return subprocess.check_output([*client, 'resident', action, *args], cwd=self.root,
                                           env=env, text=True, timeout=15).strip()

        # Installing a project-local lookalike must not redirect the bundled lobby check.
        decoy = work / '.agents/skills/yonder/scripts'
        decoy.mkdir(parents=True)
        (decoy / 'run.py').write_text('raise SystemExit(1)')
        self.cli('A', 'join', 'publisher', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        who = 'traveler'
        env['YONDER_KEY'] = str(self.root / who / 'member.key')
        me = json.loads(subprocess.check_output([*client, '--full', 'lobby', '--join', 'traveler',
                                                 '--invite-file', self.root / 'invite'], cwd=self.root,
                                                env=env, timeout=15))
        self.assertEqual(run('probe'), 'false')
        self.assertFalse(home.exists())
        owner = f"{me['guild_id']}:{me['member_id']}"
        run('init', '--harness', 'pi', '--owner', owner, '--workspace', work)
        self.assertTrue(json.loads(run('status'))['paused'])
        key = self.root / 'memory.key'
        self.cli(who, 'memory-keygen', key)
        env.update(YONDER_MEMORY_OWNER=f"{me['guild_id']}:{me['member_id']}", YONDER_MEMORY_KEY=str(key))
        # Only the Harness is a stand-in. Each invocation uses the installed Skill.
        probe = self.root / 'probe.py'
        probe.write_text('''import json, os, subprocess, sys
from pathlib import Path
skill = [sys.executable, '-I', '-B', Path(os.environ['SKILL']) / 'scripts/run.py', '--full']
assert os.environ['YONDER_AUTO_INSTALL'] == '0'
with open('prompts', 'a') as f:
    print(sys.argv[-1], file=f)
wake = json.load(sys.stdin)
letter = wake.get('letter')
if not letter:
    retry = Path(os.environ['YONDER_HOME']) / 'retry.sealed'
    subprocess.run([*skill, 'remember', retry, '--kind', 'wake'], input=b'synthetic', check=True)
    subprocess.run([*skill[:-1], 'resident', 'schedule', '1'], check=True)
elif letter == 'synthetic':
    Path('seen').write_text(wake['owner'].split(':')[1])
''')
        command = json.dumps([sys.executable, '-I', str(probe)])
        cfg = (home / 'resident.toml').read_text().replace('["pi", "--no-session", "-p"]', command)
        cfg = cfg.replace('minimum = 300', 'minimum = 1')
        cfg = cfg.replace('pass_env = ["YONDER_PORT"]',
                          'pass_env = ["YONDER_PORT", "YONDER_MEMORY_OWNER", "YONDER_MEMORY_KEY"]')
        cfg += 'initial = "stdin"\n'
        (home / 'resident.toml').write_text(cfg)
        run('resume')
        self.assertEqual(run('tick'), 'ok')
        self.assertTrue(json.loads(run('status'))['early'])
        time.sleep(1)
        self.assertEqual(run('tick'), 'ok')
        self.assertEqual((work / 'seen').read_text(), me['member_id'])
        self.assertFalse(json.loads(run('status'))['early'])

        # The bundled predicate runs without the model or wake letter.
        (home / 'resident.toml').write_text(cfg.replace('# wake_check = ', 'wake_check = '))
        run('check')
        time.sleep(1)
        self.assertEqual(run('tick'), 'idle')
        first = self.cli('A', 'dm', me['member_id'], '--key', 'hello', body=b'synthetic')
        probe = json.loads(run('probe'))
        reminder, = probe['reasons']
        self.assertRegex(reminder, '^dm:[0-9a-f]{64}$')
        self.assertEqual(probe['reasons'][reminder], '未读私信 1')
        self.assertEqual(run('tick'), 'ok')
        self.assertEqual(self.cli(who, 'inbox')['total_unread'], 1)
        self.assertEqual(json.loads(run('status'))['used_today'], 3)
        regular, booked, event = (work / 'prompts').read_text().splitlines()
        self.assertIn('定时唤醒', regular)
        self.assertIn('预约唤醒', booked)
        self.assertIn('脚本唤醒', event)
        self.assertIn('未读私信 1', event)
        self.assertNotIn(reminder, event)
        self.assertNotIn('不要把阅读当作完成', event)
        self.assertNotIn('synthetic', event)
        self.assertIn(str(skill / 'SKILL.md'), event)
        self.assertFalse(list(skill.rglob('__pycache__')))
        self.assertFalse((self.root / '.config').exists())

        # An unchanged unread count triggers another early launch by default.
        time.sleep(1)
        self.assertEqual(run('tick'), 'ok')
        self.assertEqual(json.loads(run('status'))['used_today'], 4)
        self.assertEqual(self.cli(who, 'inbox')['total_unread'], 1)

        # Same two ticks, now with suppression enabled. CLI success is not a read receipt.
        run('pause')
        with (home / 'resident.toml').open('a') as f:
            print('\nrepeat_after = 1800', file=f)
        run('resume')
        time.sleep(1)
        self.assertEqual(run('tick'), 'ok')
        run('pause')
        self.cli(who, 'rotate', '--credential-id', self.cli(who, 'me')['credential_id'])
        run('resume')  # An unchanged reminder still belongs to this member after signing rotation.
        time.sleep(1)
        self.assertEqual(run('tick'), 'idle')
        self.assertEqual(self.cli(who, 'inbox')['total_unread'], 1)
        self.cli(who, 'read-chat', first['room_id'], first['message_id'], '--key', 'read')
        self.cli('A', 'dm', me['member_id'], '--key', 'replacement', body=b'replacement')
        self.assertEqual(run('tick'), 'ok')  # Different message, same count.
        self.assertEqual(json.loads(run('status'))['used_today'], 6)
        time.sleep(1)
        self.cli('A', 'dm', me['member_id'], '--key', 'more', body=b'more')
        self.assertEqual(run('tick'), 'ok')
        self.assertIn('未读私信 2', (work / 'prompts').read_text().splitlines()[-1])
        self.assertEqual(self.cli(who, 'inbox')['total_unread'], 2)
