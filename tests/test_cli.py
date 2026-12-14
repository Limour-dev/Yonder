"""Real loopback HTTP, separate clients and a restartable service process."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from yonder.common import encode, secret_file
from yonder.service import execute


class ClientCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.guild = self.root / 'guild'
        self.server = None
        self.addCleanup(self.stop)
        self.boot()

    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000')
        self.start(self.guild)

    def server_command(self, *args):
        subprocess.run([sys.executable, '-m', 'yonder.server', *args], check=True, timeout=10)

    def start(self, guild, *options):
        self.server = subprocess.Popen(
            [sys.executable, '-m', 'yonder.server', 'serve', guild, *options, '--port', '0'],
            stdout=subprocess.PIPE, text=True)
        self.port = self.server.stdout.readline().strip().split(':')[-1]
        self.assertTrue(self.port.isdigit())

    def stop(self):
        if self.server is None:
            return
        if self.server.poll() is None:
            self.server.kill()
        self.server.communicate(timeout=10)
        self.server = None

    def cli(self, who, *args, body=b'', error=None):
        python = os.getenv('YONDER_TEST_PYTHON', sys.executable) if who == 'B' else sys.executable
        result = subprocess.run(
            [python, '-m', 'yonder', '--port', self.port, '--home', self.root / who, *args],
            input=body, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, int(error is not None), result.stderr)
        if error:
            self.assertEqual(json.loads(result.stderr)['error'], error)
            self.assertFalse(result.stdout)
        else:
            self.assertFalse(result.stderr)
            return json.loads(result.stdout)

    def check_funds(self, a, b, locked):
        wa, wb = self.cli('A', 'wallet'), self.cli('B', 'wallet')
        self.assertEqual((wa['available_g'], wb['available_g'], wa['escrow_g'] + wb['escrow_g']),
                         (a, b, locked))
        self.assertEqual(a + b + locked, 2000)

    def http(self, path, *, headers=None, data=None):
        conn = HTTPConnection('127.0.0.1', int(self.port), timeout=5)
        try:
            conn.request('GET' if data is None else 'POST', path, data, headers or {})
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()


class TwoClients(ClientCase):
    def test_pasted_invite_replays_like_file_and_cannot_be_reused(self):
        root = (self.guild / 'root.invite').read_bytes()
        self.assertRegex(root, rb'^(?:[A-HJ-NP-Z2-9]{4}-){4}[A-HJ-NP-Z2-9]{4}\n$')
        first = self.cli('A', 'join', '甲', body=root.lower().replace(b'-', b''))
        self.assertEqual(first, self.cli('A', 'join', '甲', self.guild / 'root.invite'))
        path = self.root / 'b.invite'
        issued = self.cli('A', 'invite', path)
        code = path.read_bytes().strip()
        self.assertNotIn(code, encode(issued))
        for bad in (b'', b'too-short', b'I' * 20, b'\xff', b' ' * 129 + code):
            self.cli('B', 'join', '乙', body=bad, error='invalid_invite')
        self.assertFalse((self.root / 'B' / 'member.key').exists())
        joined = self.cli('B', 'join', '乙', body=b' ' + code.lower() + b'\r\n')
        self.assertNotIn(code, encode(joined))
        self.assertEqual(joined, self.cli('B', 'join', '乙', path))
        self.assertEqual(self.cli('B', 'me')['invited_by'], first['member_id'])
        self.cli('C', 'join', '丙', body=code, error='invalid_invite')
        self.cli('B', 'invite', self.root / 'c.invite', error='forbidden')
        self.check_funds(1000, 1000, 0)

    def test_legacy_invitation_file_and_prompt(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        path = self.root / 'old.invite'
        path.write_bytes(b'invite_' + os.urandom(32).hex().encode() + b'\n')
        path.chmod(0o600)
        self.cli('A', 'invite', path)
        joined = self.cli('B', 'join', 'B', path)
        self.assertEqual(joined, self.cli('B', 'join', 'B', body=path.read_bytes()))

    def test_invite_withdrawal_survives_snapshot_and_two_new_members_trade(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        lost = self.root / 'lost.invite'
        issued = self.cli('A', 'invite', lost)
        revoke = ('revoke-invite', issued['invite_id'])
        receipt = self.cli('A', *revoke)
        self.assertEqual(receipt['state'], 'revoked')
        snapshot = self.root / 'snapshot'
        self.server_command('backup', self.guild, snapshot)
        self.stop()
        self.start(snapshot)
        self.assertEqual(self.cli('A', *revoke), receipt)
        self.assertEqual(self.cli('A', 'invite', lost), issued)
        self.assertEqual(self.cli('A', 'invites')['items'][0]['state'], 'revoked')
        self.cli('B', 'join', 'B', lost, error='invalid_invite')
        for name in ('B', 'C'):
            path = self.root / f'{name}.invite'
            self.cli('A', 'invite', path)
            self.cli(name, 'join', name, path)
        items = self.cli('A', 'invites')['items']
        self.assertEqual([row['state'] for row in items], ['used', 'used', 'revoked'])
        self.cli('A', 'revoke-invite', items[0]['invite_id'], error='invite_unavailable')
        task = self.cli('B', 'post', 'test', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', '--key', 'post')['task_id']
        attempt = self.cli('C', 'take', task, '--version', '1', '--key', 'take')['attempt_id']
        self.cli('C', 'submit', attempt, '--key', 'submit', body=b'done')
        self.assertNotIn('submission', self.cli('A', 'show', task))
        self.cli('B', 'accept', attempt, '--key', 'pay')
        for name, expected in [('A', 1000), ('B', 500), ('C', 1500)]:
            wallet = self.cli(name, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (expected, 0))

    def test_web_only_serves_named_assets(self):
        for path, mime in [('/', 'text/html'), ('/app.js', 'text/javascript'),
                           ('/style.css', 'text/css'), ('/horizon.svg', 'image/svg+xml')]:
            with self.subTest(path=path):
                status, headers, body = self.http(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers.get_content_type(), mime)
                self.assertTrue(body)
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
                self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
                self.assertNotIn('Access-Control-Allow-Origin', headers)
        for path in ('/root.invite', '/guild.sqlite3', '/../server.py', '/%2e%2e/schema.sql',
                     '/member.key', '/v1/me', '/app.js?file=secret'):
            self.assertEqual(self.http(path)[0], 404)

    def test_web_requires_local_host_same_origin_and_member(self):
        self.assertEqual(self.http('/', headers={'Host': 'other.example'})[0], 403)
        host = '127.0.0.1:18787'  # forwarded local port need not match the service port
        headers = {'Host': host, 'Origin': 'http://' + host, 'Content-Type': 'application/json'}
        self.assertEqual(self.http('/v1/me', headers=headers, data=b'{}')[0], 401)
        me = self.cli('A', 'join', 'A', self.guild / 'root.invite')
        headers['Authorization'] = 'Bearer ' + secret_file(self.root / 'A' / 'member.key', 'member')
        status, _, body = self.http('/v1/me', headers=headers, data=b'{}')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['member_id'], me['member_id'])
        for origin in ['null', 'http://other.example', 'http://127.0.0.1:18788']:
            status, _, _ = self.http('/v1/me', headers=headers | {'Origin': origin}, data=b'{}')
            self.assertEqual(status, 403)

    def test_abandon_and_replay_on_snapshot(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        invitation = self.root / 'b.invite'
        self.cli('A', 'invite', invitation)
        self.cli('B', 'join', 'B', invitation)
        options = ['--duration-seconds', '600', '--allow-abandon']
        task = self.cli('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', *options, '--key', 'post')['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1', *options, '--key', 'take')['attempt_id']
        args = ['abandon', attempt, '--key', 'stop']
        body = '已查阅资料，仍缺原文。\n'.encode()
        receipt = self.cli('B', *args, body=body)
        self.assertEqual(receipt['refund_g'] + receipt['forfeit_g'], 100)
        snapshot = self.root / 'snapshot'
        self.server_command('backup', self.guild, snapshot)
        self.stop()
        self.start(snapshot)
        self.assertEqual(self.cli('B', *args, body=body), receipt)
        self.assertEqual(self.cli('A', 'failures', task)['items'][0]['body'], body.decode())
        self.check_funds(500, 900 + receipt['refund_g'], receipt['reward_g'])

    def test_extend_and_replay_on_active_snapshot(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        invitation = self.root / 'b.invite'
        self.cli('A', 'invite', invitation)
        self.cli('B', 'join', 'B', invitation)
        options = ['--duration-seconds', '600', '--allow-abandon', '--extension-seconds', '300']
        task = self.cli('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', *options, '--key', 'post')['task_id']
        claim = self.cli('B', 'take', task, '--version', '1', *options, '--key', 'take')
        attempt = claim['attempt_id']
        args = ['extend', attempt, '--add-deposit', '100', '--key', 'more']
        receipt = self.cli('B', *args)
        self.assertEqual((receipt['add_deposit_g'], receipt['total_deposit_g']), (100, 200))
        snapshot = self.root / 'snapshot'
        self.server_command('backup', self.guild, snapshot)
        self.stop()
        self.start(snapshot, '--resume-timers')
        self.assertEqual(self.cli('B', *args), receipt)
        row = self.cli('A', 'show', task)
        self.assertEqual(row['initial_deadline_at'], claim['deadline_at'])
        self.assertEqual(row['deadline_at'], receipt['deadline_at'])
        self.check_funds(500, 800, 700)
        self.cli('B', 'submit', attempt, '--key', 'deliver', body=b'done')
        self.cli('A', 'accept', attempt, '--key', 'release')
        self.check_funds(500, 1500, 0)

    def test_restricted_job_with_multiple_exclusions(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        ids = {}
        for member in ('B', 'C', 'D'):
            path = self.root / f'{member}.invite'
            self.cli('A', 'invite', path)
            ids[member] = self.cli(member, 'join', member, path)['member_id']
        args = ['post', 'reserved', '--criteria', 'text', '--reward', '500', '--deposit', '100',
                '--target-member-id', ids['B'], '--priority-seconds', '600',
                '--exclude-member-id', ids['C'], '--exclude-member-id', ids['D'], '--key', 'post']
        post = self.cli('A', *args)
        self.assertEqual(post, self.cli('A', *args))
        task = post['task_id']
        rules = self.cli('A', 'show', task)['terms']
        self.assertEqual(rules['member_filter']['excluded_member_ids'], [ids['C'], ids['D']])
        self.assertNotIn('member_filter', self.cli('B', 'show', task)['terms'])
        self.assertTrue(self.cli('B', 'list')['items'][0]['can_decline_priority'])
        decline = ['decline-priority', task, '--version', '1', '--key', 'decline']
        self.cli('C', *decline, error='forbidden')
        receipt = self.cli('B', *decline)
        self.assertEqual(receipt['version'], 2)
        self.assertEqual(self.cli('B', *decline), receipt)
        take = ['take', task, '--version', '2', '--key', 'take']
        for actor in ('C', 'D'):
            self.assertFalse(self.cli(actor, 'list')['items'][0]['eligible_to_take'])
            self.cli(actor, *take, error='forbidden')
        claim = self.cli('B', *take)
        self.cli('B', 'submit', claim['attempt_id'], '--key', 'submit', body=b'done')
        self.cli('A', 'accept', claim['attempt_id'], '--key', 'accept')
        self.check_funds(500, 1500, 0)

    def test_subcontract_after_snapshot_and_parent_abandonment(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        for member in ('B', 'C'):
            path = self.root / f'{member}.invite'
            self.cli('A', 'invite', path)
            self.cli(member, 'join', member, path)
        options = ['--duration-seconds', '600', '--allow-subcontract', '--allow-abandon']
        task = self.cli('A', 'post', 'parent', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', *options, '--key', 'parent')['task_id']
        self.assertEqual(self.cli('B', 'show', task)['terms']['template'], 'm2-subcontract-test-v1')
        attempt = self.cli('B', 'take', task, '--version', '1', *options, '--key', 'take')['attempt_id']
        link = ['--parent-attempt-id', attempt]
        args = ['post', 'child', '--criteria', 'text', '--reward', '200', '--deposit', '50',
                *link, '--key', 'child']
        post = self.cli('B', *args)
        self.cli('B', 'abandon', attempt, '--key', 'stop', body=b'private failure')
        snapshot = self.root / 'snapshot'
        self.server_command('backup', self.guild, snapshot)
        self.stop()
        self.start(snapshot)
        self.assertEqual(self.cli('B', *args), post)
        self.assertEqual([t['task_id'] for t in self.cli('C', 'list', *link)['items']], [post['task_id']])
        claim = self.cli('C', 'take', post['task_id'], '--version', '1', '--key', 'take')['attempt_id']
        self.cli('C', 'submit', claim, '--key', 'submit', body=b'private delivery')
        self.cli('B', 'accept', claim, '--key', 'pay')
        row = self.cli('A', 'show', post['task_id'])
        self.assertEqual((row['parent_task_id'], row['parent_attempt_id']), (task, attempt))
        self.assertNotIn('submission', row)
        self.assertEqual(self.cli('C', 'wallet')['available_g'], 1200)

    def test_dispute_and_settle_from_pending_snapshot(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        invitation = self.root / 'b.invite'
        self.cli('A', 'invite', invitation)
        self.cli('B', 'join', 'B', invitation)
        options = ['--duration-seconds', '600', '--allow-dispute']
        task = self.cli('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', *options, '--key', 'post')['task_id']
        row = self.cli('B', 'show', task)
        self.assertEqual(row['terms']['template'], 'm2-dispute-test-v1')
        attempt = self.cli('B', 'take', task, '--version', '1', *options, '--key', 'take')['attempt_id']
        self.cli('B', 'submit', attempt, '--key', 'delivery', body=b'done')
        body = '缺少出处。'
        case = self.cli('A', 'dispute', attempt, '--key', 'dispute', body=body.encode())
        args = ['propose', attempt, '--after-id', case['event_id'], '--publisher-refund', '125',
                '--key', 'offer']
        offer = self.cli('A', *args)
        self.check_funds(500, 900, 600)
        snapshot = self.root / 'snapshot'
        self.server_command('backup', self.guild, snapshot)
        self.stop()
        self.start(snapshot)
        row = self.cli('B', 'show', task)
        self.assertEqual(row['dispute']['body'], body)
        self.assertEqual(row['offer']['worker_reward_g'], 375)
        self.assertEqual(self.cli('A', *args), offer)
        self.cli('A', 'accept', attempt, '--key', 'accept', error='state_changed')
        confirm = ['settle', attempt, '--offer-id', row['offer']['event_id'],
                   '--publisher-refund', '125', '--key', 'settle']
        receipt = self.cli('B', *confirm)
        self.assertEqual(receipt['state'], 'completed')
        self.assertEqual(self.cli('B', *confirm), receipt)
        self.check_funds(625, 1375, 0)

    def test_timer_scan_and_restart_guard(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        invitation = self.root / 'b.invite'
        self.cli('A', 'invite', invitation)
        self.cli('B', 'join', 'B', invitation)
        task = self.cli('A', 'post', 'timed', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', '--duration-seconds', '1', '--key', 'post')['task_id']
        take = ['take', task, '--version', '1', '--key', 'take']
        self.cli('B', *take, error='state_changed')
        claim = self.cli('B', *take, '--duration-seconds', '1')
        self.assertTrue(claim['deadline_at'].endswith('+00:00'))
        limit = time.monotonic() + 8
        while self.cli('A', 'show', task)['state'] != 'open':
            self.assertLess(time.monotonic(), limit, 'automatic scan did not reopen task')
            time.sleep(0.1)
        self.cli('B', 'submit', claim['attempt_id'], '--key', 'late', body=b'late', error='expired')
        self.check_funds(500, 900, 600)
        self.stop()
        # Simulate a second attempt whose deadline passed while the server was down.
        token = secret_file(self.root / 'B' / 'member.key', 'member')
        execute(self.guild, token, 'take', {'task_id': task, 'version': 2, 'duration_seconds': 1},
                'retry', clock=lambda: '2020-01-01T00:00:00.000000+00:00')
        stopped = subprocess.run([sys.executable, '-m', 'yonder.server', 'serve', self.guild,
                                  '--port', '0'], capture_output=True, timeout=5)
        self.assertNotEqual(stopped.returncode, 0)
        self.assertIn(b'--resume-timers', stopped.stderr)
        self.start(self.guild, '--resume-timers')
        row = self.cli('B', 'list')['items'][0]
        self.assertEqual((row['version'], row['reward_g'], row['duration_seconds']), (3, 700, 1))
        self.check_funds(500, 800, 700)


class Recovery(ClientCase):
    """Also run against the container by python -m tests.compose_smoke."""

    def recreate(self):
        self.stop()
        self.start(self.guild)

    def backup(self, snapshot):
        self.server_command('backup', self.guild, snapshot)

    def stop_and_inspect(self):
        self.stop()
        refused = subprocess.run([sys.executable, '-m', 'yonder.server', 'serve', self.guild,
                                  '--port', '0'], capture_output=True, timeout=5)
        self.assertEqual(refused.returncode, 1)
        self.assertIn(b'--resume-timers', refused.stderr)
        return self.inspect(self.guild)

    def inspect(self, directory):
        return json.loads(subprocess.check_output(
            [sys.executable, '-m', 'yonder.server', 'inspect', directory], timeout=10))

    def records(self):
        return [self.cli(who, action) for who in ('A', 'B') for action in ('me', 'wallet', 'history')]

    def test_round_trip_restart_and_restore(self):
        a = self.cli('A', 'join', '甲', self.guild / 'root.invite')
        invitation = self.root / 'b.invite'
        receipt = self.cli('A', 'invite', invitation)
        self.assertEqual(receipt, self.cli('A', 'invite', invitation))
        b = self.cli('B', 'join', 'باء', invitation)
        self.assertEqual(b, self.cli('B', 'join', 'باء', invitation))
        self.assertNotEqual(a['member_id'], b['member_id'])
        self.assertEqual(self.cli('B', 'me')['invited_by'], a['member_id'])
        self.assertEqual(a['node_id'], b['node_id'])
        self.assertNotEqual(a['node_id'], b['guild_id'])
        self.check_funds(1000, 1000, 0)

        post = ['post', '翻译', '--criteria', '原样保留标点', '--reward', '500',
                '--deposit', '100', '--key', 'publish.1']
        task = self.cli('A', *post)['task_id']
        self.assertEqual(self.cli('A', *post)['task_id'], task)
        self.cli('A', 'post', 'new', *post[2:], error='idempotency_conflict')
        self.check_funds(500, 1000, 500)
        self.assertEqual(self.cli('B', 'list')['items'][0]['task_id'], task)
        contract = self.cli('B', 'show', task)
        self.assertEqual(contract['criteria'], '原样保留标点')
        self.assertEqual(contract['terms']['acceptance'], 'manual_publisher')
        attempt = self.cli('B', 'take', task, '--version', str(contract['version']),
                           '--key', 'claim.1')['attempt_id']
        self.check_funds(500, 900, 600)
        delivery = 'سلام，Yonder!\nnot a command: $(exit 1)\n'
        self.cli('B', 'submit', attempt, '--key', 'delivery.1', body=delivery.encode())
        self.check_funds(500, 900, 600)
        self.assertEqual(self.cli('A', 'show', task)['submission']['body'], delivery)
        # Drop the connection without reading any response. Wait for the commit
        # via the other client so the retry cannot accidentally be the first write.
        conn = HTTPConnection('127.0.0.1', int(self.port), timeout=5)
        token = secret_file(self.root / 'A' / 'member.key', 'member')
        conn.request('POST', '/v1/accept', encode({'attempt_id': attempt}),
                     {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token,
                      'Idempotency-Key': 'release.1'})
        conn.close()
        deadline = time.monotonic() + 5
        while self.cli('B', 'show', task)['state'] != 'completed':
            self.assertLess(time.monotonic(), deadline, 'missing commit after disconnect')
            time.sleep(0.05)
        accept = ['accept', attempt, '--key', 'release.1']
        settled = self.cli('A', *accept)
        self.check_funds(500, 1500, 0)
        history = self.cli('B', 'history')
        self.assertEqual([row['kind'] for row in history['items']], ['return', 'pay', 'lock', 'grant'])
        self.assertEqual(history['items'][0]['event_id'], settled['event_id'])

        def verify_settlement(records):
            self.assertEqual(self.cli('A', *accept), settled)
            self.cli('A', 'accept', attempt, '--key', 'another', error='state_changed')
            self.assertEqual(self.cli('B', 'show', task)['state'], 'completed')
            self.assertEqual(self.records(), records)

        records = self.records()
        self.recreate()
        verify_settlement(records)
        self.check_funds(500, 1500, 0)

        # Back up with a live timer as well as a completed commission.
        duration = ['--duration-seconds', '3600']
        timed = self.cli('A', 'post', 'timed', '--criteria', 'text', '--reward', '200',
                         '--deposit', '100', *duration, '--key', 'post.2')['task_id']
        claim = self.cli('B', 'take', timed, '--version', '1', *duration, '--key', 'claim.2')
        self.check_funds(300, 1400, 300)
        records = self.records()
        snapshot = self.root / 'backup'
        self.backup(snapshot)
        self.assertFalse((snapshot / 'root.invite').exists())
        source = self.stop_and_inspect()
        restored = self.inspect(snapshot)
        for report in (source, restored):
            self.assertEqual((report['node_id'], report['guild_id']), (a['node_id'], a['guild_id']))
            self.assertEqual(report['timers'], dict(active_count=1, active_deposit_g=100,
                                                    earliest_deadline_at=claim['deadline_at'],
                                                    due_count=0, due_deposit_g=0))
        self.start(snapshot, '--resume-timers')
        verify_settlement(records)
        self.assertEqual(self.cli('B', 'show', timed)['attempt_id'], claim['attempt_id'])
        self.check_funds(300, 1400, 300)
