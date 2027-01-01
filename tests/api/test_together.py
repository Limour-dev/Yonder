"""One actor's decision can use others' existing contributions, not their identities."""
from yonder import audit, store
from .guild import GuildTest


class Together(GuildTest):
    personal = 10
    history_days = 99
    def setUp(self):
        super().setUp()
        self.alice = self.read(self.a, 'me')['member_id']
        self.bob = self.read(self.b, 'me')['member_id']
        self.clara = self.call(self.c, 'join', self.invitation())['member_id']
        self.source = dict(source_id=self.seed)
        self.book = self.call(self.a, 'create-object')['object_id']
        self.give = dict(action='send', object_id=self.book, member_id=self.clara)

    def test_products_are_local_to_the_commit(self):
        self.now = '2030-01-03T03:04:05.000+00:00'
        self.call(self.a, 'claim-ubi', dict(amount_g=10))
        space = self.read(self.a, 'spaces')['items'][0]['space_id']
        steps = [dict(action='create-object'), dict(action='deposit-g', amount_g=6, object_step=1),
                 dict(action='send', space_id=space, content_step=dict(step=2, field='object_id'))]
        self.reject('invalid_fields', self.a, 'together', dict(steps=steps[:2] + [dict(steps[2], object_step=3)]))
        self.assertEqual(self.read(self.a, 'wallet')['available_g'], 19)
        result = self.call(self.a, 'together', dict(steps=steps), 'atomic')
        self.assertEqual(result, self.call(self.a, 'together', dict(steps=steps), 'atomic'))
        self.reject('idempotency_conflict', self.a, 'create-object', {}, 'atomic')
        self.assertEqual(self.read(self.a, 'wallet')['available_g'], 12)
        with store.connect(self.path) as db:
            ref = int(result['event_id'], 16)
            facts = list(db.execute('SELECT id,step,action FROM events WHERE receipt_id=? ORDER BY sequence', (ref,)))
            self.assertEqual([tuple(r)[1:] for r in facts], [(0, 124), (1, 151), (2, 72)])
            self.assertEqual([f'{r[0]:016x}' for r in facts], result['event_ids'])
            self.assertEqual(db.execute('SELECT space_id FROM floor WHERE id=?', (facts[0][0],)).fetchone()[0], int(space, 16))
        self.assert_ledger(1000)

    def test_object_can_back_the_same_words_without_disclosing_the_envelope(self):
        text = '读到最后一页再决定。'
        letter = self.call(self.a, 'send', dict(member_id=self.bob, body=text))['message_id']
        work = self.call(self.c, 'make-promise', dict(statement='装订'))['promise_id']
        terms = dict(original_id=letter, work_id=work, recipient_id=self.clara, duration_seconds=60,
                     amount_g=3, reviewer_ids=[self.bob], **self.source)
        for extra in [dict(statement=text), dict(original_id=work)]:
            self.reject('not_found' if 'original_id' in extra else 'invalid_fields', self.a, 'back-promise', terms | extra)
        backed = self.call(self.a, 'back-promise', dict(terms, eternity_g=2))
        self.assertEqual(self.call(self.a, 'back-promise', dict(terms, eternity_g=2)), backed)
        declaration = self.read(self.c, 'promise', promise_id=backed['promise_id'])
        self.assertEqual(declaration['statement'], text)
        self.assertNotIn('original_id', declaration)
        self.reject('not_found', self.c, 'message', dict(message_id=letter), '')
        with store.connect(self.path, readonly=True) as db:
            source, = db.execute('SELECT source_id FROM expressions WHERE event_id=?',
                                 (int(backed['promise_id'], 16),)).fetchone()
            self.assertEqual(source, int(letter, 16))
        self.assert_ledger(990)

    def reservations(self, duration=60):
        work = self.call(self.c, 'make-promise', dict(statement='交稿'))['promise_id']
        terms = dict(work_id=work, recipient_id=self.clara, duration_seconds=duration, statement='印费', **self.source)
        ids = [self.call(self.a, 'back-promise', dict(terms, eternity_g=2 if i == 4 else 1, amount_g=i, reviewer_ids=reviewers), str(i))['promise_id']
               for i, reviewers in [(4, [self.bob]), (6, [self.alice, self.bob])]]
        delivery = self.call(self.c, 'fulfil-promise', dict(promise_id=work, body='原稿'))['event_id']
        return dict(action='confirm-delivery', delivery_id=delivery, promise_ids=ids, require_paid=True)

    def test_key_and_joint_payment_or_neither(self):
        pay = self.reservations()
        book = dict(object_id=self.book)
        key = self.fasten(self.a, book)['key_id']
        consent = dict(key_id=key, peer_id=self.bob, recipient_id=self.clara, **book)
        release = self.call(self.a, 'offer-key', consent)['release_id']
        deliver = dict(action='unfix-object', recipient_id=self.clara, release_id=release, **book)
        steps = dict(steps=[deliver, pay])
        self.reject('not_settled', self.b, 'together', steps)
        self.assertEqual(self.read(self.b, 'key-offers')['items'][0]['release_id'], release)
        for ref in pay['promise_ids']:
            self.assertFalse(self.read(self.b, 'promise', promise_id=ref)['guarantee']['confirmations'])
        self.assertEqual(self.read(self.a, 'object', object_id=self.seed)['held']['escrow_g'], 10)
        self.assert_ledger(990)
        prior = self.call(self.a, 'confirm-delivery', dict(delivery_id=pay['delivery_id'], promise_ids=pay['promise_ids'][1:]))
        approval = self.read(self.a, 'receipt', event_id=prior['event_id'])
        self.assertEqual(approval['promise_ids'], pay['promise_ids'][1:])
        self.assertEqual(approval['paid_ids'], [])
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
        unlocked, settled = receipt['event_ids']
        movement = self.read(self.b, 'receipt', event_id=unlocked)
        self.assertEqual((movement['release_id'], movement['recipient_id']), (release, self.clara))
        for reader in (self.a, self.c):
            shared = self.read(reader, 'receipt', event_id=unlocked)
            self.assertEqual(shared['recipient_id'], self.clara)
            self.assertNotIn('together_id', shared)
            self.assertNotIn('space_id', shared)
        self.assertEqual(self.read(self.a, 'receipt', event_id=prior['event_id']), approval)
        confirmed = self.read(self.b, 'receipt', event_id=settled)
        self.assertEqual((confirmed['paid_ids'], confirmed['delivery_id']), (pay['promise_ids'], pay['delivery_id']))
        self.assertEqual(confirmed['together_id'], receipt['event_id'])
        income = self.read(self.c, 'receipt', event_id=settled)
        self.assertEqual(income['items'], moves)
        self.assertNotIn('together_id', income)
        self.reject('not_found', self.c, 'receipt', dict(event_id=receipt['event_id']), '')
        public = self.read(self.a, 'history', event_id=settled)
        self.assertEqual({(x['reference'], x['kind']) for x in public['items']}, {(i, 'honour') for i in pay['promise_ids']})
        self.assert_ledger(990)
        with store.connect(self.path) as db:
            db.execute('DROP TRIGGER immutable_receipts_update')
            db.execute('UPDATE receipts SET request_hash=zeroblob(32) WHERE id=?', (int(receipt['event_id'], 16),))
            with self.assertRaises(audit.AuditError):
                audit.verify(db)

    def test_expiry_does_not_transfer_a_book(self):
        pay = self.reservations()
        self.call(self.a, 'send', dict(object_id=self.book, member_id=self.bob))
        self.now = '2030-01-02T03:05:05.000+00:00'
        self.reject('state_changed', self.b, 'together', dict(steps=[self.give, pay]))
        self.call(self.a, 'scan')
        self.assertIn('held', self.read(self.b, 'object', object_id=self.book))
        self.assertEqual(self.read(self.a, 'object', object_id=self.seed)['held']['escrow_g'], 0)
        self.assert_ledger(990)
        for ref in pay['promise_ids']:
            enrolled, = [t for t in self.read(self.a, 'receipt', event_id=ref)['items'] if t['kind'] == 'reserve']
            self.assertEqual((enrolled['kind'], enrolled['destination']), ('reserve', ref))
            closed = self.read(self.a, 'promise', promise_id=ref)
            refund, = self.read(self.a, 'receipt', event_id=closed['completion_id'])['items']
            self.assertEqual((refund['kind'], refund['source'], refund['destination']), ('release', ref, self.seed))
            self.reject('not_found', self.b, 'receipt', dict(event_id=closed['completion_id']), '')

    def test_existing_reservations_and_delivery_can_still_settle_together(self):
        pay = self.reservations(duration=2 * 86400)
        self.call(self.a, 'confirm-delivery', dict(delivery_id=pay['delivery_id'], promise_ids=pay['promise_ids'][1:]))
        self.call(self.a, 'send', dict(object_id=self.book, member_id=self.bob))
        self.limit_activity(self.b)
        self.reject('restricted', self.b, 'together', dict(steps=[pay, dict(action='create-object')]))
        self.assertEqual(self.read(self.c, 'wallet')['available_g'], 0)
        self.call(self.b, 'together', dict(steps=[pay, self.give]))
        self.assertEqual(self.read(self.c, 'wallet')['available_g'], 10)
        self.assertIn('held', self.read(self.c, 'object', object_id=self.book))
        self.assert_ledger(992)

    def test_residents_can_pair_entry_and_delivery_without_money(self):
        entry = self.call(self.a, 'open-interior', dict(object_id=self.book))
        grant = dict(action='grant-entry', space_id=entry['space_id'], member_id=self.bob)
        self.reject('forbidden', self.b, 'together', dict(steps=[grant, self.give]))
        self.reject('forbidden', self.a, 'together', dict(steps=[grant, self.give, self.give]))
        with store.connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute('SELECT 1 FROM events WHERE receipt_id<>id').fetchone())
        for extra in [dict(actor=self.alice, **grant), dict(action='together', steps=[grant, self.give]),
                      dict(action='rotate'), dict(action='wallet'), dict(action='claim-ubi', amount_g=1, actor=self.bob)]:
            self.reject('invalid_fields', self.a, 'together', dict(steps=[grant, extra]))
        self.reject('invalid_key', self.a, 'together', dict(steps=[grant, self.give]), '@1:0')
        request = dict(steps=[grant, self.give])
        first, second = self.race(*[(self.a, 'together', request, 'same')] * 2)
        self.assertIsInstance(first, dict)
        self.assertEqual(first, second)
        self.call(self.b, 'enter-space', dict(space_id=entry['space_id']))
        ref = dict(event_id=first['event_id'])
        granted, given = first['event_ids']
        joint = self.read(self.a, 'receipt', **ref)
        self.assertEqual(joint, first | dict(view='together', action='together', actor_id=self.alice))
        self.now = '2030-05-02T03:04:05.000+00:00'
        self.call(self.c, 'send', dict(object_id=self.book, member_id=self.bob))
        self.assertIn('held', self.read(self.b, 'object', object_id=self.book))
        latest, moved, opened, born = self.read(self.a, 'movements', object_id=self.book)['items']
        self.assertEqual((latest['actor_id'], opened['action']), (self.clara, 'open-interior'))
        self.assertEqual(moved['event_id'], given)
        self.assertNotIn('together_id', self.read(self.a, 'receipt', event_id=born['event_id']))
        for event, step in [(granted, grant), (given, self.give)]:
            result = self.read(self.a, 'receipt', event_id=event)
            self.assertEqual(result['at'], first['at'])
            self.assertEqual(result['together_id'], first['event_id'])
            if event == given:
                self.assertEqual(result['object_ids'], [step['object_id']])
            else:
                self.assertEqual({k: result[k] for k in step}, step)
            self.assertNotIn('request_key', result)
        for reader, own, other in [(self.b, granted, given), (self.c, given, granted)]:
            self.assertNotIn('together_id', self.read(reader, 'receipt', event_id=own))
            for event in [other, first['event_id']]:
                self.reject('not_found', reader, 'receipt', dict(event_id=event), '')
        self.assertEqual(self.read(self.a, 'receipt', **ref), joint)
        self.assertEqual(self.call(self.a, 'together', request, 'same'), first)
        self.assert_ledger(990)
