"""Real loopback streams, isolated database, no external client or server."""

import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from tests.guild import token
from yonder.common import encode, secret_file
from yonder.httpd import Connections
from yonder.server import READ_SLOTS, GuildServer
from yonder.service import PAGE_SIZE, execute
from yonder.store import initialize


class AsyncServer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'guild'
        initialize(directory, 1000)
        self.app = GuildServer(directory)
        self.token = token()
        self.join = encode({'invite': secret_file(directory / 'root.invite', 'invite')})
        listener = await asyncio.start_server(Connections(self.app.dispatch), '127.0.0.1', 0)
        await self.enterAsyncContext(listener)
        self.address = listener.sockets[0].getsockname()

    def post(self, action, body):
        return (f'POST /v1/{action} HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {self.token}\r\n'
                f'Idempotency-Key: one\r\nContent-Type: application/json\r\n'
                f'Content-Length: {len(body)}\r\n\r\n').encode() + body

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

    async def test_partial_body_does_not_block_replays(self):
        raw = self.post('join', self.join)
        reader, writer = await asyncio.open_connection(*self.address)
        try:
            writer.write(raw[:-1])
            replies = await asyncio.gather(*(self.request(raw) for _ in range(8)))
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
        raw = self.post('join', self.join)
        receipt = await self.request(raw)
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()

        def slow_scan(directory):
            loop.call_soon_threadsafe(started.set)
            self.assertTrue(release.wait(5))

        with patch('yonder.server.expire_due', slow_scan):
            scan = asyncio.create_task(self.app.scan())
            try:
                await asyncio.wait_for(started.wait(), 3)
                replay = asyncio.create_task(self.request(raw))
                status, _ = await self.request(self.post('me', b'{}'))
                self.assertEqual(status, 200)
                self.assertFalse(replay.done())
            finally:
                release.set()
                await scan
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
            return self.app.outcome(self.token, 'me', {}, '')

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
