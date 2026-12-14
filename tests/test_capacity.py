"""Check the drill's queue attribution without running the load generator."""

import asyncio
import unittest

from tests.capacity import ScanWait, TimedLock, write_report


class ScanQueue(unittest.TestCase):
    def test_tail_and_queued_writes_in_lock_order(self):
        lock = TimedLock()
        lock.holds = [(0, 2), (3, 6), (7, 11), (12, 17), (19, 22), (25, 27)]
        stages = [('a', 0, 1, [0.1]), ('a', 4, 5, []), ('b', 7, 10, [0.1]),
                  ('c', 13, 16, [0.1]), ('b', 19, 21, []), ('c', 25, 26, [])]
        receipts = {key: {'task_id': key} for key in 'cba'}
        _, holds = write_report(lock, stages, receipts, [1] * len(stages))
        # The scanner arrives during replay a and acquires before replay c.
        queue = ScanWait(4, 24, 1, 5, busy=True).queue_report(holds)
        self.assertEqual(queue, {
            'in_flight': 'replay', 'in_flight_ms': 2000, 'handoff_ms': 6000,
            'order': ['post', 'post', 'replay'], 'posts': 2, 'replays': 1,
            'post_hold_ms': 9000, 'post_tx_ms': 6000, 'replay_hold_ms': 3000, 'replay_tx_ms': 2000,
        })

    def test_between_holders_and_empty_queue(self):
        holds = [('post', 1, 2, 1), ('replay', 4, 5, 1)]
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
