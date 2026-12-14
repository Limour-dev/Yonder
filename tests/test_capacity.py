"""Check the drill's transaction and queue accounting without running the load generator."""

import asyncio
from collections import defaultdict
from threading import Event
import unittest
from unittest.mock import patch

from tests.capacity import ScanWait, TimedLock, current_post, write_durations, write_report, writer_session
from tests.guild import GuildTest, POST
from yonder import service
from yonder.common import digest
from yonder.server import GuildServer
from yonder.store import connect


class WriteTiming(GuildTest):
    def test_commit_rollback_and_original_receipt(self):
        app = GuildServer(self.path)

        async def post(key, data=POST, *, actor=self.a, error=None):
            samples = defaultdict(list)
            token = current_post.set(samples)
            try:
                status, result = await app.outcome(actor, 'post', data, key)
            finally:
                current_post.reset(token)
            if error:
                self.assertEqual(result['error'], error)
                self.assertFalse(samples['commit'])
                return
            self.assertEqual(status, 200)
            self.assertEqual((len(samples['connect']), len(samples['close'])), (1, 1))
            return result, len(samples['commit'])

        async def exercise():
            self.assertEqual(await app.scan(), 0)
            first, commits = await post('first')
            self.assertEqual(commits, 1)
            # A failed debit must not leave the task or its escrow account behind.
            await post('next', POST | {'reward_g': 501}, error='insufficient_funds')
            await post('first', POST | {'title': 'changed'}, error='idempotency_conflict')
            self.assertEqual(await post('first'), (first, 0))
            self.assertEqual((await post('next'))[1], 1)
            # Reads still use separate connections; rotation must invalidate even a replay.
            _, me = await app.outcome(self.a, 'me', {}, '')
            data = dict(credential_id=me['credential_id'], replacement_hash=digest(self.c))
            self.assertEqual((await app.outcome(self.a, 'rotate', data, 'rotate'))[0], 200)
            await post('first', error='unauthorized')
            self.assertEqual(await post('first', actor=self.c), (first, 0))
            self.assertEqual(await app.scan(), 0)

        with writer_session(self.path, 'reuse') as stats:
            asyncio.run(exercise())
        self.assertEqual((stats['opens'], stats['requests']), (1, 10))
        self.assertGreater(stats['wal_peak_bytes'], 0)
        self.assertEqual(stats['wal_closed_bytes'], 0)
        self.assertEqual(len(self.call(self.c, 'list', {'before': 0})['items']), 2)
        with connect(self.path, readonly=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM accounts WHERE kind='reward'").fetchone()[0], 2)
        self.assert_ledger(2000)

    def test_fresh_connections_in_both_controls(self):
        app = GuildServer(self.path)

        async def exercise(key):
            self.assertEqual(await app.scan(), 0)
            post = (self.a, 'post', POST, key)
            first = await app.outcome(*post)
            self.assertEqual(first[0], 200)
            self.assertEqual(await app.outcome(*post), first)

        for mode in ('fresh', 'dedicated'):
            with self.subTest(mode=mode), writer_session(self.path, mode) as stats:
                asyncio.run(exercise(mode))
                self.assertEqual((stats['opens'], stats['requests']), (3, 3))
                self.assertGreater(stats['wal_peak_bytes'], 0)

    def test_shutdown_after_interrupted_drill(self):
        app = GuildServer(self.path)
        resume = Event()
        mutate = service.mutate

        async def interrupt():
            loop = asyncio.get_running_loop()
            started = asyncio.Event()

            def pause(*args):
                result = mutate(*args)
                loop.call_soon_threadsafe(started.set)
                if not resume.wait(5):
                    raise TimeoutError('writer not released')
                return result

            with patch.object(service, 'mutate', pause):
                task = asyncio.create_task(app.outcome(self.a, 'post', POST, 'first'))
                try:
                    await asyncio.wait_for(started.wait(), 5)
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    raise RuntimeError('interrupted')
                finally:
                    resume.set()

        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            with writer_session(self.path, 'reuse') as stats:
                asyncio.run(interrupt())
        self.assertGreater(stats['wal_end_bytes'], 0)
        self.assertEqual(stats['wal_closed_bytes'], 0)
        # Cancelling the await does not cancel a transaction already running on the worker.
        first, = self.call(self.a, 'list', {'before': 0})['items']
        self.assertEqual(self.call(self.a, 'post', POST, 'first')['task_id'], first['task_id'])

    def test_incomplete_or_overlapping_samples_rejected(self):
        good = dict(connect=[1], close=[1], commit=[1], balance=[1])
        for change in (dict(connect=[]), dict(close=[1, 1]), dict(commit=[]), dict(balance=[2])):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                write_durations('post', 4, good | change)
        with self.assertRaises(RuntimeError):
            write_durations('replay', 4, good | dict(balance=[]))


class ScanQueue(unittest.TestCase):
    def test_tail_and_queued_writes_in_lock_order(self):
        lock = TimedLock()
        lock.holds = [(0, 2), (3, 6), (7, 11), (12, 17), (19, 22), (25, 27)]
        post = dict(connect=[0.2], close=[0.1], commit=[0.3], balance=[0.1])
        replay = dict(connect=[0.3], close=[0.1], commit=[], balance=[])
        stages = [('a', 0, 1, post), ('a', 4, 5, replay), ('b', 7, 10, post),
                  ('c', 13, 16, post), ('b', 19, 21, replay), ('c', 25, 26, replay)]
        receipts = {key: {'task_id': key} for key in 'cba'}
        report, holds = write_report(lock, stages, receipts, [1] * len(stages))
        self.assertEqual(report['post_process_ms']['total'], 5200)
        self.assertEqual(report['replay_process_ms']['median'], 600)
        self.assertNotIn('replay_commit_ms', report)
        # The scanner arrives during replay a and acquires before replay c.
        queue = ScanWait(4, 24, 1, 5, busy=True).queue_report(holds)
        self.assertEqual(queue, {
            'in_flight': 'replay', 'in_flight_ms': 2000, 'handoff_ms': 6000,
            'order': ['post', 'post', 'replay'], 'posts': 2, 'replays': 1,
            'post_hold_ms': 9000, 'post_tx_ms': 6000, 'replay_hold_ms': 3000, 'replay_tx_ms': 2000,
            'post_connect_ms': 400, 'post_process_ms': 4800, 'post_commit_ms': 600, 'post_close_ms': 200,
            'replay_connect_ms': 300, 'replay_process_ms': 1600, 'replay_close_ms': 100,
        })

    def test_between_holders_and_empty_queue(self):
        holds = [('post', 1, 2, {'hold': 1}), ('replay', 4, 5, {'hold': 1})]
        queue = ScanWait(3, 7, 1, 2, busy=False).queue_report(holds)
        self.assertIsNone(queue['in_flight'])
        self.assertEqual(queue['order'], ['replay'])
        self.assertEqual(queue['handoff_ms'], 3000)
        idle = ScanWait(8, 8, 2, 2, busy=False).queue_report(holds)
        self.assertEqual(idle['order'], [])
        self.assertFalse(any(idle.values()))

    def test_lock_excludes_later_arrivals(self):
        lock = TimedLock()

        async def once():
            async with lock:
                pass

        async def contend():
            await once()
            async with lock:
                before = asyncio.create_task(once())
                lock.scanner = asyncio.create_task(once())
                after = asyncio.create_task(once())
                await asyncio.sleep(0)  # let all three reach the held lock
            await asyncio.gather(before, lock.scanner, after)

        asyncio.run(contend())
        scan, = lock.scans
        self.assertEqual((scan.first, scan.stop, scan.busy), (1, 3, True))
        self.assertEqual(len(lock.holds), 4)
