"""Clock handoff and scanner supervision against an isolated, audited guild."""
import asyncio
import sqlite3
from unittest.mock import patch

from yonder import inspection, outages, server, store
from yonder.common import epoch_ms, iso_time
from yonder.service import Intent

from .guild import GuildTest, NOW
from .test_transport import exchange


class SettlementClock(GuildTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Reuse only the route table for the serial probes, not the writer or scanner.
        from yonder.api import create_app
        cls.enterClassContext(patch('yonder.api.create_app', return_value=create_app()))

    def setUp(self):
        super().setUp()
        self.wall = epoch_ms(NOW)
        self.elapsed = 0
        self.enterContext(patch.object(store, 'time_ns', lambda: self.wall * 1_000_000))
        self.enterContext(patch.object(outages, 'monotonic', lambda: self.elapsed / 1000))

    def advance(self, ms):
        self.wall += ms
        self.elapsed += ms

    def start(self, node, **options):
        asyncio.run(node.serve('127.0.0.1', 0, **options))

    funded = True

    def backing(self):
        bob = self.read(self.b, 'me')['member_id']
        work = self.call(self.b, 'make-promise', dict(statement='draft'))
        return dict(work_id=work['promise_id'], duration_seconds=5, statement='review', amount_g=5,
                    reviewer_ids=[self.read(self.a, 'me')['member_id']], recipient_id=bob)

    def test_only_open_reservations_gain_time_after_a_later_outage(self):
        terms = dict(self.backing(), eternity_g=2)
        paid = self.call(self.a, 'back-promise', terms)['promise_id']
        pending = self.call(self.a, 'back-promise', dict(terms, eternity_g=1), 'other')['promise_id']
        delivery = self.call(self.b, 'fulfil-promise', dict(promise_id=terms['work_id'], body='map'))
        self.call(self.a, 'confirm-delivery', dict(delivery_id=delivery['event_id'], promise_ids=[paid]))
        before = self.read(self.a, 'promise', promise_id=paid)
        self.advance(15_000)
        with store.connect(self.path) as db:
            outages.record(db, epoch_ms(NOW), self.wall)
        self.now = iso_time(self.wall)
        self.assertEqual(self.read(self.a, 'promise', promise_id=paid), before)
        invitation, = self.read(self.a, 'promises', personal='review')['items']
        self.assertEqual(invitation['promise_id'], pending)
        self.assertEqual(invitation['guarantee']['deadline_at'], iso_time(self.wall + 5000))
        self.assert_ledger(12000)

    def test_slow_recovery_pauses_only_the_confirmed_interval(self):
        terms = dict(self.backing(), eternity_g=2)
        receipt = self.call(self.a, 'back-promise', terms)
        self.advance(1000)
        resume = dict(resume_timers=True, outage_start=iso_time(self.wall))
        self.advance(1000)
        with self.assertRaisesRegex(ValueError, '--resume-timers'):
            self.start(server.GuildServer(self.path))

        check = inspection.check_snapshot

        def slow_audit(db):
            self.advance(11_000)
            return check(db)

        node = server.GuildServer(self.path)
        with (patch.object(inspection, 'check_snapshot', slow_audit),
              patch.object(node.app, 'openapi', lambda: self.advance(13_000)),
              patch.object(server.uvicorn.Server, 'serve') as http):
            self.start(node, **resume)
            http.assert_awaited_once()

        report = inspection.inspect_guild(self.path)
        self.assertEqual(report['outages']['compensated_ms'], 25_000)
        self.assertEqual(report['outages']['clock_floor'], iso_time(self.wall))
        self.assertEqual(report['timers']['earliest_deadline_at'], iso_time(self.wall + 4000))
        self.now = iso_time(self.wall)
        self.assertEqual(self.call(self.a, 'back-promise', terms), receipt)
        self.wall -= 1  # Later than every event but before the last resumption.
        with self.assertRaisesRegex(ValueError, 'clock precedes'):
            self.start(server.GuildServer(self.path), **resume)
        self.advance(1000)
        with self.assertRaisesRegex(ValueError, 'unverified outage'):
            self.start(server.GuildServer(self.path), **resume)
        self.assertEqual(inspection.inspect_guild(self.path)['outages']['intervals'], 1)
        self.assert_ledger(12000)

    def test_startup_faults_precede_outage_and_sweep(self):
        self.call(self.a, 'back-promise', dict(self.backing(), eternity_g=2))
        self.advance(2000)
        options = dict(resume_timers=True, outage_start=NOW)
        check = inspection.check_snapshot
        for audit_jump, schema_jump in [(-1, 0), (0, 501), (300, 300)]:
            with self.subTest(audit=audit_jump, schema=schema_jump):
                node = server.GuildServer(self.path)

                def audit(db):
                    self.wall += audit_jump
                    return check(db)

                def openapi():
                    self.wall += schema_jump

                with (patch.object(inspection, 'check_snapshot', audit), patch.object(node.app, 'openapi', openapi),
                      patch.object(node, 'scan') as scan, self.assertRaisesRegex(store.Problem, 'clock_error')):
                    self.start(node, **options)
                scan.assert_not_awaited()
        self.assertEqual(inspection.inspect_guild(self.path)['outages']['intervals'], 0)

    async def health(self, node):
        return await exchange(node.app, '/healthz', b'', {}, method='GET')

    def test_live_clock_faults_latch_and_stop_http(self):
        self.advance(2000)
        for wall, elapsed in [(-1, 0), (1501, 1000), (11_000, 11_000)]:
            with self.subTest(wall=wall, elapsed=elapsed):
                node = server.GuildServer(self.path)
                observed = []

                async def serve(http, sockets):
                    observed.append(await self.health(node))
                    self.wall += wall
                    self.elapsed += elapsed
                    if elapsed > 10_000:
                        observed.append(await self.health(node))
                    if wall < 0:  # A request can discover the fault before the next scan.
                        with self.assertRaisesRegex(store.Problem, 'clock_error'):
                            await node.outcome(Intent(self.a, 'send', dict(public=True, body='private'), 'blocked'))
                        self.wall -= wall
                        observed.append(await self.health(node))
                    async with asyncio.timeout(2):
                        while not http.should_exit:
                            await asyncio.sleep(0)
                    observed.append(await self.health(node))

                with (patch.object(node.app, 'openapi'), patch.object(server.uvicorn.Server, 'serve', serve),
                      patch.object(server, 'sleep', lambda delay: asyncio.sleep(0)),
                      self.assertRaisesRegex(store.Problem, 'clock_error')):
                    self.start(node)
                self.assertEqual(observed[0], (200, {'settlement': 'ok'}))
                if elapsed > 10_000:
                    self.assertEqual(observed[1], (503, {'settlement': 'scanner_stale'}))
                self.assertEqual(observed[-1], (503, {'settlement': 'clock_error'}))
                with self.assertRaisesRegex(store.Problem, 'clock_error'):
                    node.worker.clock()

    def test_busy_scan_is_unhealthy_until_a_successful_retry(self):
        node = server.GuildServer(self.path)
        busy = sqlite3.OperationalError()
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        observed = []
        retry = asyncio.Event()

        async def pause(delay):
            observed.append(await self.health(node))
            if len(observed) == 3:
                retry.set()
                await asyncio.Future()

        async def serve(http, sockets):
            scan = node.scan

            async def contend():
                if len(observed) == 1:
                    raise busy
                return await scan()

            with patch.object(node, 'scan', contend):
                async with asyncio.timeout(2):
                    await retry.wait()

        with (patch.object(node.app, 'openapi'), patch.object(server.uvicorn.Server, 'serve', serve),
              patch.object(server, 'sleep', pause)):
            self.start(node)
        self.assertEqual(observed, [(200, {'settlement': 'ok'}), (503, {'settlement': 'storage_error'}),
                                    (200, {'settlement': 'ok'})])

    def test_scanner_loss_is_fatal_and_private(self):
        for failure in (RuntimeError('private'), sqlite3.DatabaseError('private'), asyncio.CancelledError(), None):
            with self.subTest(failure=type(failure).__name__):
                node = server.GuildServer(self.path)
                observed = []

                async def serve(http, sockets):
                    async with asyncio.timeout(2):
                        while not http.should_exit:
                            await asyncio.sleep(0)
                    observed.append(await self.health(node))
                    try:
                        await node.outcome(Intent(self.a, 'send', dict(public=True, body='private'), 'blocked'))
                    except store.Problem as exc:
                        observed.append(exc.status)

                with (patch.object(node.app, 'openapi'), patch.object(server.uvicorn.Server, 'serve', serve),
                      patch.object(node, 'scan_periodically', side_effect=failure), self.assertRaises(store.Problem) as error):
                    self.start(node)
                self.assertNotIn('private', error.exception.hint)
                code = 'storage_error' if isinstance(failure, sqlite3.Error) else 'scanner_stopped'
                self.assertEqual(observed, [(503, {'settlement': code}), 503])
