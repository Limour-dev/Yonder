"""Check the drill's transaction and queue accounting without running the load generator."""

import asyncio
from collections import defaultdict
from contextlib import redirect_stderr
from functools import partial
from io import StringIO
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from tests import discovery_load
from tests.capacity import ScanWait, TimedLock, current_post, write_durations, write_report, writer_session
from tests.contracts import ContractCase, DUE, DURATION
from tests.guild import GuildTest, POST
from yonder import server, service, store, transitions
from yonder.common import wire_ids
from yonder.server import GuildServer
from yonder.store import connect


class DiscoveryLoad(unittest.TestCase):
    def test_fixture_and_receipts(self):
        for keywords in ('0', '16'):
            with self.subTest(keywords=keywords), tempfile.TemporaryDirectory() as tmp:
                args = discovery_load.options(['--members', '6', '--visitors', '2', '--keywords', keywords,
                                               '--unrelated', '21'])
                path = Path(tmp) / 'guild'
                handles = [discovery_load.Participant() for _ in range(3)]
                visitors, receipts = discovery_load.seed(path, args, *handles)
                self.assertEqual((len(visitors), len(receipts)), (2, 23))
                for i, (handle, member) in enumerate(visitors):
                    reply = service.execute(path, handle, 'lobby', {'skip_tasks': True})
                    discovery_load.check_lobby(reply, member, i == 0, args.keywords)
                    with self.assertRaisesRegex(RuntimeError, 'incorrect compact lobby'):
                        discovery_load.check_lobby(reply, member, i != 0, args.keywords)
                discovery_load.audit_tasks(path, [], receipts)
                receipts.pop('match')
                with self.assertRaisesRegex(RuntimeError, 'one funded commission'):
                    discovery_load.audit_tasks(path, [], receipts)

    def test_traffic_includes_failure_and_scheduling_delay(self):
        traffic = discovery_load.Traffic()
        self.assertIsNone(traffic.report([])['requests_per_second'])

        async def exercise():
            with (patch.object(discovery_load, 'monotonic', side_effect=[1, 1.1, 1.2, 1.5, 1.6, 2.1]),
                  patch.object(discovery_load, 'request', side_effect=[{}, ConnectionError()])):
                self.assertEqual(await traffic.send(1), {})
                with self.assertRaisesRegex(RuntimeError, 'queue samples'):
                    traffic.report([])
                self.assertIsNone(await traffic.send(1.5))

        asyncio.run(exercise())
        report = traffic.report([0.01])
        self.assertEqual((report['requests'], report['peak_in_flight'], report['errors']), (2, 1, 1))
        self.assertEqual((report['requests_per_second'], report['error_rate']), (2, 0.5))
        self.assertEqual(report['http_ms'], dict(count=2, median=300, p95=500, max=500))
        self.assertEqual(report['start_delay_ms']['median'], 100)
        self.assertEqual(report['wait_ms']['count'], 1)

    def test_bounded_load(self):
        with redirect_stderr(StringIO()):
            for argv in (['--members', '4', '--visitors', '2'], ['--visitors', '97'],
                         ['--unrelated', '10001'], ['--keywords', '17']):
                with self.subTest(argv=argv), self.assertRaises(SystemExit):
                    discovery_load.options(argv)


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
            data = dict(credential_id=me['credential_id'], new_key_hash=self.c)
            self.assertEqual((await app.outcome(self.a, 'rotate', data, 'rotate'))[0], 200)
            await post('first', error='unauthorized')
            self.assertEqual(await post('first', actor=self.c), (first, 0))
            self.assertEqual(await app.scan(), 0)

        with writer_session(app, 'reuse') as stats:
            asyncio.run(exercise())
        self.assertEqual((stats['opens'], stats['requests']), (1, 10))
        self.assertGreater(stats['wal_peak_bytes'], 0)
        self.assertEqual(stats['wal_closed_bytes'], 0)
        self.assertEqual(len(self.call(self.c, 'postings', {'before': 0})['items']), 2)
        with connect(self.path, readonly=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM accounts WHERE kind='reward'").fetchone()[0], 2)
        self.assert_ledger(2000)

    def test_fresh_connections_in_both_controls(self):
        async def exercise(key):
            self.assertEqual(await app.scan(), 0)
            post = (self.a, 'post', POST, key)
            first = await app.outcome(*post)
            self.assertEqual(first[0], 200)
            self.assertEqual(await app.outcome(*post), first)

        for mode in ('fresh', 'dedicated'):
            app = GuildServer(self.path)
            with self.subTest(mode=mode), writer_session(app, mode) as stats:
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
            with writer_session(app, 'reuse') as stats:
                asyncio.run(interrupt())
        self.assertGreater(stats['wal_end_bytes'], 0)
        self.assertEqual(stats['wal_closed_bytes'], 0)
        # Cancelling the await does not cancel a transaction already running on the worker.
        first, = self.call(self.a, 'postings', {'before': 0})['items']
        self.assertEqual(self.call(self.a, 'post', POST, 'first')['task_id'], first['task_id'])

    def test_incomplete_or_overlapping_samples_rejected(self):
        good = dict(connect=[1], close=[1], commit=[1], balance=[1])
        for change in (dict(connect=[]), dict(close=[1, 1]), dict(commit=[]), dict(balance=[2])):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                write_durations('post', 4, good | change)
        with self.assertRaises(RuntimeError):
            write_durations('replay', 4, good | dict(balance=[]))


def fail_commit(db, *, committed):
    if committed:
        sqlite3.Connection.commit(db)
        raise sqlite3.OperationalError('lost commit acknowledgement')
    # Clamp growth to the current size, without filling the host disk.
    db.execute('PRAGMA max_page_count=1')
    db.execute('CREATE TABLE overflow AS SELECT zeroblob(1048576) AS data')
    raise AssertionError('expected SQLITE_FULL')


class WriterRecovery(ContractCase):
    def check_retry(self, *, committed):
        app = GuildServer(self.path)
        post = (self.a, 'post', POST, 'retry')
        attempted = []
        closed = Event()

        class FaultyWriter(sqlite3.Connection):
            def commit(db):
                # The receipt and funding are already in this transaction.
                result, = db.execute("SELECT result FROM events WHERE action='post'").fetchone()
                attempted.append(wire_ids(json.loads(result)))
                fail_commit(db, committed=committed)

            def close(db):
                super().close()
                closed.set()

        async def exercise():
            with (patch.object(sqlite3, 'connect', partial(sqlite3.connect, factory=FaultyWriter)),
                  redirect_stderr(StringIO()) as log):
                status, error = await app.outcome(*post)
            self.assertEqual((status, error['error']), (503, 'storage_error'))
            if not committed:
                self.assertIn('SQLITE_FULL', log.getvalue())
            self.assertTrue(closed.is_set())
            original, = attempted
            if committed:
                self.assert_funded_posts(original)
            else:
                self.assert_funded_posts()
            status, result = await app.outcome(*post)
            self.assertEqual(status, 200)
            if committed:
                self.assertEqual(result, original)
            self.assertEqual(await app.outcome(*post), (200, result))
            return result

        with writer_session(app, 'reuse') as stats:
            receipt = asyncio.run(exercise())
        self.assertEqual((stats['opens'], stats['requests']), (2, 3))
        self.assert_funded_posts(receipt)
        self.assert_ledger(2000)

    def test_full_before_commit(self):
        self.check_retry(committed=False)

    def test_lost_ack_after_commit(self):
        self.check_retry(committed=True)

    def test_scan_retries_settle_once(self):
        self.start_contract(DURATION)
        app = GuildServer(self.path)
        scan_due = partial(transitions.expire_due, clock=lambda: DUE)

        async def attempt(committed):
            class FaultyScan(sqlite3.Connection):
                def commit(db):
                    fail_commit(db, committed=committed)

            with patch.object(sqlite3, 'connect', partial(sqlite3.connect, factory=FaultyScan)):
                with self.assertRaises(sqlite3.OperationalError) as failure:
                    await app.scan()
            if not committed:
                self.assertEqual(failure.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
            self.assertEqual(self.show()['version'], 2 if committed else 1)

        async def exercise():
            await attempt(committed=False)
            await attempt(committed=True)
            self.assertEqual(await app.scan(), 0)

        with writer_session(app, 'reuse') as stats, patch.object(server, 'expire_due', scan_due):
            asyncio.run(exercise())
        self.assertEqual((stats['opens'], stats['requests']), (3, 3))
        row = self.show()
        self.assertEqual((row['state'], row['version'], row['reward_g']), ('open', 2, 500))
        with connect(self.path, readonly=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE action='timeout'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM transfers WHERE kind='return'").fetchone()[0], 1)
        self.assert_ledger(2000)

    def test_failed_replay_rollback_and_schema_recheck(self):
        app = GuildServer(self.path)
        post = (self.a, 'post', POST, 'replay')

        class FailedRollback(sqlite3.Connection):
            def rollback(db):
                raise sqlite3.OperationalError('rollback failed')

        async def exercise():
            with patch.object(sqlite3, 'connect', partial(sqlite3.connect, factory=FailedRollback)):
                first = await app.outcome(*post)
            self.assertEqual(first[0], 200)
            with redirect_stderr(StringIO()):
                status, error = await app.outcome(*post)
            self.assertEqual((status, error['error']), (503, 'storage_error'))
            # A scan shares the same writer. It must reconnect, reject an incompatible
            # schema before starting work, and not cache the failed initialization.
            with patch.object(store, 'SCHEMA_VERSION', store.SCHEMA_VERSION + 1):
                with self.assertRaisesRegex(ValueError, 'unsupported schema'):
                    await app.scan()
            self.assertEqual(await app.scan(), 0)
            self.assertEqual(await app.outcome(*post), first)

        with writer_session(app, 'reuse') as stats:
            asyncio.run(exercise())
        self.assertEqual((stats['opens'], stats['requests']), (2, 4))
        self.assert_ledger(2000)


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
