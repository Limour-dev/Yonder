"""Read windows and deadline work compete for different resources."""
import asyncio
from io import BytesIO
from unittest.mock import patch

from yonder import originals, parameters, server
from yonder.common import digest
from yonder.store import connect
from yonder.transitions import ExpiryBatch, expire_due

from .guild import GuildTest, POST, key_hash


class Budgets(GuildTest):
    job = POST | dict(reward_g=2, deposit_g=1)

    def scan(self):
        return expire_due(self.path, clock=lambda: self.now)

    def test_small_query_pages_do_not_shrink_previews_prefetch_or_expiry(self):
        me = self.read(self.b, 'me')
        for i in range(5):
            self.call(self.a, 'post', self.job, str(i))
            self.call(self.a, 'send', dict(public=True, body='public'), str(i))
            sent = self.call(self.a, 'send', dict(member_id=me['member_id'], body='private'), f'dm:{i}')
        room = sent['room_id']
        with patch.object(parameters, 'QUERY_PAGE_SIZE', 2):
            for action, data in [('list', {}), ('messages', {}), ('unread', dict(room_id=room))]:
                self.assertEqual(len(self.read(self.b, action, **data)['items']), 2)
            lobby = self.read(self.b, 'lobby', chat_limit=5)
            desk = self.read(self.b, 'desk', context_room_id=room, context_prefetch=True,
                             context_member_id=me['member_id'], context_guild_id=me['guild_id'])
            self.assertFalse(desk['chat']['public'])
            self.assertNotIn('tasks', desk)
            self.assertEqual(len(lobby['chat']['public']), 5)
            self.assertEqual(len(lobby['tasks']['items']), 5)
            self.assertEqual(len(desk['context']['unread_ids']), 5)
            with patch('yonder.board.task_page', side_effect=AssertionError('unrequested board')):
                self.assertNotIn('tasks', self.read(self.b, 'lobby', task_limit=0))
            self.now = '2030-01-16T03:04:05.000+00:00'
            self.assertEqual(self.scan(), ExpiryBatch(5, False))

    def test_small_expiry_batches_do_not_shrink_pages_or_sleep_on_a_new_release(self):
        for i in range(5):
            self.call(self.a, 'post', self.job, str(i))
        task = self.call(self.a, 'post', self.job | dict(review_seconds=1, fallback_seconds=1))
        claim = self.call(self.b, 'take', dict(task_id=task['task_id'], version=1))
        self.call(self.b, 'submit', dict(attempt_id=claim['attempt_id'], body='delivery'))
        with patch.object(parameters, 'EXPIRY_BATCH_SIZE', 1):
            self.assertEqual(len(self.read(self.b, 'list')['items']), 5)
            self.now = '2030-01-05T03:04:05.000+00:00'
            self.assertEqual(self.scan(), ExpiryBatch(1, True))
            self.assertEqual(self.scan(), ExpiryBatch(1, False))
            self.assertEqual(self.scan(), ExpiryBatch(0, False))
        self.assert_ledger(2000)

    def test_stream_chunks_do_not_set_inline_or_storage_boundaries(self):
        text = '海🌊' * 9
        raw = text.encode()
        with patch.object(parameters, 'STREAM_CHUNK_BYTES', 5):
            upload = originals.Upload(BytesIO(raw), len(raw), digest(text))
            receipt = self.call(self.a, 'send', dict(public=True, body=upload))
            data = dict(message_id=receipt['message_id'])
            self.assertEqual(self.read(self.b, 'message', **data)['body'], text)
            with patch.object(originals, 'INLINE_BYTES', 1):
                ref = self.read(self.b, 'message', **data)['body']
            self.assertEqual(ref['size'], len(raw))
            source = originals.Source(int(receipt['message_id'], 16), 0, len(raw))
            self.assertEqual(ref['source'], source.name)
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
            self.call(self.a, 'post-bounty', dict(title='map', criteria='text', reward_g=1), str(i))
            self.call(self.a, 'post', self.job, f'open-{i}')
            for kind in ('working', 'submitted'):
                key = f'{kind}-{i}'
                task = self.call(self.a, 'post', self.job, key)
                claim = self.call(self.b, 'take', dict(task_id=task['task_id'], version=1), key)
                if kind == 'submitted':
                    self.call(self.b, 'submit', dict(attempt_id=claim['attempt_id'], body='delivery'), key)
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
                await app.outcome(self.b, 'send', dict(public=True, body='still here'), str(len(batches)))

            try:
                with patch.object(app, 'scan', record), patch.object(server, 'sleep', pause):
                    first = await app.scan()
                    with self.assertRaises(asyncio.CancelledError):
                        await app.scan_periodically(first.more)
            finally:
                app.worker.shutdown()
            # Each submission costs two slots: open the case, then release escrow.
            self.assertEqual(batches, [ExpiryBatch(6, True)] * (count - 1) + [ExpiryBatch(6, False)])

        with patch.object(parameters, 'EXPIRY_BATCH_SIZE', 6):
            asyncio.run(exercise())
        self.assertEqual(self.scan(), ExpiryBatch(0, False))
        with connect(self.path, readonly=True) as db:
            for table in ('name_leases', 'bounty_timers', 'pending_releases'):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM messages').fetchone()[0], count - 1)
        self.assert_ledger((count + 1) * self.grant_g)
