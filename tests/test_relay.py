"""Only synthetic members, ephemeral servers and explicitly chosen local files."""
import asyncio
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
import errno
from hashlib import sha256
import json
import os
from socket import EAI_AGAIN, gaierror
from ssl import SSLCertVerificationError
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import patch

from tests.client import ClientCase
from tests.guild import GuildTest, key_hash
from tests.test_https import HTTPSCase
from yonder.common import RELAY_BLOCK as BLOCK, RELAY_KEY, RELAY_LIMIT
from yonder.identity import Member
from yonder.presence import Presence
from yonder.relay import GRACE, TTL, WINDOW
from yonder.relay_client import Refused, Session
from yonder.server import GuildServer
from yonder.service import execute
from yonder.snapshots import backup
from yonder.store import Problem, connect
from yonder.transport import TransportError, request


def checksum(raw):
    return sha256(raw).hexdigest()


def part(raw, offset=0):
    return dict(offset=offset, block=b64encode(raw).decode(), block_hash=checksum(raw))


class Lifecycle(GuildTest):
    def setUp(self):
        super().setUp()
        self.live = Presence()
        self.b_id = self.read(self.b, 'me')['member_id']
        self.room = self.call(self.a, 'dm', dict(member_id=self.b_id, body='hello'))['room_id']
        self.tick = self.enterContext(patch('yonder.relay.tick', return_value=1000))
        listing = self.rpc(self.a, 'list', room_id=self.room)
        self.offer = dict(room_id=self.room, issued=listing['issued'], boot=listing['boot'], peer_id=self.b_id)

    def rpc(self, who, operation, **data):
        return execute(self.path, who, 'relay', dict(operation=operation, **data), RELAY_KEY,
                       clock=lambda: self.now, presence=self.live, connection=connect(self.path, readonly=True))

    def denied(self, code, *args, **data):
        with self.assertRaises(Problem) as failure:
            self.rpc(*args, **data)
        self.assertEqual(failure.exception.code, code)

    def create(self, size):
        secret = key_hash()
        info = self.rpc(self.a, 'create', **self.offer, size=size, secret=secret)
        self.assertEqual(info, self.rpc(self.a, 'create', **self.offer, size=size, secret=secret))
        return dict(transfer=info['transfer'], secret=secret), dict(transfer=info['transfer'], secret=key_hash())

    def test_auth_first_block_backpressure_offsets_and_release(self):
        self.call(self.c, 'join', self.invitation())
        group = self.call(self.a, 'group', dict(member_ids=[self.b_id], title='test'))['room_id']
        for who, room in ((self.a, group), (self.c, self.room)):
            self.denied('not_found', who, 'list', room_id=room)
        up, down = self.create((WINDOW + 2) * BLOCK)
        entry = self.live.relays.entries[up['transfer']]
        self.assertFalse(self.rpc(self.b, 'list', room_id=self.room)['items'])
        self.denied('relay_gone', self.b, 'claim', **down)
        block = b'a' * BLOCK
        self.denied('relay_conflict', self.a, 'push', **up, **part(block, BLOCK))
        self.denied('relay_conflict', self.a, 'push', **up, **part(block) | dict(block_hash='0' * 64))
        self.denied('relay_conflict', self.a, 'finish', **up, file_hash=checksum(block))
        for _ in range(2):
            self.assertEqual(self.rpc(self.a, 'push', **up, **part(block))['received'], BLOCK)
        self.denied('relay_conflict', self.a, 'push', **up, **part(b'b' * BLOCK))
        item, = self.rpc(self.b, 'list', room_id=self.room)['items']
        self.assertEqual((item['received'], item['claimed'], item['uploaded']), (BLOCK, False, False))
        for who in (self.c, self.a):
            self.denied('relay_gone', who, 'claim', **down)
        self.rpc(self.b, 'claim', **down)
        self.denied('relay_gone', self.a, 'revoke', transfer=up['transfer'])
        self.denied('relay_gone', self.b, 'pull', **up, offset=0)
        self.denied('relay_conflict', self.b, 'pull', **down, offset=BLOCK)
        for _ in range(2):
            self.assertEqual(self.rpc(self.b, 'pull', **down, offset=0)['block'], part(block)['block'])
        self.assertTrue(self.rpc(self.b, 'pull', **down, offset=BLOCK)['wait'])
        self.assertFalse(entry.blocks)
        self.denied('relay_conflict', self.b, 'pull', **down, offset=0)
        for n in range(1, WINDOW + 1):
            self.rpc(self.a, 'push', **up, **part(block, n * BLOCK))
        last = part(block, (WINDOW + 1) * BLOCK)
        self.assertTrue(self.rpc(self.a, 'push', **up, **last)['wait'])
        self.assertEqual(len(entry.blocks), WINDOW)
        self.rpc(self.b, 'pull', **down, offset=BLOCK)
        self.rpc(self.b, 'pull', **down, offset=2 * BLOCK)
        self.assertEqual(self.rpc(self.a, 'push', **up, **last)['received'], entry.size)
        self.rpc(self.b, 'abort', **down)
        self.assertFalse(entry.blocks)
        self.denied('relay_gone', self.b, 'claim', transfer=up['transfer'], secret=key_hash())

    def test_capacity_revoke_unclaimed_expiry_and_restart(self):
        self.denied('invalid_integer', self.a, 'create', **self.offer, secret=key_hash(), size=RELAY_LIMIT + 1)
        up, down = self.create(RELAY_LIMIT)
        self.create(RELAY_LIMIT)
        self.denied('relay_full', self.a, 'create', **self.offer, secret=key_hash(), size=1)
        self.rpc(self.a, 'revoke', transfer=up['transfer'])
        self.denied('relay_gone', self.b, 'claim', **down)
        up, down = self.create(0)
        self.rpc(self.a, 'finish', **up, file_hash=checksum(b''))
        self.create(0)
        self.create(0)
        self.denied('relay_full', self.a, 'create', **self.offer, secret=key_hash(), size=0)
        self.tick.return_value += GRACE
        self.live.relays.sweep()
        self.assertEqual(len(self.rpc(self.a, 'list', room_id=self.room)['items']), 1)
        self.tick.return_value = 1000 + TTL
        self.live.relays.sweep()
        self.assertFalse(self.live.relays.entries)
        self.denied('relay_gone', self.b, 'claim', **down)
        self.tick.return_value = 1000
        self.live = Presence()
        self.denied('relay_gone', self.a, 'create', **self.offer, secret=up['secret'], size=0)

    def test_rotation_and_social_restriction_during_transfer(self):
        self.call(self.c, 'join', self.invitation())
        self.appoint_appeals()
        up, down = self.create(1)
        self.rpc(self.a, 'push', **up, **part(b'x'))
        self.rpc(self.b, 'claim', **down)
        self.call(self.b, 'rotate', dict(credential_id=self.read(self.b, 'me')['credential_id'], new_key_hash=key_hash()))
        self.denied('unauthorized', self.b, 'pull', **down, offset=0)
        self.denied('relay_gone', self.a, 'finish', **up, file_hash=checksum(b'x'))
        up, down = self.create(1)
        report = self.call(self.c, 'report', dict(member_id=self.b_id, body='test'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=60, body='test'))
        self.denied('restricted', self.a, 'push', **up, **part(b'x'))

    def test_claim_race_and_unattended_scan(self):
        async def race():
            app = GuildServer(self.path)
            app.presence = self.live
            app.worker.clock = lambda: self.now
            up, down = self.create(1)
            self.rpc(self.a, 'push', **up, **part(b'x'))
            self.rpc(self.a, 'finish', **up, file_hash=checksum(b'x'))
            try:
                # Hold both admission slots until the third claim has been checked.
                # Otherwise a fast writer can free a slot before the last task starts.
                async with app.writer:
                    requests = [down | dict(operation='claim', secret=key_hash()) for _ in range(3)]
                    claims = [asyncio.create_task(app.admit(self.b, 'relay', data, RELAY_KEY, None)) for data in requests]
                    done, pending = await asyncio.wait(claims, timeout=5, return_when=asyncio.FIRST_COMPLETED)
                    self.assertEqual((len(done), len(pending)), (1, 2))
                results = await asyncio.gather(*claims)
                self.assertEqual(sorted(status for status, _ in results), [200, 409, 429])
                self.tick.return_value += GRACE
                await app.scan()
                self.assertFalse(self.live.relays.entries[up['transfer']].blocks)
                self.denied('relay_gone', self.b, 'claim', **down)
            finally:
                app.worker.shutdown()
        asyncio.run(race())


