"""A notice can go quiet without settling anyone's affairs."""
from .guild import GuildTest
from yonder.common import deadline_after
from yonder.inspection import inspect_guild


class Commons(GuildTest):
    funded = True

    def setUp(self):
        super().setUp()
        self.alice = self.read(self.a, 'me')['member_id']
        self.bob = self.read(self.b, 'me')['member_id']
        self.issue = self.call(self.a, 'post-issue', dict(title='索引', body='see draft'))['issue_id']
        self.notice = dict(issue_id=self.issue)

    def test_board_without_a_contract(self):
        self.assertEqual(self.read(self.b, 'lobby')['issues']['items'][0]['issue_id'], self.issue)
        notice = self.read(self.a, 'issues')['items'][0]
        life = self.read(self.b, 'original-life', use_id=self.issue)
        self.assertEqual(life['born_at'], notice['created_at'])
        self.assertFalse(notice['has_promises'])
        self.reject('forbidden', self.b, 'close-issue', self.notice)
        self.call(self.a, 'close-issue', self.notice)
        self.assertFalse(self.read(self.b, 'issues')['items'])
        closed = self.read(self.b, 'issue', **self.notice)
        self.assertEqual((closed['body'], closed['created_at']), ('see draft', notice['created_at']))
        self.assertEqual(self.read(self.b, 'original-life', use_id=self.issue), life)
        self.reject('state_changed', self.a, 'close-issue', self.notice, 'again')
        self.assertFalse(self.read(self.b, 'promises')['items'])
        self.assert_ledger(3000)

    def test_scoped_links_and_replay(self):
        space = self.call(self.a, 'create-space', dict(title='studio'))['space_id']
        secret = self.call(self.a, 'post-issue', dict(title='private', body='draft', space_id=space), 'private')['issue_id']
        self.assertEqual(len(self.read(self.b, 'issues')['items']), 1)
        args = dict(issue_id=secret, space_id=space, statement='review')
        p = self.call(self.a, 'make-promise', args)
        self.assertEqual(self.call(self.a, 'make-promise', args), p)
        self.reject('not_found', self.a, 'attach-promise', self.notice | dict(promise_id=p['promise_id']))
        self.assertFalse(self.read(self.b, 'promises')['items'])
        for link in (dict(issue_id=secret), dict(promise_id=p['promise_id'])):
            self.reject('invalid_fields', self.a, 'send', dict(member_id=self.bob, body='look', references=[link]))
        self.assert_ledger(3000)

    def test_subject_sets_board_without_changing_the_signed_request(self):
        space = self.call(self.a, 'create-space', dict(title='studio'))['space_id']
        issue = self.call(self.a, 'post-issue', dict(space_id=space, title='index', body='draft'), 'private')['issue_id']
        args = dict(issue_id=issue, statement='review')
        signed = self.call(self.a, 'make-promise', args)
        self.assertEqual(self.call(self.a, 'make-promise', args), signed)
        item, = self.read(self.a, 'promises', issue_id=issue)['items']
        self.assertEqual(item['space_id'], space)
        about = dict(subject_promise_id=signed['promise_id'])
        reply = self.call(self.a, 'make-promise', dict(about, statement='check'), 'reply')['promise_id']
        self.call(self.a, 'attach-promise', dict(issue_id=issue, promise_id=reply))
        both, = self.read(self.a, 'promises', issue_id=issue, **about)['items']
        self.assertEqual(both['promise_id'], reply)
        self.reject('not_found', self.a, 'promises', self.notice | about, '')
        self.reject('not_found', self.a, 'make-promise', dict(self.notice, space_id=space, statement='wrong'), 'wrong')
        self.reject('not_found', self.b, 'promises', about, '')
        self.reject('not_found', self.b, 'make-promise', args)
        self.assertFalse(self.read(self.a, 'promises')['items'])
        self.assert_ledger(3000)

    def test_waking_queue_follows_current_membership_even_across_pages(self):
        space = self.call(self.a, 'create-space', dict(title='studio'))['space_id']
        secret = self.call(self.a, 'make-promise', dict(statement='studio', space_id=space))
        self.call(self.b, 'make-promise', dict(statement='not mine'))
        self.call(self.a, 'make-promise', dict(statement='public'), 'hall')
        mine = dict(personal='issued', outstanding=True)
        self.assertEqual(len(self.read(self.a, 'promises', **mine)['items']), 1)
        self.assertEqual(self.read(self.a, 'attention')['outstanding_promises'], 2)
        query = dict(mine, include_spaces=True, page_size=1)
        first = self.read(self.a, 'promises', **query)
        self.assertEqual(first['items'][0]['statement'], 'public')
        later = query | dict(before=first['next_before'])
        item, = self.read(self.a, 'promises', **later)['items']
        self.assertEqual(item['promise_id'], secret['promise_id'])
        self.reject('invalid_fields', self.a, 'promises', query | dict(space_id=space), '')
        self.reject('invalid_fields', self.a, 'promises', dict(include_spaces=True), '')
        self.call(self.a, 'leave-space', dict(space_id=space, version=1))
        self.assertFalse(self.read(self.a, 'promises', **later)['items'])
        self.assertEqual(self.read(self.a, 'attention')['outstanding_promises'], 1)

    def test_withdrawn_work_ends_review_invitation_not_reservation(self):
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
        self.assertIsNone(self.read(self.a, 'promise', promise_id=ref)['outcome'])
        self.assert_assets(self.a, 975, frozen=25, escrow=25, reserved=25)
        self.assert_ledger(3000)

    def test_no_late_binding(self):
        c = self.call(self.a, 'create-clause', dict(title='review', template='Review {work} by {date}'))['clause_id']
        ref = dict(clause_id=c, revision_id=c)
        fields = [dict(name='work', value='index')]
        filled = self.read(self.b, 'fill-clause', **ref, fields=fields)
        self.assertEqual(filled['blanks'], ['date'])
        copy = self.call(self.b, 'create-clause', dict(title='special', source=ref, template=filled['statement']))
        fields.append(dict(name='date', value='Friday'))
        args = dict(clause=ref, fields=fields, statement='Review index by Friday')
        p = self.call(self.b, 'make-promise', args)
        new = self.call(self.a, 'edit-clause', ref | dict(template='different', title='review'))
        self.reject('state_changed', self.b, 'make-promise', args, 'again')
        self.call(self.a, 'delete-clause', dict(clause_id=c, revision_id=new['event_id']))
        self.assertEqual(self.read(self.a, 'clause', clause_id=copy['clause_id'])['template'], 'Review index by {date}')
        self.assertEqual(self.read(self.a, 'promise', promise_id=p['promise_id'])['statement'], args['statement'])
        self.assert_ledger(3000)

    def test_specialize_reservation_without_authorizing_payment(self):
        base = dict(title='Review grant', template='Check {result}', backing=dict(duration_seconds=300))
        parent = self.call(self.b, 'create-clause', base)['clause_id']
        edition = dict(clause_id=parent, revision_id=parent)
        partial = self.read(self.a, 'fill-clause', **edition, fields=[], backing=dict(reviewer_ids=[self.alice]))
        self.assertEqual(partial['backing'], dict(duration_seconds=300, reviewer_ids=[self.alice]))
        copy = dict(title='My grant', template=partial['statement'], backing=partial['backing'], source=edition)
        child = self.call(self.a, 'create-clause', copy)['clause_id']
        ref = dict(clause_id=child, revision_id=child)
        self.call(self.b, 'delete-clause', edition)
        self.assertEqual(self.read(self.b, 'clauses')['items'][0]['backing'], partial['backing'])
        fields = [dict(name='result', value='timings')]
        preview = self.read(self.a, 'fill-clause', **ref, fields=fields, backing=dict(amount_g=25))
        signature = dict(clause=ref, fields=fields, statement=preview['statement'])
        self.reject('invalid_fields', self.a, 'make-promise', signature)
        work = self.call(self.b, 'make-promise', dict(statement='Time both indexes'))['promise_id']
        request = signature | preview['backing'] | dict(work_id=work, recipient_id=self.bob)
        plain = self.call(self.a, 'create-clause', dict(title='Review', template=preview['statement']), 'plain')['clause_id']
        self.reject('invalid_fields', self.a, 'back-promise', request | dict(
            clause=dict(clause_id=plain, revision_id=plain), fields=[]))
        for change in (dict(reviewer_ids=[self.bob]), dict(duration_seconds=1), dict(statement='Something else')):
            self.reject('invalid_fields', self.a, 'back-promise', request | change)
        self.assert_assets(self.a, 1000)
        signed = self.call(self.a, 'back-promise', request)
        self.call(self.a, 'edit-clause', ref | dict(title='Free', template='No payment'))
        self.assertNotIn('backing', self.read(self.a, 'clause', clause_id=child))
        self.assertEqual(self.call(self.a, 'back-promise', request), signed)
        guarantee = self.read(self.b, 'promise', promise_id=signed['promise_id'])['guarantee']
        self.assertEqual({k: guarantee[k] for k in preview['backing']}, preview['backing'])
        self.assert_assets(self.a, 975, frozen=25, escrow=25, reserved=25)
        self.assert_ledger(3000)

    def test_backing_delivered_work_still_requires_unanimous_review(self):
        reviewer = self.call(self.c, 'join', self.invitation())['member_id']
        self.call(self.b, 'set-name', dict(name='same'))
        self.call(self.c, 'set-name', dict(name='same'))
        work = self.call(self.b, 'make-promise', dict(statement='Draw a map'))['promise_id']
        original = dict(promise_id=work, body='the map')
        self.reject('forbidden', self.a, 'fulfil-promise', original)
        delivery = self.call(self.b, 'fulfil-promise', original)['event_id']
        self.reject('state_changed', self.b, 'fulfil-promise', original | dict(body='a revision'), 'revision')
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
        self.assert_ledger(3000)

    def test_shared_delivery_and_explicit_scope(self):
        david = self.call(self.c, 'join', self.invitation())['member_id']
        work = self.call(self.b, 'make-promise', self.notice | dict(statement='Build index'))['promise_id']
        self.assertTrue(self.read(self.a, 'issue', **self.notice)['has_promises'])
        self.call(self.b, 'detach-promise', self.notice | dict(promise_id=work))
        self.assertFalse(self.read(self.a, 'issue', **self.notice)['has_promises'])
        self.assertEqual(self.read(self.a, 'promise', promise_id=work)['subject_issue_id'], self.issue)
        terms = dict(statement='passes tests', amount_g=100, work_id=work, recipient_id=self.bob,
                     reviewer_ids=[david], duration_seconds=60)
        ref = self.call(self.a, 'back-promise', terms)['promise_id']
        other = self.call(self.a, 'back-promise', terms | dict(reviewer_ids=[self.alice, david]), 'two')['promise_id']
        self.assert_assets(self.a, 800, frozen=200, escrow=200, reserved=200)
        self.call(self.a, 'attach-promise', self.notice | dict(promise_id=ref))
        self.call(self.a, 'detach-promise', self.notice | dict(promise_id=ref))
        self.call(self.a, 'close-issue', self.notice)
        self.reject('state_changed', self.a, 'withdraw-promise', dict(promise_id=ref))
        delivery = self.call(self.b, 'fulfil-promise', dict(promise_id=work, body='immutable data'))['event_id']
        batch = dict(promise_ids=[ref, other], delivery_id=delivery)
        self.reject('forbidden', self.b, 'confirm-delivery', batch)
        self.reject('state_changed', self.c, 'confirm-delivery', batch | dict(promise_ids=[ref, work]))
        # The invalid second reservation rolls back even a unanimous first approval.
        self.assertEqual(self.read(self.a, 'promise', promise_id=ref)['guarantee']['confirmations'], [])
        self.assert_assets(self.a, 800, frozen=200, escrow=200, reserved=200)
        self.assert_ledger(3000)
        signed = self.call(self.c, 'confirm-delivery', batch)
        self.assertEqual(signed['paid_ids'], [ref])
        self.assertEqual(self.call(self.c, 'confirm-delivery', batch), signed)
        partial = self.read(self.a, 'promise', promise_id=other)
        self.assertIsNone(partial['completed_at'])
        self.assertEqual(partial['guarantee']['confirmations'],
                         [dict(member_id=david, event_id=signed['event_id'], at=signed['at'])])
        self.assertFalse(self.read(self.c, 'promises', personal='review')['items'])
        invitation, = self.read(self.a, 'promises', personal='review')['items']
        self.assertEqual(invitation['delivery_id'], delivery)
        self.assertEqual(invitation['guarantee'], partial['guarantee'])
        self.assert_ledger(3000)
        self.now = deadline_after(self.now, 60)
        self.reject('state_changed', self.a, 'confirm-delivery', batch | dict(promise_ids=[other]))
        self.assertFalse(self.read(self.a, 'promises', personal='review')['items'])
        self.assertEqual(inspect_guild(self.path, clock=lambda: self.now)['timers']['due_count'], 1)
        self.assertEqual(self.call(self.a, 'scan'), 1)
        self.assert_assets(self.a, 900, remainder=6_000_000)
        self.assertEqual(self.read(self.b, 'history', payments=True)['items'][0]['kind'], 'honour')
        self.assert_ledger(3000)
