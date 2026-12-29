"""Read windows and deadline work compete for different resources."""
import asyncio
from io import BytesIO
from unittest.mock import patch

from yonder import originals, parameters, server, service
from yonder.common import digest
from yonder.store import connect
from yonder.transitions import ExpiryBatch, expire_due

from .guild import GuildTest, key_hash


class Budgets(GuildTest):
    job = dict(title='topic', body='details')
    policy = dict(asset_limit_g=90, gift_threshold_g=100)

    def fund(self, key):
        bob = self.read(self.b, 'me')['member_id']
        work = self.call(self.b, 'make-promise', dict(statement='review'), key)
        self.call(self.a, 'back-promise', dict(work_id=work['promise_id'], recipient_id=bob, reviewer_ids=[self.read(self.a, 'me')['member_id']],
                                               duration_seconds=60, amount_g=1, statement='fund review'), key)

    def scan(self):
        return expire_due(self.path, clock=lambda: self.now)

    def test_small_query_pages_do_not_shrink_previews_prefetch_or_expiry(self):
        me = self.read(self.b, 'me')
        for i in range(5):
            self.call(self.a, 'post-issue', self.job, str(i))
            self.call(self.a, 'send', dict(public=True, body='public'), str(i))
            sent = self.call(self.a, 'send', dict(member_id=me['member_id'], body='private'), f'dm:{i}')
        room = sent['room_id']
        with patch.object(parameters, 'QUERY_PAGE_SIZE', 2):
            for action, data in [('issues', {}), ('messages', {}), ('unread', dict(room_id=room))]:
                self.assertEqual(len(self.read(self.b, action, **data)['items']), 2)
            lobby = self.read(self.b, 'lobby', chat_limit=5)
            desk = self.read(self.b, 'desk', context_room_id=room, context_prefetch=True,
                             context_member_id=me['member_id'], context_guild_id=me['guild_id'])
            self.assertFalse(desk['chat']['public'])
            self.assertNotIn('issues', desk)
            self.assertEqual(len(lobby['chat']['public']), 5)
            self.assertEqual(len(lobby['issues']['items']), 5)
            self.assertEqual([item['body'] for item in desk['context']['items']], ['private'] * 5)
            with patch('yonder.notices.query', side_effect=AssertionError('unrequested board')):
                self.assertNotIn('issues', self.read(self.b, 'lobby', issue_limit=0))
            self.now = '2030-01-16T03:04:05.000+00:00'
            self.assertEqual(self.scan(), ExpiryBatch(0, False))

    def test_small_expiry_batches_do_not_shrink_pages_or_sleep_on_a_new_release(self):
        for i in range(5):
            self.call(self.a, 'post-issue', self.job, str(i))
        self.fund('first')
        self.fund('second')
        with patch.object(parameters, 'EXPIRY_BATCH_SIZE', 1):
            self.assertEqual(len(self.read(self.b, 'issues')['items']), 5)
            self.now = '2030-01-05T03:04:05.000+00:00'
            self.assertEqual(self.scan(), ExpiryBatch(1, True))
            self.assertEqual(self.scan(), ExpiryBatch(1, False))
            self.assertEqual(self.scan(), ExpiryBatch(0, False))
        self.assert_ledger(2000)

    def test_stream_chunks_do_not_set_inline_or_storage_boundaries(self):
        text = '海🌊' * 9
        raw = text.encode()
        with patch.object(parameters, 'STREAM_CHUNK_BYTES', 5):
            metadata = dict(public=True, body=digest(text))
            receipt = service.invoke(self.path, self.a, 'send', metadata, 'test', clock=lambda: self.now,
                                     upload=originals.Upload(BytesIO(raw), len(raw)))
            self.assertEqual(metadata['body'], digest(text))
            data = dict(message_id=receipt['message_id'])
            self.assertEqual(self.read(self.b, 'message', **data)['body'], text)
            with patch.object(originals, 'INLINE_BYTES', 1):
                ref = self.read(self.b, 'message', **data)['body']
            self.assertEqual(ref['size'], len(raw))
            source = service.invoke(self.path, self.b, 'message', data, source=ref['source'], clock=lambda: self.now)
            self.assertEqual(ref['source'], originals.Span(int(receipt['message_id'], 16), 0, len(raw)).name)
            self.assertEqual(b''.join(source.read(self.path, i) for i in range(0, len(raw), 5)), raw)
        self.assert_ledger(2000)

    def test_leases_alone_can_keep_the_scanner_running(self):
        self.call(self.b, 'lease-name', dict(name='second'))
        self.now = '2030-02-02T03:04:05.000+00:00'
        with patch.object(parameters, 'EXPIRY_BATCH_SIZE', 1):
            self.assertEqual(self.scan(), ExpiryBatch(1, True))
            self.assertEqual(self.scan(), ExpiryBatch(1, False))

    def test_mixed_backlog_yields_the_writer_between_bounded_transactions(self):
        count = 12
        for i in range(count):
            if i:  # The founder already holds a lease.
                self.call(key_hash(), 'join', self.invitation() | dict(name=f'name{i}'))
            self.fund(str(i))
        self.now = '2030-02-02T03:04:05.000+00:00'

        async def exercise():
            app = server.GuildServer(self.path)
            app.worker.clock = lambda: self.now
            batches = []
            scan = app.scan

            async def record():
                batch = await scan()
                batches.append(batch)
                return batch

            async def pause(delay):
                self.assertFalse(app.writer.locked())
                self.assertEqual(delay, 0 if len(batches) < count else 1)
                if delay:
                    raise asyncio.CancelledError
                # A normal write can commit before the next timer transaction.
                intent = service.Intent(self.b, 'send', dict(public=True, body='still here'), str(len(batches)))
                await app.outcome(intent)

            try:
                with patch.object(app, 'scan', record), patch.object(server, 'sleep', pause):
                    first = await app.scan()
                    with self.assertRaises(asyncio.CancelledError):
                        await app.scan_periodically(first.more)
            finally:
                app.worker.shutdown()
            self.assertEqual(batches, [ExpiryBatch(2, True)] * (count - 1) + [ExpiryBatch(2, False)])

        with patch.object(parameters, 'EXPIRY_BATCH_SIZE', 2):
            asyncio.run(exercise())
        self.assertEqual(self.scan(), ExpiryBatch(0, False))
        with connect(self.path, readonly=True) as db:
            for table in ('name_leases', 'reservations'):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM messages').fetchone()[0], count - 1)
        self.assert_ledger((count + 1) * self.grant_g)
