"""One actor's decision can use others' existing contributions, not their identities."""
from tools import convert_originals
from yonder import audit, store
from .guild import GuildTest
from .test_conversion import old_profiles


class Together(GuildTest):
    def setUp(self):
        super().setUp()
        self.alice = self.read(self.a, 'me')['member_id']
        self.bob = self.read(self.b, 'me')['member_id']
        self.clara = self.call(self.c, 'join', self.invitation())['member_id']
        self.seal = dict(seal_id=self.seed)
        self.book = self.call(self.a, 'create-object', self.seal)['object_id']
        self.give = dict(action='give-object', object_id=self.book, member_id=self.clara)

    def test_seal_can_back_the_same_words_without_disclosing_the_envelope(self):
        text = '读到最后一页再决定。'
        letter = self.call(self.a, 'send', dict(member_id=self.bob, body=text))['message_id']
        work = self.call(self.c, 'make-promise', dict(statement='装订'))['promise_id']
        terms = dict(original_id=letter, work_id=work, recipient_id=self.clara, duration_seconds=60,
                     amount_g=3, reviewer_ids=[self.bob], **self.seal)
        for extra in [dict(statement=text), dict(fields=[]), dict(original_id=work)]:
            self.reject('not_found' if 'original_id' in extra else 'invalid_fields', self.a, 'back-promise', terms | extra)
        backed = self.call(self.a, 'back-promise', terms)
        self.assertEqual(self.call(self.a, 'back-promise', terms), backed)
        declaration = self.read(self.c, 'promise', promise_id=backed['promise_id'])
        self.assertEqual(declaration['statement'], text)
        self.assertNotIn('original_id', declaration)
        self.reject('not_found', self.c, 'message', dict(message_id=letter), '')
        with store.connect(self.path, readonly=True) as db:
            source, = db.execute('SELECT source_id FROM original_uses WHERE event_id=?',
                                 (int(backed['promise_id'], 16),)).fetchone()
            self.assertEqual(source, int(letter, 16))
        self.assert_ledger(1000)

    def reservations(self):
        work = self.call(self.c, 'make-promise', dict(statement='交稿'))['promise_id']
        terms = dict(work_id=work, recipient_id=self.clara, duration_seconds=60, statement='印费', **self.seal)
        ids = [self.call(self.a, 'back-promise', dict(terms, amount_g=i, reviewer_ids=reviewers), str(i))['promise_id']
               for i, reviewers in [(4, [self.bob]), (6, [self.alice, self.bob])]]
        delivery = self.call(self.c, 'fulfil-promise', dict(promise_id=work, body='原稿'))['event_id']
        return dict(action='confirm-delivery', delivery_id=delivery, promise_ids=ids)

    def test_key_and_joint_payment_or_neither(self):
        pay = self.reservations()
        book = dict(object_id=self.book)
        key = self.call(self.a, 'fix-object', dict(place=True, **book, **self.seal))['key_id']
        consent = dict(key_id=key, peer_id=self.bob, recipient_id=self.clara, **book)
        release = self.call(self.a, 'offer-key', consent)['release_id']
        deliver = dict(action='unfix-object', recipient_id=self.clara, release_id=release, **book)
        steps = dict(steps=[deliver, pay])
        self.reject('not_settled', self.b, 'together', steps)
        self.assertEqual(self.read(self.b, 'key-offers')['items'][0]['release_id'], release)
        for ref in pay['promise_ids']:
            self.assertFalse(self.read(self.b, 'promise', promise_id=ref)['guarantee']['confirmations'])
        self.assertEqual(self.read(self.a, 'fund', **self.seal)['items'][0]['escrow_g'], 10)
        self.assert_ledger(1000)

        self.call(self.a, 'confirm-delivery', dict(delivery_id=pay['delivery_id'], promise_ids=pay['promise_ids'][1:]))
        self.reject('forbidden', self.b, 'together', dict(steps=[pay, deliver | dict(recipient_id=self.bob)]))
        self.assertEqual(self.read(self.c, 'wallet')['available_g'], 0)
        receipt = self.call(self.b, 'together', steps)
        self.assertEqual(receipt, self.call(self.b, 'together', steps))
        self.reject('idempotency_conflict', self.b, 'together', dict(steps=[pay, deliver]))
        self.reject('forbidden', self.b, 'together', steps, 'another')
        self.assertIn('held', self.read(self.c, 'object', **book))
        self.assertIn('held', self.read(self.a, 'object', object_id=self.seed))
        self.assertEqual(self.read(self.a, 'receipt', event_id=release)['items'][0]['state'], 'delivered')
        self.assertEqual(self.read(self.c, 'wallet')['available_g'], 10)
        moves = self.read(self.c, 'history', event_id=receipt['event_ids'][1])['items']
        self.assertEqual({r['reference'] for r in moves}, set(pay['promise_ids']))
        self.assert_ledger(1000)
        with store.connect(self.path) as db:
            db.execute('DROP TRIGGER immutable_events_update')
            db.execute('UPDATE events SET request_hash=zeroblob(32) WHERE id=?', (int(receipt['event_id'], 16),))
            with self.assertRaises(audit.AuditError):
                audit.verify(db)

    def test_expiry_does_not_transfer_a_book(self):
        pay = self.reservations()
        self.call(self.a, 'give-object', dict(object_id=self.book, member_id=self.bob))
        self.now = '2030-01-02T03:05:05.000+00:00'
        self.reject('state_changed', self.b, 'together', dict(steps=[self.give, pay]))
        self.call(self.a, 'scan')
        self.assertIn('held', self.read(self.b, 'object', object_id=self.book))
        self.assertEqual(self.read(self.a, 'fund', **self.seal)['items'][0]['escrow_g'], 0)
        self.assert_ledger(1000)

    def test_combination_cannot_bypass_a_restriction_on_one_act(self):
        self.appoint_appeals()
        pay = self.reservations()
        self.call(self.a, 'confirm-delivery', dict(delivery_id=pay['delivery_id'], promise_ids=pay['promise_ids'][1:]))
        self.call(self.a, 'give-object', dict(object_id=self.book, member_id=self.bob))
        report = self.call(self.c, 'report', dict(member_id=self.bob, body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='trade', duration_seconds=60, body='reason'))
        self.reject('restricted', self.b, 'together', dict(steps=[pay, self.give]))
        self.assertEqual(self.read(self.c, 'wallet')['available_g'], 0)
        self.assertIn('held', self.read(self.b, 'object', object_id=self.book))

    def test_residents_can_pair_entry_and_delivery_without_money(self):
        entry = self.call(self.a, 'open-interior', dict(object_id=self.book, **self.seal))
        grant = dict(action='grant-entry', space_id=entry['space_id'], member_id=self.bob)
        self.reject('forbidden', self.b, 'together', dict(steps=[grant, self.give]))
        self.reject('forbidden', self.a, 'together', dict(steps=[grant, self.give, self.give]))
        for extra in [dict(actor=self.alice, **grant), dict(action='together', steps=[grant, self.give]),
                      dict(action='unfix-object', object_id=self.book), dict(action='claim-ubi', amount_g=1)]:
            self.reject('invalid_fields', self.a, 'together', dict(steps=[grant, extra]))
        self.reject('invalid_key', self.a, 'together', dict(steps=[grant, self.give]), '@1:0')
        request = dict(steps=[grant, self.give])
        first, second = self.race(*[(self.a, 'together', request, 'same')] * 2)
        self.assertIsInstance(first, dict)
        self.assertEqual(first, second)
        self.call(self.b, 'enter-space', dict(space_id=entry['space_id']))
        self.assert_ledger(1000)

    def test_conversion_keeps_live_offers_and_their_outcome_index(self):
        book = dict(object_id=self.book)
        key = self.call(self.a, 'fix-object', dict(place=True, **book, **self.seal))['key_id']
        self.call(self.a, 'offer-key', dict(key_id=key, peer_id=self.bob, recipient_id=self.clara, **book))
        offers = self.read(self.b, 'key-offers')
        with store.connect(self.path) as db:
            old_profiles(db)
            db.execute('PRAGMA user_version=132')
        convert_originals.convert(self.path)
        self.assertEqual(self.read(self.b, 'key-offers'), offers)
        self.call(self.a, 'give-object', dict(object_id=key, member_id=self.bob))
        self.assertFalse(self.read(self.b, 'key-offers')['items'])
        self.assert_ledger(1000)
