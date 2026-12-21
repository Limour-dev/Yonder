"""Real loopback streams, isolated database, no external client or server."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.client import HTTPMessage
from io import StringIO
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from tests.guild import POST
from yonder import rpc, sealed, social
from yonder.endpoints import decode_json, web_request
from yonder.limits import Buckets, client_address
from yonder.identity import Member
from yonder.common import digest, encode
from yonder.secret_files import invite_code, invite_file
from yonder.httpd import Connections
from yonder.server import READ_SLOTS, GuildServer
from yonder.service import execute
from yonder.genesis import initialize
from yonder.snapshots import check_snapshot
from yonder.store import connect, utc_now
from yonder.transport import encrypted_request, request
from yonder.parameters import PAGE_SIZE
from yonder.waiting import MAX_WAITS, PER_MEMBER


class Admission(unittest.TestCase):
    def test_proxy_origin_and_signed_json_before_dispatch(self):
        headers = HTTPMessage()
        headers['Host'] = 'example.test:443'
        headers['X-Forwarded-Proto'] = 'https'
        self.assertTrue(web_request(headers, True))
        self.assertFalse(web_request(headers, True, post=True))
        headers['Origin'] = 'https://example.test:443'
        self.assertTrue(web_request(headers, True, post=True))
        self.assertFalse(web_request(headers, False, post=True))
        headers['Origin'] = 'https://example.test:443'
        self.assertFalse(web_request(headers, True, post=True))
        for raw in (b'{"a":{"id":1,"id":2}}', br'{"name":"\ud800"}'):
            with self.assertRaises(ValueError):
                decode_json(raw)

    def test_refill_and_capacity_do_not_evict_a_live_budget(self):
        limits = Buckets(2, 1, capacity=2)
        with patch('yonder.limits.monotonic', return_value=0) as clock:
            self.assertTrue(limits.allow('one'))
            self.assertTrue(limits.allow('one'))
            self.assertTrue(limits.allow('two'))
            self.assertFalse(limits.allow('three'))
            clock.return_value = 0.75
            self.assertFalse(limits.allow('one'))
            clock.return_value = 1
            self.assertTrue(limits.allow('one'))
            self.assertFalse(limits.allow('one'))
            clock.return_value = 2
            self.assertTrue(limits.allow('three'))
            self.assertEqual(list(limits.entries), ['one', 'three'])

    def test_address_requires_one_overwritten_ip_from_trusted_tls_proxy(self):
        peer = '127.0.0.1'
        headers = HTTPMessage()
        headers['X-Forwarded-For'] = '::ffff:192.0.2.1'
        self.assertEqual(client_address(peer, headers, True), peer)
        headers['X-Forwarded-Proto'] = 'https'
        self.assertEqual(client_address(peer, headers, False), peer)
        self.assertEqual(client_address(peer, headers, True), '192.0.2.1')
        headers['X-Forwarded-For'] = '192.0.2.2'
        self.assertEqual(client_address(peer, headers, True), peer)
        for value in ('192.0.2.1, 192.0.2.2', 'unknown', '::1%zone'):
            del headers['X-Forwarded-For']
            headers['X-Forwarded-For'] = value
            self.assertEqual(client_address(peer, headers, True), peer)


class Loopback(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'guild'
        initialize(directory, 1000)
        self.app = GuildServer(directory)
        self.member = Member.generate()
        self.handle = self.member.handle
        self.join = encode({'invite': invite_file(directory / 'root.invite')})

    def post(self, action, body):
        data = json.loads(body)
        proof = self.member.authorize(self.app.challenges.challenge().hex(), action, data if isinstance(data, dict) else {}, 'one')
        return (f'POST /v1/{action} HTTP/1.1\r\nHost: localhost\r\nAuthorization: {proof}\r\n'
                f'Idempotency-Key: one\r\nContent-Type: application/json\r\n'
                f'Connection: close\r\nContent-Length: {len(body)}\r\n\r\n').encode() + body

    async def request(self, raw):
        async with asyncio.timeout(3):
            reader, writer = await asyncio.open_connection(*self.address)
            try:
                writer.write(raw)
                writer.write_eof()
                head, body = (await reader.read()).split(b'\r\n\r\n', 1)
                self.assertIn(b'Connection: close', head)
                self.assertIn(f'Content-Length: {len(body)}'.encode(), head)
                return int(head.split()[1]), body
            finally:
                writer.close()
                await writer.wait_closed()


class ServerLifetime(Loopback):
    def track_writer(self, before_commit):
        trace = []

        class Tracked(sqlite3.Connection):
            def commit(db):
                before_commit(db)
                super().commit()
                trace.append(('commit', threading.current_thread()))

            def close(db):
                super().close()
                trace.append(('close', threading.current_thread()))

        self.enterContext(patch.object(sqlite3, 'connect', partial(sqlite3.connect, factory=Tracked)))
        return trace

    async def test_failed_first_scan_never_accepts_and_joins_writer(self):
        def fail(db):
            self.assertTrue(db.in_transaction)
            raise sqlite3.OperationalError('startup scan')

        trace = self.track_writer(fail)
        with patch.object(asyncio.Server, 'start_serving') as start:
            with self.assertRaisesRegex(sqlite3.OperationalError, 'startup scan'):
                await self.app.serve('127.0.0.1', 0)
            start.assert_not_called()
        (preflight, reader), (event, owner) = trace
        self.assertEqual((preflight, event), ('close', 'close'))
        self.assertIsNot(reader, owner)
        self.assertFalse(owner.is_alive())

    async def test_stop_cancels_queued_request_but_waits_for_running_commit(self):
        loop = asyncio.get_running_loop()
        ready, started, queued = asyncio.Event(), asyncio.Event(), asyncio.Event()
        release = threading.Event()
        outcome = self.app.outcome

        def listening(message, *, flush):
            self.address = ('127.0.0.1', int(message.rsplit(':', 1)[1]))
            ready.set()

        def pause(db):
            row = db.execute("SELECT id FROM events WHERE action=31").fetchone()
            if row:
                self.join_event = f'{row[0]:016x}'
                loop.call_soon_threadsafe(started.set)
                self.assertTrue(release.wait(5))

        async def observe(handle, action, data, key):
            if action == 'post':
                queued.set()
            return await outcome(handle, action, data, key)

        async def send(action, body):
            reader, writer = await asyncio.open_connection(*self.address)
            self.addAsyncCleanup(writer.wait_closed)
            self.addCleanup(writer.close)
            writer.write(self.post(action, body))
            return reader

        trace = self.track_writer(pause)
        with (patch('yonder.server.print', listening), patch.object(self.app, 'outcome', observe),
              patch('yonder.server.sleep', lambda _: asyncio.Event().wait())):
            serving = asyncio.create_task(self.app.serve('127.0.0.1', 0))
            try:
                async with asyncio.timeout(3):
                    await ready.wait()
                    first = await send('join', self.join)
                    await started.wait()
                    second = await send('post', encode(POST))
                    await queued.wait()
                    serving.cancel()
                    # Both HTTP handlers stop even while the worker is blocked.
                    self.assertEqual(await first.read(), b'')
                    self.assertEqual(await second.read(), b'')
                    self.assertFalse(serving.done())
            finally:
                release.set()
                if not serving.cancelling():
                    serving.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await serving

        (preflight, reader), *writes = trace
        self.assertEqual(preflight, 'close')
        owner = writes[0][1]
        self.assertIsNot(reader, owner)
        self.assertEqual(writes, [('commit', owner), ('commit', owner), ('close', owner)])
        self.assertFalse(owner.is_alive())
        # The lost join response is replayable. The queued post didn't take funds.
        replay = execute(self.app.directory, self.handle, 'join', json.loads(self.join), 'one')
        self.assertEqual(replay['event_id'], self.join_event)
        wallet = execute(self.app.directory, self.handle, 'wallet', {})
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (1000, 0))


class Serving(Loopback):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addAsyncCleanup(asyncio.to_thread, self.app.worker.shutdown)
        self.clients = Connections(self.app.dispatch)
        self.addCleanup(self.clients.stop)
        listener = await asyncio.start_server(self.clients, '127.0.0.1', 0)
        await self.enterAsyncContext(listener)
        self.address = listener.sockets[0].getsockname()

    async def exchange(self, reader, writer, request, status=200, *, close=False):
        async with asyncio.timeout(3):
            writer.write(request)
            head = await reader.readuntil(b'\r\n\r\n')
            self.assertEqual(int(head.split()[1]), status)
            self.assertIn(b'Connection: close' if close else b'Connection: keep-alive', head)
            length = int(head.split(b'Content-Length: ')[1].split(b'\r\n')[0])
            body = await reader.readexactly(length)
            if close:
                self.assertEqual(await reader.read(), b'')
            return body

    def http_client(self):
        # Blocking clients must not compete with the server for its asyncio workers.
        clients = ThreadPoolExecutor(max_workers=20)
        self.addAsyncCleanup(asyncio.to_thread, clients.shutdown)
        loop = asyncio.get_running_loop()

        async def call(member, action, data, key='one'):
            status, result = await loop.run_in_executor(clients, request, self.address[1], member, action, data, key)
            self.assertEqual(status, 200, result.get('error'))
            return result

        return call


class AsyncServer(Serving):
    async def test_twenty_signed_members_settle_behind_one_address(self):
        call = self.http_client()

        async def join(member, index):
            code = invite_code()
            await call(self.member, 'invite', {'invite_hash': digest(code)}, f'invite-{index}')
            await call(member, 'join', {'invite': code})

        async def trade(publisher, worker):
            job = await call(publisher, 'post', POST)
            taken = await call(worker, 'take', dict(task_id=job['task_id'], version=1))
            ref = dict(attempt_id=taken['attempt_id'])
            await call(worker, 'submit', ref | {'body': 'synthetic'})
            paid = await call(publisher, 'accept', ref)
            self.assertEqual(await call(publisher, 'accept', ref), paid)

        members = [self.member] + [Member.generate() for _ in range(19)]
        await call(self.member, 'join', json.loads(self.join))
        await asyncio.gather(*(join(m, i) for i, m in enumerate(members[1:])))
        await asyncio.gather(*(trade(p, w) for p, w in zip(members[:10], members[10:], strict=True)))
        pages = await asyncio.gather(*(call(m, 'lobby', {}, '') for m in members))
        for page, available in zip(pages, [500] * 10 + [1500] * 10, strict=True):
            self.assertEqual(page['wallet']['available_g'], available)
            self.assertEqual(page['wallet']['escrow_g'], 0)
        with connect(self.app.directory, readonly=True) as db:
            db.execute('BEGIN')
            self.assertEqual(check_snapshot(db), 20000)

    async def test_challenge_and_request_budgets_are_separate(self):
        self.app.challenge_limits = Buckets(1, 1)
        self.app.request_limits = Buckets(1, 1)
        raw = (b'POST /v1/challenge HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n'
               b'X-Forwarded-For: 192.0.2.1\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}')
        with patch('yonder.limits.monotonic', return_value=0):
            self.assertEqual((await self.request(raw))[0], 200)
            status, reply = await self.request(raw.replace(b'192.0.2.1', b'192.0.2.2'))
            self.assertEqual((status, json.loads(reply)['error']), (429, 'rate_limited'))
            self.assertEqual(len(self.app.challenges.pending), 1)
            self.assertEqual((await self.request(self.post('join', self.join)))[0], 200)
            self.assertEqual((await self.request(self.post('me', b'{}')))[0], 429)

    async def test_encrypted_challenge_and_signed_write_limits(self):
        node = sealed.MLKEM768PrivateKey.generate()
        self.app.receiver = rpc.Receiver(node)
        self.app.challenge_limits = Buckets(1, 1)
        self.app.write_limits = Buckets(1, 1)

        def post(path, body):
            return self.request((f'POST /rpc{path} HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/octet-stream\r\n'
                                 f'Content-Length: {len(body)}\r\n\r\n').encode() + body)

        with patch('yonder.limits.monotonic', return_value=0):
            status, nonce = await post('/challenge', b'')
            self.assertEqual(status, 200)
            self.assertEqual(await post('/challenge', b''), (429, b''))
            self.assertTrue(self.app.write_limits.allow(self.handle))
            data = json.loads(self.join)
            proof = self.member.authorize(nonce.hex(), 'join', data, 'one')
            frame, key = rpc.pack(node.public_key(), nonce, proof, 'join', data, 'one')
            status, reply = await post('', frame)
            self.assertEqual(status, 200)
            self.assertEqual(rpc.unpack(key, nonce, reply)[0], 429)
            self.assertIsNone(self.app.worker.db)

    async def test_reads_share_credential_limit_and_rejected_writes_can_retry(self):
        self.app.write_limits = Buckets(1, 1)
        self.app.read_limits = Buckets(1, 1)
        with patch('yonder.limits.monotonic', return_value=0) as clock:
            self.assertEqual((await self.request(self.post('join', self.join)))[0], 200)
            self.assertEqual((await self.request(self.post('me', b'{}')))[0], 200)
            token = self.app.sessions.issue(self.handle)['access_token']
            read = (f'POST /v1/lobby HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {token}\r\n'
                    'Content-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}').encode()
            self.assertEqual((await self.request(read))[0], 429)
            self.assertEqual((await self.request(self.post('post', encode(POST))))[0], 429)
            self.assertEqual(await self.app.scan(), 0)
            clock.return_value = 1
            status, wallet = await self.request(self.post('wallet', b'{}'))
            self.assertEqual((status, json.loads(wallet)['available_g']), (200, 1000))
            self.assertEqual((await self.request(self.post('post', encode(POST))))[0], 200)

    async def test_log_omits_request_and_exception_material(self):
        raw = self.post('join', self.join)
        with (patch('yonder.server.execute', side_effect=RuntimeError(raw.decode())),
              patch('sys.stderr', new_callable=StringIO) as log):
            status, body = await self.request(raw)
            self.assertEqual((status, json.loads(body)['error']), (500, 'internal_error'))
            self.assertNotIn(json.loads(self.join)['invite'].encode(), body)
            self.assertEqual(log.getvalue(), 'request error: RuntimeError\n')

    async def test_reuse_reauthenticates_and_replays_only_one_join(self):
        reader, writer = await asyncio.open_connection(*self.address)
        self.addAsyncCleanup(writer.wait_closed)
        self.addCleanup(writer.close)
        send = partial(self.exchange, reader, writer)
        await send(b'GET / HTTP/1.1\r\nHost: localhost\r\n\r\n')
        join = self.post('join', self.join).replace(b'Connection: close', b'Connection: Keep-Alive')
        receipt = await send(join)
        retry = self.post('join', self.join).replace(b'Connection: close', b'Connection: Keep-Alive')
        self.assertEqual(await send(retry), receipt)
        me = self.post('me', b'{}').replace(b'Connection: close\r\n', b'')
        self.assertEqual(json.loads(await send(me))['member_id'], json.loads(receipt)['member_id'])
        await send(me, 401, close=True)  # same signature cannot be replayed

    async def test_reuse_limits_and_unconsumed_bodies(self):
        get = b'GET / HTTP/1.1\r\nHost: localhost\r\n\r\n'
        with patch('yonder.httpd.MAX_REQUESTS', 2):
            for last in (get, get.replace(b'1.1', b'1.0'),
                         get[:-2] + b'Connection: close\r\n\r\n',
                         get[:-2] + b'Content-Length: 1\r\n\r\nx',
                         get[:-2] + b'Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n'):
                reader, writer = await asyncio.open_connection(*self.address)
                try:
                    if last == get:
                        await self.exchange(reader, writer, get)
                    await self.exchange(reader, writer, last + get, close=True)
                finally:
                    writer.close()
                    await writer.wait_closed()

    async def test_partial_body_does_not_block_replays(self):
        raw = self.post('join', self.join)
        reader, writer = await asyncio.open_connection(*self.address)
        try:
            writer.write(raw[:-1])
            replies = await asyncio.gather(*(self.request(self.post('join', self.join)) for _ in range(8)))
            status, receipt = replies[0]
            self.assertEqual(status, 200)
            self.assertEqual(replies, [(status, receipt)] * 8)
            writer.write(raw[-1:])
            async with asyncio.timeout(3):
                self.assertEqual((await reader.read()).split(b'\r\n\r\n', 1)[1], receipt)
        finally:
            writer.close()
            await writer.wait_closed()
        status, wallet = await self.request(self.post('wallet', b'{}'))
        self.assertEqual((status, json.loads(wallet)['available_g']), (200, 1000))

    async def test_busy_scanner_queues_writes_but_not_reads(self):
        receipt = await self.request(self.post('join', self.join))
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()

        def slow_scan(directory, *, connection):
            with connection as db:
                db.execute('BEGIN IMMEDIATE')
                loop.call_soon_threadsafe(started.set)
                self.assertTrue(release.wait(5))

        with patch('yonder.server.expire_due', slow_scan):
            scan = asyncio.create_task(self.app.scan())
            try:
                await asyncio.wait_for(started.wait(), 3)
                replay = asyncio.create_task(self.request(self.post('join', self.join)))
                status, _ = await self.request(self.post('me', b'{}'))
                self.assertEqual(status, 200)
                self.assertFalse(replay.done())
                # The coroutine lock is released on cancellation, but the writer
                # must finish and roll back the scan before serving the replay.
                scan.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await scan
                self.assertEqual((await self.request(self.post('me', b'{}')))[0], 200)
                self.assertFalse(replay.done())
            finally:
                release.set()
            self.assertEqual(await replay, receipt)

    async def test_full_read_queue_leaves_writes_and_scans_independent(self):
        # Hold all the read slots at the thread boundary. One more read must
        # wait without dispatching, but the writer and scanner can still run.
        started, release = asyncio.Queue(), asyncio.Event()
        dispatch = asyncio.to_thread

        async def hold_reads(fn, *args):
            if fn is execute and args[2] == 'me':
                started.put_nowait(None)
                await release.wait()
            return await dispatch(fn, *args)

        def read():
            return self.app.outcome(self.handle, 'me', {}, '')

        with patch('yonder.server.asyncio.to_thread', hold_reads):
            async with asyncio.timeout(3), asyncio.TaskGroup() as group:
                for _ in range(READ_SLOTS):
                    group.create_task(read())
                for _ in range(READ_SLOTS):
                    await started.get()
                queued = group.create_task(read())
                status, _ = await self.request(self.post('join', self.join))
                self.assertEqual(status, 200)
                self.assertEqual(await self.app.scan(), 0)
                self.assertTrue(started.empty())
                release.set()
            self.assertEqual(queued.result()[0], 200)

    async def test_full_scans_yield_and_retry_but_errors_back_off(self):
        batches = [PAGE_SIZE, PAGE_SIZE - 1, 2 * PAGE_SIZE, sqlite3.OperationalError(), 0]
        with (patch('yonder.server.expire_due', side_effect=batches) as expire,
              patch('yonder.server.sleep', side_effect=[None] * 4 + [asyncio.CancelledError]) as sleep,
              patch('yonder.server.sys.stderr')):
            with self.assertRaises(asyncio.CancelledError):
                await self.app.scan_periodically(await self.app.scan())
        self.assertEqual(expire.call_count, len(batches))
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [0, 1, 0, 1, 1])
        self.assertFalse(self.app.writer.locked())

    async def test_stalled_client_releases_connection(self):
        with patch('yonder.httpd.IO_TIMEOUT', 0.1):
            reader, writer = await asyncio.open_connection(*self.address)
            try:
                writer.write(self.post('join', self.join)[:-1])
                self.assertEqual(await asyncio.wait_for(reader.read(), 3), b'')
            finally:
                writer.close()
                await writer.wait_closed()
        self.assertEqual((await self.request(self.post('me', b'{}')))[0], 401)

    async def test_bad_framing_and_short_reads(self):
        raw = self.post('me', b'{}')
        for extra, status in [(b'Host: localhost', 403), (b'Origin: null', 403),
                              (b'Content-Length: 2', 400), (b'Transfer-Encoding: chunked', 400),
                              (b' Origin: null', 400), (b'Bad Header: x', 400)]:
            with self.subTest(extra=extra):
                request = raw.replace(b'\r\n\r\n', b'\r\n' + extra + b'\r\n\r\n')
                self.assertEqual((await self.request(request))[0], status)
        for bad in [raw[:-1], self.post('me', b'{"x":1,"x":2}'), self.post('me', b'"\\ud800"')]:
            status, body = await self.request(bad)
            self.assertEqual((status, json.loads(body)['error']), (400, 'invalid_json'))
        huge = raw.replace(b'Length: 2', b'Length: 65537')
        self.assertEqual((await self.request(huge))[0], 413)


class LongPolling(Serving):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.receipt = await self.write('join', json.loads(self.join))

    async def write(self, action, data, key='one', *, member=None):
        status, receipt = await self.app.outcome((member or self.member).handle, action, data, key)
        self.assertEqual(status, 200, receipt.get('error'))
        return receipt

    async def peer(self, key='one'):
        member, code = Member.generate(), invite_code()
        await self.write('invite', {'invite_hash': digest(code)}, key)
        joined = await self.write('join', {'invite': code}, member=member)
        return member, joined['member_id']

    async def start(self, member=None, *, token=None, **options):
        reader, writer = await asyncio.open_connection(*self.address)
        self.addAsyncCleanup(writer.wait_closed)
        self.addCleanup(writer.close)
        data = dict(timeout_seconds=10) | options
        if not options.keys() & {'sources', 'baseline', 'discussion_after'}:
            data.setdefault('public_after', 'start')
        if token is None:
            nonce = self.app.challenges.challenge().hex()
            proof = (member or self.member).authorize(nonce, 'wait', data, '')
        else:
            proof = 'Bearer ' + token
        body = encode(data)
        writer.write((f'POST /v1/wait HTTP/1.1\r\nHost: localhost\r\nAuthorization: {proof}\r\n'
                      f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n').encode() + body)
        return reader, writer

    async def result(self, pair, status=200):
        return json.loads(await self.exchange(*pair, b'', status, close=status != 200))

    async def parked(self, count):
        async with asyncio.timeout(5):
            while self.app.waits.active.total() != count:
                await asyncio.sleep(0.01)

    async def test_validation_timeout_and_sequential_reuse(self):
        for options in (dict(timeout_seconds=-1), dict(timeout_seconds=11), dict(timeout_seconds=True),
                        dict(public_after=''), dict(room_id=self.receipt['member_id']), dict(read_session=False)):
            await self.result(await self.start(**options), 400)
        await self.result(await self.start(Member.generate()), 401)
        lost = await self.result(await self.start(public_after=self.receipt['event_id']), 409)
        self.assertEqual(lost['error'], 'cursor_lost')
        start = asyncio.get_running_loop().time()
        pair = await self.start(timeout_seconds=1)
        await self.parked(1)
        await self.write('post', POST)  # unrelated wake-up neither ends nor restarts the wait
        result = await self.result(pair)
        self.assertGreaterEqual(asyncio.get_running_loop().time() - start, 0.95)
        self.assertEqual((result['status'], result['events']), ('timeout', []))
        self.assertFalse(self.app.waits.active)
        await self.exchange(*pair, self.post('me', b'{}'), close=True)

    async def test_write_between_snapshot_and_registration(self):
        original = self.app.outcome
        queried, release = asyncio.Event(), asyncio.Event()
        worker, _ = await self.peer()
        task = (await self.write('post', POST))['task_id']
        taken = await self.write('take', dict(task_id=task, version=1), member=worker)
        source = dict(task_id=task, version=1, state='working')

        async def pause(*args):
            reply = await original(*args)
            if args[1] == 'wait' and not queried.is_set():
                queried.set()
                await release.wait()
            return reply

        with patch.object(self.app, 'outcome', pause):
            pair = await self.start(public_after='start', sources=[source])
            await asyncio.wait_for(queried.wait(), 3)
            signal = self.app.waits.signal
            first = await self.write('chat', {'body': 'one'})
            await self.write('chat', {'body': 'two'}, 'second')
            await self.write('submit', dict(attempt_id=taken['attempt_id'], body='private'), member=worker)
            await asyncio.wait_for(asyncio.shield(signal), 3)
            self.assertFalse(self.app.waits.active)
            release.set()
            result = await self.result(pair)
        self.assertEqual(result['status'], 'changed')
        self.assertEqual(result['events'], [dict(kind='public', message_id=first['message_id']),
                                            dict(source, kind='task', state='submitted')])

    async def test_source_limits_and_validation(self):
        peer, other = await self.peer()
        rooms = []
        for i in range(8):
            group = await self.write('group', dict(title='room', member_ids=[other]), str(i))
            rooms.append(dict(room_id=group['room_id'], after='start'))
        for sources in (rooms, rooms[:-1]):
            options = {} if len(sources) == 8 else dict(public_after='start')
            reply = await self.result(await self.start(peer, sources=sources, timeout_seconds=0, **options))
            self.assertEqual(reply['status'], 'timeout')
        await self.result(await self.start(public_after='start', sources=rooms), 400)
        room = rooms[0]
        for sources in ([], None, {}, [None], [room, room], [dict(room, extra=True)], [dict(room, after=0)],
                        [dict(room, room_id='bad')], [dict(space_id=other, after='start')],
                        [dict(task_id=other, version=True, state='open')], [dict(task_id=other, version=1, state={})]):
            with self.subTest(sources=sources):
                await self.result(await self.start(sources=sources), 400)
        self.assertEqual((await self.app.outcome(self.handle, 'wait', {'timeout_seconds': 0}, ''))[0], 400)
        self.assertFalse(self.app.waits.active)

    async def test_listener_discussion_only_personal_pending_posts(self):
        peer, _ = await self.peer()
        query = dict(latest_incoming=True, timeout_seconds=0, discussion_after='start')
        baseline = dict(timeout_seconds=0, baseline=['discussion'])
        self.assertEqual((await self.result(await self.start(**baseline)))['positions'], [dict(post_id=None)])
        await self.result(await self.start(timeout_seconds=0, discussion_after='start'), 400)
        await self.result(await self.start(**dict(query, discussion_after='bad')), 400)
        await self.result(await self.start(**dict(baseline, baseline=['discussion'] * 2)), 400)
        rooms = [dict(room_id=f'{i:016x}', after='start') for i in range(1, 8)]
        await self.result(await self.start(**query, public_after='start', sources=rooms), 400)

        share = dict(body='not in events', share_with_guild=True)
        article = (await self.write('publish-article', dict(share, title='private to guild')))['article_id']
        opening = dict(share, article_id=article)
        topic = (await self.write('discuss', opening, member=peer))['discussion_id']
        self.assertEqual((await self.result(await self.start(**baseline)))['positions'], [dict(post_id=topic)])
        self.assertEqual((await self.result(await self.start(peer, **query)))['events'], [])
        await self.write('watch-discussion', dict(discussion_id=topic))
        reply = dict(share, discussion_id=topic, reply_to_id=topic)
        last = (await self.write('reply-discussion', reply, member=peer))['post_id']
        withdrawn = (await self.write('discuss', opening, 'other', member=peer))['discussion_id']
        await self.write('withdraw-discussion-post', dict(post_id=withdrawn), member=peer)
        for _ in range(2):  # repeat snapshots do not confirm or replay older posts
            self.assertEqual((await self.result(await self.start(**query)))['events'],
                             [dict(kind='discussion', post_id=last)])
        await self.write('mark-discussion', dict(discussion_id=topic, post_id=last))
        self.assertEqual((await self.result(await self.start(**query)))['events'], [])
        await self.write('withdraw-discussion-post', dict(post_id=last), 'second', member=peer)
        pair = await self.start(discussion_after=last, latest_incoming=True)
        await self.parked(1)
        new = (await self.write('reply-discussion', reply, 'new', member=peer))['post_id']
        self.assertEqual((await self.result(pair))['events'], [dict(kind='discussion', post_id=new)])
        await self.write('chat', dict(body='another hit'))
        public = (await self.write('chat', dict(body='incoming'), 'incoming', member=peer))['message_id']
        chat = dict(public_after='start', timeout_seconds=0, latest_incoming=True)
        expected = [dict(kind='public', message_id=public)]
        self.assertEqual((await self.result(await self.start(**chat)))['events'], expected)
        both = await self.result(await self.start(**chat, discussion_after=last))
        self.assertEqual(both['events'], expected + [dict(kind='discussion', post_id=new)])
        lost = await self.result(await self.start(**dict(query, discussion_after=article, public_after='start')), 409)
        self.assertNotIn('events', lost)

    async def test_listener_coalesces_only_incoming_messages(self):
        peer, other = await self.peer()
        group = await self.write('group', dict(title='group', member_ids=[other]))
        room = group['room_id']
        space = (await self.write('create-space', dict(room_id=room, title='space')))['space_id']
        offer = await self.write('offer-space', dict(space_id=space, kind='invite', member_id=other, version=1))
        await self.write('decide-space', dict(offer_id=offer['offer_id'], response='accept'), member=peer)
        query = dict(latest_incoming=True, timeout_seconds=0, public_after='start',
                     sources=[dict(room_id=room, after='start'), dict(space_id=space, joined_version=2, after='start')])
        for i in ('one', 'two'):
            public = await self.write('chat', dict(body='public'), i)
            message = await self.write('send', dict(room_id=room, body='group'), i)
            private = await self.write('send-space', dict(space_id=space, version=2, body='private'), i)
        await self.write('send-space', dict(space_id=space, version=2, body='self'), 'self', member=peer)
        reply = await self.result(await self.start(peer, **query))
        self.assertEqual(reply['events'], [dict(kind='public', message_id=public['message_id']),
                                           dict(kind='group', room_id=room, message_id=message['message_id']),
                                           dict(kind='space', space_id=space, message_id=private['message_id'])])
        query['public_after'] = public['message_id']
        query['sources'][0]['after'] = message['message_id']
        query['sources'][1]['after'] = private['message_id']
        self.assertEqual((await self.result(await self.start(peer, **query)))['status'], 'timeout')
        await self.result(await self.start(peer, **dict(query, latest_incoming=1)), 400)
        await self.result(await self.start(peer, baseline=['public'], latest_incoming=True, timeout_seconds=0), 400)
        await self.write('leave-space', dict(space_id=space, version=2), member=peer)
        await self.write('chat', dict(body='hit'), 'hit')
        self.assertNotIn('events', await self.result(await self.start(peer, **query), 404))

    async def test_combined_reconnect_and_independent_message_cursors(self):
        peer, other = await self.peer()
        dm = await self.write('dm', dict(member_id=other, body='hello'))
        group = await self.write('group', dict(title='group', member_ids=[other]))
        task = (await self.write('post', POST))['task_id']
        sources = [dict(room_id=dm['room_id'], after=dm['message_id']),
                   dict(room_id=group['room_id'], after='start'), dict(task_id=task, version=1, state='open')]
        _, writer = await self.start(sources=sources)
        await self.parked(1)
        writer.close()
        await self.parked(0)
        first, second, third = [await self.write('send', dict(room_id=room, body='private'), str(i), member=peer)
                                for i, room in enumerate((dm['room_id'], group['room_id'], dm['room_id']))]
        taken = await self.write('take', dict(task_id=task, version=1), member=peer)
        await self.write('abandon', dict(attempt_id=taken['attempt_id'], body='reopen'), member=peer)
        expected = [dict(kind='dm', room_id=dm['room_id'], message_id=first['message_id']),
                    dict(kind='group', room_id=group['room_id'], message_id=second['message_id']),
                    dict(kind='task', task_id=task, version=2, state='open')]
        for _ in range(2):
            reply = await self.result(await self.start(sources=sources))
            self.assertEqual(reply['events'], expected)
        sources[0]['after'] = first['message_id']
        sources[1]['after'] = second['message_id']
        sources[2]['version'] = 2
        reply = await self.result(await self.start(sources=sources))
        self.assertEqual(reply['events'], [dict(expected[0], message_id=third['message_id'])])
        sources[0]['after'] = third['message_id']
        pair = await self.start(sources=sources)
        await self.parked(1)
        await self.write('cancel', dict(task_id=task, version=2))
        self.assertEqual((await self.result(pair))['events'], [dict(expected[2], state='cancelled')])
        status, inbox = await self.app.outcome(self.handle, 'inbox', {'before': 0}, '')
        self.assertEqual((status, inbox['total_unread']), (200, 3))
        for invalid in (dict(sources[0], after=second['message_id']), dict(sources[2], version=3)):
            self.assertEqual((await self.result(await self.start(sources=[invalid]), 409))['error'], 'cursor_lost')

    async def test_bearer_wakes_on_either_room_without_changing_unread(self):
        peer, other = await self.peer()
        dm = await self.write('dm', dict(member_id=other, body='hello'))
        group = await self.write('group', dict(title='group', member_ids=[other]))
        sources = [dict(room_id=dm['room_id'], after=dm['message_id']),
                   dict(room_id=group['room_id'], after='start')]
        signed = await self.result(await self.start(peer, sources=sources, timeout_seconds=0, read_session=True))
        for kind, source in zip(('dm', 'group'), sources, strict=True):
            pair = await self.start(token=signed['access_token'], sources=sources)
            await self.parked(1)
            msg = await self.write('send', dict(room_id=source['room_id'], body='private'), kind)
            reply = await self.result(pair)
            self.assertNotIn('access_token', reply)
            self.assertEqual(reply['events'], [dict(kind=kind, room_id=source['room_id'], message_id=msg['message_id'])])
            source['after'] = msg['message_id']
        status, inbox = await self.app.outcome(peer.handle, 'inbox', {'before': 0}, '')
        self.assertEqual((status, inbox['total_unread']), (200, 3))

    async def test_hidden_source_fails_entire_wait_even_after_a_hit(self):
        worker, other = await self.peer()
        outsider, _ = await self.peer('outsider')
        dm = await self.write('dm', dict(member_id=other, body='secret'))
        task = (await self.write('post', POST))['task_id']
        source = dict(task_id=task, version=1, state='open')
        pair = await self.start(outsider, sources=[source])
        await self.parked(1)
        await self.write('take', dict(task_id=task, version=1), member=worker)
        hidden = await self.result(pair, 404)
        self.assertEqual(hidden['error'], 'not_found')
        await self.write('chat', {'body': 'hit'})
        for item in (source, dict(room_id=dm['room_id'], after='start')):
            failure = await self.result(await self.start(outsider, public_after='start', sources=[item]), 404)
            self.assertNotIn('events', failure)
            self.assertEqual(failure['error'], 'not_found')
        self.assertFalse(self.app.waits.active)

    async def test_space_membership_bounds_and_exit_while_waiting(self):
        peer, other = await self.peer()
        group = await self.write('group', dict(title='group', member_ids=[other]))
        room = dict(room_id=group['room_id'], after='start')
        ref = (await self.write('create-space', dict(room_id=room['room_id'], title='private')))['space_id']

        async def invite(version):
            offer = await self.write('offer-space', dict(space_id=ref, kind='invite', version=version, member_id=other),
                                     str(version))
            await self.write('decide-space', dict(offer_id=offer['offer_id'], response='accept'), str(version), member=peer)

        source = dict(space_id=ref, joined_version=2, after='start')
        old = await self.write('send-space', dict(space_id=ref, version=1, body='before'))
        await self.result(await self.start(peer, sources=[room, source]), 404)
        await invite(1)
        await self.result(await self.start(peer, sources=[dict(source, after=old['message_id'])]), 409)
        pair = await self.start(peer, sources=[room, source])
        await self.parked(1)
        msg = await self.write('send-space', dict(space_id=ref, version=2, body='visible'), 'second')
        self.assertEqual((await self.result(pair))['events'],
                         [dict(kind='space', space_id=ref, message_id=msg['message_id'])])
        pair = await self.start(peer, sources=[room, dict(source, after=msg['message_id'])])
        await self.parked(1)
        await self.write('leave-space', dict(space_id=ref, version=2), member=peer)
        self.assertEqual((await self.result(pair, 404))['error'], 'not_found')
        await self.write('send-space', dict(space_id=ref, version=3, body='after'), 'third')
        await invite(3)
        self.assertEqual((await self.result(await self.start(peer, sources=[source]), 409))['error'], 'cursor_lost')
        fresh = await self.result(await self.start(peer, sources=[room, dict(source, joined_version=4)], timeout_seconds=0))
        self.assertEqual(fresh['events'], [])

    async def test_bearer_expiry_and_end_session_during_wait(self):
        signed = await self.result(await self.start(read_session=True, timeout_seconds=0))
        token = signed['access_token']
        await self.result(await self.start(token=token, read_session=True), 400)
        pair = await self.start(token=token)
        await self.parked(1)
        end = (f'POST /v1/end-session HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {token}\r\n'
               'Content-Type: application/json\r\nConnection: close\r\nContent-Length: 2\r\n\r\n{}').encode()
        self.assertEqual((await self.request(end))[0], 200)
        self.assertEqual((await self.result(pair, 401))['error'], 'invalid_token')
        with patch('yonder.sessions.monotonic', return_value=0) as clock:
            token = self.app.sessions.issue(self.handle)['access_token']
            pair = await self.start(token=token)
            await self.parked(1)
            clock.return_value = 901
            await self.write('chat', {'body': 'expired'})
            self.assertEqual((await self.result(pair, 401))['error'], 'invalid_token')
        self.assertFalse(self.app.waits.active)

    async def test_bearer_rechecked_after_snapshot(self):
        await self.write('chat', {'body': 'hit'})
        token = self.app.sessions.issue(self.handle)['access_token']
        original = self.app.outcome

        async def discard(*args):
            reply = await original(*args)
            self.app.sessions.resolve(token, discard=True)
            return reply

        with patch.object(self.app, 'outcome', discard):
            reply = await self.result(await self.start(token=token), 401)
        self.assertEqual(reply['error'], 'invalid_token')
        self.assertNotIn('events', reply)

    async def test_disconnect_reconnect_and_stop(self):
        _, writer = await self.start()
        await self.parked(1)
        writer.close()
        await self.parked(0)
        first = await self.write('chat', {'body': 'one'})
        second = await self.write('chat', {'body': 'two'}, 'second')
        for after, receipt in [('start', first), ('start', first), (first['message_id'], second)]:
            result = await self.result(await self.start(public_after=after))
            self.assertEqual(result['events'], [{'kind': 'public', 'message_id': receipt['message_id']}])
        reader, _ = await self.start(public_after=second['message_id'])
        await self.parked(1)
        self.clients.stop()
        self.assertEqual(await asyncio.wait_for(reader.read(), 3), b'')
        self.assertFalse(self.app.waits.active)

    async def test_encrypted_wait_uses_same_commit_signal(self):
        node = sealed.MLKEM768PrivateKey.generate()
        self.app.receiver = rpc.Receiver(node)
        origin = urlsplit(f'http://127.0.0.1:{self.address[1]}')
        poll = asyncio.create_task(asyncio.to_thread(encrypted_request, origin, node.public_key(), self.member,
                                                     'wait', dict(public_after='start', timeout_seconds=5), ''))
        await self.parked(1)
        receipt = await self.write('chat', {'body': 'one'})
        status, result = await asyncio.wait_for(poll, 3)
        self.assertEqual(status, 200)
        self.assertEqual(result['events'], [{'kind': 'public', 'message_id': receipt['message_id']}])
        self.assertFalse(self.app.waits.active)

    async def test_rechecks_credential_before_returning(self):
        pair = await self.start()
        token = self.app.sessions.issue(self.handle)['access_token']
        bearer = await self.start(token=token)
        await self.parked(2)
        _, me = await self.app.outcome(self.handle, 'me', {}, '')
        await self.write('rotate', dict(credential_id=me['credential_id'], new_key_hash=Member.generate().handle))
        self.assertEqual((await self.result(pair, 401))['error'], 'unauthorized')
        self.assertEqual((await self.result(bearer, 401))['error'], 'unauthorized')
        self.assertFalse(self.app.waits.active)

    async def test_rollback_and_replay_are_not_changes_but_cancelled_commit_is(self):
        pair = await self.start()
        await self.parked(1)
        signal = self.app.waits.signal
        await self.write('join', json.loads(self.join))
        self.assertEqual(await self.app.scan(), 0)
        status, _ = await self.app.outcome(self.handle, 'send', dict(room_id=self.receipt['member_id'], body='no'), 'one')
        self.assertEqual(status, 404)
        self.assertFalse(self.app.waits.scheduled)
        self.assertFalse(signal.done())

        # Cancellation of the request does not cancel the writer's transaction.
        mutate = social.mutate
        loop = asyncio.get_running_loop()
        inserted, release = asyncio.Event(), threading.Event()

        def pause(*args):
            receipt = mutate(*args)
            loop.call_soon_threadsafe(inserted.set)
            self.assertTrue(release.wait(5))
            return receipt

        with patch.object(social, 'mutate', pause):
            task = asyncio.create_task(self.write('chat', {'body': 'committing'}))
            try:
                await asyncio.wait_for(inserted.wait(), 3)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                probe = await self.result(await self.start(timeout_seconds=0))
                self.assertEqual(probe['events'], [])
            finally:
                release.set()
        result = await self.result(pair)
        replay = await self.write('chat', {'body': 'committing'})
        self.assertEqual(result['events'][0]['message_id'], replay['message_id'])

    async def test_capacity_leaves_room_for_reads_writes_and_due_scan(self):
        members = [self.member]
        for i in range(MAX_WAITS // PER_MEMBER):
            member, code = Member.generate(), invite_code()
            await self.write('invite', {'invite_hash': digest(code)}, str(i))
            status, _ = await self.app.outcome(member.handle, 'join', {'invite': code}, 'one')
            self.assertEqual(status, 200)
            members.append(member)
        await self.write('post', POST)
        pairs = [await self.start() for _ in range(PER_MEMBER)]
        await self.parked(PER_MEMBER)
        self.assertEqual((await self.result(await self.start(), 429))['error'], 'wait_limit')
        pairs.extend(await asyncio.gather(*(self.start(m) for m in members[1:-1] for _ in range(PER_MEMBER))))
        await self.parked(MAX_WAITS)
        self.assertEqual((await self.result(await self.start(members[-1]), 429))['error'], 'wait_limit')
        pairs.pop()[1].close()
        await self.parked(MAX_WAITS - 1)
        pairs.append(await self.start(members[-1]))
        await self.parked(MAX_WAITS)
        async with asyncio.timeout(5):
            self.assertEqual((await self.request(self.post('me', b'{}')))[0], 200)
            with connect(self.app.directory, readonly=True) as db:
                due = db.execute('SELECT open_until FROM tasks').fetchone()[0]
            self.app.worker.clock = lambda: due
            signal = self.app.waits.signal
            self.assertEqual(await self.app.scan(), 1)
            await asyncio.shield(signal)
            self.assertEqual(self.app.waits.active.total(), MAX_WAITS)
            status, body = await self.request(self.post('chat', encode({'body': 'broadcast'})))
            self.assertEqual(status, 200)
            event = {'kind': 'public', 'message_id': json.loads(body)['message_id']}
            for result in await asyncio.gather(*(self.result(pair) for pair in pairs)):
                self.assertEqual(result['events'], [event])
        self.assertFalse(self.app.waits.active)

    async def test_mixed_load_reclaims_disconnected_and_revoked_waits(self):
        call = self.http_client()
        members = [(await self.peer(str(i)))[0] for i in range(MAX_WAITS // 2)]
        # Stagger four real expiry batches using only the writer's synthetic clock.
        now = utc_now()
        self.app.worker.clock = lambda: now
        for i in range(4):
            for member in members[4 * i:4 * (i + 1)]:
                await self.write('post', POST, member=member)
            now += 1000
        with connect(self.app.directory, readonly=True) as db:
            deadlines = [row[0] for row in db.execute('SELECT DISTINCT open_until FROM tasks ORDER BY open_until')]
        self.assertEqual(len(deadlines), 4)

        async def both(member):
            token = self.app.sessions.issue(member.handle)['access_token']
            return await asyncio.gather(self.start(member), self.start(token=token))

        pairs = await asyncio.gather(*(both(m) for m in members))
        await self.parked(MAX_WAITS)
        messages = set()
        for i, now in enumerate(deadlines):
            signal = self.app.waits.generation()
            reads = [call(m, 'lobby', {}, '') for m in members[8 * i:8 * (i + 1)]]
            writes = [call(m, 'dm', dict(member_id=self.receipt['member_id'], body='private'), str(i))
                      for m in members[:4]]
            settled, *results = await asyncio.gather(self.app.scan(), *reads, *writes)
            self.assertEqual(settled, 4)
            messages.update(item['message_id'] for item in results[len(reads):])
            await asyncio.wait_for(asyncio.shield(signal), 3)
            self.assertEqual(self.app.waits.active.total(), MAX_WAITS)
        self.assertEqual(len(messages), 16)
        self.assertEqual((await call(self.member, 'inbox', {'before': 0}, ''))['total_unread'], 16)

        # Drop four sockets, then rotate another member's key under both types of wait.
        for pair in pairs[:2]:
            for _, writer in pair:
                writer.close()
        await self.parked(MAX_WAITS - 4)
        me = await call(members[2], 'me', {}, '')
        replacement = Member.generate()
        await call(members[2], 'rotate', dict(credential_id=me['credential_id'], new_key_hash=replacement.handle,
                                              candidate=replacement))
        for pair in pairs[2]:
            failure = await self.result(pair, 401)
            self.assertEqual(failure['error'], 'unauthorized')
            self.assertNotIn('events', failure)
        await self.parked(MAX_WAITS - 6)
        pairs[:3] = await asyncio.gather(both(members[0]), both(members[1]), both(replacement))
        await self.parked(MAX_WAITS)
        sent = await call(self.member, 'chat', {'body': 'public'})
        for batch in pairs:
            for pair in batch:
                reply = await self.result(pair)
                self.assertEqual(reply['events'], [dict(kind='public', message_id=sent['message_id'])])
                pair[1].close()
        async with asyncio.timeout(3):
            while self.clients.active:
                await asyncio.sleep(0.01)
        self.assertFalse(self.app.waits.active)
        self.assertEqual(await self.app.scan(), 0)
        with connect(self.app.directory, readonly=True) as db:
            db.execute('BEGIN')
            self.assertEqual(check_snapshot(db), (len(members) + 1) * 1000)
