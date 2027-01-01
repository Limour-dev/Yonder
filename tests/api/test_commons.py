"""Personal declarations and independent financial guarantees."""
from .guild import GuildTest
from yonder.common import deadline_after
from yonder.inspection import inspect_guild


class Commons(GuildTest):
    funded = True

    def setUp(self):
        super().setUp()
        self.alice = self.read(self.a, 'me')['member_id']
        self.bob = self.read(self.b, 'me')['member_id']

    def test_subject_sets_audience_without_changing_the_signed_request(self):
        space = self.call(self.a, 'create-space', dict(title='studio'))['space_id']
        args = dict(space_id=space, statement='review')
        signed = self.call(self.a, 'make-promise', args)
        self.assertEqual(self.call(self.a, 'make-promise', args), signed)
        item, = self.read(self.a, 'promises', space_id=space)['items']
        self.assertEqual(item['space_id'], space)
        about = dict(subject_promise_id=signed['promise_id'])
        reply = self.call(self.a, 'make-promise', dict(about, statement='check'), 'reply')['promise_id']
        response, = self.read(self.a, 'promises', **about)['items']
        self.assertEqual((response['promise_id'], response['space_id']), (reply, space))
        wrong = dict(about, space_id=self.call(self.a, 'create-space', {}, 'other')['space_id'])
        self.reject('not_found', self.a, 'promises', wrong, '')
        self.reject('not_found', self.a, 'make-promise', dict(wrong, statement='wrong'), 'wrong')
        self.reject('not_found', self.b, 'promises', about, '')
        self.reject('not_found', self.b, 'make-promise', args)
        self.assertFalse(self.read(self.a, 'promises')['items'])
        self.assert_ledger(12000)

    def test_waking_queue_survives_departure_even_across_pages(self):
        space = self.call(self.a, 'create-space', dict(title='studio'))['space_id']
        secret = self.call(self.a, 'make-promise', dict(statement='studio', space_id=space))
        self.call(self.b, 'make-promise', dict(statement='not mine'))
        self.call(self.a, 'make-promise', dict(statement='public'), 'hall')
        mine = dict(personal='issued', outstanding=True)
        self.assertEqual(len(self.read(self.a, 'promises', **mine)['items']), 2)
        self.assertEqual(self.read(self.a, 'attention')['outstanding_promises'], 2)
        query = dict(mine, page_size=1)
        first = self.read(self.a, 'promises', **query)
        self.assertEqual(first['items'][0]['statement'], 'public')
        later = query | dict(before=first['next_before'])
        item, = self.read(self.a, 'promises', **later)['items']
        self.assertEqual(item['promise_id'], secret['promise_id'])
        self.assertEqual(self.read(self.a, 'promises', **mine, space_id=space)['items'], [item])
        self.call(self.a, 'leave-space', dict(space_id=space, membership_id=space))
        self.assertEqual(self.read(self.a, 'promises', **later)['items'], [item])
        self.assertEqual(self.read(self.a, 'attention')['outstanding_promises'], 2)
        self.call(self.a, 'withdraw-promise', dict(promise_id=secret['promise_id']))
        self.assertEqual(self.read(self.a, 'attention')['outstanding_promises'], 1)

    def test_withdrawn_work_returns_unused_reservation(self):
        work = self.call(self.b, 'make-promise', dict(statement='map'))['promise_id']
        terms = dict(statement='check', amount_g=25, work_id=work, recipient_id=self.bob,
                     reviewer_ids=[self.alice], duration_seconds=60)
        ref = self.call(self.a, 'back-promise', terms)['promise_id']
        invitation, = self.read(self.a, 'promises', personal='review')['items']
        self.assertEqual(invitation['promise_id'], ref)
        self.assertNotIn('delivery_id', invitation)
        withdrawal = self.call(self.b, 'withdraw-promise', dict(promise_id=work))
        self.reject('state_changed', self.a, 'confirm-delivery',
                    dict(promise_ids=[ref], delivery_id=withdrawal['event_id']))
        self.reject('state_changed', self.a, 'back-promise', terms, 'after-withdrawal')
        self.assertFalse(self.read(self.a, 'promises', personal='review')['items'])
        self.assertEqual(self.read(self.a, 'promise', promise_id=ref)['outcome'], 'refunded')
        self.assert_assets(self.a, 1000)
        self.assert_ledger(12000)

    def test_backing_delivered_work_still_requires_unanimous_review(self):
        reviewer = self.call(self.c, 'join', self.invitation())['member_id']
        self.call(self.b, 'set-name', dict(name='same'))
        self.call(self.c, 'set-name', dict(name='same'))
        work = self.call(self.b, 'make-promise', dict(statement='Draw a map'))['promise_id']
        original = dict(promise_id=work, body='the map')
        self.reject('forbidden', self.a, 'fulfil-promise', original)
        delivery = self.call(self.b, 'fulfil-promise', original)['event_id']
        revision = self.call(self.b, 'fulfil-promise', original | dict(body='a revision'), 'revision')
        self.assertEqual(self.read(self.a, 'receipt', event_id=delivery)['delivery'], 'the map')
        self.assertEqual(self.read(self.a, 'promise', promise_id=work)['delivery_id'], revision['event_id'])
        self.reject('state_changed', self.b, 'withdraw-promise', dict(promise_id=work))

        terms = dict(statement='Check the map', amount_g=25, work_id=work, recipient_id=self.bob,
                     reviewer_ids=[self.alice, reviewer], duration_seconds=60)
        self.reject('invalid_fields', self.a, 'back-promise', terms | dict(recipient_id=reviewer))
        self.reject('invalid_fields', self.b, 'back-promise', terms)
        ref = self.call(self.a, 'back-promise', terms)['promise_id']
        self.reject('state_changed', self.a, 'fulfil-promise', dict(promise_id=ref, body='approved'))
        approval = dict(promise_ids=[ref], delivery_id=delivery)
        self.reject('state_changed', self.a, 'confirm-delivery', approval | dict(delivery_id=work))
        first = self.call(self.a, 'confirm-delivery', approval)
        self.assertEqual(first['paid_ids'], [])
        self.reject('forbidden', self.a, 'confirm-delivery', approval, 'again')
        self.assert_assets(self.a, 975, frozen=25, escrow=25, reserved=25)
        self.assert_assets(self.b, 1000)

        # A new name does not move the approved beneficiary or the right to review.
        self.call(self.b, 'set-name', dict(name='画师'), 'rename')
        self.reject('forbidden', self.b, 'confirm-delivery', approval)
        last = self.call(self.c, 'confirm-delivery', approval)
        self.assertEqual(last['paid_ids'], [ref])
        self.assertEqual(self.call(self.a, 'confirm-delivery', approval), first)
        paid, = self.read(self.b, 'promises', personal='beneficiary')['items']
        self.assertEqual((paid['outcome'], paid['completion_id']), ('paid', last['event_id']))
        self.assertNotIn('delivery_id', paid)
        self.assertEqual([r['event_id'] for r in paid['guarantee']['confirmations']],
                         [first['event_id'], last['event_id']])
        self.assert_assets(self.a, 975)
        self.assert_assets(self.b, 1025)
        self.assert_ledger(12000)

    def test_shared_delivery_and_explicit_scope(self):
        david = self.call(self.c, 'join', self.invitation())['member_id']
        work = self.call(self.b, 'make-promise', dict(statement='Build index'))['promise_id']
        terms = dict(statement='passes tests', amount_g=100, work_id=work, recipient_id=self.bob,
                     reviewer_ids=[david], duration_seconds=60)
        ref = self.call(self.a, 'back-promise', terms)['promise_id']
        other = self.call(self.a, 'back-promise', terms | dict(reviewer_ids=[self.alice, david]), 'two')['promise_id']
        self.assert_assets(self.a, 800, frozen=200, escrow=200, reserved=200)
        self.reject('state_changed', self.a, 'withdraw-promise', dict(promise_id=ref))
        delivery = self.call(self.b, 'fulfil-promise', dict(promise_id=work, body='immutable data'))['event_id']
        batch = dict(promise_ids=[ref, other], delivery_id=delivery)
        self.reject('forbidden', self.b, 'confirm-delivery', batch)
        self.reject('state_changed', self.c, 'confirm-delivery', batch | dict(promise_ids=[ref, work]))
        # The invalid second reservation rolls back even a unanimous first approval.
        self.assertEqual(self.read(self.a, 'promise', promise_id=ref)['guarantee']['confirmations'], [])
        self.assert_assets(self.a, 800, frozen=200, escrow=200, reserved=200)
        self.assert_ledger(12000)
        signed = self.call(self.c, 'confirm-delivery', batch)
        self.assertEqual(signed['paid_ids'], [ref])
        self.assertEqual(self.call(self.c, 'confirm-delivery', batch), signed)
        partial = self.read(self.a, 'promise', promise_id=other)
        self.assertIsNone(partial['completed_at'])
        self.assertEqual(partial['guarantee']['confirmations'],
                         [dict(delivery_id=delivery, member_id=david, event_id=signed['event_id'], at=signed['at'])])
        self.assertFalse(self.read(self.c, 'promises', personal='review')['items'])
        invitation, = self.read(self.a, 'promises', personal='review')['items']
        self.assertEqual(invitation['delivery_id'], delivery)
        self.assertEqual(invitation['guarantee'], partial['guarantee'])
        self.assert_ledger(12000)
        self.now = deadline_after(self.now, 60)
        self.reject('state_changed', self.a, 'confirm-delivery', batch | dict(promise_ids=[other]))
        self.assertFalse(self.read(self.a, 'promises', personal='review')['items'])
        self.assertEqual(inspect_guild(self.path, clock=lambda: self.now)['timers']['due_count'], 1)
        self.assertEqual(self.call(self.a, 'scan'), 1)
        self.assert_assets(self.a, 900, remainder=6_000_000)
        self.assertEqual(self.read(self.b, 'history', payments=True)['items'][0]['kind'], 'honour')
        self.assert_ledger(12000)
