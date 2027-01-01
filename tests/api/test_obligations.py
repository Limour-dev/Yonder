"""Rights that survive changes of audience, custody and connection."""
from unittest.mock import patch

from yonder import custody, pledges, store
from yonder.common import DAY_MS, epoch_ms
from .guild import GuildTest


class Obligations(GuildTest):
    funded = True
    reuse_connections = False

    def setUp(self):
        super().setUp()
        self.bob = self.read(self.b, 'me')['member_id']
        self.cara = self.call(self.c, 'join', self.invitation())['member_id']
        self.object = dict(object_id=self.seed)
        self.terms = dict(statement='review', recipient_id=self.bob, amount_g=50,
                          reviewer_ids=[self.alice, self.bob, self.cara], duration_seconds=3600)

    def test_private_instalments_after_leaving(self):
        space = self.call(self.a, 'create-space', {})['space_id']
        here = dict(space_id=space)
        self.call(self.a, 'grant-entry', dict(here, member_id=self.bob))
        self.call(self.b, 'enter-space', here)
        work = self.call(self.b, 'make-promise', dict(here, statement='private work'))['promise_id']
        secret = self.call(self.a, 'make-promise', dict(subject_promise_id=work, statement='unrelated'))['promise_id']
        terms = dict(self.terms, work_id=work, source_id=self.seed)
        self.reject('invalid_fields', self.a, 'back-promise', dict(terms, required=4))
        any_one, two = [self.call(self.a, 'back-promise', dict(terms, required=n), f'back{n}')['promise_id']
                        for n in [1, 2]]
        for actor in self.a, self.b:
            self.call(actor, 'leave-space', self.departure(actor, space))
        for actor in self.b, self.c:
            self.reject('not_found', actor, 'promise', dict(promise_id=secret), '')
            self.reject('not_found', actor, 'promises', here, '')
            self.assertEqual(len(self.read(actor, 'promises', subject_promise_id=work)['items']), 2)
        self.reject('not_found', self.host, 'promise', dict(promise_id=work), '')
        self.reject('not_found', self.c, 'back-promise', dict(self.terms, work_id=work))
        self.assertEqual(self.read(self.c, 'promise', promise_id=work)['statement'], 'private work')
        self.assertEqual(len(self.read(self.b, 'promises', personal='beneficiary')['items']), 2)
        self.assertEqual(self.read(self.b, 'promises', personal='issued')['items'][0]['promise_id'], work)
        versions = [self.call(self.b, 'fulfil-promise', dict(promise_id=work, partial=True, body=text), text)['event_id']
                    for text in ['draft', 'revision']]
        self.assertEqual(self.read(self.b, 'attention')['outstanding_promises'], 1)
        self.assertEqual([v['delivery_id'] for v in self.read(self.c, 'promise-deliveries', promise_id=work)['items']],
                         versions[::-1])
        self.assertEqual(self.read(self.c, 'promise', promise_id=work, delivery_id=versions[0])['delivery'], 'draft')
        self.assertEqual(self.read(self.c, 'promises', personal='review')['items'][0]['delivery_id'], versions[1])
        first = dict(delivery_id=versions[0], promise_ids=[any_one, two])
        self.assertEqual(self.call(self.a, 'confirm-delivery', first)['paid_ids'], [any_one])
        later = dict(delivery_id=versions[1], promise_ids=[two])
        self.assertFalse(self.call(self.c, 'confirm-delivery', later)['paid_ids'])
        self.call(self.b, 'withdraw-promise', dict(promise_id=work))
        self.assert_assets(self.b, 1050)
        outcomes = self.race((self.a, 'confirm-delivery', later, 'revision'),
                             (self.c, 'confirm-delivery', dict(first, promise_ids=[two]), 'draft'))
        self.assertIn('state_changed', outcomes)
        self.assertEqual([x['paid_ids'] for x in outcomes if isinstance(x, dict)], [[two]])
        self.assert_assets(self.b, 1100)
        self.assertEqual(self.read(self.c, 'promise', promise_id=two)['guarantee']['required'], 2)
        self.assert_ledger(12000)

    def test_withdrawal_rolls_back_or_restores_original_accounts(self):
        work = self.call(self.b, 'make-promise', dict(statement='later'))['promise_id']
        terms = dict(self.terms, work_id=work)
        old = self.read(self.a, 'object', **self.object)['held']['available_g']
        self.call(self.a, 'back-promise', terms)
        self.call(self.a, 'back-promise', dict(terms, source_id=self.seed), 'object')
        self.call(self.a, 'give-object', dict(self.object, member_id=self.cara))
        request = (self.b, 'withdraw-promise', dict(promise_id=work))
        real = pledges.settle

        def fail(*args):
            real(*args)
            raise OSError('synthetic failure before commit')

        with patch.object(pledges, 'settle', fail), self.assertRaises(OSError):
            self.call(*request)
        self.assert_ledger(12000)
        self.assertEqual(self.read(self.c, 'object', **self.object)['held']['escrow_g'], 50)
        result, replay = self.race(request, request)
        self.assertEqual(result, replay)
        self.assertEqual(self.read(self.c, 'object', **self.object)['held']['available_g'], old)
        self.assert_assets(self.a, 1000)
        self.assert_assets(self.c, 0)
        self.assert_ledger(12000)

    def test_enclosures_after_fading_and_conflicting_decisions(self):
        other = self.call(self.a, 'create-object')['object_id']
        old = self.read(self.a, 'object', **self.object)['held']['available_g']
        mail = self.call(self.a, 'send', dict(member_id=self.bob, body='note', object_ids=[self.seed, other]))
        self.now = epoch_ms(self.now) + 31 * DAY_MS
        self.call(self.a, 'scan')
        parcel = dict(message_id=mail['message_id'], **self.object)
        self.reject('forbidden', self.a, 'refuse-object', parcel)
        self.reject('forbidden', self.c, 'refuse-object', parcel)
        reply = self.call(self.b, 'refuse-object', parcel)
        self.assertEqual(reply, self.call(self.b, 'refuse-object', parcel))
        self.reject('forbidden', self.b, 'take-object', parcel)
        self.reject('forbidden', self.b, 'refuse-object', parcel, 'again')
        self.assertEqual(self.read(self.a, 'object', **self.object)['held']['available_g'], old)
        rest = dict(parcel, object_id=other)
        results = self.race((self.b, 'refuse-object', rest, 'refuse'), (self.b, 'take-object', rest, 'accept'))
        self.assertEqual(results.count('forbidden'), 1)
        letter = self.read(self.b, 'message', message_id=mail['message_id'])
        self.assertTrue(letter['attachments'][0]['refused'])
        self.assertEqual(letter['body'], {'faded': True})
        self.assert_ledger(12000)

    def test_refusal_never_creates_a_containment_cycle(self):
        space = self.call(self.a, 'open-interior', self.object)['space_id']
        mail = self.call(self.a, 'send', dict(member_id=self.bob, body='ship', object_ids=[self.seed]))
        item = dict(self.object, message_id=mail['message_id'])
        ship, letter, bob, alice = (int(key, 16) for key in (self.seed, item['message_id'], self.bob, self.alice))
        with store.connect(self.path, readonly=True) as db:
            db.execute('BEGIN')
            direct, receipt = custody.refusal(db, ship, letter, bob)
            self.assertEqual(direct.produce, custody.At(holder=alice))
            self.assertEqual(receipt, dict(recipient_id=alice))
            old_claim = custody.parcel(db, ship, letter).collect(bob)
        # The first prediction has no authority. A stay changes the answer.
        self.call(self.a, 'enter-space', dict(space_id=space, reside=True))
        with store.connect(self.path, readonly=True) as db:
            db.execute('BEGIN')
            pending, receipt = custody.refusal(db, ship, letter, bob)
            self.assertEqual(pending.produce, custody.At(letter=letter))
            self.assertEqual(receipt, dict(recipient_id=alice, pending_return=True))
        refused = self.call(self.b, 'refuse-object', item)
        self.assertEqual(refused['recipient_id'], self.alice)
        self.assertTrue(refused['pending_return'])
        self.reject('forbidden', self.b, 'take-object', item)
        self.reject('forbidden', self.b, 'refuse-object', item, 'again')
        self.reject('containment_cycle', self.a, 'take-object', item)
        with store.connect(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            # Even though the letter did not change, its first claim was spent.
            with self.assertRaisesRegex(store.Problem, 'forbidden'):
                old_claim.apply(db, int(refused['event_id'], 16))
        self.assert_ledger(12000)
        self.call(self.a, 'leave-space', self.departure(self.a, space))
        self.call(self.a, 'take-object', item)
        self.assertEqual(refused, self.call(self.b, 'refuse-object', item))
        past = self.read(self.b, 'receipt', event_id=refused['event_id'])
        self.assertTrue(past['pending_return'])
        self.assertNotIn('space_id', past)
        self.assert_ledger(12000)

    def test_joint_parcel_and_birth_cost_are_atomic(self):
        create = dict(action='create-object')
        fund = dict(action='deposit-g', amount_g=9, object_step=1, source_id=self.seed)
        send = dict(action='send', member_id=self.bob, body='gift', object_ids=[dict(step=1, field='object_id')])
        plan = dict(steps=[create, fund, send])
        self.reject('forbidden', self.a, 'together', dict(steps=[create, send, fund]))
        self.assert_assets(self.a, 1000)
        result = self.call(self.a, 'together', plan)
        self.assertEqual(result, self.call(self.a, 'together', plan))
        obj, _, mid = result['event_ids']
        self.assertEqual(self.read(self.a, 'receipt', event_id=mid)['object_ids'], [obj])
        self.assert_assets(self.a, 999)
        item = dict(object_id=obj, message_id=mid)
        self.call(self.b, 'refuse-object', item)
        self.assertEqual(self.read(self.a, 'object', object_id=obj)['held']['available_g'], 9)
        self.assert_ledger(12000)

    def test_no_substitution_and_composable_claims(self):
        self.call(self.a, 'deposit-g', dict(self.object, amount_g=1000))
        self.call(self.b, 'accuse', dict(member_id=self.cara, amount_g=2))
        sign = dict(action='make-promise', statement='signed')
        for op in 'accuse', 'support':
            data = dict(member_id=self.cara, amount_g=2)
            self.reject('insufficient_funds', self.a, op, data)
            self.reject('invalid_fields', self.a, op, dict(data, source_id=self.seed))
            self.reject('insufficient_funds', self.a, 'together', dict(steps=[sign, dict(data, action=op)]))
        self.assertFalse(self.read(self.a, 'promises', personal='issued')['items'])
        plan = dict(steps=[sign, dict(action='fulfil-promise', promise_step=1, body='delivered')])
        work, delivery = self.call(self.b, 'together', plan)['event_ids']
        reserve = dict(self.terms, action='back-promise', work_id=work, source_id=self.seed, required=2)
        group = dict(steps=[reserve, dict(action='give-object', member_id=self.bob, **self.object)])
        ref = self.call(self.a, 'together', group)['event_ids'][0]
        payment = dict(action='confirm-delivery', promise_ids=[ref], delivery_id=delivery)
        self.call(self.a, 'together', dict(steps=[sign, payment]), 'approve')
        self.assert_assets(self.a, 0)
        self.call(self.b, 'confirm-delivery', dict(promise_ids=[ref], delivery_id=delivery))
        self.assert_assets(self.b, 1048)
        self.assert_ledger(12000)
