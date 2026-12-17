"""Real loopback streams, isolated database, no external client or server."""

import asyncio
from functools import partial
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from tests.guild import POST
from yonder.identity import Member
from yonder.common import encode, invite_file
from yonder.httpd import Connections
from yonder.server import READ_SLOTS, GuildServer
from yonder.service import execute
from yonder.store import initialize
from yonder.validation import PAGE_SIZE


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
            row = db.execute("SELECT id FROM events WHERE action='join'").fetchone()
            if row:
                self.join_event = row[0]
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


class AsyncServer(Loopback):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addAsyncCleanup(asyncio.to_thread, self.app.worker.shutdown)
        listener = await asyncio.start_server(Connections(self.app.dispatch), '127.0.0.1', 0)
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
