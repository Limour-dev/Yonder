"""One delivery per intent, even across restarts and changing permissions."""
import sqlite3
import unittest
from unittest.mock import patch

from yonder import service
from yonder.store import Problem, connect
from yonder.transitions import expire_due
from yonder.writer import Writer

from .guild import GuildTest


class Delivery(GuildTest, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.peer = self.read(self.b, 'me')['member_id']
        self.writer = Writer(self.path, lambda changes: None)
        self.writer.clock = lambda: self.now
        self.addCleanup(self.writer.shutdown)

    async def write(self, actor, action, key='test', **data):
        return await self.writer.run(service.invoke, actor, action, data, f'{action}:test' if key == 'test' else key)

    async def restart(self):
        await self.writer.dispatch(self.writer.close_connection)

    def counts(self):
        with connect(self.path, readonly=True) as db:
            self.assertIsNone(db.execute('PRAGMA foreign_key_check').fetchone())
            return tuple(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                         for table in ('deliveries', 'originals', 'events'))

    async def test_self_delivery_is_one_unread_letter_not_a_room(self):
        from .test_memory import save
        _, _, note, mid = save(self.b)
        data = dict(member_id=self.peer, body=note['ciphertext'], memory_id=mid, after_seconds=18000)
        before = self.counts()
        queued = await self.write(self.b, 'send', **data)
        self.assertTrue(queued['queued'])
        self.assertNotIn('message_id', queued)
        self.assertEqual(before, self.counts())
        self.assertEqual(queued, await self.write(self.b, 'send', **data))
        attention = self.read(self.b, 'attention')
        poll = dict(timeout_seconds=0, sources=[dict(kind='self', after='start')])
        self.assertFalse(self.read(self.b, 'messages', mailbox=True)['items'])
        await self.writer.run(expire_due)
        self.assertFalse(self.read(self.b, 'wait', **poll)['events'])
        self.now = '2030-01-02T08:04:05.000+00:00'
        await self.writer.run(expire_due)
        event, = self.read(self.b, 'wait', **poll)['events']
        letter, = self.read(self.b, 'messages', mailbox=True, unread_only=True)['items']
        self.assertEqual(event['message_id'], letter['message_id'])
        self.assertNotIn('room_id', letter)
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.read(self.b, 'message-context', message_id=letter['message_id'])
        self.assertEqual(letter['body'], data['body'])
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.read(self.b, 'uses', event_id=letter['message_id'])
        with self.assertRaisesRegex(Problem, 'not_found'):
            await self.write(self.b, 'make-promise', original_id=letter['message_id'])
        self.assertEqual(self.read(self.b, 'attention'), attention)
        chat = self.read(self.b, 'desk')['chat']
        self.assertEqual(chat['unread'], dict(dm=0, group=0, self=1))
        self.assertEqual(chat['pending_self'][0]['message_id'], letter['message_id'])
        self.assertEqual(self.read(self.b, 'positions', baseline=['self'])['positions'], [event['position']])
        self.assertFalse(self.read(self.a, 'messages', mailbox=True)['items'])
        ref = dict(message_id=letter['message_id'])
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.read(self.a, 'message', **ref)
        self.assertEqual((await self.write(self.b, 'send', **data))['message_id'], letter['message_id'])
        await self.write(self.b, 'read-chat', message_ids=[letter['message_id']])
        self.assertFalse(self.read(self.b, 'wait', **poll)['events'])
        self.assertEqual(self.read(self.b, 'message', **ref)['body'], data['body'])
        with self.assertRaisesRegex(Problem, 'memory_missing'):
            await self.write(self.b, 'forget-memory', 'forget:' + mid, memory_id=mid)
        self.assertEqual(self.read(self.b, 'messages', mailbox=True)['items'][0]['message_id'], letter['message_id'])

    async def test_wait_position_belongs_to_the_queried_conversation(self):
        first = self.call(self.a, 'send', dict(member_id=self.peer, body='direct'))
        other = self.call(self.a, 'send', dict(public=True, body='public'), 'other')
        for kind in ('room', 'unread'):
            source = dict(kind=kind, room_id=first['room_id'], after=other['message_id'])
            with self.assertRaisesRegex(Problem, 'cursor_lost'):
                self.read(self.b, 'wait', sources=[source], timeout_seconds=0)

    async def test_revoked_sender_cannot_dispatch_pending_mail(self):
        data = dict(member_id=self.peer, body='never', after_seconds=60)
        await self.write(self.a, 'send', **data)
        credential = self.read(self.a, 'me')['credential_id']
        await self.write(self.a, 'rotate', credential_id=credential, new_key_hash=self.c)
        await self.restart()
        self.now = '2030-01-02T04:04:05.000+00:00'
        await self.writer.run(expire_due)
        self.assertFalse(self.read(self.b, 'messages', mailbox=True)['items'])
        self.assertEqual((await self.write(self.c, 'send', **data))['undelivered'], 'cancelled')

    async def test_mail_survives_restart_and_reply_closes_exactly_one_round(self):
        data = dict(member_id=self.peer, body='first')
        first = await self.write(self.a, 'send', **data)
        mid = first['message_id']
        room = dict(room_id=first['room_id'])
        await self.restart()
        self.assertEqual(first, await self.write(self.a, 'send', **data))
        note, = self.read(self.b, 'unread', **room)['items']
        self.assertEqual(note['body'], 'first')
        ref = '\0{M:%s:%s:%s}' % (first['node_id'], first['guild_id'], mid)
        reply = self.cargo(self.seed, **room, body=ref, message_ids=[mid], resolve_through_id=mid)
        # Only the holder can enclose the parcel. A rejected reply cannot acknowledge.
        with self.assertRaisesRegex(Problem, 'forbidden'):
            await self.write(self.b, 'send', **reply)
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 1)
        reply.pop('eternity_g')
        reply['body'] = ref
        closed = await self.write(self.b, 'send', **reply)
        self.assertEqual(closed['message_count'], 2)
        last = self.cargo(self.seed, **room, body='last', source_id=self.seed)
        parcel = await self.write(self.a, 'send', 'parcel', **last)
        await self.restart()
        self.assertEqual(closed, await self.write(self.b, 'send', **reply))
        page = self.read(self.a, 'message-context', message_id=closed['message_id'])
        self.assertEqual([m['body'] for m in page['items']], ['first', ref, last['body']])
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 1)
        await self.write(self.b, 'take-object', object_id=self.seed, message_id=parcel['message_id'])
        self.assert_ledger(1000)

    async def test_bounded_unread_tracks_deliveries_not_outgoing_tail(self):
        first = await self.write(self.a, 'send', 'one', member_id=self.peer, body='first')
        room = dict(room_id=first['room_id'])
        bound = (await self.write(self.a, 'send', 'two', **room, body='second'))['message_id']
        reply = await self.write(self.b, 'send', **room, body='my reply')
        pending, = self.read(self.b, 'pending-mail')['items']
        self.assertEqual(pending['last_unread_id'], bound)
        page = self.read(self.b, 'unread', **room, through_id=bound, page_size=1)
        self.assertEqual(page['room_tail_id'], reply['message_id'])
        self.assertEqual(page['next_after_id'], first['message_id'])
        self.assertEqual(page['through_id'], bound)
        await self.write(self.a, 'send', 'three', **room, body='later')
        view = self.read(self.b, 'unread', **room, after_id=page['next_after_id'], through_id=bound)
        self.assertEqual([i['message_id'] for i in view['items']], [bound])
        self.assertEqual((view['skipped'], view['remaining'], view['next_after_id']), (1, 0, None))
        await self.write(self.b, 'read-chat', message_ids=[bound])
        self.assertEqual(self.read(self.b, 'unread', **room, after_id=first['message_id'], through_id=bound)['items'], [])

    async def test_timer_survives_restart_and_retries_do_not_rearm_it(self):
        data = dict(member_id=self.peer, body='later' * 100, after_seconds=60)
        queued = await self.write(self.a, 'send', **data)
        await self.restart()
        self.assertEqual(queued, await self.write(self.a, 'send', **data))
        self.assertFalse(self.read(self.b, 'messages', mailbox=True)['items'])
        with self.assertRaisesRegex(Problem, 'idempotency_conflict'):
            await self.write(self.a, 'block', 'send:test', member_id=self.peer)
        self.now = '2030-01-02T04:04:05.000+00:00'
        with patch('yonder.originals.record', side_effect=sqlite3.OperationalError('interrupted')):
            with self.assertRaises(sqlite3.OperationalError):
                await self.writer.run(expire_due)
        self.assertFalse(self.read(self.b, 'messages', mailbox=True)['items'])
        self.assertEqual(queued, await self.write(self.a, 'send', **data))
        await self.writer.run(expire_due)
        await self.restart()
        await self.writer.run(expire_due)
        sent = await self.write(self.a, 'send', **data)
        letter, = self.read(self.b, 'messages', mailbox=True)['items']
        self.assertEqual(letter['message_id'], sent['message_id'])
        self.assertEqual(letter['body'], data['body'])
        self.assertNotEqual(sent['event_id'], queued['event_id'])
        with self.assertRaisesRegex(Problem, 'idempotency_conflict'):
            await self.write(self.a, 'send', **dict(data, after_seconds=61))

    async def test_queue_checks_the_address_without_starting_a_conversation(self):
        me = self.read(self.a, 'me')
        with self.assertRaisesRegex(Problem, 'invalid_fields'):
            await self.write(self.a, 'send', member_id=self.peer, body='never', on_sender_id=me['member_id'])
        group = self.circle(self.a, 'fieldwork', self.peer)
        sent = await self.write(self.a, 'send', room_id=group['room_id'], body='group only')
        ref = '\0{M:%s:%s:%s}' % (sent['node_id'], sent['guild_id'], sent['message_id'])
        await self.write(self.a, 'send', 'reference', member_id=self.peer, body=ref, after_seconds=60)
        await self.write(self.a, 'send', 'right', member_id=self.peer, body='later', after_seconds=60)
        private = self.read(self.a, 'profile', member_id=self.peer)['dm_room_id']
        await self.write(self.a, 'send', 'alias', room_id=private, body='later', after_seconds=60)
        self.assertEqual([r['room_id'] for r in self.read(self.b, 'inbox')['items']], [group['room_id']])
        with self.assertRaisesRegex(Problem, 'not_found'):
            await self.write(self.b, 'read-chat', message_ids=[sent['message_id']], room_id=self.peer)
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 1)
        await self.write(self.b, 'read-chat', message_ids=[sent['message_id']])
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 0)

    async def test_first_condition_cancellation_and_rights_at_delivery(self):
        sender = self.read(self.a, 'me')['member_id']
        await self.write(self.b, 'send', 'first', member_id=sender, body='first', on_sender_id=sender, after_seconds=90)
        await self.write(self.b, 'send', 'unless', member_id=sender, body='cancel', unless_sender_id=sender, after_seconds=90)
        await self.write(self.b, 'send', 'later', member_id=sender, body='blocked', after_seconds=90)
        await self.write(self.a, 'send', member_id=self.peer, body='arrival')
        await self.writer.run(expire_due)
        await self.write(self.a, 'block', member_id=self.peer)
        self.now = '2030-01-02T04:04:05.000+00:00'
        await self.writer.run(expire_due)
        self.assertEqual([m['body'] for m in self.read(self.a, 'messages', mailbox=True)['items']], ['first', 'arrival'])
        await self.restart()
        cancelled = await self.write(self.b, 'send', 'unless', member_id=sender, body='cancel',
                                     unless_sender_id=sender, after_seconds=90)
        self.assertEqual(cancelled['undelivered'], 'cancelled')
        blocked = await self.write(self.b, 'send', 'later', member_id=sender, body='blocked', after_seconds=90)
        self.assertEqual(blocked['undelivered'], 'dm_blocked')

    async def test_reuse_rechecks_lifetime_at_dispatch(self):
        posted = await self.write(self.a, 'send', 'source', public=True, body='夏天')
        source = dict(original_id=posted['event_id'], member_id=self.peer, after_seconds=60)
        queued = await self.write(self.a, 'send', 'soon', **source)
        self.now = '2030-01-03T03:04:05.000+00:00'
        await self.writer.run(expire_due)
        sent = await self.write(self.a, 'send', 'soon', **source)
        self.assertEqual(queued['original_expires_at'], sent['original_expires_at'])
        self.assertEqual(self.read(self.b, 'message', message_id=sent['message_id'])['body'], '夏天')
        self.assertEqual(self.counts()[1], 1)
        await self.write(self.a, 'send', 'late', **source)
        self.now = '2030-02-03T03:04:05.000+00:00'
        await self.writer.run(expire_due)
        self.assertIn('undelivered', await self.write(self.a, 'send', 'late', **source))
        self.assertEqual(self.read(self.b, 'message', message_id=sent['message_id'])['body'], {'faded': True})

    async def test_upload_preflight_cannot_authorize_a_later_write(self):
        from dataclasses import replace
        from io import BytesIO
        from yonder.common import digest
        from yonder.endpoints import preflight
        from yonder.originals import Upload

        intent = service.Intent(self.b, 'send', dict(public=True, body=digest('hello')), 'upload')
        preflight(self.writer.reader, intent)
        credential = self.read(self.b, 'me')['credential_id']
        await self.write(self.b, 'rotate', credential_id=credential, new_key_hash=self.c)
        with BytesIO(b'hello') as file, self.assertRaisesRegex(Problem, 'unauthorized'):
            await self.writer.run(service.execute, replace(intent, upload=Upload(file, 5)))
        self.assertFalse(self.read(self.a, 'messages')['items'])

    async def test_upload_admission_and_replay_use_the_same_mailbox(self):
        from yonder.endpoints import preflight
        self.limit_activity(self.b)
        data = dict(member_id=self.read(self.a, 'me')['member_id'], body='original')
        sent = await self.write(self.b, 'send', **data)
        with patch('yonder.endpoints.utc_now', return_value=self.now):
            preflight(self.writer.reader, service.Intent(self.b, 'send', data, 'send:test'))
            preflight(self.writer.reader, service.Intent(self.b, 'send', data, 'new'))
            with self.assertRaisesRegex(Problem, 'restricted'):
                preflight(self.writer.reader, service.Intent(self.b, 'send', dict(public=True, body='hello'), 'new'))
        self.assertEqual(await self.write(self.b, 'send', **data), sent)
        with self.assertRaisesRegex(Problem, 'idempotency_conflict'):
            await self.write(self.b, 'send', **(data | {'body': 'different'}))

    async def test_revision_rings_once_after_restart(self):
        from .test_memory import save
        article = (await self.write(self.a, 'publish-article', share_with_guild=True, body='edition'))['article_id']
        _, _, note, mid = save(self.b)
        await self.write(self.b, 'send', 'revision', member_id=self.peer, memory_id=mid,
                         body=note['ciphertext'], on_article_id=article)
        await self.restart()
        await self.write(self.a, 'publish-article', 'next', share_with_guild=True, body='new',
                         relations=[dict(source_article_id=article, relation='revision')])
        await self.restart()
        await self.writer.run(expire_due)
        letter, = self.read(self.b, 'messages', mailbox=True)['items']
        self.assertEqual(letter['body'], note['ciphertext'])
