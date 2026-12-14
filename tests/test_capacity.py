"""Check the drill's transaction and queue accounting without running the load generator."""

import asyncio
from collections import defaultdict
import unittest
from unittest.mock import patch

from tests.capacity import ScanWait, TimedLock, current_post, post_connect, write_durations, write_report
from tests.guild import GuildTest, POST
from yonder.store import Problem, connect


class WriteTiming(GuildTest):
    def test_commit_rollback_and_original_receipt(self):
        def post(key, data=POST):
            samples = defaultdict(list)
            token = current_post.set(samples)
            try:
                result = self.call(self.a, 'post', data, key)
            finally:
                current_post.reset(token)
            self.assertEqual((len(samples['connect']), len(samples['close'])), (1, 1))
            return result, len(samples['commit'])

        with patch('yonder.service.connect', post_connect):
            first, commits = post('first')
            self.assertEqual(commits, 1)
            # A failed debit must not leave the task or its escrow account behind.
            with self.assertRaises(Problem) as error:
                post('next', POST | {'reward_g': 501})
            self.assertEqual(error.exception.code, 'insufficient_funds')
            self.assertEqual(post('first'), (first, 0))
            self.assertEqual(post('next')[1], 1)
            self.assertEqual(len(self.call(self.a, 'list', {'before': 0})['items']), 2)
            with connect(self.path, readonly=True) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM accounts WHERE kind='reward'").fetchone()[0], 2)
            self.assert_ledger(2000)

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
