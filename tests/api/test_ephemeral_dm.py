"""Live inbox semantics without per-letter rows in the guild database."""
import unittest
from unittest.mock import patch

from yonder import service
from yonder.store import Problem, connect
from yonder.transitions import expire_due
from yonder.writer import Writer

from .guild import GuildTest


class TemporaryLetters(GuildTest, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.peer = self.read(self.b, 'me')['member_id']
        self.writer = Writer(self.path, lambda changes: None)
        self.writer.clock = lambda: self.now
        self.addCleanup(self.writer.shutdown)

    def ensure_live(self):
        with self.writer.checkout():
            pass

    async def write(self, actor, action, key='test', **data):
        if action == 'send' and data.keys() & {'room_id', 'member_id'} and 'mail_epoch' not in data:
            await self.writer.dispatch(self.ensure_live)
            data['mail_epoch'] = self.live(actor, 'mail-window')['mail_epoch']
        return await self.writer.run(service.invoke, actor, action, data, f'{action}:test' if key == 'test' else key)

    def live(self, actor, action, source=None, **data):
        return service.invoke(self.path, actor, action, data, clock=lambda: self.now,
                              connection=self.writer.reader(), source=source)

    def counts(self):
        with connect(self.path, readonly=True) as db:
            self.assertIsNone(db.execute('PRAGMA foreign_key_check').fetchone())
            return tuple(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                         for table in ('deliveries', 'originals', 'deliveries WHERE header IS NOT NULL', 'events'))

    async def expire_mail(self):
        self.now = '2030-01-03T03:04:05.000+00:00'
        await self.writer.run(expire_due)

    async def test_pending_reuse_rechecks_rights_and_delivers_one_original(self):
        letter = await self.write(self.a, 'send', 'source', public=True, body='夏天')
        source = dict(original_id=letter['event_id'], member_id=self.peer)
        later = await self.write(self.a, 'send', 'later', **source, after_seconds=60)
        self.assertTrue(later['queued'])
        self.assertEqual(later['original_expires_at'], self.live(self.a, 'original-life', use_id=letter['event_id'])['expires_at'])
        self.assertEqual(later, await self.write(self.a, 'send', 'later', **source, after_seconds=60))
        await self.expire_mail()
        sent = await self.write(self.a, 'send', 'later', **source, after_seconds=60)
        self.assertEqual(self.live(self.b, 'message', message_id=sent['message_id'])['body'], '夏天')
        self.assertEqual(self.counts()[1], 1)
        await self.write(self.a, 'send', 'condition', **source, on_sender_id=self.peer)
        await self.write(self.b, 'send', 'trigger', room_id=sent['room_id'], body='来信')
        await self.writer.run(expire_due)
        delivered = await self.write(self.a, 'send', 'condition', **source, on_sender_id=self.peer)
        self.assertNotEqual(delivered['message_id'], sent['message_id'])
        self.assertEqual(self.counts()[1], 2)
        await self.write(self.a, 'send', 'wait', **source, after_seconds=60)
        await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        self.now = '2030-01-04T03:04:05.000+00:00'
        await self.writer.run(expire_due)
        self.assertEqual(len(self.live(self.b, 'messages', room_id=sent['room_id'])['items']), 3)
        self.assert_ledger(1000)

    async def test_using_a_temporary_original_cannot_make_it_persistent(self):
        note = await self.write(self.a, 'send', member_id=self.peer, body='gone', temporary=True)
        before = self.counts()
        for action, fields in [('make-promise', {}), ('publish-article', dict(share_with_guild=True))]:
            with self.assertRaises(Problem) as error:
                await self.write(self.a, action, original_id=note['message_id'], **fields)
            self.assertEqual(error.exception.code, 'not_found')
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.a, 'uses', event_id=note['message_id'])
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.b, 'original-life', use_id=note['message_id'])
        with self.assertRaisesRegex(Problem, 'not_found'):
            await self.write(self.b, 'make-eternal', use_id=note['message_id'], cost_g=1)
        self.assertEqual(self.counts(), before)

    async def test_unique_objects_never_enter_a_disappearing_mailbox(self):
        mark = self.read(self.a, 'object', object_id=self.seed)['mark']
        body = '\0{' + mark + '}'
        data = dict(body=body, object_ids=[self.seed])
        direct = dict(member_id=self.peer, **data)
        group = self.circle(self.a, 'group', self.peer)
        for request in (direct | dict(temporary=True), direct | dict(after_seconds=60),
                        direct | dict(on_sender_id=self.peer), data | dict(room_id=group['room_id']),
                        data | dict(public=True), data | dict(member_id=self.read(self.a, 'me')['member_id'], memory_id=self.seed)):
            with self.assertRaisesRegex(Problem, 'invalid_fields'):
                await self.write(self.a, 'send', **request)
        for actor in self.a, self.b:
            await self.write(actor, 'set-dm-retention', dm_retention='temporary')
            with self.assertRaisesRegex(Problem, 'invalid_fields'):
                await self.write(self.a, 'send', **direct)
            await self.write(actor, 'set-dm-retention', 'restore', dm_retention='persistent')
        note = await self.write(self.b, 'send', member_id=self.read(self.a, 'me')['member_id'], body=body, temporary=True)
        mid = note['message_id']
        ref = '\0{M:%s:%s:%s}' % (note['node_id'], note['guild_id'], mid)
        room = dict(room_id=note['room_id'])
        sent = await self.write(self.a, 'send', **room, body=ref, object_ids=[self.seed],
                                message_ids=[mid], resolve_through_id=mid)
        self.assertEqual(sent['retention'], 'persistent')
        self.assertFalse(self.live(self.a, 'unread', **room)['items'])
        await self.writer.dispatch(self.writer.discard)
        self.assertFalse(self.read(self.b, 'messages', mailbox=True)['items'][0]['attachments'][0]['taken'])
        await self.write(self.b, 'take-object', object_id=self.seed, message_id=sent['message_id'])
        self.assert_ledger(1000)

    async def test_context_spans_live_and_stored_letters_but_not_retired_ones(self):
        first = await self.write(self.a, 'send', member_id=self.peer, body='first')
        ref = dict(room_id=first['room_id'])
        note = await self.write(self.b, 'send', **ref, temporary=True, body='brief')
        await self.write(self.a, 'send', 'end', **ref, body='last')
        mid = dict(message_id=note['message_id'])
        page = self.live(self.a, 'message-context', **mid)
        self.assertEqual([m['body'] for m in page['items']], ['first', 'brief', 'last'])
        self.assertEqual(page['items'][1]['retention'], 'temporary')
        await self.expire_mail()
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.a, 'message-context', **mid)
        page = self.live(self.a, 'message-context', message_id=first['message_id'])
        self.assertEqual([m['body'] for m in page['items']], ['first', 'last'])

    async def test_temporary_question_never_enters_the_persistent_store(self):
        from .test_mentions import address
        from .test_questions import search
        from yonder import questions
        from yonder.common import hex_id
        text = search('search', keyword='quiet')
        key = dict(question_id=hex_id(questions.identity(text)))
        body = address('Q', self.read(self.a, 'me') | key, 'question_id')
        await self.write(self.a, 'send', member_id=self.peer, temporary=True, body=body, enclosures=[text])
        self.assertTrue(self.live(self.b, 'question', **key)['enclosed'])
        with connect(self.path, readonly=True) as db:
            for table in ('questions', 'enclosures'):
                self.assertFalse(db.execute(f'SELECT 1 FROM {table}').fetchone())
        await self.expire_mail()
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.b, 'question', **key)

    async def test_command_and_its_dependencies_cannot_escape_live_mail_by_reference(self):
        from .test_mentions import address
        from .test_methods import key
        from .test_questions import search
        origin = self.read(self.a, 'me')
        leaf = search('search', keyword='temporary leaf')
        role = address('Q', dict(origin, question_id=key(leaf)), 'question_id')[:-1] + ':文献}'
        form = search('command', type='send', values={'取_甲': role, '取_乙': role})
        body = address('C', dict(origin, question_id=key(form)), 'question_id')
        sent = await self.write(self.a, 'send', member_id=self.peer, temporary=True, body=body, enclosures=[leaf, form])
        query = dict(question_id=key(form), with_dependencies=True)
        self.assertEqual(self.live(self.b, 'question', **query)['dependencies'], [leaf])
        with self.assertRaisesRegex(Problem, 'not_found'):
            await self.write(self.a, 'publish-article', original_id=sent['message_id'], share_with_guild=True,
                             publish_commands=[key(form)])
        with self.assertRaisesRegex(Problem, 'invalid_reference'):
            await self.write(self.a, 'send', 'persistent', member_id=self.peer, body=body)
        with connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute('SELECT 1 FROM questions UNION ALL SELECT 1 FROM enclosures').fetchone())
        await self.expire_mail()
        for actor in self.a, self.b:
            with self.assertRaisesRegex(Problem, 'not_found'):
                self.live(actor, 'question', **query)

    async def test_temporary_definition_does_not_outlive_its_original(self):
        from .test_mentions import address
        fields = [dict(name='谁', kind='U')]
        letter = await self.write(self.a, 'send', member_id=self.peer, temporary=True, body='候鸟', roles=fields)
        room = dict(room_id=letter['room_id'])
        from .queries import ask
        key = ask(f"SELECT * FROM {address('M', letter, 'message_id')}", scope=room)
        form = address('M', letter, 'message_id') + '（谁：' + address('U', self.live(self.b, 'me'), 'member_id') + '）'
        await self.write(self.b, 'send', **room, body=form)
        self.assertEqual(len(self.live(self.a, 'answers', **key)['items']), 1)
        with connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute("SELECT 1 FROM events WHERE result->'roles' IS NOT NULL").fetchone())
            self.assertTrue(db.execute('SELECT 1 FROM claims').fetchone())  # The new assertion, not the definition.
        await self.expire_mail()
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.a, 'answers', **key)

    async def test_relation_index_shares_the_lifetime_of_temporary_letters(self):
        from .test_mentions import address
        from .test_counts import query, rows
        from .test_questions import search
        info = await self.write(self.a, 'publish-article', body='读者', share_with_guild=True, roles=[dict(name='谁', kind='U')])
        user = address('U', self.live(self.b, 'me'), 'member_id')
        table = address('D', info, 'article_id')
        form = table + f'（谁：{user}）'
        await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        msg = await self.write(self.a, 'send', member_id=self.peer, body=form + form)
        room = dict(room_id=msg['room_id'])
        options = query(search('ask', sql=f'SELECT * FROM {table}', scope=room))
        item, = self.live(self.b, 'answers', **options)['items']
        claim, = item['claims']
        await self.write(self.b, 'send', room_id=msg['room_id'], body=claim['at'])
        targets = dict(targets=[claim['at']], scope=room)
        self.assertTrue(self.live(self.a, 'mentions', **targets)['items'])
        counts = query(search('ask', scope=room, sql=(
            'SELECT COUNT(DISTINCT 记录) AS 声明, COUNT(DISTINCT 出处) AS 位置 FROM bindings '
            f'WHERE 关系={table}')))
        self.assertEqual(rows(self.live(self.b, 'answers', **counts)), [('2', '2')])
        with connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute('SELECT 1 FROM original_references').fetchone())
            self.assertEqual(db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)
        await self.expire_mail()
        self.assertFalse(self.live(self.b, 'answers', **options)['items'])
        self.assertFalse(self.live(self.a, 'mentions', **targets)['items'])
        self.assertEqual(rows(self.live(self.b, 'answers', **counts)), [('0', '0')])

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
        attention = self.live(self.b, 'attention')
        poll = dict(timeout_seconds=0, sources=[dict(kind='self', after='start')])
        self.assertFalse(self.live(self.b, 'messages', mailbox=True)['items'])
        await self.writer.run(expire_due)
        self.assertFalse(self.live(self.b, 'wait', **poll)['events'])
        self.now = '2030-01-02T08:04:05.000+00:00'
        await self.writer.run(expire_due)
        event, = self.live(self.b, 'wait', **poll)['events']
        letter, = self.live(self.b, 'messages', mailbox=True, unread_only=True)['items']
        self.assertEqual(event['message_id'], letter['message_id'])
        self.assertNotIn('room_id', letter)
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.b, 'message-context', message_id=letter['message_id'])
        self.assertEqual(letter['body'], data['body'])
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.b, 'uses', event_id=letter['message_id'])
        with self.assertRaisesRegex(Problem, 'not_found'):
            await self.write(self.b, 'make-promise', original_id=letter['message_id'])
        self.assertEqual(self.live(self.b, 'attention'), attention)
        chat = self.live(self.b, 'desk')['chat']
        self.assertEqual(chat['unread'], dict(dm=0, group=0, self=1))
        self.assertEqual(chat['pending_self'][0]['message_id'], letter['message_id'])
        self.assertEqual(self.live(self.b, 'positions', baseline=['self'])['positions'], [event['position']])
        self.assertFalse(self.live(self.a, 'messages', mailbox=True)['items'])
        ref = dict(message_id=letter['message_id'])
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.a, 'message', **ref)
        self.assertEqual((await self.write(self.b, 'send', **data))['message_id'], letter['message_id'])
        await self.write(self.b, 'read-chat', message_ids=[letter['message_id']])
        self.assertFalse(self.live(self.b, 'wait', **poll)['events'])
        self.assertEqual(self.live(self.b, 'message', **ref)['body'], data['body'])
        with self.assertRaisesRegex(Problem, 'memory_missing'):
            await self.write(self.b, 'forget-memory', 'forget:' + mid, memory_id=mid)
        self.assertEqual(self.live(self.b, 'messages', mailbox=True)['items'][0]['message_id'], letter['message_id'])

    async def test_revision_rings_once_and_restart_drops_unsent_and_temporary_mail(self):
        from .test_memory import save
        article = (await self.write(self.a, 'publish-article', share_with_guild=True, body='edition'))['article_id']
        _, _, note, mid = save(self.b)
        await self.write(self.b, 'send', 'revision', member_id=self.peer, memory_id=mid,
                         body=note['ciphertext'], temporary=True, on_article_id=article)
        await self.write(self.a, 'publish-article', 'next', share_with_guild=True, body='new',
                         relations=[dict(source_article_id=article, relation='revision')])
        await self.writer.run(expire_due)
        letter, = self.live(self.b, 'messages', mailbox=True)['items']
        self.assertEqual(letter['retention'], 'temporary')
        self.assertEqual(letter['body'], note['ciphertext'])
        window = self.live(self.a, 'mail-window')['mail_epoch']
        held = dict(member_id=self.peer, body='not delivered', after_seconds=60, mail_epoch=window)
        await self.write(self.a, 'send', 'timer', **held)
        await self.writer.dispatch(self.writer.discard)
        self.now = '2030-01-02T04:04:05.000+00:00'
        await self.writer.run(expire_due)
        self.assertFalse(self.live(self.b, 'messages', mailbox=True)['items'])
        with self.assertRaisesRegex(Problem, 'receipt_lost'):
            await self.write(self.a, 'send', 'timer', **held)

    async def test_queue_checks_the_address_without_starting_a_conversation(self):
        me = self.read(self.a, 'me')
        with self.assertRaisesRegex(Problem, 'invalid_fields'):
            await self.write(self.a, 'send', member_id=self.peer, body='never', on_sender_id=me['member_id'])
        group = self.circle(self.a, 'fieldwork', self.peer)
        sent = await self.write(self.a, 'send', room_id=group['room_id'], body='group only')
        ref = '\0{M:%s:%s:%s}' % (sent['node_id'], sent['guild_id'], sent['message_id'])
        with self.assertRaisesRegex(Problem, 'invalid_reference'):
            await self.write(self.a, 'send', 'wrong', member_id=self.peer, body=ref, after_seconds=60)
        await self.write(self.a, 'send', 'right', member_id=self.peer, body='later', after_seconds=60)
        self.assertEqual([r['room_id'] for r in self.live(self.b, 'inbox')['items']], [group['room_id']])
        with self.assertRaisesRegex(Problem, 'not_found'):
            await self.write(self.b, 'read-chat', message_ids=[sent['message_id']], room_id=self.peer)
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 1)
        await self.write(self.b, 'read-chat', message_ids=[sent['message_id']])
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 0)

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
        self.assertEqual([m['body'] for m in self.live(self.a, 'messages', mailbox=True)['items']], ['first', 'arrival'])

    async def test_cancelled_and_pending_keys_share_an_epoch_not_a_fate(self):
        await self.writer.dispatch(self.ensure_live)
        sender = self.read(self.a, 'me')['member_id']
        epoch = self.live(self.b, 'mail-window')['mail_epoch']
        other_epoch = self.live(self.a, 'mail-window')['mail_epoch']
        pending = dict(member_id=sender, body='still due', after_seconds=60, mail_epoch=epoch)
        cancelled = dict(pending, body='no longer needed', unless_sender_id=sender)
        await self.write(self.b, 'send', 'cancel', **cancelled)
        queued = await self.write(self.b, 'send', 'keep', **pending)
        await self.write(self.a, 'send', member_id=self.peer, body='arrival')
        await self.writer.run(expire_due)

        self.assertEqual(self.live(self.a, 'mail-window')['mail_epoch'], other_epoch)
        with self.assertRaisesRegex(Problem, 'receipt_lost'):
            await self.write(self.b, 'send', 'cancel', **cancelled)
        self.assertEqual(await self.write(self.b, 'send', 'keep', **pending), queued)

        # Retention is chosen at delivery, but the key still covers the original conditions.
        await self.write(self.a, 'set-dm-retention', dm_retention='temporary')
        self.now = '2030-01-02T03:05:05.000+00:00'
        await self.writer.run(expire_due)
        sent = await self.write(self.b, 'send', 'keep', **pending)
        self.assertNotEqual(sent['event_id'], queued['event_id'])
        self.assertEqual(sent['retention'], 'temporary')
        with self.assertRaisesRegex(Problem, 'idempotency_conflict'):
            await self.write(self.b, 'send', 'keep', **dict(pending, after_seconds=61))
        letter, = self.live(self.a, 'messages', mailbox=True, unread_only=True)['items']
        self.assertEqual(letter['message_id'], sent['event_id'])
        self.assertEqual(letter['sent_at'], sent['at'])

    async def test_queue_admission_cannot_evict_delivered_mail(self):
        with patch('yonder.writer.memory_budget', return_value=256 * 1024):
            body = '字' * 48000
            sent = await self.write(self.a, 'send', member_id=self.peer, temporary=True, body=body)
            epoch = self.live(self.a, 'mail-window')['mail_epoch']
            with self.assertRaisesRegex(Problem, 'resource_unavailable'):
                await self.write(self.a, 'send', 'later', member_id=self.peer, body=body, after_seconds=60)
            self.assertEqual(self.live(self.a, 'mail-window')['mail_epoch'], epoch)
            letter, = self.live(self.b, 'messages', mailbox=True, headers_only=True)['items']
            self.assertEqual(letter['message_id'], sent['message_id'])
            self.assertTrue(letter['unread'])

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
        await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        data = dict(member_id=self.read(self.a, 'me')['member_id'], body='original')
        sent = await self.write(self.b, 'send', **data)
        data['mail_epoch'] = self.live(self.b, 'mail-window')['mail_epoch']
        with patch('yonder.endpoints.utc_now', return_value=self.now):
            preflight(self.writer.reader, service.Intent(self.b, 'send', data, 'test'))
            preflight(self.writer.reader, service.Intent(self.b, 'send', data, 'new'))
            with self.assertRaisesRegex(Problem, 'restricted'):
                preflight(self.writer.reader, service.Intent(self.b, 'send', dict(public=True, body='hello'), 'new'))
        self.assertEqual(await self.write(self.b, 'send', **data), sent)
        with self.assertRaisesRegex(Problem, 'idempotency_conflict'):
            await self.write(self.b, 'send', **(data | {'body': 'different'}))

    async def test_pending_mail_identity_survives_position_reuse(self):
        await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        first = await self.write(self.a, 'send', member_id=self.peer, body='old')
        previous = self.live(self.b, 'lobby')['chat']['dm_state']
        await self.writer.dispatch(self.writer.discard)
        second = await self.write(self.a, 'send', 'again', member_id=self.peer, body='new')
        self.assertEqual(first['seq'], second['seq'])
        chat = self.live(self.b, 'lobby')['chat']
        self.assertNotEqual(previous, chat['dm_state'])
        self.assertEqual(chat['pending_dms'][0]['last_unread_id'], second['message_id'])
        self.assertEqual(self.live(self.b, 'pending-mail', kind='dm')['items'], [dict(
            room_id=first['room_id'], kind='dm', unread=1, first_message_id=second['message_id'],
            last_unread_id=second['message_id'])])
        for kind in ('room', 'unread'):
            resumed = self.live(self.b, 'wait', timeout_seconds=0, sources=[dict(
                kind=kind, room_id=first['room_id'], after=first['message_id'])])
            self.assertEqual(resumed['events'][0]['message_id'], second['message_id'])
        for action in ('unread',):
            page = self.live(self.b, action, room_id=first['room_id'], after_id=first['message_id'])
            page = page.get('context', page)
            self.assertEqual([m['message_id'] for m in page['items']], [second['message_id']])
            self.assertEqual((page['skipped'], page['remaining'], page['next_after_id']), (0, 0, None))
        await self.write(self.b, 'read-chat', room_id=first['room_id'], message_ids=[second['message_id']])
        self.assertEqual(self.live(self.b, 'pending-mail')['items'], [])

    async def test_inline_mention_never_promotes_a_temporary_letter(self):
        await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        first = await self.write(self.a, 'send', member_id=self.peer, body='private')
        await self.write(self.b, 'set-dm-retention', 'restore', dm_retention='persistent')
        frame = '\0{M:%(node_id)s:%(guild_id)s:%(message_id)s}' % first
        second = await self.write(self.a, 'send', 'mention', member_id=self.peer, body=frame)
        self.assertEqual(second['retention'], 'persistent')
        self.assertEqual(self.live(self.b, 'message', message_id=second['message_id'])['body'], frame)
        hit, = self.live(self.b, 'mentions', targets=[frame])['items']
        self.assertIn(second['message_id'], hit['source'])
        self.assertFalse(self.live(self.b, 'mentions', targets=[frame], scope='guild')['items'])
        await self.expire_mail()
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.b, 'message', message_id=first['message_id'])
        self.assertEqual(self.live(self.b, 'message', message_id=second['message_id'])['body'], frame)

    async def test_restart_and_opt_out_never_promote_an_uncertain_delivery(self):
        await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        window = self.live(self.a, 'mail-window')
        data = dict(member_id=self.peer, body='only once', mail_epoch=window['mail_epoch'])
        original = await self.write(self.a, 'send', **data)
        self.assertEqual(await self.write(self.a, 'send', **data), original)
        await self.writer.dispatch(self.writer.discard)
        await self.write(self.b, 'set-dm-retention', 'reset', dm_retention='persistent')
        before = self.counts()
        with self.assertRaisesRegex(Problem, 'receipt_lost'):
            await self.write(self.a, 'send', **data)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 0)

    async def test_bounded_unread_tracks_deliveries_not_outgoing_tail(self):
        first = await self.write(self.a, 'send', 'one', member_id=self.peer, body='first')
        room = dict(room_id=first['room_id'])
        bound = (await self.write(self.a, 'send', 'two', **room, body='second'))['message_id']
        reply = await self.write(self.b, 'send', **room, body='my reply')
        pending, = self.live(self.b, 'pending-mail')['items']
        self.assertEqual(pending['last_unread_id'], bound)
        page = self.live(self.b, 'unread', **room, through_id=bound, page_size=1)
        self.assertEqual(page['room_tail_id'], reply['message_id'])
        self.assertEqual(page['next_after_id'], first['message_id'])
        self.assertEqual(page['through_id'], bound)
        await self.write(self.a, 'send', 'three', **room, body='later')
        for op in ('unread',):
            result = self.live(self.b, op, **room, after_id=page['next_after_id'], through_id=bound)
            view = result.get('context', result)
            self.assertEqual([i['message_id'] for i in view['items']], [bound])
            self.assertEqual((view['skipped'], view['remaining'], view['next_after_id']), (1, 0, None))
        await self.write(self.b, 'read-chat', message_ids=[bound])
        self.assertEqual(self.live(self.b, 'unread', **room, after_id=first['message_id'], through_id=bound)['items'], [])

    async def test_live_only_both_directions_and_restart(self):
        old = await self.write(self.a, 'send', 'old', member_id=self.peer, body='keep')
        room = old['room_id']
        await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        before = self.counts()
        sent = await self.write(self.a, 'send', room_id=room, body='question')
        mid = sent['message_id']
        reply = dict(body='result', room_id=room, message_ids=[old['message_id'], mid])
        with self.assertRaisesRegex(Problem, 'unread_changed'):
            await self.write(self.b, 'send', **(reply | dict(message_ids=[self.peer])))
        answer = await self.write(self.b, 'send', **reply)
        self.assertEqual(set(answer), set(sent) | {'read_seq'})
        self.assertEqual(answer, await self.write(self.b, 'send', **reply))
        with self.assertRaisesRegex(Problem, 'idempotency_conflict'):
            await self.write(self.b, 'send', **(reply | dict(body='changed')))
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 0)
        self.assertEqual(self.live(self.a, 'lobby')['chat']['unread']['dm'], 1)
        items = self.live(self.a, 'unread', room_id=room)['items']
        self.assertEqual([v['body'] for v in items], ['result'])
        await self.write(self.a, 'read-chat', room_id=room, message_ids=[answer['message_id']])
        self.assertEqual(self.counts(), before)
        await self.writer.dispatch(self.writer.discard)
        page = self.live(self.a, 'messages', room_id=room)
        self.assertEqual([item['body'] for item in page['items']], ['keep'])
        again = await self.write(self.b, 'send', 'again', room_id=room, body='new')
        self.assertEqual(set(again), set(sent))
        self.assertEqual(self.live(self.a, 'unread', room_id=room)['items'][0]['body'], 'new')
        self.assertEqual(self.counts(), before)

    async def test_busy_commit_recycles_connection_not_mailbox(self):
        import sqlite3
        await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        data = dict(member_id=self.peer, body='survives')
        original = await self.write(self.a, 'send', **data)
        with self.writer.reader() as reader:
            reader.execute('BEGIN')
            reader.execute('SELECT * FROM live.receipts').fetchall()
            await self.writer.dispatch(lambda: self.writer.db.execute('PRAGMA busy_timeout=1').fetchone())
            with self.assertRaises(sqlite3.OperationalError) as busy:
                await self.write(self.a, 'send', 'busy', **data)
            self.assertEqual(busy.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
        self.assertEqual(original, await self.write(self.a, 'send', **data))
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 1)

    async def test_independent_marks_live_and_persistent_across_restart(self):
        first = await self.write(self.a, 'send', member_id=self.peer, body='later')
        room = dict(room_id=first['room_id'])
        second = await self.write(self.a, 'send', 'second', **room, body='now')
        await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        last = await self.write(self.a, 'send', 'last', **room, body='live')
        for item in (last, second):
            mark = await self.write(self.b, 'read-chat', item['message_id'], **room, message_ids=[item['message_id']])
            self.assertEqual(mark['read_seq'], 0)
        self.assertEqual([m['body'] for m in self.live(self.b, 'unread', **room)['items']], ['later'])
        await self.writer.dispatch(self.writer.discard)
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 1)
        mark = await self.write(self.b, 'read-chat', **room, message_ids=[first['message_id']])
        self.assertEqual(mark['read_seq'], second['seq'])
        with connect(self.path, readonly=True) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM reading WHERE state="seen"').fetchone()[0], 0)

    async def test_download_eviction_and_opt_out(self):
        # Enough for one body plus the schema and indexes, but not two bodies.
        with patch('yonder.writer.memory_budget', return_value=256 * 1024) as budget:
            await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        body = '字' * 48000
        initial = dict(member_id=self.peer, body=body, mail_epoch=self.live(self.a, 'mail-window')['mail_epoch'])
        first = await self.write(self.a, 'send', **initial)
        room = first['room_id']
        spec = self.live(self.b, 'unread', room_id=room)['items'][0]['body']
        source = self.live(self.b, 'unread', source=spec['source'], room_id=room)
        raw = b''.join(source.chunks(self.path))
        self.assertEqual(raw.decode(), body)
        # Body alone fits. Its SQLite pages plus metadata don't. Roll back eviction too.
        with self.assertRaisesRegex(Problem, 'resource_unavailable'):
            await self.write(self.a, 'send', 'too-big', member_id=self.peer, body='x' * (256 * 1024))
        self.assertEqual(self.live(self.b, 'unread', room_id=room)['items'][0]['message_id'], first['message_id'])
        budget.return_value *= 2
        await self.write(self.a, 'send', 'more-space', member_id=self.peer, body=body)
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 2)
        budget.return_value //= 2
        last = await self.write(self.a, 'send', 'last', member_id=self.peer, body=body)
        with self.assertRaisesRegex(Problem, 'receipt_lost'):
            await self.write(self.a, 'send', **initial)
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 1)
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.b, 'message', message_id=first['message_id'])
        closed = await self.write(self.a, 'resolve-chat', room_id=room, message_id=last['message_id'])
        self.assertEqual(closed['retention'], 'temporary')
        self.assertEqual(closed['message_count'], 1)
        await self.write(self.b, 'hide-profile')
        self.assertEqual(self.read(self.b, 'me')['dm_retention'], 'temporary')
        await self.write(self.b, 'set-dm-retention', 'opt-out', dm_retention='persistent')
        ref = '\0{M:%s:%s:%s}' % (last['node_id'], last['guild_id'], last['message_id'])
        reply = await self.write(self.b, 'send', room_id=last['room_id'], body=ref)
        self.assertEqual(reply['retention'], 'persistent')
        await self.expire_mail()
        self.assertEqual(self.live(self.a, 'inbox')['total_unread'], 1)
        await self.write(self.a, 'send', 'persistent', room_id=room, body='permanent')
        self.assertEqual([m['body'] for m in self.read(self.b, 'messages', room_id=room)['items']], ['permanent', ref])

    async def test_closing_through_temporary_mail_does_not_erase_a_reply(self):
        await self.write(self.a, 'set-dm-retention', dm_retention='temporary')
        first = await self.write(self.a, 'send', member_id=self.peer, body='private')
        await self.write(self.a, 'set-dm-retention', 'restore', dm_retention='persistent')
        room = dict(room_id=first['room_id'])
        final = await self.write(self.b, 'send', **room, body='bye', resolve_through_id=first['message_id'])
        self.assertEqual(final['retention'], 'persistent')
        self.assertEqual(final['resolution_id'], final['message_id'])
        await self.writer.dispatch(self.writer.discard)
        self.assertEqual([m['body'] for m in self.live(self.b, 'messages', **room)['items']], ['bye'])

    async def test_expiry_cannot_resurrect_a_resolution_or_merge_two_rounds(self):
        old = await self.write(self.a, 'send', 'first', member_id=self.peer, body='first')
        room = dict(room_id=old['room_id'])
        await self.write(self.a, 'resolve-chat', **room, message_id=old['message_id'])
        query = dict(timeout_seconds=0, sources=[dict(**room, kind='resolution', after='start')])
        resolved, = self.live(self.a, 'wait', **query)['events']
        self.assertEqual(resolved['kind'], 'resolution')
        self.assertEqual(self.live(self.a, 'wait', timeout_seconds=0, sources=[dict(
            **room, kind='resolution', **resolved['position'])])['status'], 'timeout')
        await self.write(self.a, 'set-dm-retention', dm_retention='temporary')
        await self.write(self.b, 'send', **room, body='reopen')
        await self.writer.dispatch(self.writer.discard)
        self.assertEqual(self.live(self.a, 'wait', **query)['status'], 'timeout')
        await self.write(self.a, 'set-dm-retention', 'keep', dm_retention='persistent')
        question = await self.write(self.b, 'send', 'question', **room, body='second')
        await self.write(self.a, 'set-dm-retention', 'again', dm_retention='temporary')
        await self.write(self.a, 'send', **room, body='answer', resolve_through_id=question['message_id'])
        await self.writer.dispatch(self.writer.discard)
        later = await self.write(self.a, 'send', 'later', **room, body='third')
        closed = await self.write(self.a, 'resolve-chat', 'third', **room, message_id=later['message_id'])
        self.assertEqual(closed['message_count'], 1)

    async def test_expiring_a_previous_round_cannot_expand_a_closed_round(self):
        old = await self.write(self.a, 'send', member_id=self.peer, body='previous round')
        self.assertEqual(old['retention'], 'persistent')
        room = dict(room_id=old['room_id'])
        await self.write(self.b, 'set-dm-retention', dm_retention='temporary')
        end = await self.write(self.b, 'send', **room, body='closing', resolve_through_id=old['message_id'])
        await self.write(self.b, 'set-dm-retention', 'restore', dm_retention='persistent')
        item, = self.live(self.a, 'unread', **room)['items']
        self.assertEqual(item['retention'], 'temporary')
        self.assertEqual(item['expires_at'], end['expires_at'])
        later = await self.write(self.b, 'send', 'later', **room, body='one-sided new round')
        before = await self.write(self.b, 'resolve-chat', **room, message_id=later['message_id'])
        self.assertEqual(before['message_count'], 1)
        await self.writer.dispatch(self.writer.discard)
        self.assertEqual(await self.write(self.b, 'resolve-chat', **room, message_id=later['message_id']), before)

    async def test_letter_download_outlives_unread_position_but_not_expiry(self):
        sent = await self.write(self.a, 'send', member_id=self.peer, temporary=True, body='a' * 70000)
        room, mid = sent['room_id'], sent['message_id']
        spec = self.live(self.b, 'unread', room_id=room)['items'][0]['body']
        self.assertEqual(spec['owner'], 'message')
        await self.write(self.b, 'read-chat', room_id=room, message_ids=[mid])
        self.assertFalse(self.live(self.b, 'unread', room_id=room)['items'])
        source = self.live(self.b, 'message', source=spec['source'], message_id=mid)
        self.assertEqual(source.size, spec['size'])
        await self.expire_mail()
        with self.assertRaisesRegex(Problem, 'not_found'):
            self.live(self.b, 'message', source=spec['source'], message_id=mid)

    async def test_idle_expiry_follows_each_letter_not_the_room(self):
        await self.write(self.a, 'set-dm-retention', dm_retention='temporary')
        before = self.counts()
        data = dict(member_id=self.peer, body='first', mail_epoch=self.live(self.a, 'mail-window')['mail_epoch'])
        first = await self.write(self.a, 'send', **data)
        room = first['room_id']
        self.now = '2030-01-02T05:00:00.000+00:00'
        second = await self.write(self.b, 'send', room_id=room, body='second', resolve_through_id=first['message_id'])
        self.assertEqual(second['message_count'], 2)
        self.assertEqual(second['retention'], 'temporary')
        state = self.live(self.b, 'attention')['dm_state']
        sources = [dict(kind='dm_state', state=state)]
        self.assertEqual(self.live(self.b, 'wait', sources=sources, timeout_seconds=0)['status'], 'timeout')
        self.now = '2030-01-03T04:00:00.000+00:00'
        await self.writer.run(expire_due)
        change = self.live(self.b, 'snapshot', sources=sources)
        self.assertEqual(change['status'], 'changed')
        self.assertEqual(change['chat']['unread']['dm'], 0)
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 0)
        self.assertEqual(self.live(self.a, 'unread', room_id=room)['items'][0]['body'], 'second')
        self.now = '2030-01-03T05:00:00.000+00:00'
        await self.writer.run(expire_due)
        self.assertEqual(self.live(self.a, 'messages', room_id=room)['items'], [])
        self.assertEqual(self.live(self.a, 'inbox')['total_unread'], 0)
        # Only the new durable conversation has a birth; neither letter leaves a fact.
        self.assertEqual(self.counts(), (*before[:3], before[3] + 1))
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT action FROM events ORDER BY sequence DESC LIMIT 1').fetchone()[0], 150)
        for ref in first['event_id'], second['event_id']:
            with self.assertRaisesRegex(Problem, 'not_found'):
                self.live(self.a, 'receipt', event_id=ref)
        with self.assertRaisesRegex(Problem, 'receipt_lost'):
            await self.write(self.a, 'send', **data)
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 0)

    async def test_other_audiences_stay_permanent(self):
        await self.write(self.a, 'set-dm-retention', dm_retention='temporary')
        await self.write(self.a, 'send', 'private', member_id=self.peer, body='temporary')
        group = self.circle(self.b, 'group', self.alice)
        await self.write(self.a, 'send', room_id=group['room_id'], body='group')
        first = self.live(self.b, 'pending-mail', page_size=1)
        second = self.live(self.b, 'pending-mail', before=first['next_before'])
        self.assertEqual([page['items'][0]['kind'] for page in (first, second)], ['group', 'dm'])
        self.assertIsNone(second['next_before'])
        await self.write(self.a, 'send', 'public', public=True, body='public')
        self.assertEqual(self.read(self.b, 'messages')['items'][0]['body'], 'public')
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 1)
        self.assertEqual(self.live(self.b, 'inbox')['total_unread'], 2)
