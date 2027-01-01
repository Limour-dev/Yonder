"""Rights that survive changes of audience, custody and connection."""

from yonder import custody, store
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
        any_one, two = [self.call(self.a, 'back-promise', dict(terms, required=n, eternity_g=3-n), f'back{n}')['promise_id']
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
        self.assert_assets(self.b, 1050)
        outcomes = self.race((self.a, 'confirm-delivery', later, 'revision'),
                             (self.c, 'confirm-delivery', dict(first, promise_ids=[two]), 'draft'))
        self.assertIn('state_changed', outcomes)
        self.assertEqual([x['paid_ids'] for x in outcomes if isinstance(x, dict)], [[two]])
        self.assert_assets(self.b, 1100)
        self.assertEqual(self.read(self.c, 'promise', promise_id=two)['guarantee']['required'], 2)
        self.assert_ledger(12000)


    def test_enclosures_after_fading_and_conflicting_decisions(self):
        other = self.call(self.a, 'create-object')['object_id']
        old = self.read(self.a, 'object', **self.object)['held']['available_g']
        mail = self.call(self.a, 'send', self.cargo(self.seed, other, member_id=self.bob, body='note'))
        self.now = epoch_ms(self.now) + 31 * DAY_MS
        self.call(self.a, 'scan')
        parcel = dict(message_id=mail['message_id'], **self.object)
        self.reject('forbidden', self.a, 'refuse-object', parcel)
        self.reject('forbidden', self.c, 'refuse-object', parcel)
        self.reject('forbidden', self.b, 'together', dict(steps=[
            dict(parcel, action='refuse-object'), dict(parcel, action='take-object')]))
        reply = self.call(self.b, 'refuse-object', parcel)
        self.assertEqual(reply, self.call(self.b, 'refuse-object', parcel))
        self.reject('forbidden', self.b, 'take-object', parcel)
        self.reject('forbidden', self.b, 'refuse-object', parcel, 'again')
        self.assertTrue(reply['pending_return'])
        self.assertNotIn('held', self.read(self.a, 'object', **self.object))
        self.call(self.a, 'take-object', parcel, 'returned')
        self.reject('forbidden', self.a, 'take-object', parcel, 'duplicate')
        self.assertEqual(self.read(self.a, 'object', **self.object)['held']['available_g'], old)
        returned = self.read(self.a, 'messages', space_id=self.alice)['items']
        self.assertNotIn(mail['message_id'], [m['message_id'] for m in returned])
        rest = dict(parcel, object_id=other)
        results = self.race((self.b, 'refuse-object', rest, 'refuse'), (self.b, 'take-object', rest, 'accept'))
        self.assertEqual(results.count('forbidden'), 1)
        letter = self.read(self.b, 'message', message_id=mail['message_id'])
        # A refused attachment is still in M; only a collected one becomes a mark.
        self.assertEqual(letter['body'].count('\0{z:'), 1 + ('held' in self.read(self.b, 'object', object_id=other)))
        self.assert_ledger(12000)


    def test_joint_parcel_and_birth_cost_are_atomic(self):
        create = dict(action='create-object')
        fund = dict(action='deposit-g', amount_g=9, object_step=1, source_id=self.seed)
        send = dict(action='send', member_id=self.bob, content_step=1)
        plan = dict(steps=[create, fund, send])
        self.reject('forbidden', self.a, 'together', dict(steps=[create, send, fund]))
        self.assert_assets(self.a, 1000)
        result = self.call(self.a, 'together', plan)
        self.assertEqual(result, self.call(self.a, 'together', plan))
        obj, _, mid = result['event_ids']
        self.assertEqual(self.read(self.a, 'receipt', event_id=mid)['object_ids'], [obj])
        self.assert_assets(self.a, 999)
        self.assertEqual(self.read(self.b, 'object', object_id=obj)['held']['available_g'], 9)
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
        reserve = dict(self.terms, action='back-promise', work_id=work, source_id=self.seed, required=2, eternity_g=2)
        group = dict(steps=[reserve, dict(action='send', member_id=self.bob, **self.object)])
        ref = self.call(self.a, 'together', group)['event_ids'][0]
        payment = dict(action='confirm-delivery', promise_ids=[ref], delivery_id=delivery)
        self.call(self.a, 'together', dict(steps=[sign, payment]), 'approve')
        self.assert_assets(self.a, 0)
        self.call(self.b, 'confirm-delivery', dict(promise_ids=[ref], delivery_id=delivery))
        self.assert_assets(self.b, 1048)
        self.assert_ledger(12000)
