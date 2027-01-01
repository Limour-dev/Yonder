"""A reader can keep an original without acquiring it or any of its audiences."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import sqlite3
from threading import Event
from unittest.mock import patch

from yonder import audit, originals, service, store
from yonder.common import DAY_MS, epoch_ms, iso_time
from .guild import GuildTest, NOW, key_hash
from .queries import ask
from .test_mentions import address
from .test_memory import save


START = epoch_ms(NOW)


def decision(use):
    return dict(use_id=use, cost_g=1)


class Eternity(GuildTest):
    funded = True

    def setUp(self):
        super().setUp()
        self.bean = self.read(self.b, 'me')['member_id']

    def test_space_readers_can_keep_an_older_original_without_opening_it_to_outsiders(self):
        scope = dict(space_id=self.call(self.a, 'create-space')['space_id'])
        kept = self.call(self.a, 'send', dict(scope, body='keep'))['message_id']
        fleeting = self.call(self.a, 'send', dict(scope, body='fade'), 'another')['message_id']
        self.call(self.a, 'grant-entry', dict(scope, member_id=self.bean))
        self.call(self.b, 'enter-space', scope)
        self.call(self.b, 'make-eternal', decision(kept))
        self.call(self.b, 'leave-space', self.departure(self.b, **scope))
        self.reject('not_found', self.b, 'message', dict(message_id=kept), '')
        self.now = iso_time(START + 60 * DAY_MS)
        self.call(self.b, 'enter-space', scope, 'return')
        self.assertEqual(self.read(self.b, 'message', message_id=kept)['body'], 'keep')
        self.assertEqual(self.read(self.b, 'message', message_id=fleeting)['body'], {'faded': True})

    def life(self, reader, use):
        return self.read(reader, 'original-life', use_id=use)

    def unavailable(self, reader, use):
        self.reject('not_found', reader, 'original-life', dict(use_id=use), '')
        self.reject('not_found', reader, 'make-eternal', decision(use), 'unavailable')

    def test_keeping_a_definition_does_not_keep_every_use_or_open_the_room(self):
        letter = self.call(self.a, 'send', dict(member_id=self.bean, body='留给你的座位', roles=[dict(name='座位', kind='number')]))
        room = dict(room_id=letter['room_id'])
        table = address('M', letter, 'message_id')
        note = self.call(self.b, 'send', dict(room, body=table + '（座位：1）'))
        self.call(self.b, 'send', dict(room, body=table + '（座位：2）'), 'second')
        self.call(self.b, 'make-eternal', decision(letter['message_id']))
        self.call(self.b, 'make-eternal', decision(note['message_id']), 'keep')
        query = ask(f'SELECT * FROM {table}', scope=room)
        self.assertEqual(len(self.read(self.a, 'answers', **query)['items']), 2)
        self.call(self.c, 'join', self.invitation())
        self.now = START + 31 * DAY_MS
        hit, = self.read(self.b, 'answers', **query, evidence=True)['items']
        self.assertEqual(hit['source'], address('M', note, 'message_id', ':1'))
        self.assertEqual(hit['claims'][0]['definition'], table)
        self.reject('not_found', self.c, 'answers', dict(query, evidence=True))

    def test_letter_on_day_29_and_after_reopening(self):
        text = '小麦听见了。\n手稿还开着。'
        letter = self.call(self.a, 'send', dict(member_id=self.bean, body=text))['message_id']
        self.now = START + 29 * DAY_MS
        self.assertEqual(self.read(self.b, 'message', message_id=letter)['body'], text)
        preview = self.life(self.b, letter)
        self.assertEqual((preview['born_at'], preview['expires_at'], preview['cost_g']),
                         (NOW, iso_time(START + 30 * DAY_MS), 1))
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 1000)
        payment = self.call(self.b, 'make-eternal', decision(letter))
        self.assertTrue(payment['eternal'])
        self.now += 400 * DAY_MS
        # Each service call opens a fresh connection. A different signing key is
        # still the same resident, including for replay and private history.
        new = key_hash()
        cred = self.read(self.b, 'me')['credential_id']
        self.call(self.b, 'rotate', dict(credential_id=cred, new_key_hash=new))
        self.reject('unauthorized', self.b, 'original-life', dict(use_id=letter), '')
        self.assertEqual(self.call(new, 'make-eternal', decision(letter)), payment)
        for reader in (self.a, new):
            life = self.life(reader, letter)
            self.assertEqual(life, dict(preview, expires_at=None, eternal=True, cost_g=0))
            self.assertEqual(self.read(reader, 'message', message_id=letter)['body'], text)
            self.reject('already_eternal', reader, 'make-eternal', decision(letter), 'again')
        receipt = dict(event_id=payment['event_id'])
        entry, = self.read(new, 'receipt', **receipt)['items']
        self.assertEqual((entry['kind'], entry['reference'], entry['available_delta_g'], entry['destination_kind']),
                         ('eternity', letter, -1, 'USED'))
        self.reject('not_found', self.a, 'receipt', receipt, '')
        self.assertEqual(self.read(new, 'wallet')['available_g'], 999)
        self.assert_ledger(12000)

    def test_only_the_named_door_is_visible(self):
        self.call(self.c, 'join', self.invitation())
        text = '一声很小的雷。'
        private = self.call(self.a, 'send', dict(member_id=self.bean, body=text))['message_id']
        self.now = START + 29 * DAY_MS
        self.call(self.c, 'claim-ubi', dict(amount_g=1))
        public = self.call(self.a, 'publish-article', dict(share_with_guild=True, original_id=private))['article_id']
        other = self.call(self.a, 'publish-article', dict(share_with_guild=True, body=text), 'new')['article_id']
        self.assertEqual(self.read(self.c, 'article', article_id=public)['body'], text)
        self.unavailable(self.c, private)
        preview = self.life(self.c, public)
        self.assertEqual(preview['born_at'], NOW)
        payment = self.call(self.c, 'make-eternal', decision(public))
        history = self.read(self.c, 'history', event_id=payment['event_id'])
        self.assertEqual(history['items'][0]['reference'], public)
        for hidden in (private, self.bean):
            self.assertNotIn(hidden, str((preview, payment, history)))
        self.reject('not_found', self.c, 'uses', dict(event_id=public), '')
        self.reject('not_found', self.c, 'message', dict(message_id=private), '')
        self.unavailable(self.c, private)
        self.assertTrue(self.life(self.b, private)['eternal'])
        self.assertFalse(self.life(self.c, other)['eternal'])
        self.reject('idempotency_conflict', self.c, 'make-eternal', decision(other))
        self.reject('insufficient_funds', self.c, 'make-eternal', decision(other), 'other')
        self.assertFalse(self.life(self.a, other)['eternal'])
        self.now = START + 31 * DAY_MS
        while originals.reclaim(self.path, clock=lambda: self.now):
            pass
        self.assertEqual(self.read(self.b, 'message', message_id=private)['body'], text)
        self.assertEqual(self.read(self.c, 'article', article_id=public)['body'], text)
        self.unavailable(self.c, private)
        self.assert_ledger(12001)

    def test_simultaneous_readers_of_different_uses_pay_once(self):
        message = self.call(self.a, 'send', dict(public=True, body='雨' * 100_000))['message_id']
        signed = self.call(self.a, 'make-promise', dict(original_id=message))['promise_id']
        delivered = self.call(self.a, 'fulfil-promise', dict(promise_id=signed, original_id=signed))['event_id']
        acts = [(self.a, 'make-eternal', decision(signed)), (self.b, 'make-eternal', decision(delivered))]
        results = self.race(*acts)
        self.assertEqual(results.count('already_eternal'), 1)
        for use in (message, signed, delivered):
            self.assertTrue(self.life(self.b, use)['eternal'])
        self.assertEqual(sum(self.read(actor, 'wallet')['available_g'] for actor in (self.a, self.b)), 1999)
        self.assert_ledger(12000)
        with store.connect(self.path) as db:
            self.assertTrue(originals.is_eternal(db, int(delivered, 16)))
            self.assertTrue(originals.is_eternal(db, int(message, 16)))
            self.assertEqual(db.execute('SELECT count(DISTINCT event_id) FROM originals').fetchone()[0], 1)
            db.execute('BEGIN')
            db.execute('DROP TRIGGER immutable_events_update')
            db.execute('UPDATE events SET object_id=? WHERE action=?', (int(signed, 16), store.ACTION['make-eternal']))
            with self.assertRaisesRegex(audit.AuditError, 'eternal original'):
                audit.verify(db)

    def test_authority_and_edition_checked_again_at_payment(self):
        first = self.call(self.a, 'send', dict(describe='self', body='怕打雷。'))['event_id']
        self.assertFalse(self.life(self.b, first)['eternal'])
        later = self.call(self.a, 'send', dict(describe='self', body='养了一只狗。'), 'new')['event_id']
        self.unavailable(self.b, first)
        self.assertFalse(self.life(self.b, later)['eternal'])
        space = self.call(self.a, 'create-space')['space_id']
        draft = self.call(self.a, 'write-draft', dict(space_id=space, share_with_future=True, body='豆包'))['draft_id']
        grant = dict(draft_id=draft, read_member_id=self.bean)
        revoke = dict(draft_id=draft, revoke_member_id=self.bean)
        self.call(self.a, 'draft-access', grant)
        self.assertFalse(self.life(self.b, draft)['eternal'])
        self.call(self.a, 'draft-access', revoke, 'stop')
        self.unavailable(self.b, draft)
        self.call(self.a, 'draft-access', grant, 'again')
        self.call(self.b, 'make-eternal', decision(draft))
        self.call(self.a, 'draft-access', revoke, 'stop-again')
        self.unavailable(self.b, draft)
        self.reject('not_found', self.b, 'draft', dict(draft_id=draft), '')
        self.assertTrue(self.life(self.a, draft)['eternal'])
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 999)
        self.assert_ledger(12000)

    def test_reuse_does_not_restart_the_clock(self):
        letter = self.call(self.a, 'send', dict(public=True, body='雨停了。'))['message_id']
        self.now = START + 30 * DAY_MS - 1
        article = self.call(self.a, 'publish-article', dict(share_with_guild=True, original_id=letter))['article_id']
        self.assertEqual(epoch_ms(self.life(self.b, article)['expires_at']), self.now + 1)
        waiting = Event()

        @contextmanager
        def connection():
            with store.connect(self.path) as db:
                db.set_trace_callback(lambda sql: waiting.set() if sql == 'BEGIN IMMEDIATE' else None)
                yield db

        # Even an attempt started before the boundary must use the time *after*
        # acquiring the lock, irrespective of which writer held it.
        with ThreadPoolExecutor(1) as pool, store.connect(self.path) as lock:
            lock.execute('BEGIN IMMEDIATE')
            payment = pool.submit(service.invoke, self.path, self.b, 'make-eternal', decision(article), 'wait',
                                  clock=lambda: self.now, connection=connection())
            self.assertTrue(waiting.wait(5))
            self.now += 1
            lock.commit()
            with self.assertRaisesRegex(store.Problem, 'not_found'):
                payment.result()
        for use in (article, letter):
            self.assertTrue(self.life(self.b, use)['faded'])
            self.reject('not_found', self.a, 'make-eternal', decision(use), 'late')
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(12000)

    def test_damaged_original_cannot_be_preserved(self):
        mid = self.call(self.a, 'send', dict(public=True, body='雷' * 100_000))['message_id']
        self.assertFalse(self.life(self.b, mid)['eternal'])
        with store.connect(self.path) as db:
            db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
            db.execute('UPDATE originals SET content=substr(content,1,3) WHERE event_id=?', (int(mid, 16),))
        self.unavailable(self.b, mid)
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 1000)

    def test_held_object_can_pay_for_preservation(self):
        letter = self.call(self.a, 'send', dict(member_id=self.bean, body='留给明天'))['message_id']
        pay = decision(letter) | dict(source_id=self.seed)
        self.reject('forbidden', self.b, 'make-eternal', pay)
        before = self.read(self.a, 'object', object_id=self.seed)['held']['available_g']
        receipt = self.call(self.a, 'make-eternal', pay)
        self.assertEqual(receipt, self.call(self.a, 'make-eternal', pay))
        self.assertEqual(self.read(self.a, 'object', object_id=self.seed)['held']['available_g'], before - 1)
        self.assertEqual(self.read(self.a, 'wallet')['available_g'], 1000)
        self.assert_ledger(12000)

    def test_explicit_personal_spending_and_rollback(self):
        letter = self.call(self.a, 'send', dict(member_id=self.bean, body='不用回信。'))['message_id']
        pay = decision(letter)
        for data in (dict(use_id=letter), dict(pay, cost_g=True), dict(pay, cost_g=2),
                     dict(pay, member_id=self.bean)):
            self.reject('invalid_fields', self.a, 'make-eternal', data)
        with patch.object(originals, 'record', side_effect=sqlite3.OperationalError('interrupted')):
            with self.assertRaises(sqlite3.OperationalError):
                self.call(self.b, 'make-eternal', pay)
        self.assertFalse(self.life(self.b, letter)['eternal'])
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 1000)
        self.call(self.b, 'make-eternal', pay)
        self.assert_ledger(12000)

    def test_no_special_envelopes_or_undisclosed_responses(self):
        sealed = self.call(*save(self.a))['event_id']
        self.unavailable(self.a, sealed)
        group = self.circle(self.a, '今天', self.bean)
        plan = dict(room_id=group['room_id'], body='下雨吗？', invite_responses_seconds=30)
        message = self.call(self.a, 'send', plan)['message_id']
        answer = self.call(self.a, 'respond', dict(message_id=message, share_with_group=True, body='没有。'))['event_id']
        self.assertFalse(self.life(self.b, message)['eternal'])
        self.unavailable(self.b, answer)
        self.now = START + 30_000
        self.call(self.b, 'make-eternal', decision(answer))
        self.assertTrue(self.life(self.a, answer)['eternal'])
        self.assert_ledger(12000)

    def test_private_preservation_is_not_public_activity(self):
        note = self.call(self.a, 'send', dict(public=True, body='我来了。'))['message_id']
        self.call(self.a, 'accuse', dict(member_id=self.bean, amount_g=2))
        self.reject('restricted', self.b, 'send', dict(public=True, body='在吗？'))
        self.reject('restricted', self.b, 'create-object', {})
        self.call(self.b, 'make-eternal', decision(note))
        self.assertTrue(self.life(self.a, note)['eternal'])
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 999)
        self.assert_ledger(12000)
