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
from unittest.mock import patch

from tests.client import ClientCase
from skills.yonder.scripts import resident, wake_if
from skills.yonder.scripts.residency import clock as storage, listener, policy, positions, settings
from yonder import wait_client
from yonder.transport import TransportError, parse_origin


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

    def prompts(self):
        return [json.loads(line)[0][-1] for line in (self.work / 'calls').read_text().splitlines()]

    def enable_check(self, source, *, timeout=5):
        path = self.home / 'wake_if.py'
        path.write_text(source)
        argv = [sys.executable, '-I', '-B', path.name]
        with self.config.open('a') as f:
            print('wake_check =', json.dumps(argv), file=f)
            print('check_timeout =', timeout, file=f)
        return path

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

    def enable_repeats(self, reasons):
        with self.config.open('a') as f:
            print('repeat_after = 1800', file=f)
        self.set_clock(paused=0, due=int(time.time()) + 3600)
        return self.enable_check(f"print({json.dumps({'wake': True, 'reasons': reasons})!r})")


class PiWeb(ResidentCase):
    def test_private_web_requires_binding_and_fallback_keeps_stdin(self):
        with self.pi_web() as (server, calls):
            root = self.home.parent
            self.cli('pi-web user', 'memory-keygen', root / 'memory.key')
            self.cli('pi-web user', 'remember', '--kind', 'wake', body=b'private-letter')
            self.cli('pi-web user', 'remember', '--kind', 'pin', '--tag', 'private-label', body=b'private-pin')
            self.cli('pi-web user', 'remember', root / 'story', body=b'private-story')
            self.invoke('resume')
            self.assertEqual(self.invoke('tick'), 'ok')
            self.assertNotIn('private-', calls[-1][2]['message'])
            base = self.config.read_text()
            self.set_clock(started=0, due=0)
            for binding in ('stdin', self.owner + ':0', self.owner + ':65536', 'wrong:' + str(server.server_port)):
                self.config.write_text(base + f'initial = "{binding}"')
                self.invoke('check', ok=False)
            self.config.write_text(base + f'initial = "{self.owner}:{server.server_port}"')
            self.invoke('check')
            server.running = (200, server.idle | {'runningSessionIds': ['busy']})
            self.assertEqual(self.invoke('tick'), 'web_busy')
            server.running = (200, server.idle)
            expected = {'owner': self.owner, 'letter': 'private-letter', 'pins': ['private-pin']}
            (self.work / 'expected').write_text(json.dumps(expected))
            server.result = (400, {'accepted': False})
            self.assertEqual(self.invoke('tick'), 'ok')
            self.assertEqual(json.loads(calls[-1][2]['message'].split('\n', 1)[1]), expected)
            self.assertTrue((self.work / 'initial-received').exists())
            self.assertNotIn('private-', self.prompts()[0])
            self.assertNotIn(b'private-', (self.home / 'clock.db').read_bytes())
            (self.home / 'pi-web.password').unlink()
            self.invoke('check', ok=False)

    def test_pi_web_prefers_new_turn_only_when_waking(self):
        with self.pi_web() as (_, calls):
            self.invoke('check')
            self.assertEqual(self.invoke('tick'), 'idle')
            self.invoke('resume')
            self.assertEqual(calls, [])
            self.assertEqual(self.invoke('tick'), 'ok')
            self.assertEqual(self.invoke('tick'), 'idle')
            probe, running, post = calls
            self.assertEqual(running, ('/api/agent/running', probe[1]))
            self.assertEqual(probe, ('/api/web-auth', 'Basic cGk6dGVzdA=='))
            self.assertEqual(post[:2], ('/api/agent/new', probe[1]))
            body = post[2]
            prompt = body.pop('message')
            self.assertEqual(body, {'cwd': str(self.work), 'type': 'prompt'})
            self.assertIn('定时唤醒', prompt)
            self.assertIn(self.owner, prompt)
            self.assertNotIn('resident schedule', prompt)
            self.assertNotIn(self.env['YONDER_KEY'], prompt)
            self.assertFalse((self.work / 'calls').exists())
            self.assertEqual(self.status()['used'], 1)

    def test_pi_web_busy_unknown_and_budget_leave_clock_alone(self):
        with self.pi_web() as (server, calls):
            self.set_clock(paused=0, started=int(time.time()) - 310, due=1, early=1)
            before = self.status()
            for field in server.idle:
                server.running = (200, server.idle | {field: ['secret-session']})
                self.assertEqual(self.invoke('tick'), 'web_busy')
            for bad in (None, (401, {}), (404, {}), (200, []), (200, {}),
                        (200, b'{'), (200, server.idle | {'success': False}),
                        (200, server.idle | {'runningSessionIds': False}),
                        (200, server.idle | {'awaitingInputSessionIds': [0]})):
                server.running = bad
                self.assertEqual(self.invoke('tick'), 'web_unknown')
            self.assertEqual(self.status(), before)
            self.assertNotIn(b'secret-session', (self.home / 'clock.db').read_bytes())
            self.assertFalse((self.work / 'calls').exists())
            self.assertFalse(server.received.is_set())
            self.set_clock(used=318, day=int(time.time()) // policy.DAY)
            n = len(calls)
            self.assertEqual(self.invoke('tick'), 'idle')
            self.assertEqual(len(calls), n)
            self.set_clock(used=0)
            server.running = (200, server.idle)
            self.assertEqual(self.invoke('tick'), 'ok')
            self.assertIn('预约唤醒', calls[-1][2]['message'])

    def test_pi_web_preflight_cancel_timeout_and_config_change(self):
        with self.pi_web() as (server, calls):
            self.invoke('resume')
            server.block_probe = True
            server.running = None
            self.assertEqual(self.invoke('tick'), 'web_unknown')  # socket timeout
            server.release.set()
            self.assertTrue(server.probe_done.wait(2))
            for action in ('pause', 'config', 'signal'):
                server.probed.clear()
                server.release.clear()
                server.running = (200, server.idle)
                with subprocess.Popen([*CLI, 'tick'], env=self.env, stdout=subprocess.PIPE) as proc:
                    try:
                        self.assertTrue(server.probed.wait(4))
                        self.assertEqual(self.invoke('tick'), 'busy')
                        if action == 'pause':
                            self.invoke('pause')
                            self.invoke('resume')
                        elif action == 'config':
                            self.config.write_text(self.config.read_text() + 'daily_limit = 5\n')
                        else:
                            proc.terminate()
                        self.assertEqual(proc.communicate(timeout=2)[0].strip(), b'idle')
                    finally:
                        server.running = None
                        server.release.set()
                        self.assertTrue(server.probe_done.wait(2))
            self.assertFalse(server.received.is_set())
            self.assertFalse((self.work / 'calls').exists())
            self.assertEqual(self.status()['used'], 0)

    def test_pi_web_script_rechecks_and_only_records_successful_reminders(self):
        with self.pi_web() as (server, calls):
            check = self.enable_repeats({'item': 'new'})
            original = check.read_text()
            server.running = (200, server.idle | {'runningSessionIds': ['manual']})
            self.assertEqual(self.invoke('tick'), 'web_busy')
            check.write_text("print('false')")
            server.running = (200, server.idle)
            self.assertEqual(self.invoke('tick'), 'idle')
            self.assertEqual(len(calls), 2)
            check.write_text(original)
            self.assertEqual(self.invoke('tick'), 'ok')
            self.assertIn('脚本唤醒', calls[-1][2]['message'])
            self.set_clock(started=0)
            self.assertEqual(self.invoke('tick'), 'idle')
            self.assertEqual(self.status()['used'], 1)

    def test_web_and_cli_get_only_the_trigger_and_available_interfaces(self):
        with self.pi_web() as (server, calls):
            self.invoke('resume')
            self.assertEqual(self.invoke('tick'), 'ok')
            web = calls[-1][2]['message']
        self.set_clock(started=0, due=0)
        self.assertEqual(self.invoke('tick'), 'ok')
        cli = self.prompts()[0]
        common = f'Yonder · 定时唤醒 · {settings.SKILL}/SKILL.md'
        self.assertEqual(web, f'{common} · pi-web · {self.owner}')
        self.assertEqual(cli, f'{common} · resident schedule 300–3599 秒 / resident cancel')
        self.config.write_text(self.config.read_text().replace('minimum = 300', 'minimum = 3600'))
        self.set_clock(started=0, due=0)
        self.assertEqual(self.invoke('tick'), 'ok')
        self.assertEqual(self.prompts()[-1], common)

    def test_old_config_never_starts_or_resumes_and_can_be_replaced_in_place(self):
        with self.pi_web() as (server, calls):
            current = self.config.read_text()
            self.assertIn('format = 2', current)
            self.invoke('resume')
            self.set_clock(used=1, day=int(time.time()) // policy.DAY, due=42, early=1)
            before = self.status()
            self.config.write_text(current.replace('format = 2', ''))
            for action in ('tick', 'listen', 'probe', 'check'):
                result = subprocess.run([*CLI, action], env=self.env, capture_output=True, text=True, timeout=6)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('format = 2', result.stderr)
                self.assertIn('references/upgrade.md', result.stderr)
                self.assertIn('resident check', result.stderr)
            self.invoke('pause')
            self.invoke('resume', ok=False)
            for section in ('behavior', 'live', 'permissions', 'capabilities', 'resources'):
                with self.subTest(section=section):
                    self.assertNotIn(f'[{section}]', current)
                    self.config.write_text(current + f'[{section}]\n')
                    self.invoke('check', ok=False)
            for invalid in ('2.0', 'true', '3'):
                self.config.write_text(current.replace('format = 2', 'format = ' + invalid))
                self.invoke('check', ok=False)
            self.assertEqual(calls, [])
            self.assertFalse((self.work / 'calls').exists())
            self.config.write_text(current)
            self.invoke('check')
            self.assertEqual(self.status(), dict(before, paused=1))
            self.invoke('resume')
            self.assertEqual(self.invoke('tick'), 'ok')
            self.assertIn('预约唤醒', calls[-1][2]['message'])

    def test_pi_web_fallback_preserves_cli_appointments(self):
        with self.pi_web() as (server, calls):
            (self.work / 'request').write_text('900')
            self.invoke('resume')
            server.authenticated = False
            # Authentication failure is not proof of an idle instance.
            self.assertEqual(self.invoke('tick'), 'web_unknown')
            self.assertEqual(self.status()['used'], 0)
            self.assertFalse((self.work / 'calls').exists())
            self.assertEqual(len(calls), 1)
            server.authenticated = True
            server.result = (400, {'code': 'prompt_rejected', 'accepted': False})
            self.set_clock(started=0, due=0)
            self.assertEqual(self.invoke('tick'), 'ok')
            self.assertEqual(len(calls), 4)
        self.set_clock(started=0, due=0)
        self.assertEqual(self.invoke('tick'), 'ok')
        self.assertEqual(self.status()['used'], 2)
        self.assertTrue(self.status()['early'])
        self.assertEqual(len(self.prompts()), 2)
        for prompt in self.prompts():
            self.assertIn('resident schedule', prompt)

    def test_pi_web_no_replay_on_ambiguous_post(self):
        with self.pi_web() as (server, calls):
            self.invoke('resume')
            for result in (None, (502, {'error': 'unknown'}), (200, {}), (200, {'success': False})):
                server.result = result
                self.set_clock(started=0, due=0)
                self.assertEqual(self.invoke('tick', ok=False), 'failed')
            self.assertEqual(len(calls), 12)
            self.assertEqual(self.status()['used'], 4)
            self.assertFalse((self.work / 'calls').exists())

    def test_pi_web_default_wait_holds_lock_until_reply(self):
        with self.pi_web() as (server, calls):
            server.hold = True
            self.invoke('resume')
            with subprocess.Popen([*CLI, 'tick'], env=self.env, stdout=subprocess.PIPE, text=True) as proc:
                try:
                    self.assertTrue(server.received.wait(5))
                    self.set_clock(started=0, due=0)
                    self.assertEqual(self.invoke('tick'), 'busy')
                    self.assertEqual(self.status()['result'], 'running')
                finally:
                    server.release.set()
                self.assertEqual(proc.communicate(timeout=4)[0].strip(), 'ok')
            self.assertEqual(len(calls), 3)
            self.assertEqual(self.status()['used'], 1)

    def test_pi_web_timeout_does_not_start_cli(self):
        with self.pi_web() as (server, calls):
            server.hold = True
            server.result = None
            self.config.write_text(self.config.read_text().replace('timeout = 0', 'timeout = 1'))
            self.invoke('resume')
            self.assertEqual(self.invoke('tick', ok=False), 'timeout')
            self.assertEqual(len(calls), 3)
            self.assertFalse((self.work / 'calls').exists())
            self.assertEqual(self.status()['used'], 1)

    def test_pi_web_local_config_only(self):
        with self.pi_web() as (_, calls):
            password = self.home / 'pi-web.password'
            password.chmod(0o644)
            self.invoke('check', ok=False)
            password.unlink()
            self.invoke('check')
            for value in ('http://example.org:30141', 'http://127.0.0.1:30141@other', 'http://127.0.0.1:0'):
                (self.home / 'pi-web.url').write_text(value)
                self.invoke('check', ok=False)
            self.assertEqual(calls, [])


class Listener(ResidentCase):
    def test_definite_launch_error_can_resume_after_restart(self):
        self.config.write_text(self.config.read_text() + 'wake_events = ["public:message"]')
        self.set_clock(paused=0, due=int(time.time()) + 3600)
        start, saved, until = self.listener_helpers()
        exe = self.base / 'pi'
        good = exe.read_bytes()
        exe.write_bytes(b'#!/no/such/interpreter\n')
        proc = start()
        until(saved)
        before = saved()
        sent = self.cli('A', 'chat', '--key', 'ping', body=b'private-example')
        self.assertIn(b'launch_error', proc.communicate(timeout=7)[0])
        self.assertEqual(saved(), before)
        self.assertEqual(self.status()['used'], 1)
        exe.write_bytes(good)
        self.set_clock(started=0)
        proc = start()
        until(lambda: self.status()['result'] == 'ok')
        self.assertEqual(saved()['public']['after'], sent['message_id'])
        self.assertEqual(self.status()['used'], 2)
        self.assertNotIn('private-example', self.prompts()[0])
        proc.terminate()
        self.cli('A', 'chat', '--key', 'end', body=b'end')
        proc.communicate(timeout=4)

    def test_event_position_and_charge_roll_back_together(self):
        self.set_clock(paused=0, due=int(time.time()) + 3600)
        db = sqlite3.connect(self.home / 'clock.db')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        before = storage.state(db)
        cfg = settings.config(self.home)
        paths = resident.MemberPaths.select(None, self.env['YONDER_KEY'])
        cache = positions.EventPositions(db, cfg['owner'], ['public'])
        owner = ['node', *cfg['owner'].split(':')]
        cache.save({'public': dict(owner=owner, position='before')})
        self.assertFalse(db.in_transaction)

        def fail_after_ack():
            self.assertEqual(storage.state(db)['used'], 1)
            cache.save({'public': dict(owner=owner, position='after')})
            raise RuntimeError('rollback')

        with patch.dict(os.environ, self.env), self.assertRaisesRegex(RuntimeError, 'rollback'):
            resident.tick(paths, db, cfg, lambda: False, acknowledge=fail_after_ack)
        self.assertFalse(db.in_transaction)
        self.assertEqual(storage.state(db), before)
        reopened = positions.EventPositions(db, cfg['owner'], ['public'])
        self.assertEqual(json.loads(reopened.previous['public'])['position'], 'before')
        self.assertFalse((self.work / 'calls').exists())

    def test_listener_rules_and_host_boundary(self):
        self.invoke('resume')
        self.assertEqual(self.invoke('listen'), 'idle')
        self.invoke('reset-events', ok=False)
        old = self.config.read_text()
        for rules in (['room:@A:message'], ['task:0000000000000001:paid'], ['public:message'] * 2,
                      ['discussion:message'], ['discussion:notice'] * 2,
                      ['room:0000000000000001:submitted'], [f'space:{n:016x}:message' for n in range(1, 10)]):
            self.config.write_text(old + 'wake_events = ' + json.dumps(rules))
            self.invoke('check', ok=False)
        self.config.write_text(old + 'wake_events = ["public:message"]')
        self.invoke('pause')
        self.assertEqual(self.invoke('listen'), 'idle')
        self.env['YONDER_SESSION'] = 'not-a-host'
        for name in ('listen', 'reset-events'):
            self.invoke(name, ok=False)
        self.assertFalse((self.work / 'calls').exists())

    def test_listener_discussion_notices(self):
        start, positions, until = self.listener_helpers()
        original = self.config.read_text()
        user = 'pi user'
        share = ('--share-with-guild', '--key')
        article = self.cli('A', 'publish-article', 'Clock', *share, 'book', body=b'UTC')['article_id']
        self.cli(user, 'watch-article', article, '--key', 'follow')
        topic = self.cli('A', 'discuss', article, *share, 'topic', body=b'private-topic')['discussion_id']
        self.cli(user, 'watch-discussion', topic, '--key', 'watch')
        self.set_clock(paused=0, due=int(time.time()) + 3000)
        self.assertEqual(self.cli(user, 'inbox')['discussion_unread'], 1)
        self.assertEqual(self.invoke('listen'), 'idle')  # a watch is not a wake subscription
        self.invoke('pause')
        self.config.write_text(original + 'wake_events = ["discussion:notice"]')
        self.invoke('resume')
        proc = start()
        until(lambda: positions().get('discussion') == {'after': topic})
        self.assertFalse((self.work / 'calls').exists())

        def reply(who, target, key):
            return self.cli(who, 'reply-discussion', topic, target, *share, key, body=b'private-post')['post_id']

        own = reply(user, topic, 'mine')
        first = reply('A', own, 'first')  # both watched and directly addressed
        until(lambda: positions()['discussion']['after'] == first and self.status()['result'] == 'ok')
        self.assertEqual(reply('A', own, 'first'), first)
        own = reply(user, first, 'again')
        second = reply('A', own, 'second')
        time.sleep(1)
        self.assertIsNone(proc.poll())
        self.assertEqual(self.status()['used'], 1)  # mutual replies do not bypass cooldown
        self.assertEqual(positions()['discussion']['after'], first)
        self.invoke('pause')
        proc.communicate(timeout=5)
        self.set_clock(used=318, started=0, day=int(time.time()) // policy.DAY)
        last = reply('A', own, 'last')
        self.assertEqual(self.invoke('listen'), 'idle')
        self.invoke('resume')
        proc = start()
        time.sleep(1.2)
        self.assertIsNone(proc.poll())
        self.assertEqual(positions()['discussion']['after'], first)  # daily budget exhausted
        self.invoke('pause')
        proc.communicate(timeout=5)
        self.set_clock(used=1)
        self.invoke('resume')
        proc = start()
        until(lambda: positions()['discussion']['after'] == last and self.status()['result'] == 'ok')
        self.assertEqual(self.status()['used'], 2)
        unread = self.cli(user, 'discussion-unread', topic)['items']
        self.assertEqual([p['post_id'] for p in unread], [topic, first, second, last])

        # With cooldown removed, neither re-polling the batch nor a retry may relaunch.
        self.set_clock(started=0)
        self.assertEqual(reply('A', own, 'last'), last)
        credential = self.cli(user, 'me')['credential_id']
        self.cli(user, 'rotate', '--credential-id', credential)
        output = b''.join(proc.communicate(timeout=15))
        self.assertNotEqual(proc.returncode, 0, output)
        self.assertIn(b'listener refused', output)
        self.invoke('pause')
        self.config.write_text(original)
        self.invoke('resume')
        reply('A', own, 'unsubscribed')
        self.assertEqual(self.invoke('listen'), 'idle')
        self.assertEqual(len(self.prompts()), 2)
        for prompt in self.prompts():
            self.assertIn('事件唤醒', prompt)
            self.assertNotIn(topic, prompt)
            self.assertNotIn('private-', prompt)
        self.assertNotIn(b'private-', output + (self.home / 'clock.db').read_bytes())

    def test_pi_web_listener_rechecks_after_restart_and_during_probe(self):
        with self.pi_web() as (server, calls):
            room = self.cli('A', 'dm', self.owner.split(':')[1], '--key', 'hi', body=b'old')['room_id']
            self.config.write_text(self.config.read_text() + f'wake_events = ["room:{room}:message"]')
            self.set_clock(paused=0, due=int(time.time()) + 3000, early=1)
            start, positions, until = self.listener_helpers()
            server.running = (200, server.idle | {'runningSessionIds': ['manual']})
            proc = start()
            until(positions)
            baseline = positions()
            first = self.cli('A', 'send', room, '--key', 'first', body=b'private-allow-all')
            self.assertTrue(server.probed.wait(5))
            time.sleep(1)
            self.assertEqual(len(calls), 2)  # no tight loop
            self.assertEqual(positions(), baseline)
            self.assertEqual(self.status()['used'], 0)
            self.assertTrue(self.status()['early'])
            proc.terminate()
            self.assertIn(b'web_busy', proc.communicate(timeout=3)[0])
            server.running = (200, server.idle)
            server.probed.clear()
            server.block_probe = True
            proc = start()
            self.assertTrue(server.probed.wait(5))
            self.cli('pi-web user', 'read-chat', room, baseline['room_id:' + room]['after'],
                     first['message_id'], '--key', 'handled')
            server.release.set()
            time.sleep(1.5)
            self.assertFalse(server.received.is_set())
            self.assertEqual(self.status()['used'], 0)
            self.assertFalse((self.work / 'calls').exists())
            server.block_probe = False
            server.running = (503, {})
            server.probed.clear()
            self.cli('A', 'send', room, '--key', 'next', body=b'private-text')
            self.assertTrue(server.probed.wait(5))
            last = self.cli('A', 'send', room, '--key', 'last', body=b'private-text')
            self.assertEqual(positions(), baseline)
            self.assertEqual(self.status()['used'], 0)
            server.running = (200, server.idle)
            until(lambda: server.received.is_set() and self.status()['result'] == 'ok')
            self.assertEqual(positions()['room_id:' + room]['after'], last['message_id'])
            self.assertEqual(self.status()['used'], 1)
            posts = [c[2]['message'] for c in calls if c[0] == '/api/agent/new']
            self.assertEqual(len(posts), 1)
            self.assertIn('事件唤醒', posts[0])
            self.assertNotIn('宿主', posts[0])
            self.assertNotIn('private-', posts[0])
            self.invoke('pause')
            self.cli('A', 'send', room, '--key', 'exit', body=b'exit')
            output = proc.communicate(timeout=5)
            self.assertIn(b'web_unknown', output[0])
            self.assertEqual(proc.returncode, 0, output)

    def test_listener_coalesces_resumes_and_shares_the_clock(self):
        me = self.owner.split(':')[1]
        room = self.cli('A', 'dm', me, '--key', 'hi', body=b'old')['room_id']
        task = self.cli('A', 'post', 'job', '--criteria', 'text', '--reward', '100', '--deposit', '10',
                        '--key', 'job')['task_id']
        original = self.config.read_text()
        self.config.write_text(original + f'wake_events = ["room:{room}:message", "task:{task}:submitted"]')
        self.set_clock(paused=0, due=int(time.time()) + 3000, early=1)
        start, positions, until = self.listener_helpers()
        proc = start()
        until(lambda: len(positions()) == 2)
        self.invoke('listen', ok=False)
        self.assertEqual(self.invoke('tick'), 'idle')  # The parked listener does not hold clock.lock.
        self.cli('A', 'chat', '--key', 'public', body=b'unsubscribed')
        self.cli('pi user', 'send', room, '--key', 'own', body=b'own')
        attempt = self.cli('pi user', 'take', task, '--version', '1', '--key', 'work')['attempt_id']
        until(lambda: positions()['task_id:' + task]['state'] == 'working')
        self.assertEqual(self.status()['used'], 0)
        proc.kill()  # Restart after a durable position; collect multiple sources and a burst.
        proc.communicate(timeout=3)
        self.cli('pi user', 'submit', attempt, '--key', 'submit', body=b'private-delivery')
        for key in ('first', 'second'):
            sent = self.cli('A', 'send', room, '--key', key, body=b'private-text')
        self.cli('pi user', 'send', room, '--key', 'later', body=b'own')
        (self.work / 'sleep').touch()
        proc = start()
        until(lambda: (self.work / 'calls').exists() and self.prompts())
        self.assertEqual(self.invoke('tick'), 'busy')
        self.assertEqual(positions()['room_id:' + room]['after'], sent['message_id'])
        self.assertEqual(positions()['task_id:' + task]['state'], 'submitted')
        self.invoke('pause')
        proc.communicate(timeout=5)
        self.assertEqual(self.status()['used_today'], 1)
        self.assertEqual(self.status()['result'], 'stopped')
        (self.work / 'sleep').unlink()
        self.invoke('resume')
        proc = start()
        self.cli('A', 'send', room, '--key', 'next', body=b'private-text')
        time.sleep(1)
        self.assertEqual(self.status()['used_today'], 1)  # cooldown
        self.invoke('pause')
        proc.communicate(timeout=5)
        self.set_clock(used=318, started=0)
        self.invoke('resume')
        proc = start()
        time.sleep(1.2)
        self.assertIsNone(proc.poll())
        self.assertEqual(self.status()['used_today'], 318)
        self.assertEqual(positions()['room_id:' + room]['after'], sent['message_id'])
        self.invoke('pause')
        self.cli('A', 'send', room, '--key', 'last', body=b'private-text')
        proc.communicate(timeout=5)
        self.assertEqual(len(self.prompts()), 1)
        self.set_clock(used=1)
        self.invoke('resume')
        proc = start()
        until(lambda: len(self.prompts()) == 2 and self.status()['result'] == 'ok')
        self.invoke('pause')
        self.invoke('resume')  # An immediate resume must not revive an outstanding poll.
        self.cli('A', 'send', room, '--key', 'cancelled', body=b'private-text')
        output = b''.join(proc.communicate(timeout=5))
        self.assertEqual(proc.returncode, 0, output)
        self.assertEqual(self.status()['used'], 2)
        self.invoke('pause')
        self.invoke('reset-events')
        self.assertFalse(positions())
        self.config.write_text(original)
        self.invoke('resume')
        self.assertEqual(self.invoke('listen'), 'idle')
        for prompt in self.prompts():
            self.assertIn('事件唤醒', prompt)
            for secret in ('private-', room, task):
                self.assertNotIn(secret, prompt)
        self.assertNotIn(b'private-', output + (self.home / 'clock.db').read_bytes())
        self.assertFalse((self.home.parent / 'wait.sqlite3').exists())
        self.assertTrue(self.cli('pi user', 'unread', room)['items'])

    def test_listener_https_renewal_and_reconnect_cost_nothing(self):
        me = self.cli('pi user', 'me')
        identity = {k: me[k] for k in ('node_id', 'guild_id', 'member_id')}
        self.config.write_text(self.config.read_text() + 'wake_events = ["public:message"]')
        self.set_clock(paused=0, due=int(time.time()) + 3600)
        db = sqlite3.connect(self.home / 'clock.db')
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        paths = resident.MemberPaths.select(None, self.env['YONDER_KEY'])
        issued, now, reads = [], [0], []

        def exchange(port, member, action, data, key, origin, *, bearer, timeout):
            if action == 'end-session':
                self.assertEqual(bearer, issued[-1])
                return 200, {}
            reply = dict(identity, events=[], status='timeout')
            if bearer:
                self.assertEqual(bearer, issued[-1])
            else:
                self.assertTrue(data['read_session'])
                issued.append(str(len(issued)) * 43)
                reply.update(access_token=issued[-1], expires_in=900)
            if 'baseline' in data:
                return 200, dict(reply, status='baseline', positions=[dict(message_id=None)])
            self.assertTrue(data['latest_incoming'])
            self.assertEqual(data['public_after'], 'start')
            reads.append(now[0])
            if len(reads) == 3:
                raise TransportError('direct', ConnectionResetError())
            now[0] += data['timeout_seconds']
            if now[0] >= 930:
                self.assertEqual(storage.state(db)['used'], 0)
                self.assertFalse((self.work / 'calls').exists())
                reply.update(status='changed', events=[dict(kind='public', message_id='0000000000000001')])
            return 200, reply

        clock = self.enterContext(patch.object(listener, 'time', wraps=time))
        clock.monotonic.side_effect = lambda: now[0]
        self.enterContext(patch.object(wait_client, 'monotonic', clock.monotonic))
        self.enterContext(patch.object(wait_client, 'request', side_effect=exchange))
        endpoint = (None, parse_origin('https://test.invalid'), None, 'test')
        self.enterContext(patch('yonder.client_rpc.connection', return_value=(200, endpoint)))
        with patch.dict(os.environ, self.env):
            listener.listen(paths, db, settings.config(self.home), lambda: storage.state(db)['result'] == 'ok',
                            tick=resident.tick)
        self.assertEqual(len(issued), 2)
        self.assertEqual(reads[2], reads[3])
        self.assertEqual(storage.state(db)['used'], 1)
        self.assertEqual(len(self.prompts()), 1)
        for token in issued:
            self.assertNotIn(token.encode(), (self.home / 'clock.db').read_bytes() + (self.work / 'calls').read_bytes())


class WakeRules(unittest.TestCase):
    def test_example_rules(self):
        quiet = {'chat': {'unread': {'dm': 0, 'group': 2}}, 'opportunities': {'total': 0},
                 'review_counts': {'disputed': 1}}
        self.assertIs(wake_if.wake_decision(quiet), False)
        events = {'chat': {'unread': {'dm': 1}}, 'opportunities': {'total': 2},
                  'review_counts': {'submitted': 3}, 'jury_count': 4}
        self.assertEqual(wake_if.wake_decision(events),
                         {'wake': True, 'reasons': {'dm:1': '未读私信 1', 'opportunity:2': '新委托提醒 2',
                                                    'submitted:3': '待验收委托 3', 'jury:4': '待投票仲裁 4'}})
        for bad in ('private message', -1, True):
            with self.assertRaises(ValueError):
                wake_if.wake_decision(events | {'jury_count': bad})

    def test_predicate_requires_public_reason(self):
        for bad in (True, {'wake': True}, {'wake': 1, 'reason': 'test'},
                    *({'wake': True, 'reason': value} for value in (None, '', '   ', 'x\ny', 'x' * 121))):
            self.assertEqual(policy.parse_check(json.dumps(bad).encode()), ('check_invalid_output', None))
        for bad in ({}, [], {'': 'test'}, {'a\nb': 'test'}, {'x' * 129: 'test'}, {'k': None},
                    {'a': 'valid', 'b': ' '}, {'a': 'x' * 60, 'b': 'y' * 60}):
            data = json.dumps({'wake': True, 'reasons': bad}).encode()
            self.assertEqual(policy.parse_check(data), ('check_invalid_output', None))


class Predicate(ResidentCase):
    def test_repeat_windows_are_independent_and_do_not_slide(self):
        script = self.enable_repeats({'private-key': '未读私信 1'})
        (self.work / 'request').write_text('900')
        db = sqlite3.connect(self.home / 'clock.db')
        self.addCleanup(db.close)
        self.assertEqual(db.execute('SELECT count(*) FROM reminders').fetchone()[0], 0)
        self.assertEqual(self.invoke('tick'), 'ok')
        # Check the exact expiry boundary without waiting for the real window.
        deadline = db.execute('SELECT expires FROM reminders').fetchone()[0]
        self.assertGreaterEqual(deadline, self.status()['started'] + 1800)
        reasons = {'private-key': '未读私信 1'}
        self.assertFalse(storage.pending_reasons(db, reasons, 1800, deadline - 1)[0])
        self.assertEqual(storage.pending_reasons(db, reasons, 1800, deadline)[0], '未读私信 1')
        expires = int(time.time()) + 300
        with db:
            db.execute('UPDATE reminders SET expires=?', (expires,))
        self.set_clock(started=0)
        before = self.status()
        self.assertTrue(before['early'])
        self.assertEqual(self.invoke('tick'), 'idle')
        self.assertEqual(self.status(), before)

        # Changing only the public label does not reset a key. Other keys can still wake together.
        script.write_text('print(\'{"wake":true,"reasons":{"private-key":"旧提醒","b":"验收 1","c":"投票 2"}}\')')
        self.assertEqual(self.invoke('tick'), 'ok')
        self.set_clock(started=0)
        self.assertEqual(self.invoke('tick'), 'idle')
        first, second = self.prompts()
        self.assertIn('验收 1，投票 2', second)
        self.assertNotIn('旧提醒', second)
        self.assertNotIn('private-key', first + second + self.invoke('status'))
        self.assertNotIn(b'private-key', (self.home / 'clock.db').read_bytes())

        # Expire just the first reminder; neither a repeat nor a mixed hit extends it.
        with db:
            changed = db.execute('UPDATE reminders SET expires=0 WHERE expires=?', (expires,))
            self.assertEqual(changed.rowcount, 1)
        self.assertEqual(self.invoke('tick'), 'ok')
        prompt = self.prompts()[-1]
        self.assertIn('旧提醒', prompt)
        self.assertNotIn('验收 1', prompt)
        self.set_clock(started=0, due=0)
        self.assertEqual(self.invoke('tick'), 'ok')
        self.assertIn('预约唤醒', self.prompts()[-1])
        self.assertEqual(self.status()['used'], 4)

    def test_only_successful_script_sessions_suppress_repeats(self):
        script = self.enable_repeats({'one': '公开理由'})
        source = script.read_text()
        script.write_text(source + '; raise SystemExit(1)')
        self.assertEqual(self.invoke('tick', ok=False), 'check_failed')
        self.assertEqual(self.status()['used'], 0)
        script.write_text(source)
        (self.work / 'fail').touch()
        self.assertEqual(self.invoke('tick', ok=False), 'failed')
        self.assertEqual(self.status()['used'], 1)
        (self.work / 'fail').unlink()
        self.assertEqual(self.invoke('tick'), 'idle')  # Minimum still applies.
        self.set_clock(started=0)
        self.assertEqual(self.invoke('tick'), 'ok')
        self.set_clock(started=0)
        self.assertEqual(self.invoke('tick'), 'idle')
        script.write_text('print(\'{"wake":true,"reason":"公开理由"}\')')
        for _ in range(2):  # Unkeyed checks still work even with the same public reason.
            self.set_clock(started=0)
            self.assertEqual(self.invoke('tick'), 'ok')

    def test_predicate_between_appointments(self):
        self.config.write_text(self.config.read_text().replace('pass_env = []',
                               'pass_env = ["EXAMPLE", "YONDER_MEMORY_KEY"]'))
        self.enable_check('''import os, sys
from pathlib import Path
assert len(sys.argv) == 1 and Path(os.environ['YONDER_KEY']).is_file()
assert not {'EXAMPLE', 'YONDER_MEMORY_KEY', 'UNRELATED', 'YONDER_SESSION'} & os.environ.keys()
assert not sys.stdin.buffer.read()
with open('checks', 'a') as f:
    print('checked', file=f)
print('private error', file=sys.stderr)
print('{"wake":true,"reason":"有两份交付待验收"}' if Path('event').exists() else 'false')
''')
        (self.work / 'request').write_text('900')
        self.invoke('check')
        self.invoke('resume')
        self.invoke('tick', ok=False)  # Explicit memory grant, key not provisioned yet.
        self.assertEqual(self.status()['used_today'], 0)
        self.assertFalse((self.work / 'calls').exists())
        self.cli('pi user', 'memory-keygen', self.env['YONDER_MEMORY_KEY'])
        self.assertEqual(self.invoke('tick'), 'ok')  # first scheduled wake, no predicate
        self.assertEqual(self.invoke('tick'), 'idle')  # minimum
        checks = self.home / 'checks'
        self.assertFalse(checks.exists())
        self.set_clock(started=int(time.time()) - 301)
        before = self.status()
        self.assertTrue(before['early'])
        self.assertEqual(self.invoke('tick'), 'idle')
        self.assertEqual(self.status(), before)
        (self.home / 'event').touch()
        self.assertEqual(self.invoke('tick'), 'ok')
        first, second = self.prompts()
        self.assertTrue(first.startswith('Yonder · 定时唤醒'))
        self.assertTrue(second.startswith('Yonder · 脚本唤醒 · '))
        self.assertIn('有两份交付待验收', second)
        self.assertNotIn('有两份交付待验收', self.invoke('status'))
        self.assertEqual(self.status()['used_today'], 2)
        self.set_clock(started=0, used=318)
        self.assertEqual(self.invoke('tick'), 'idle')  # budget
        self.invoke('pause')
        self.set_clock(used=0)
        self.assertEqual(self.invoke('tick'), 'idle')
        self.assertEqual(checks.read_text().splitlines(), ['checked', 'checked'])

    def test_check_errors_never_consume_or_delay_timer(self):
        script = self.enable_check('', timeout=1)
        self.set_clock(due=int(time.time()) + 600, paused=0)
        before = self.status()
        yes = 'print(\'{"wake":true,"reason":"public"}\', flush=True)'
        for source, error in [(yes + '; raise SystemExit(1)', 'failed'),
                              ("print('true')", 'invalid_output'),
                              (yes + "; print('private output')", 'invalid_output'),
                              (yes + "; print(' ' * 1024)", 'invalid_output'),
                              (yes + '; import time; time.sleep(20)', 'timeout')]:
            script.write_text(source)
            self.assertEqual(self.invoke('tick', ok=False), 'check_' + error)
            self.assertEqual(self.status(), before)
            self.assertFalse((self.work / 'calls').exists())
        script.unlink()
        self.set_clock(due=0)
        self.assertEqual(self.invoke('tick'), 'ok')
        self.assertEqual(self.status()['used'], 1)
        self.assertTrue(json.loads((self.work / 'calls').read_text())[0][-1].startswith('Yonder · 定时唤醒'))

    def test_keyed_check_crossing_appointment_does_not_count_as_reminded(self):
        self.enable_repeats({'one': '待验收委托 2'})
        due = int(time.time())
        self.set_clock(early=1, due=due)
        db = sqlite3.connect(self.home / 'clock.db')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        paths = resident.MemberPaths.select(None, self.env['YONDER_KEY'])
        with patch.dict(os.environ, self.env), patch.object(time, 'time', side_effect=[due - 1, due - 1, due, due, due]):
            self.assertEqual(resident.tick(paths, db, settings.config(self.home), lambda: False), 'ok')
        self.set_clock(started=0)
        self.assertEqual(self.invoke('tick'), 'ok')
        booked, early = self.prompts()
        self.assertIn('预约唤醒', booked)
        self.assertNotIn('待验收委托 2', booked)
        self.assertIn('待验收委托 2', early)

    def test_check_timeout_crosses_appointment(self):
        self.enable_check("import time; time.sleep(20)")
        self.set_clock(paused=0, early=1, due=int(time.time()) + 2)
        self.assertEqual(self.invoke('tick'), 'ok')
        self.assertEqual(self.status()['used'], 1)
        self.assertTrue(json.loads((self.work / 'calls').read_text())[0][-1].startswith('Yonder · 预约唤醒'))

    def test_pause_during_predicate(self):
        self.enable_check("import time; time.sleep(20); print('true')")
        self.assertEqual(self.invoke('probe'), 'false')  # Never run a custom predicate for probe.
        self.set_clock(paused=0, due=int(time.time()) + 600)
        with subprocess.Popen([*CLI, 'tick'], env=self.env, stdout=subprocess.PIPE, text=True) as proc:
            try:
                limit = time.monotonic() + 4
                while self.status()['result'] != 'checking':
                    self.assertLess(time.monotonic(), limit)
                self.assertEqual(self.invoke('tick'), 'busy')
                self.invoke('pause')
                self.assertEqual(proc.communicate(timeout=3)[0].strip(), 'stopped')
            finally:
                if proc.poll() is None:
                    proc.terminate()
        self.assertEqual(self.status()['used'], 0)
        self.assertTrue(self.status()['paused'])
        self.assertFalse((self.work / 'calls').exists())


class Resident(ResidentCase):
    def test_prefetch_rechecks_owner_pause_and_consumed_events_before_charge(self):
        db = sqlite3.connect(self.home / 'clock.db')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        paths = resident.MemberPaths.select(None, self.env['YONDER_KEY'])
        self.set_clock(paused=0)
        cfg = settings.config(self.home)

        def pause_resume(*args):
            self.invoke('pause')
            self.invoke('resume')
            return {'letter': 'private-letter'}

        replies = [json.dumps(self.cli('pi user', 'me')), json.dumps(self.cli('A', 'wake'))]
        with patch.dict(os.environ, self.env):
            with patch.object(resident.harness, 'prefetch', side_effect=pause_resume):
                self.assertEqual(resident.tick(paths, db, cfg, lambda: False), 'idle')
            with patch.object(resident.harness, 'client_output', side_effect=replies):
                with self.assertRaisesRegex(ValueError, 'owner mismatch'):
                    resident.tick(paths, db, cfg, lambda: False)
            self.assertEqual(resident.tick(paths, db, cfg, lambda: False, acknowledge=self.fail,
                                           refresh=lambda: None), 'idle')
        self.assertEqual(self.status()['used'], 0)
        self.assertFalse((self.work / 'calls').exists())

    def test_presets_and_environment(self):
        for harness, flags in [('pi', ['--no-session', '-p']), ('agy', ['-p']),
                               ('codex', ['exec', '--ephemeral', '--skip-git-repo-check'])]:
            with self.subTest(harness=harness):
                if harness != 'pi':
                    self.setup_home(harness)
                self.invoke('check')
                self.assertEqual(self.invoke('tick'), 'idle')
                self.assertFalse((self.work / 'calls').exists())
                self.config.write_text(self.config.read_text().replace('pass_env = []', 'pass_env = ["EXAMPLE"]'))
                self.invoke('resume')
                self.assertEqual(self.invoke('tick'), 'ok')
                self.assertEqual(self.invoke('tick'), 'idle')
                args, key, memory, unrelated, example = json.loads((self.work / 'calls').read_text())
                self.assertEqual(args[:-1], flags)
                public = f'Yonder · 定时唤醒 · {settings.SKILL}/SKILL.md · resident schedule 300–3599 秒 / resident cancel'
                self.assertEqual(args[-1], '-' if harness == 'codex' else public)
                self.assertEqual((self.work / 'initial-received').exists(), harness != 'agy')
                self.assertEqual(key, self.env['YONDER_KEY'])
                self.assertEqual((memory, unrelated, example), (None, None, 'passed'))
                self.assertEqual(self.status()['used'], 1)

    def test_idle_tick_leaves_appointment_and_budget_untouched(self):
        (self.work / 'request').write_text('900')
        self.invoke('resume')
        self.assertEqual(self.invoke('tick'), 'ok')
        before = self.status()
        self.assertTrue(before['early'])
        # An idle system tick must not even prepare a Harness launch.
        (self.base / 'pi').unlink()
        self.assertEqual(self.invoke('tick'), 'idle')
        after = self.status()
        for key in ('started', 'due', 'early', 'used', 'result'):
            self.assertEqual(after[key], before[key])

    def test_session_limits_and_legacy_overrides(self):
        text = self.config.read_text()
        for minimum, limit in ((300, 318), (700, 153), (1, 86430)):
            self.config.write_text(text.replace('minimum = 300', f'minimum = {minimum}'))
            row = self.status()
            self.assertEqual((row['timeout'], row['daily_limit']), (0, limit))
        self.config.write_text(text.replace('timeout = 0', 'timeout = 600') + 'daily_limit = 30\n')
        row = self.status()
        self.assertEqual((row['timeout'], row['daily_limit']), (600, 30))
        for bad in ('-1', 'true', '0.0', '86401'):
            self.config.write_text(text.replace('timeout = 0', 'timeout = ' + bad))
            with self.assertRaisesRegex(ValueError, 'invalid timeout'):
                settings.config(self.home)

    def test_early_budget_and_restart(self):
        self.config.write_text(self.config.read_text() + 'daily_limit = 1\n')
        (self.work / 'request').write_text('320\n')
        self.invoke('resume')
        self.invoke('tick')
        row = self.status()
        self.assertTrue(row['early'])
        self.assertGreaterEqual(row['due'], row['started'] + 320)
        self.assertGreaterEqual(row['eligible_at'], (row['day'] + 1) * 86400)
        cfg = settings.config(self.home)
        self.assertEqual(policy.eligible(row, cfg, row['started'] - 86400), (row['eligible_at'], 1))
        self.assertEqual(policy.eligible(row, cfg, row['eligible_at']), (row['due'], 0))
        self.invoke('pause')
        self.invoke('resume')
        self.assertEqual(self.invoke('tick'), 'idle')
        self.assertEqual(self.status()['due'], row['due'])

    def test_invalid_or_stale_request(self):
        cfg = settings.config(self.home)
        path = self.home / 'wake-after'
        self.invoke('schedule', '300', ok=False)
        self.invoke('cancel', ok=False)
        for data in ('', '0', '-5', '299', '3600', '1' * 5000, '300; echo', '300\n301'):
            path.write_bytes(storage.request_header('test') + data.encode())
            self.assertIsNone(storage.appointment(path, cfg, 'test'))
        path.write_bytes(storage.request_header('old') + b'300')
        self.assertIsNone(storage.appointment(path, cfg, 'new'))
        other = self.work / 'link'
        other.symlink_to(path)
        self.assertIsNone(storage.appointment(other, cfg, 'old'))
        self.invoke('resume')
        self.invoke('tick')
        self.assertFalse(self.status()['early'])
        self.assertFalse(path.exists())

    def test_failure_no_retry_or_early(self):
        (self.work / 'fail').touch()
        (self.work / 'request').write_text('300')
        self.invoke('resume')
        self.assertEqual(self.invoke('tick', ok=False), 'failed')
        row = self.status()
        self.assertEqual(row['exit_code'], 7)
        self.assertEqual(row['due'], row['started'] + 3600)
        self.assertEqual(self.invoke('tick'), 'idle')

    def test_custom_argv_timeout(self):
        command = json.dumps([str(self.base / 'pi'), 'one; $(touch injected)'])
        text = self.config.read_text().replace('["pi", "--no-session", "-p"]', command)
        self.config.write_text(text.replace('timeout = 0', 'timeout = 1'))
        (self.work / 'sleep').touch()
        self.invoke('resume')
        self.assertEqual(self.invoke('tick', ok=False), 'timeout')
        self.assertFalse((self.work / 'injected').exists())
        self.assertEqual(json.loads((self.work / 'calls').read_text())[0][0], 'one; $(touch injected)')
        self.assertEqual(self.status()['used'], 1)

    def test_concurrent_pause(self):
        (self.work / 'sleep').touch()
        self.enable_repeats({'one': '公开理由'})
        with subprocess.Popen([*CLI, 'tick'], env=self.env, stdout=subprocess.PIPE, text=True) as proc:
            try:
                limit = time.monotonic() + 5
                while not (self.work / 'calls').exists():
                    self.assertLess(time.monotonic(), limit)
                    time.sleep(0.05)
                self.assertEqual(self.invoke('tick'), 'busy')
                self.invoke('recover', ok=False)
                self.invoke('pause')
                self.assertEqual(proc.communicate(timeout=4)[0].strip(), 'stopped')
                self.assertEqual(proc.returncode, 1)
            finally:
                if proc.poll() is None:
                    proc.terminate()
        self.assertEqual(self.status()['result'], 'stopped')
        self.assertTrue(self.status()['paused'])
        self.assertEqual(self.status()['used'], 1)
        (self.work / 'sleep').unlink()
        self.set_clock(started=0)
        self.invoke('resume')
        self.assertEqual(self.invoke('tick'), 'ok')

    def test_interrupted_start_requires_confirmation(self):
        for result in (1, 2):  # running, checking
            self.set_clock(result=result, paused=0, used=1)
            self.invoke('tick', ok=False)
            self.invoke('recover')
            self.assertEqual(self.invoke('tick'), 'idle')
            row = self.status()
            self.assertEqual((row['result'], row['used'], row['paused']), ('interrupted', 1, 1))
            self.assertFalse((self.work / 'calls').exists())

    def test_offline_controls_and_project_boundaries(self):
        text = self.config.read_text()
        for work in ('.', self.base, self.home, settings.SKILL, self.work / 'missing'):
            self.config.write_text(text.replace(str(self.work), str(work)))
            self.invoke('check', ok=False)
        self.config.write_text(text)
        self.stop()
        self.invoke('check')
        self.invoke('resume')
        self.invoke('tick', ok=False)
        self.invoke('probe', ok=False)
        self.invoke('pause')
        self.assertEqual(self.status()['used'], 0)
        self.assertFalse((self.work / 'calls').exists())
        self.env['YONDER_KEY'] = 'member.key'
        self.invoke('status', ok=False)

    def test_invalid_configuration_and_identity(self):
        self.invoke('init', '--harness', 'pi', '--owner', self.owner, '--workspace', self.work, ok=False)
        text = self.config.read_text()
        self.env['YONDER_MEMORY_OWNER'] = self.owner
        self.config.write_text(text.replace('pass_env = []', 'pass_env = ["YONDER_MEMORY_OWNER"]'))
        self.invoke('check', ok=False)
        for bad in ('0', 'true', '3601', '-1'):
            self.config.write_text(text.replace('minimum = 300', 'minimum = ' + bad))
            self.invoke('check', ok=False)
        for bad in ('wake_check = "true"', 'wake_check = [""]', 'check_timeout = 0', 'check_timeout = true',
                    'daily_limit = 0', 'daily_limit = true', 'daily_limit = 86401',
                    'repeat_after = -1', 'repeat_after = true', 'repeat_after = 86401'):
            self.config.write_text(text + bad)
            self.invoke('check', ok=False)
        self.config.write_text(text)
        Path(self.env['YONDER_KEY']).chmod(0o644)
        self.invoke('check', ok=False)
        self.invoke('resume')
        self.invoke('tick', ok=False)
        self.assertEqual(self.status()['used'], 0)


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