class Offline(TestCase):
    def test_missing_route_temporary_dns_and_certificate(self):
        failures = [TransportError('direct', OSError(errno.ENETUNREACH, 'offline')),
                    TransportError('direct', gaierror(EAI_AGAIN, 'temporary')),
                    TransportError('tls', SSLCertVerificationError())]
        calls = []

        def exchange(data, timeout):
            calls.append(data['operation'])
            raise failures.pop(0)

        with patch('yonder.relay_client.sleep'), self.assertRaises(TransportError) as failure:
            Session(exchange).call('push', **part(b'a'))
        self.assertEqual(failure.exception.reason, 'SSLCertVerificationError')
        self.assertEqual(calls, ['push', 'probe', 'probe'])


class Clients(ClientCase):
    def setUp(self):
        super().setUp()
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'inv')
        peer = self.cli('B', 'join', 'B', self.root / 'inv')['member_id']
        self.room = self.cli('A', 'dm', peer, '--key', 'hello', body=b'hello')['room_id']
        self.source, self.out = self.root / 'private-source', self.root / 'result'

    def test_no_persistent_transfer_state_and_no_follow(self):
        raw = os.urandom(BLOCK + 3)
        self.source.write_bytes(raw)
        link = self.root / 'link'
        link.symlink_to(self.source)
        self.cli('A', 'relay', 'put', self.room, '--file', link, error='relay_failed')
        with connect(self.guild, readonly=True) as db:
            before = db.execute('SELECT count(*) FROM events').fetchone()[0]
            transfer = self.cli('A', 'relay', 'put', self.room, '--file', self.source)['transfer']
            for invalid in (link, self.source, self.root / 'missing' / 'out'):
                self.cli('B', 'relay', 'take', transfer, '--out', invalid, error='relay_failed')
            self.assertEqual(self.source.read_bytes(), raw)
            entry, = self.cli('B', '--brief', 'relay', 'list', self.room)['items']
            self.assertFalse(entry['claimed'])
            backup(self.guild, self.root / 'archive')
            self.cli('B', 'relay', 'take', transfer, '--out', self.out)
            self.assertEqual(self.out.read_bytes(), raw)
            self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
            self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0], before)
            for path in self.root.rglob('*'):
                if path.is_file() and not path.is_symlink() and path not in (self.out, self.source):
                    content = path.read_bytes()
                    for marker in (raw[:64], b64encode(raw[:60]), transfer.encode(), checksum(raw).encode(), self.source.name.encode()):
                        self.assertFalse(marker in content, path.name)
        self.source.write_bytes(b'')
        empty = self.cli('A', 'relay', 'put', self.room, '--file', self.source)['transfer']
        self.cli('B', 'relay', 'take', empty, '--out', self.root / 'empty')
        self.assertEqual((self.root / 'empty').read_bytes(), b'')
        old = self.cli('A', 'relay', 'put', self.room, '--file', self.source)['transfer']
        self.stop()
        self.start(self.guild)
        self.cli('B', 'relay', 'take', old, '--out', self.root / 'lost', error='relay_gone')
        self.assertFalse((self.root / 'lost').exists())

    def test_directory_syntax_cannot_send_or_consume_a_transfer(self):
        self.source.write_bytes(b'example')
        for suffix in ('/', '/.'):
            self.cli('A', 'relay', 'put', self.room, '--file', str(self.source) + suffix, error='relay_failed')
        self.assertFalse(self.cli('A', 'relay', 'list', self.room)['items'])
        transfer = self.cli('A', 'relay', 'put', self.room, '--file', self.source)['transfer']
        for suffix in ('/', '/.'):
            self.cli('B', 'relay', 'take', transfer, '--out', str(self.out) + suffix, error='relay_failed')
            self.assertFalse(self.out.exists())
        item, = self.cli('B', 'relay', 'list', self.room)['items']
        self.assertFalse(item['claimed'])

    def test_local_changes_before_and_during_completion(self):
        member = Member.load(self.root / 'B/member.key')
        self.source.write_bytes(b'abc')
        for stage, changed in (('pull', b'xyz'), ('pull', b''), ('complete', b'abc!'), ('complete', b'xyz')):
            with self.subTest(stage=stage, changed=changed):
                transfer = self.cli('A', 'relay', 'put', self.room, '--file', self.source)['transfer']
                dest = self.root / f'{stage}-{len(changed)}'
                operations = []

                def exchange(data, timeout):
                    operations.append(data['operation'])
                    reply = request(int(self.port), member, 'relay', data, RELAY_KEY, timeout=timeout)
                    if data['operation'] == stage and (stage == 'complete' or 'file_hash' in reply[1]):
                        self.assertEqual(dest.read_bytes(), b'abc')
                        dest.write_bytes(changed)
                    return reply

                with self.assertRaises(Refused) as failure:
                    Session(exchange).run(dict(operation='take', target=transfer, file=None, out=dest))
                self.assertEqual(failure.exception.reply[1]['error'], 'relay_failed')
                self.assertEqual(operations.count('complete'), int(stage == 'complete'))
                self.assertEqual(operations.count('abort'), int(stage == 'pull'))
                self.assertFalse(dest.exists())
                self.assertFalse(self.cli('B', 'relay', 'list', self.room)['items'])

    def test_duplex_pause_both_disconnected_and_missing_receipts(self):
        raw = os.urandom(BLOCK * 6 + 7)
        self.source.write_bytes(raw)
        ready, caught_up = Event(), Event()
        disconnected = Barrier(2, timeout=5)
        received, pushes, lost = [], [], set()
        members = {who: Member.load(self.root / who / 'member.key') for who in 'AB'}

        def exchange(who, data, timeout):
            op = data['operation']
            offset = data.get('offset')
            reply = request(int(self.port), members[who], 'relay', data, RELAY_KEY, timeout=timeout)
            if op == 'push':
                pushes.append(offset)
                if offset == 0:
                    ready.set()
                    self.assertTrue(caught_up.wait(5))
            if op == 'pull' and reply[1].get('wait') and offset == BLOCK and not caught_up.is_set():
                self.assertEqual(self.out.read_bytes(), raw[:BLOCK])
                caught_up.set()
                disconnected.wait()
                raise TimeoutError()
            if op == 'push' and offset == BLOCK:
                disconnected.wait()
                raise TransportError('direct', ConnectionResetError())
            if op in ('create', 'claim', 'finish', 'complete') and op not in lost:
                lost.add(op)
                raise TimeoutError()
            if op == 'pull' and 'block' in reply[1]:
                received.append(offset)
            return reply

        def run(who, **data):
            return Session(lambda *args: exchange(who, *args)).run(data)

        with ThreadPoolExecutor(2) as pool:
            sender = pool.submit(run, 'A', operation='put', room_id=self.room, file=self.source, out=None)
            self.assertTrue(ready.wait(5))
            item, = self.cli('B', 'relay', 'list', self.room)['items']
            self.assertFalse(item['uploaded'])
            result = run('B', operation='take', target=item['transfer'], out=self.out, file=None)
            self.assertEqual(sender.result()['recoveries'], 3)
            self.assertEqual(result['recoveries'], 3)
        self.assertEqual(self.out.read_bytes(), raw)
        self.assertEqual(received, list(range(0, len(raw), BLOCK)))
        self.assertEqual(pushes, received)

    def test_changed_source_bad_checksum_and_cleanup(self):
        raw = os.urandom(BLOCK + 1)
        self.source.write_bytes(raw)
        member = Member.load(self.root / 'A/member.key')

        def exchange(data, timeout):
            status, result = request(int(self.port), member, 'relay', data, RELAY_KEY, timeout=timeout)
            if data['operation'] == 'push':
                self.source.write_bytes(b'changed')
            if data['operation'] == 'pull' and 'file_hash' in result:
                result['file_hash'] = '0' * 64
            return status, result

        with self.assertRaises(Refused):
            Session(exchange).run(dict(operation='put', file=self.source, out=None, room_id=self.room))
        self.assertFalse(self.cli('B', 'relay', 'list', self.room)['items'])
        transfer = self.cli('A', 'relay', 'put', self.room, '--file', self.source)['transfer']
        member = Member.load(self.root / 'B/member.key')
        with self.assertRaises(Refused):
            Session(exchange).run(dict(operation='take', target=transfer, file=None, out=self.out))
        self.assertFalse(self.out.exists())
        self.assertFalse(self.cli('B', 'relay', 'list', self.room)['items'])


class HTTPSRelay(HTTPSCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000')
        self.start(self.guild, '--https-proxy', '127.0.0.1')
        self.start_relay()

    def test_fresh_signatures_after_socket_loss(self):
        member = self.remote('join', 'A', self.guild / 'root.invite')['member_id']
        self.remote('invite', self.root / 'inv')
        self.cli('B', 'join', 'B', self.root / 'inv')
        room = self.cli('B', 'dm', member, '--key', 'contact', body=b'hello')['room_id']
        source = self.root / 'input'
        source.write_bytes(os.urandom(BLOCK + 23))
        lost, proofs = set(), set()
        self.relay.requests.clear()

        def forward(path, *, headers, data):
            reply = self.http(path, headers=headers, data=data)
            if path == '/v1/relay':
                self.assertEqual(reply[1]['Cache-Control'], 'no-store')
                self.assertNotIn(headers['Authorization'], proofs)
                proofs.add(headers['Authorization'])
                op = json.loads(data)['operation']
                if op in ('push', 'pull') and op not in lost:
                    lost.add(op)
                    return reply[0], reply[1], None
            return reply

        self.relay.forward = forward
        with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
            sent = self.remote('relay', 'put', room, '--file', source)
            received = self.cli('B', '--url', self.origin, 'relay', 'take', sent['transfer'], '--out', self.root / 'output')
        self.assertEqual((sent['recoveries'], received['recoveries']), (1, 1))
        self.assertEqual(source.read_bytes(), (self.root / 'output').read_bytes())
        self.assertEqual([p for p, _ in self.relay.requests], ['/v1/challenge', '/v1/relay'] * len(proofs))


class EncryptedRelay(HTTPSCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000')
        pin = self.root / 'A' / 'node.pub'
        pin.parent.mkdir(mode=0o700)
        self.port = '0'
        self.cli('node', 'node-keygen', pin)
        (self.root / 'B').mkdir(mode=0o700)
        (self.root / 'B' / 'node.pub').write_bytes(pin.read_bytes())
        self.start(self.guild, '--rpc-home', self.root / 'node')
        self.start_relay()

    def test_pinned_rpc_never_switches_route(self):
        member = self.remote('join', 'A', self.guild / 'root.invite')['member_id']
        self.remote('invite', self.root / 'inv')
        source, dest = self.root / 'sent', self.root / 'saved'
        source.write_bytes(os.urandom(BLOCK + 1))
        with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
            self.cli('B', '--url', self.origin, 'join', 'B', self.root / 'inv')
            room = self.cli('B', 'dm', member, '--key', 'hi', body=b'hello')['room_id']
            self.relay.requests.clear()
            self.relay.fault = 'drop_second'
            # Drop only the create reply; this fake normally keeps dropping until reset.
            def forward(path, **kwargs):
                if self.relay.fault == 'drop':
                    self.relay.fault = 'drop_once'
                return self.http(path, **kwargs)
            self.relay.forward = forward
            sent = self.remote('relay', 'put', room, '--file', source)
            self.assertEqual(sent['recoveries'], 1)
            self.cli('B', 'relay', 'take', sent['transfer'], '--out', dest)
        self.assertEqual(source.read_bytes(), dest.read_bytes())
        for path, body in self.relay.requests:
            self.assertIn(path, ('/rpc', '/rpc/challenge'))
            self.assertNotIn(sent['transfer'].encode(), body)
