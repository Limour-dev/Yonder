"""Space membership, discussion and voting boundaries."""

from base64 import b64encode
from hashlib import sha256

from tests.guild import GuildTest


class SpaceTest(GuildTest):
    def setUp(self):
        super().setUp()
        self.aid = self.call(self.a, 'me')['member_id']
        self.bid = self.call(self.b, 'me')['member_id']
        self.cid = self.call(self.c, 'join', self.invitation())['member_id']
        self.room = self.call(self.b, 'group', dict(title='private group', member_ids=[self.cid]))['room_id']
        self.plan = dict(room_id=self.room, title='handbook')
        self.ref = dict(space_id=self.call(self.b, 'create-space', self.plan)['space_id'])

    def offer(self, peer, kind='invite', version=1, key='offer'):
        data = self.ref | dict(version=version, member_id=peer, kind=kind)
        return dict(offer_id=self.call(self.b, 'offer-space', data, key)['offer_id'])


class BackupInvitations(SpaceTest):
    def setUp(self):
        super().setUp()
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        self.plan = self.ref | dict(version=2, kind='backup', member_id=self.cid, invitee_id=self.aid, duration_seconds=60)

    def grant(self, key='backup'):
        offer = self.call(self.b, 'offer-space', self.plan, key)
        return dict(offer_id=offer['offer_id'])

    def send(self, key='backup'):
        grant = self.grant(key)
        self.call(self.c, 'decide-space', grant | dict(response='accept'), key)
        sent = self.call(self.c, 'use-backup', grant | dict(version=2), key)
        return grant, dict(offer_id=sent['offer_id'])

    def test_wait_rechecks_membership_even_after_a_public_hit(self):
        baseline = self.read(self.c, 'wait', timeout_seconds=0, baseline=[self.ref])
        position, = baseline['positions']
        self.assertEqual(position, dict(joined_version=2, message_id=None))
        data = dict(timeout_seconds=0, public_after='start', sources=[self.ref | dict(after='start', joined_version=2)])
        self.call(self.a, 'chat', dict(body='public'))
        self.assertEqual(self.read(self.c, 'wait', **data)['events'][0]['kind'], 'public')
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        self.reject('not_found', self.c, 'wait', data)
        offer = self.offer(self.cid, version=3, key='again')
        self.call(self.c, 'decide-space', offer | dict(response='accept'), 'again')
        self.reject('cursor_lost', self.c, 'wait', data)

    def test_consent_exact_target_once_and_no_extra_access(self):
        self.call(self.b, 'send-space', self.ref | dict(version=2, body='old'))
        for fields in (dict(member_id=self.bid), dict(member_id=self.aid), dict(invitee_id=self.cid),
                       dict(invitee_id='7'*16)):
            self.reject('invalid_members', self.b, 'offer-space', self.plan | fields)
        for seconds in (0, 86401):
            self.reject('invalid_integer', self.b, 'offer-space', self.plan | dict(duration_seconds=seconds))
        self.reject('forbidden', self.c, 'offer-space', self.plan | dict(member_id=self.bid))
        grant = self.grant()
        self.assertEqual(self.call(self.c, 'me')['pending_space_count'], 1)
        self.assertEqual(self.call(self.a, 'me')['pending_space_count'], 0)
        self.reject('not_found', self.a, 'decide-space', grant | dict(response='accept'))
        use = grant | dict(version=2)
        self.reject('not_found', self.c, 'use-backup', use)
        self.reject('space_changed', self.b, 'offer-space', self.plan, 'second')
        direct = self.ref | dict(version=2, kind='invite', member_id=self.aid)
        self.reject('space_changed', self.b, 'offer-space', direct)
        self.call(self.c, 'decide-space', grant | dict(response='accept'), 'yes')
        self.assertEqual(self.call(self.c, 'me')['pending_space_count'], 0)
        self.reject('not_found', self.c, 'space-offers', dict(before=grant['offer_id']))
        self.reject('space_changed', self.c, 'decide-space', grant | dict(response='decline'), 'late')
        self.reject('not_found', self.b, 'use-backup', use)
        self.reject('invalid_fields', self.c, 'use-backup', use | dict(member_id=self.bid))
        self.reject('space_changed', self.c, 'use-backup', use | dict(version=1))
        self.reject('forbidden', self.c, 'offer-space', direct)
        args = self.c, 'use-backup', use
        sent, replay = self.race(args, args)
        self.assertEqual(sent, replay)
        self.reject('space_changed', *args, 'again')
        self.assertEqual(self.call(self.b, 'space', self.ref)['backup']['sent_offer_id'], sent['offer_id'])
        incoming, = self.call(self.a, 'space-offers', dict(before=0))['items']
        self.assertEqual(incoming['expires_at'], sent['expires_at'])
        self.assertNotIn(self.cid, str(incoming))
        self.assertNotIn(grant['offer_id'], str(incoming))
        self.reject('not_found', self.a, 'space', self.ref)
        self.call(self.a, 'decide-space', dict(offer_id=sent['offer_id'], response='accept'))
        self.assertFalse(self.call(self.a, 'space-messages', self.ref | dict(before=0))['items'])
        detail = self.call(self.a, 'space', self.ref)
        self.assertNotIn('room_id', detail)
        self.assertEqual((detail['version'], detail['maintainer_id']), (3, self.bid))
        self.assertNotIn('backup', self.call(self.b, 'space', self.ref))
        self.assertEqual(sent, self.call(*args))
        self.reject('not_found', self.b, 'decide-space', grant | dict(response='withdraw'))
        self.assert_ledger(3000)

    def test_expiry_before_acceptance_and_at_join_deadline(self):
        from yonder.common import deadline_after
        grant = self.grant()
        self.now = deadline_after(self.now, 60)
        self.assertEqual(self.call(self.c, 'lobby')['pending_space_count'], 0)
        self.reject('not_found', self.c, 'decide-space', grant | dict(response='accept'), 'late')
        grant, invite = self.send('new')
        self.now = deadline_after(self.now, 59)
        self.assertEqual(self.call(self.a, 'me')['pending_space_count'], 1)
        self.now = deadline_after(self.now, 1)
        self.assertFalse(self.call(self.a, 'space-offers', dict(before=0))['items'])
        self.assertEqual(self.call(self.a, 'me')['pending_space_count'], 0)
        self.reject('not_found', self.a, 'space-offers', dict(before=invite['offer_id']))
        self.reject('not_found', self.a, 'decide-space', invite | dict(response='accept'))
        self.assertNotIn('backup', self.call(self.c, 'space', self.ref))
        self.offer(self.aid, version=2, key='direct')
        self.reject('not_found', self.c, 'use-backup', grant | dict(version=2))
        self.assert_ledger(3000)

    def test_withdrawal_return_refusal_departure_and_reentry(self):
        for actor, response in [(self.b, 'withdraw'), (self.c, 'return'), (self.a, 'decline')]:
            grant, invite = self.send(response)
            target = invite if actor == self.a else grant
            self.call(actor, 'decide-space', target | dict(response=response), response + '-stop')
            self.assertEqual(self.call(self.a, 'me')['pending_space_count'], 0)
            self.reject('not_found', self.a, 'decide-space', invite | dict(response='accept'))
            self.reject('not_found', self.c, 'use-backup', grant | dict(version=2))
        grant, invite = self.send()
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        self.call(self.c, 'decide-space', self.offer(self.cid, version=3, key='back') | dict(response='accept'), 'back')
        self.reject('not_found', self.a, 'decide-space', invite | dict(response='accept'))
        self.assertNotIn('backup', self.call(self.c, 'space', self.ref))
        self.reject('not_found', self.c, 'use-backup', grant | dict(version=4))
        self.assert_ledger(3000)

    def test_reservation_visibility_and_restricted_backup_can_disengage(self):
        from unittest.mock import patch
        from tests.guild import key_hash
        d = key_hash()
        did = self.call(d, 'join', self.invitation())['member_id']
        grant = self.grant()
        with patch('yonder.spaces.MAX_SEATS', 3):
            self.reject('space_full', self.b, 'offer-space', self.ref | dict(version=2, kind='invite', member_id=did))
        self.call(d, 'decide-space', self.offer(did, version=2, key='other') | dict(response='accept'))
        self.assertNotIn('backup', self.call(d, 'space', self.ref))
        self.reject('not_found', d, 'decide-space', grant | dict(response='accept'), 'peek')
        self.call(self.c, 'decide-space', grant | dict(response='accept'), 'yes')
        self.reject('space_changed', self.c, 'use-backup', grant | dict(version=2))
        self.reject('not_found', d, 'use-backup', grant | dict(version=3))
        self.appoint_appeals()
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='test'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=60, body='test'))
        self.reject('restricted', self.c, 'use-backup', grant | dict(version=3))
        self.call(self.c, 'decide-space', grant | dict(response='return'), 'stop')
        self.assertNotIn('backup', self.call(self.b, 'space', self.ref))
        self.assert_ledger(5000)

    def test_handover_cancels_in_flight_invitation(self):
        grant, invite = self.send()
        nomination = self.offer(self.cid, 'maintain', 2, 'successor')
        self.call(self.c, 'decide-space', nomination | dict(response='accept'), 'take')
        self.assertNotIn('backup', self.call(self.c, 'space', self.ref))
        self.reject('not_found', self.a, 'decide-space', invite | dict(response='accept'))
        self.reject('not_found', self.c, 'use-backup', grant | dict(version=3))
        self.assert_ledger(3000)

    def test_revoke_races_send_then_join_and_replays_do_not_reopen(self):
        grant = self.grant()
        self.call(self.c, 'decide-space', grant | dict(response='accept'), 'yes')
        revoke = self.b, 'decide-space', grant | dict(response='withdraw')
        send = self.c, 'use-backup', grant | dict(version=2)
        stopped, sent = self.race(revoke, send)
        self.assertEqual(self.call(*revoke), stopped)
        if isinstance(sent, dict):
            self.assertEqual(self.call(*send), sent)
        else:
            self.assertEqual(sent, 'not_found')
        self.assertEqual(self.call(self.a, 'me')['pending_space_count'], 0)
        new, invite = self.send('new')
        self.assertEqual(self.call(*revoke), stopped)
        self.reject('not_found', *send, 'stale')
        join = self.a, 'decide-space', invite | dict(response='accept')
        race = self.race(join, (self.b, 'decide-space', new | dict(response='withdraw'), 'stop'))
        self.assertEqual(race.count('not_found'), 1)
        detail = self.call(self.b, 'space', self.ref)
        self.assertEqual(self.aid in detail['member_ids'], isinstance(race[0], dict))
        self.assertNotIn('backup', detail)
        self.assertEqual(self.call(self.a, 'me')['pending_space_count'], 0)
        self.assert_ledger(3000)


class Experiments(SpaceTest):
    def setUp(self):
        super().setUp()
        self.draft = self.ref | dict(version=1, share_with_future=True, title='manual', hypothesis='faster',
                                     conditions='offline', method='preload', observations='2s', conclusion='works',
                                     scope='desktop', unverified='mobile', sources='trial 1')
        self.first = self.call(self.b, 'record-experiment', self.draft)
        self.target = self.ref | dict(experiment_id=self.first['experiment_id'])
        self.review = self.target | dict(version=2, share_with_future=True, finding='reproduced', basis='citation',
                                         conditions='offline', observations='2s', sources='trial 1')
        self.search = self.ref | dict(before=0, negative=True)

    def test_same_source_does_not_outvote_counterexample(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        self.reject('forbidden', self.b, 'review-experiment', self.review)
        for key in ('one', 'two'):
            self.call(self.c, 'review-experiment', self.review, key)
        self.assertFalse(self.call(self.c, 'experiments', self.search)['items'])
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='a') | dict(response='accept'))
        counter = self.review | dict(version=3, basis='firsthand', finding='counterexample',
                                     sources='trial 2', observations='Cache disabled: 10s')
        args = self.a, 'review-experiment', counter
        left, right = self.race(args, args)
        self.assertEqual(left, right)
        self.reject('idempotency_conflict', self.a, 'review-experiment', counter | dict(finding='partial'))
        for finding in ('partial', 'uncertain'):
            self.call(self.c, 'review-experiment', self.review | dict(finding=finding, version=3), finding)
        hit, = self.call(self.b, 'experiments', self.search | dict(keyword='cache'))['items']
        self.assertTrue(hit['has_counterexample'])
        self.assertNotIn('observations', hit)
        item = self.call(self.a, 'experiment', self.target)
        self.assertEqual((item['author_id'], item['conclusion']), (self.bid, 'works'))
        self.assertTrue(item['has_counterexample'])
        reviews = self.call(self.a, 'experiment-reviews', self.target | dict(before=0))['items']
        self.assertEqual([r['finding'] for r in reviews], ['uncertain', 'partial', 'counterexample', 'reproduced', 'reproduced'])
        self.assertEqual((reviews[2]['basis'], reviews[2]['author_id']), ('firsthand', self.aid))
        self.assertEqual([r['sources'] for r in reviews[-2:]], ['trial 1', 'trial 1'])
        self.assertFalse(self.call(self.b, 'search', dict(keyword='Cache disabled', before=0))['items'])
        self.assert_ledger(3000)

    def test_permission_validation_and_receipts(self):
        for actor in (self.a, self.c):  # Founder and source group member, neither in the space.
            self.reject('not_found', actor, 'experiments', self.search)
            self.reject('not_found', actor, 'experiment', self.target)
            self.reject('not_found', actor, 'experiment-reviews', self.target | dict(before=0))
            self.reject('not_found', actor, 'record-experiment', self.draft)
            self.reject('not_found', actor, 'review-experiment', self.review)
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        self.reject('space_changed', self.c, 'record-experiment', self.draft)
        self.reject('space_changed', self.c, 'review-experiment', self.review | dict(version=1))
        for change in (dict(finding='passed'), dict(basis='vote'), dict(share_with_future=False)):
            self.reject('invalid_fields', self.c, 'review-experiment', self.review | change)
        draft = self.draft | dict(version=2)
        self.reject('invalid_fields', self.c, 'record-experiment', draft | dict(share_with_future=False))
        for change in (dict(failed_attempts=' '), dict(scope='x'*513), dict(sources='')):
            self.reject('invalid_text', self.c, 'record-experiment', draft | change)
        receipt = self.call(self.c, 'review-experiment', self.review)
        self.appoint_appeals()
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='test'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=60, body='test'))
        self.reject('restricted', self.c, 'review-experiment', self.review, 'again')
        self.reject('restricted', self.c, 'record-experiment', draft)
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        self.reject('not_found', self.c, 'experiment-reviews', self.target | dict(before=0))
        self.assertEqual(receipt, self.call(self.c, 'review-experiment', self.review))
        self.assertNotIn('trial 1', str(receipt))

    def test_work_link_requires_same_space_and_never_infers_a_link_from_text(self):
        question = self.ref | dict(version=1, title='why?', body='what changed?', share_with_future=True)
        work = self.call(self.b, 'open-work', question)['work_id']
        query = self.ref | dict(work_id=work, before=0)
        draft = self.draft | dict(work_id=work)
        other = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        for actor, change in [(self.b, dict(space_id=other)), (self.b, dict(work_id='7'*16)),
                              (self.a, {}), (self.c, {})]:
            self.reject('not_found', actor, 'experiments', query | change)
            self.reject('not_found', actor, 'record-experiment', draft | change, 'bad')
        self.reject('invalid_text', self.b, 'experiments', query | dict(work_id='bad'))
        self.reject('invalid_fields', self.b, 'ask', dict(title='why?', body='?', share_with_guild=True, work_id=work))
        self.assertFalse(self.call(self.b, 'experiments', query)['items'])
        linked = self.call(self.b, 'record-experiment', draft, 'link')
        self.assertEqual(self.call(self.b, 'record-experiment', draft, 'link'), linked)
        self.reject('idempotency_conflict', self.b, 'record-experiment', self.draft, 'link')
        self.call(self.b, 'record-experiment', self.draft | dict(sources=work), 'mention')
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        self.reject('space_changed', self.c, 'record-experiment', draft)
        review = self.review | dict(experiment_id=linked['experiment_id'], finding='counterexample', observations='slow')
        self.reject('invalid_fields', self.c, 'review-experiment', review | dict(work_id=work))
        self.call(self.c, 'review-experiment', review)
        hits = query | dict(focus='counterexamples', keyword='slow', negative=True)
        hit, = self.call(self.c, 'experiments', hits)['items']
        self.assertEqual(hit['experiment_id'], linked['experiment_id'])
        self.assertFalse(self.call(self.c, 'experiments', query | dict(keyword=work))['items'])
        public = self.call(self.a, 'ask', dict(title='why?', body='?', share_with_guild=True))
        for cite in (work, linked['experiment_id']):
            self.reject('not_found', self.b, 'answer', dict(question_id=public['question_id'], cite_id=cite,
                                                            body='see source', share_with_guild=True))
        self.assert_ledger(3000)

    def test_old_experiment_resurfaces_by_latest_relevant_review(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        draft = self.draft | dict(version=2, failed_attempts='retry')
        newer = [self.call(self.b, 'record-experiment', draft, str(i))['experiment_id'] for i in range(40)]
        counter = self.review | dict(finding='counterexample', observations='cold cache')
        other = counter | dict(experiment_id=newer[0])
        self.call(self.c, 'review-experiment', other, 'other')
        recent = self.call(self.c, 'review-experiment', counter, 'late')
        self.assertEqual(recent, self.call(self.c, 'review-experiment', counter, 'late'))
        for key in ('one', 'two'):
            latest = self.call(self.c, 'review-experiment', other | dict(finding='reproduced'), key)

        # Even the negative-only history leaves the new counterexample on page three.
        history = self.search
        for start in (40, 20):
            page = self.call(self.b, 'experiments', history)
            self.assertEqual([x['experiment_id'] for x in page['items']], newer[start-20:start][::-1])
            history = history | dict(before=page['next_before'])
        old, = self.call(self.b, 'experiments', history)['items']
        self.assertEqual(old['experiment_id'], self.target['experiment_id'])

        def find(focus, **filters):
            return self.call(self.b, 'experiments', self.search | dict(focus=focus, **filters))['items']

        first, second = find('counterexamples', keyword='COLD')
        self.assertEqual((first['review_id'], first['reviewer_id'], first['reviewed_at']),
                         (recent['review_id'], self.cid, recent['at']))
        self.assertEqual((first['finding'], first['basis']), ('counterexample', 'citation'))
        self.assertEqual(second['experiment_id'], newer[0])
        last, earlier = find('reviews')
        self.assertEqual((last['review_id'], last['finding']), (latest['review_id'], 'reproduced'))
        self.assertTrue(last['has_counterexample'])
        self.assertEqual(earlier, first)
        self.assertEqual(len(find('needs-firsthand', keyword='cold')), 2)
        self.call(self.c, 'review-experiment', self.review | dict(basis='firsthand', finding='uncertain'))
        pending, = find('needs-firsthand', keyword='cold')
        self.assertEqual(pending['experiment_id'], newer[0])
        self.assertEqual(find('counterexamples'), [first, second])
        self.reject('invalid_fields', self.b, 'experiments', self.search | dict(focus='popular'))

    def test_review_focus_pages_use_visible_events_even_if_anchor_is_reviewed_again(self):
        question = self.ref | dict(version=1, title='why?', body='what changed?', share_with_future=True)
        work, other_work = [self.call(self.b, 'open-work', question, k)['work_id'] for k in ('a', 'b')]
        query = self.ref | dict(before=0, focus='reviews', work_id=work)
        for focus in ('reviews', 'counterexamples', 'needs-firsthand'):
            self.reject('not_found', self.c, 'experiments', query | dict(focus=focus))
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        self.assertFalse(self.call(self.c, 'experiments', query)['items'])
        draft = self.draft | dict(version=2, work_id=work)
        drafts = [self.call(self.b, 'record-experiment', draft, str(i)) for i in range(21)]
        reviews = [self.call(self.c, 'review-experiment', self.review | dict(experiment_id=x['experiment_id']), str(i))
                   for i, x in enumerate(drafts)]
        page = self.call(self.c, 'experiments', query)
        self.assertEqual([x['review_id'] for x in page['items']], [x['review_id'] for x in reviews[:0:-1]])
        self.assertEqual(page['next_before'], reviews[1]['review_id'])
        after = query | dict(before=page['next_before'])
        self.reject('not_found', self.b, 'experiments', after | dict(focus='counterexamples'))
        self.reject('not_found', self.b, 'experiments', after | dict(work_id=other_work))
        self.reject('not_found', self.b, 'experiments', query | dict(work_id=other_work, focus='needs-firsthand',
                                                                    before=drafts[1]['experiment_id']))
        other = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        self.reject('not_found', self.b, 'experiments', after | dict(space_id=other))
        self.reject('not_found', self.a, 'experiments', after)
        self.call(self.c, 'review-experiment', self.review | dict(experiment_id=drafts[1]['experiment_id']), 'again')
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        self.reject('not_found', self.c, 'experiments', after)
        self.call(self.c, 'decide-space', self.offer(self.cid, version=3, key='back') | dict(response='accept'), 'back')
        last, = self.call(self.c, 'experiments', after)['items']
        self.assertEqual(last['review_id'], reviews[0]['review_id'])
        pending = self.call(self.c, 'experiments', query | dict(focus='needs-firsthand'))
        self.assertEqual(pending['next_before'], drafts[1]['experiment_id'])
        cursor = dict(focus='needs-firsthand', before=pending['next_before'])
        tail = self.call(self.c, 'experiments', query | cursor)
        self.assertEqual([x['experiment_id'] for x in tail['items']], [drafts[0]['experiment_id']])
        all_work = self.call(self.c, 'experiments', self.ref | cursor)
        self.assertEqual([x['has_reviews'] for x in all_work['items']], [True, False])

    def test_negative_search_and_scoped_cursors(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        other = dict(space_id=self.call(self.b, 'create-space', self.plan, 'other')['space_id'])
        draft = self.draft | dict(version=2, failed_attempts='重试 100%_ 仍超时')
        for i in range(21):
            self.call(self.b, 'record-experiment', draft, str(i))
            self.call(self.c, 'review-experiment', self.review, str(i))
        query = self.search | dict(keyword='100%_')
        page = self.call(self.b, 'experiments', query)
        self.assertEqual(len(page['items']), 20)
        after = dict(before=page['next_before'])
        last, = self.call(self.c, 'experiments', query | after)['items']
        self.assertEqual(last['failure_preview'], draft['failed_attempts'])
        self.assertFalse(self.call(self.c, 'experiments', query | dict(keyword='100%超'))['items'])
        self.reject('not_found', self.b, 'experiments', query | other | after)
        self.reject('not_found', self.b, 'experiment', self.target | other)
        self.reject('not_found', self.b, 'review-experiment', self.review | other | dict(version=1))
        page = self.call(self.b, 'experiment-reviews', self.target | dict(before=0))
        after = dict(before=page['next_before'])
        self.assertEqual(len(self.call(self.b, 'experiment-reviews', self.target | after)['items']), 1)
        self.reject('not_found', self.b, 'experiment-reviews', self.target | other | after)
        self.reject('not_found', self.b, 'experiment-reviews', self.ref | after | dict(experiment_id=last['experiment_id']))


class Windows(SpaceTest):
    def setUp(self):
        super().setUp()
        self.draft = self.ref | dict(version=2, title='outline', body='swap chapters; restore if needed',
                                     consent_seconds=10, window_seconds=30, outline_only=True)
        self.reject('invalid_members', self.b, 'open-window', self.draft | dict(version=1))
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        self.trial = self.call(self.b, 'open-window', self.draft)
        self.window = dict(window_id=self.trial['window_id'])
        self.consent = self.window | dict(accept_silence=True)
        self.archive = self.ref | dict(before=0)

    def test_explicit_consent_required_and_expiry(self):
        self.reject('invalid_fields', self.b, 'open-window', self.draft | dict(outline_only=False))
        self.reject('invalid_integer', self.b, 'open-window', self.draft | dict(window_seconds=0))
        self.reject('invalid_fields', self.c, 'consent-window', self.window)
        self.reject('invalid_fields', self.c, 'consent-window', self.window | dict(accept_silence=False))
        self.call(self.c, 'consent-window', self.consent)
        self.reject('window_changed', self.c, 'consent-window', self.consent, 'again')
        item = self.call(self.b, 'window', self.window)
        self.assertEqual((item['status'], item['consent_count'], item['consented']), ('collecting', 1, False))
        self.now = self.trial['consent_until']
        self.reject('window_changed', self.b, 'consent-window', self.consent)
        self.assertEqual(self.call(self.c, 'space-windows', self.archive)['items'][0]['status'], 'expired')
        self.assertIsNone(self.call(self.b, 'window', self.window)['closes_at'])
        self.reject('window_changed', self.b, 'record-window', self.window | dict(body='not passed'))

    def test_full_period_from_last_consent_exact_deadline_and_execution(self):
        self.call(self.b, 'consent-window', self.consent)
        self.now = '2030-01-02T03:04:14.999+00:00'
        last = self.call(self.c, 'consent-window', self.consent)
        self.assertEqual(last['closes_at'], '2030-01-02T03:04:44.999+00:00')
        self.now = self.trial['consent_until']
        item = self.call(self.c, 'window', self.window)
        self.assertEqual((item['status'], item['opened_at']), ('open', last['at']))
        self.assertEqual({m['member_id'] for m in item['members'] if m['consented_at']}, {self.bid, self.cid})
        self.reject('window_changed', self.c, 'record-window', self.window | dict(body='early'))
        self.now = last['closes_at']
        self.reject('window_changed', self.b, 'object-window', self.window)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='a') | dict(response='accept'))
        self.reject('not_found', self.a, 'record-window', self.window | dict(body='late arrival'))
        race = self.race(*[(who, 'record-window', self.window | dict(body=text))
                           for who, text in ((self.b, 'swap'), (self.c, 'hold'))])
        self.assertEqual(race.count('window_changed'), 1)
        result = self.call(self.b, 'window', self.window)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['execution']['body'], 'hold' if race[0] == 'window_changed' else 'swap')
        self.assertEqual(self.call(self.c, 'consent-window', self.consent), last)
        self.assert_ledger(3000)

    def test_objection_stops_one_trial_and_revision_starts_over(self):
        revision = self.draft | dict(previous_window_id=self.window['window_id'])
        self.reject('window_changed', self.b, 'open-window', revision, 'revise')
        self.call(self.c, 'consent-window', self.consent)
        last = self.call(self.b, 'consent-window', self.consent)
        self.appoint_appeals()
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='test'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=60, body='test'))
        self.reject('restricted', self.c, 'open-window', self.draft)
        objection = self.call(self.c, 'object-window', self.window)
        self.now = last['closes_at']
        result = self.call(self.b, 'window', self.window)
        self.assertEqual((result['status'], result['objector_id']), ('discussion', self.cid))
        self.assertEqual(self.call(self.c, 'object-window', self.window), objection)
        self.reject('window_changed', self.b, 'record-window', self.window | dict(body='not passed'))
        race = self.race(*[(self.b, 'open-window', revision | dict(body=k), k) for k in ('rev1', 'rev2')])
        self.assertEqual(race.count('window_changed'), 1)
        fresh = self.call(self.b, 'window', self.window)['next_window_id']
        new = self.call(self.c, 'window', dict(window_id=fresh))
        self.assertEqual((new['consent_count'], new['previous_window_id']), (0, self.window['window_id']))
        self.reject('restricted', self.c, 'consent-window', dict(window_id=fresh, accept_silence=True), 'new')
        self.call(self.b, 'object-window', dict(window_id=fresh))

    def test_handover_does_not_cancel_and_other_space_cannot_link(self):
        nomination = self.offer(self.cid, kind='maintain', version=2, key='nominate')
        self.call(self.c, 'decide-space', nomination | dict(response='accept'), 'transfer')
        race = self.race((self.b, 'consent-window', self.consent), (self.c, 'consent-window', self.consent))
        self.assertEqual(sum('closes_at' in result for result in race), 1)
        self.assertEqual(self.call(self.b, 'window', self.window)['status'], 'open')
        self.call(self.c, 'object-window', self.window)
        other = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        offer = self.call(self.b, 'offer-space', dict(space_id=other, member_id=self.cid, kind='invite', version=1), 'two')
        self.call(self.c, 'decide-space', dict(offer_id=offer['offer_id'], response='accept'), 'two')
        foreign = self.draft | dict(space_id=other, previous_window_id=self.window['window_id'])
        self.reject('not_found', self.b, 'open-window', foreign, 'foreign')
        self.reject('not_found', self.b, 'space-windows', dict(space_id=other, before=self.window['window_id']))

    def test_membership_and_archive_boundaries(self):
        before = dict(before=self.window['window_id'])
        for action, data in [('window', self.window), ('space-windows', self.archive),
                             ('consent-window', self.consent), ('object-window', self.window)]:
            self.reject('not_found', self.a, action, data)
        self.call(self.b, 'consent-window', self.consent)
        self.call(self.c, 'consent-window', self.consent)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='new') | dict(response='accept'))
        self.reject('not_found', self.a, 'space-windows', self.ref | before)
        self.assertEqual(self.call(self.a, 'space-windows', self.archive)['items'], [])
        self.reject('space_changed', self.c, 'open-window', self.draft)
        revision = self.draft | dict(version=3, previous_window_id=self.window['window_id'])
        self.reject('not_found', self.a, 'open-window', revision)
        new = dict(window_id=self.call(self.c, 'open-window', revision)['window_id'])
        self.assertIsNone(self.call(self.a, 'window', new)['previous_window_id'])
        self.call(self.c, 'leave-space', self.ref | dict(version=3))
        self.reject('not_found', self.c, 'window', new)
        self.call(self.c, 'decide-space', self.offer(self.cid, version=4, key='back') | dict(response='accept'), 'back')
        self.reject('not_found', self.c, 'window', new)
        self.assertFalse(self.call(self.c, 'space-windows', self.archive)['items'])
        for trial in (new, self.window):
            self.assertEqual(self.call(self.b, 'window', trial)['status'], 'cancelled')
        for i in range(19):
            self.call(self.b, 'open-window', self.draft | dict(version=5), str(i))
        page = self.call(self.b, 'space-windows', self.archive)
        self.assertEqual(page['next_before'], new['window_id'])
        self.assertNotIn('body', page['items'][0])
        older = self.ref | dict(before=page['next_before'])
        self.assertEqual(self.call(self.b, 'space-windows', older)['items'][0]['window_id'], before['before'])


class BriefWatches(SpaceTest):
    def setUp(self):
        super().setUp()
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        self.target = self.ref | dict(version=2)
        self.draft = self.target | dict(share_with_future=True, body='team draft', base_revision=0)
        self.receipt = self.call(self.c, 'watch-brief', self.target)
        self.watch = dict(watch_id=self.receipt['watch_id'])

    def updates(self, **options):
        return self.call(self.c, 'brief-updates', dict(before=0) | options)['items']

    def test_only_explicit_marks_advance_and_new_publications_survive(self):
        self.assertFalse(self.updates())
        self.assertEqual(self.updates(all_watched=True)[0]['latest_revision'], 0)
        mark = self.watch | dict(revision=1)
        self.reject('invalid_brief_mark', self.c, 'mark-brief', mark)
        self.call(self.b, 'publish-brief', self.draft)
        self.reject('already_watching', self.c, 'watch-brief', self.target, 'duplicate')
        self.reject('invalid_integer', self.c, 'mark-brief', mark | dict(revision=0))
        self.assertEqual(self.call(self.c, 'space-brief', self.ref)['checked_revision'], 0)
        marked, published = self.race((self.c, 'mark-brief', mark),
                                      (self.b, 'publish-brief', self.draft | dict(base_revision=1), 'second'))
        self.assertEqual((marked['checked_revision'], published['revision']), (1, 2))
        self.call(self.c, 'publish-brief', self.draft | dict(base_revision=2, body='team final'))
        pending, = self.updates()
        self.assertEqual((pending['checked_revision'], pending['latest_revision']), (1, 3))
        self.assertNotIn('body', pending)
        diff = self.call(self.c, 'space-brief', self.ref | dict(compare_with=1, revision=3))
        self.assertIn('-team draft\n+team final', diff['diff'])
        self.call(self.c, 'brief-history', self.ref | dict(before=0))
        self.assertEqual(self.updates(), [pending])
        self.assertNotIn('team final', str(self.call(self.c, 'lobby')))
        self.reject('invalid_brief_mark', self.c, 'mark-brief', mark | dict(revision=4), 'future')
        self.call(self.c, 'mark-brief', mark | dict(revision=3), 'final')
        self.reject('invalid_brief_mark', self.c, 'mark-brief', mark | dict(revision=2), 'old')
        self.assertEqual(self.call(self.c, 'mark-brief', mark), marked)
        self.reject('idempotency_conflict', self.c, 'mark-brief', mark | dict(revision=3))
        self.call(self.b, 'open-work', self.target | dict(title='review', body='test', share_with_future=True))
        self.assertFalse(self.updates())
        self.assertEqual(self.updates(all_watched=True)[0]['checked_revision'], 3)
        self.assert_ledger(3000)

    def test_private_and_scoped_to_uninterrupted_membership_and_watch(self):
        self.call(self.b, 'publish-brief', self.draft)
        self.reject('not_found', self.a, 'watch-brief', self.target)
        self.assertNotIn('watch_id', self.call(self.b, 'space-brief', self.ref))
        mark = self.watch | dict(revision=1)
        cursor = dict(before=self.watch['watch_id'])
        for actor in (self.a, self.b):
            self.assertFalse(self.call(actor, 'brief-updates', dict(before=0, all_watched=True))['items'])
            self.reject('not_found', actor, 'brief-updates', cursor)
            self.reject('not_found', actor, 'mark-brief', mark)
            self.reject('not_found', actor, 'unwatch-brief', self.watch)
        self.call(self.c, 'leave-space', self.target)
        self.assertFalse(self.updates(all_watched=True))
        self.reject('not_found', self.c, 'brief-updates', cursor)
        self.call(self.c, 'decide-space', self.offer(self.cid, version=3, key='again') | dict(response='accept'), 'again')
        self.assertEqual(self.call(self.c, 'watch-brief', self.target), self.receipt)
        self.reject('space_changed', self.c, 'watch-brief', self.target, 'stale')
        self.assertFalse(self.updates(all_watched=True))
        target = self.ref | dict(version=4)
        second = self.call(self.c, 'watch-brief', target, 'second')['watch_id']
        self.reject('not_found', self.c, 'mark-brief', mark)
        self.call(self.c, 'mark-brief', dict(watch_id=second, revision=1))
        self.call(self.c, 'unwatch-brief', dict(watch_id=second))
        third = self.call(self.c, 'watch-brief', target, 'third')['watch_id']
        self.reject('not_found', self.c, 'unwatch-brief', dict(watch_id=second), 'late')
        self.reject('not_found', self.c, 'mark-brief', dict(watch_id=second, revision=1), 'late')
        pending, = self.updates()
        self.assertEqual((pending['watch_id'], pending['checked_revision']), (third, 0))

    def test_same_count_can_mean_another_space_or_newer_revision(self):
        other = dict(space_id=self.call(self.c, 'create-space', self.plan)['space_id'], version=1)
        watch = self.call(self.c, 'watch-brief', other, 'other')['watch_id']
        self.call(self.b, 'publish-brief', self.draft)
        self.call(self.c, 'publish-brief', self.draft | other)
        self.call(self.c, 'mark-brief', self.watch | dict(revision=1), 'first')
        self.call(self.c, 'mark-brief', dict(watch_id=watch, revision=1), 'other')
        self.assertFalse(self.updates())
        for base in (1, 2):
            self.call(self.b, 'publish-brief', self.draft | dict(base_revision=base), str(base))
            pending, = self.updates()
            self.assertEqual((pending['watch_id'], pending['checked_revision'], pending['latest_revision']),
                             (self.watch['watch_id'], 1, base + 1))
        self.call(self.c, 'mark-brief', self.watch | dict(revision=3))
        self.call(self.c, 'publish-brief', self.draft | other | dict(base_revision=1), 'next')
        pending, = self.updates()
        self.assertEqual((pending['watch_id'], pending['latest_revision']), (watch, 2))

    def test_same_time_cross_space_pages_and_invalidated_cursor(self):
        ids = []
        for i in range(21):
            ref = self.call(self.c, 'create-space', self.plan, str(i))['space_id']
            target = dict(space_id=ref, version=1)
            ids.append(self.call(self.c, 'watch-brief', target, str(i))['watch_id'])
            self.call(self.c, 'publish-brief', self.draft | target, str(i))
        page = self.call(self.c, 'brief-updates', dict(before=0))
        cursor = page['next_before']
        older = self.updates(before=cursor)
        self.assertEqual([i['watch_id'] for i in page['items'] + older], sorted(ids, reverse=True))
        self.call(self.c, 'mark-brief', dict(watch_id=cursor, revision=1))
        self.reject('not_found', self.c, 'brief-updates', dict(before=cursor))
        # The unpublished space from setUp is also watched at this timestamp.
        # Its random ID can sort on either side of the cursor or the last update.
        watched = sorted(ids + [self.watch['watch_id']], reverse=True)
        remaining = self.updates(before=cursor, all_watched=True)
        self.assertEqual([i['watch_id'] for i in remaining], watched[watched.index(cursor) + 1:])
        self.assertEqual(len(self.updates()), 20)


class Spaces(SpaceTest):
    def test_brief_history_requires_membership_but_does_not_unlock_sources(self):
        note = self.call(self.b, 'send-space', self.ref | dict(version=1, body='private notes'))
        draft = self.ref | dict(version=1, base_revision=0, body='source ' + note['message_id'], share_with_future=True)
        history = self.ref | dict(before=0)
        self.assertEqual(self.call(self.b, 'space-brief', self.ref)['revision'], 0)
        self.assertEqual(self.call(self.b, 'brief-history', history)['items'], [])
        self.reject('invalid_fields', self.b, 'publish-brief', draft | dict(share_with_future=False))
        self.reject('invalid_integer', self.b, 'publish-brief', draft | dict(base_revision=-1))
        for body in (' ', 'x' * 4097):
            self.reject('invalid_text', self.b, 'publish-brief', draft | dict(body=body))
        first = self.call(self.b, 'publish-brief', draft)
        offer = self.offer(self.aid)
        for actor in (self.a, self.c):  # Founder with a pending invite; source group member.
            self.reject('not_found', actor, 'space-brief', self.ref)
            self.reject('not_found', actor, 'brief-history', history)
            self.reject('not_found', actor, 'publish-brief', draft)
        self.call(self.a, 'decide-space', offer | dict(response='accept'))
        latest = self.call(self.a, 'space-brief', self.ref)
        self.assertEqual((latest['body'], latest['author_id'], latest['brief_id']),
                         (draft['body'], self.bid, first['event_id']))
        self.assertNotIn('private notes', str(latest))
        self.reject('not_found', self.a, 'space-message', self.ref | dict(message_id=note['message_id']))
        update = draft | dict(base_revision=1, body='new text')
        self.reject('space_changed', self.b, 'publish-brief', update, 'old-roster')
        self.call(self.a, 'publish-brief', update | dict(version=2))
        self.call(self.a, 'leave-space', self.ref | dict(version=2))
        self.reject('not_found', self.a, 'space-brief', self.ref | dict(revision=2, compare_with=1))
        self.reject('not_found', self.a, 'brief-history', history)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=3, key='again') | dict(response='accept'), 'again')
        self.assertEqual(self.call(self.a, 'space-brief', self.ref | dict(revision=1))['body'], draft['body'])
        self.assertEqual(self.call(self.a, 'brief-history', history)['items'][0]['author_id'], self.aid)
        self.reject('not_found', self.a, 'space-message', self.ref | dict(message_id=note['message_id']))
        self.assert_ledger(3000)

    def test_brief_concurrent_edits_replay_and_paging(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        plan = self.ref | dict(version=2, base_revision=0, body='start', share_with_future=True)
        self.call(self.b, 'publish-brief', plan, 'start')
        edits = [(actor, 'publish-brief', plan | dict(base_revision=1, body=text))
                 for actor, text in ((self.b, 'left'), (self.c, 'right'))]
        race = self.race(*edits)
        self.assertEqual(race.count('brief_changed'), 1)
        winner = 1 - race.index('brief_changed')
        actor, action, submitted = edits[winner]
        result = self.call(actor, 'space-brief', self.ref | dict(compare_with=1))
        self.assertEqual(result['revision'], 2)
        self.assertEqual(result['body'], submitted['body'])
        self.assertIn('-start\n+' + submitted['body'], result['diff'])
        for base in range(2, 21):
            self.call(self.b, action, plan | dict(base_revision=base, body=str(base)), str(base))
        self.assertEqual(self.call(*edits[winner]), race[winner])
        self.reject('idempotency_conflict', actor, action, submitted | dict(body='other'))
        page = self.call(self.b, 'brief-history', self.ref | dict(before=0))
        self.assertEqual([i['revision'] for i in page['items']], list(range(21, 1, -1)))
        self.assertNotIn('body', page['items'][0])
        older = dict(before=page['next_before'])
        self.assertEqual(self.call(self.c, 'brief-history', self.ref | older)['items'][0]['revision'], 1)
        other = dict(space_id=self.call(self.b, 'create-space', self.plan, 'other')['space_id'])
        self.reject('not_found', self.b, 'brief-history', other | older)
        self.reject('not_found', self.b, 'space-brief', other | dict(revision=1))
        self.reject('not_found', self.c, 'space-brief', self.ref | dict(compare_with=22))
        self.appoint_appeals()
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=10, body='test'))
        self.reject('restricted', self.c, action, plan | dict(base_revision=21), 'restricted')

    def test_space_poll_snapshot_references_and_newcomer_exit(self):
        plan = self.ref | dict(version=1, title='trial', body='first', rule='majority', quorum=1, duration_seconds=60)
        first = self.call(self.b, 'open-space-poll', plan)
        ref = dict(poll_id=first['poll_id'])
        vote = ref | dict(choice='yes', share_with_space=True)
        page = self.ref | dict(before=0)
        self.reject('not_found', self.c, 'space-polls', page)
        self.reject('not_found', self.c, 'poll', ref)
        self.reject('not_found', self.c, 'poll-vote', vote)
        self.reject('invalid_fields', self.b, 'poll-vote', ref | dict(choice='yes', share_with_group=True))
        self.reject('invalid_fields', self.b, 'poll-vote', vote | dict(share_with_group=True))
        self.call(self.a, 'decide-space', self.offer(self.aid) | dict(response='accept'))
        self.reject('space_changed', self.b, 'open-space-poll', plan, 'stale')
        self.reject('not_found', self.a, 'poll-vote', vote)
        self.reject('not_found', self.a, 'space-polls', self.ref | dict(before=ref['poll_id']))
        self.assertFalse(self.call(self.a, 'space-polls', page)['items'])
        self.assertEqual(self.call(self.a, 'lobby')['pending_poll_count'], 0)
        revision = plan | dict(version=2, previous_poll_id=ref['poll_id'], body='second', quorum=2)
        self.reject('not_found', self.a, 'open-space-poll', revision)
        self.reject('invalid_fields', self.b, 'open-space-poll', revision | dict(quorum=3), 'bad')
        revised = self.call(self.b, 'open-space-poll', revision, 'revision')
        new = dict(poll_id=revised['poll_id'])
        for row in (self.call(self.a, 'space-polls', page)['items'][0], self.call(self.a, 'poll', new),
                    self.call(self.a, 'my-polls', dict(before=0))['items'][0]):
            self.assertIsNone(row['previous_poll_id'])
            self.assertFalse({'seq', 'room_id', 'room_title'} & row.keys())
        self.assertEqual(self.call(self.b, 'poll', new)['previous_poll_id'], ref['poll_id'])
        self.call(self.a, 'leave-space', self.ref | dict(version=2))
        self.assertEqual(self.call(self.b, 'poll', new)['outcome'], 'cancelled')
        self.assertEqual(self.call(self.b, 'me')['pending_poll_count'], 1)
        self.call(self.b, 'poll-vote', vote)
        self.now = first['closes_at']
        result = self.call(self.b, 'poll', ref)
        self.assertEqual((result['outcome'], result['quorum'], result['voter_ids']), ('passed', 1, [self.bid]))
        self.assert_ledger(3000)

    def test_exit_at_deadline_preserves_result_but_cancels_later_poll_and_rejoin_never_restores(self):
        self.call(self.a, 'decide-space', self.offer(self.aid) | dict(response='accept'))
        plan = self.ref | dict(version=2, title='trial', body='text', rule='majority', quorum=2, duration_seconds=60)
        first = self.call(self.a, 'open-space-poll', plan)
        second = self.call(self.b, 'open-space-poll', plan | dict(duration_seconds=61))
        vote = dict(choice='yes', share_with_space=True, body='private')
        for poll in (first, second):
            self.call(self.a, 'poll-vote', vote | dict(poll_id=poll['poll_id']), poll['poll_id'])
        early, late = (dict(poll_id=p['poll_id']) for p in (first, second))
        self.call(self.b, 'poll-vote', early | dict(choice='abstain', share_with_space=True))
        self.assertNotIn('private', str(self.call(self.b, 'poll', early)))
        self.now = first['closes_at']
        original = self.call(self.b, 'poll', early)
        self.assertEqual(original['outcome'], 'passed')
        self.assertIn('private', str(original['votes']))
        self.call(self.a, 'leave-space', self.ref | dict(version=2))
        self.reject('poll_cancelled', self.b, 'poll-vote', late | vote, 'too-late')
        self.assertEqual(self.call(self.b, 'me')['pending_poll_count'], 0)
        closed = dict(before=0, closed=True)
        self.assertEqual(len(self.call(self.b, 'my-polls', closed)['items']), 2)
        self.assertEqual(self.call(self.b, 'poll', early), original)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=3, key='again') | dict(response='accept'), 'again')
        self.assertEqual(self.call(self.a, 'my-polls', closed)['items'], [])
        for ref in (early, late):
            self.reject('not_found', self.a, 'poll', ref)
            self.reject('not_found', self.a, 'poll-vote', ref | vote, 'again')
            self.reject('not_found', self.a, 'my-polls', closed | dict(before=ref['poll_id']))
        self.now = second['closes_at']
        cancelled = self.call(self.b, 'poll', late)
        self.assertEqual(cancelled['cancelled_at'], first['closes_at'])
        self.assertEqual(cancelled['outcome'], 'cancelled')
        self.assertFalse({'votes', 'counts'} & cancelled.keys())
        self.assertNotIn('private', str(cancelled))

    def test_space_poll_pagination_scope_and_exit_racing_vote(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        content = dict(title='test', body='draft', rule='survey', duration_seconds=60)
        group = self.call(self.b, 'open-poll', content | dict(room_id=self.room))
        plan = self.ref | content | dict(version=2)
        self.reject('not_found', self.b, 'open-space-poll', plan | dict(previous_poll_id=group['poll_id']))
        ids = [self.call(self.b, 'open-space-poll', plan, str(i))['poll_id'] for i in range(21)]
        other = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        self.reject('not_found', self.b, 'open-space-poll', plan | dict(space_id=other, version=1, previous_poll_id=ids[0]))
        self.reject('not_found', self.b, 'space-polls', dict(space_id=other, before=ids[0]))
        self.reject('invalid_fields', self.b, 'poll-vote', dict(poll_id=group['poll_id'], choice='yes', share_with_space=True))
        first = self.call(self.c, 'space-polls', self.ref | dict(before=0))
        last = self.call(self.c, 'space-polls', self.ref | dict(before=first['next_before']))
        self.assertEqual([i['poll_id'] for i in first['items'] + last['items']], ids[::-1])
        self.call(self.b, 'open-poll', content | dict(room_id=self.room, duration_seconds=61), 'later')
        pending = dict(before=0, closing_by=group['closes_at'])
        page = self.call(self.c, 'my-polls', pending)
        rest = self.call(self.c, 'my-polls', pending | dict(before=page['next_before']))
        self.assertEqual([i['poll_id'] for i in page['items'] + rest['items']], sorted(ids + [group['poll_id']]))
        self.assertIsNone(rest['next_before'])
        self.reject('not_found', self.a, 'my-polls', pending | dict(before=page['next_before']))
        ref = dict(poll_id=ids[0])
        race = self.race((self.b, 'poll-vote', ref | dict(choice='yes', share_with_space=True)),
                         (self.c, 'leave-space', self.ref | dict(version=2)))
        result = self.call(self.b, 'poll', ref)
        self.assertEqual(result['vote_count'] + race.count('poll_cancelled'), 1)
        self.assertEqual(result['outcome'], 'cancelled')
        for actor in (self.b, self.c):
            self.assertEqual(self.call(actor, 'me')['pending_poll_count'], 2)
            item, = self.call(actor, 'my-polls', pending)['items']
            self.assertEqual(item['poll_id'], group['poll_id'])
        self.reject('not_found', self.c, 'my-polls', pending | dict(before=ids[0]))

    def test_incoming_letter_is_bound_to_the_sender_and_audience_at_commit(self):
        raw = '夜航🌏'.encode()

        def send(actor, version, start, part):
            body = dict(sha256=sha256(raw).hexdigest(), bytes=len(raw), offset=start, part=b64encode(part).decode())
            return actor, 'send-space', self.ref | dict(version=version, body=body)

        self.call(*send(self.b, 1, 0, raw[:4]))
        self.call(self.a, 'decide-space', self.offer(self.aid) | dict(response='accept'))
        self.assertEqual(self.call(*send(self.a, 1, 4, raw[4:])), {'body_offset': 0})
        self.assertEqual(self.call(*send(self.b, 2, 4, raw[4:])), {'body_offset': 0})
        self.reject('space_changed', *send(self.b, 1, 4, raw[4:]))
        self.call(*send(self.a, 2, 0, raw[:4]))
        self.call(self.a, 'leave-space', self.ref | dict(version=2))
        self.reject('not_found', *send(self.a, 2, 4, raw[4:]))
        self.assertFalse(self.call(self.b, 'space-messages', self.ref | dict(before=0))['items'])

    def test_discussion_rejoin_resets_history_even_for_own_messages_and_replies(self):
        page = self.ref | dict(before=0)
        old = self.call(self.b, 'send-space', self.ref | dict(version=1, body='old'))['message_id']
        offer = self.offer(self.aid)
        for actor in (self.a, self.c):
            self.reject('not_found', actor, 'space-messages', page)
            self.reject('not_found', actor, 'space-message', self.ref | dict(message_id=old))
            self.reject('not_found', actor, 'send-space', self.ref | dict(version=1, body='outside'))
        self.call(self.a, 'decide-space', offer | dict(response='accept'))
        note = self.ref | dict(version=2, body='新🌏' * 160000, reply_to_id=old)
        reply = self.call(self.b, 'send-space', note, 'reply')['message_id']
        item, = self.call(self.a, 'space-messages', page)['items']
        self.assertEqual(item['body_bytes'], len(note['body'].encode()))
        self.assertIsNone(item['reply_to_id'])
        self.assertNotIn('seq', item)
        detail = self.ref | dict(message_id=reply)
        part = self.call(self.a, 'space-message', detail | dict(body_offset=0))['body_part']
        self.assertTrue(note['body'].startswith(part))
        more = detail | dict(body_offset=len(part.encode()))
        self.assertEqual(self.call(self.b, 'space-message', detail)['reply_to_id'], old)
        self.reject('not_found', self.a, 'send-space', note)
        send = (self.a, 'send-space', note | dict(reply_to_id=reply, body='mine'), 'mine')
        receipt = self.call(*send)
        self.call(self.a, 'leave-space', self.ref | dict(version=2))
        self.reject('not_found', self.a, 'space-message', more)
        self.assertEqual(self.call(*send), receipt)
        self.assertNotIn('body', receipt)
        self.assertNotIn('reply_to_id', receipt)
        gap = self.call(self.b, 'send-space', self.ref | dict(version=3, body='gap'), 'gap')['message_id']
        second = self.offer(self.aid, version=3, key='again')
        self.call(self.a, 'decide-space', second | dict(response='accept'), 'again')
        self.assertEqual(self.call(self.a, 'space-messages', page)['items'], [])
        self.reject('not_found', self.a, 'space-message', more)
        for hidden in (old, reply, receipt['message_id'], gap):
            self.reject('not_found', self.a, 'space-message', self.ref | dict(message_id=hidden))
            self.reject('not_found', self.a, 'space-messages', self.ref | dict(before=hidden))
            self.reject('not_found', self.a, 'send-space', note | dict(version=4, reply_to_id=hidden))
        self.assertEqual(len(self.call(self.b, 'space-messages', page)['items']), 4)
        self.assert_ledger(3000)

    def test_discussion_page_and_reference_scope_across_spaces_and_rooms(self):
        group = self.call(self.b, 'send', dict(room_id=self.room, body='room'))
        other = self.call(self.b, 'create-space', self.plan, 'second')['space_id']
        foreign = self.call(self.b, 'send-space', dict(space_id=other, version=1, body='other'), 'other')
        data = self.ref | dict(version=1, body='start')
        for record in (group, foreign):
            mid = record['message_id']
            self.reject('not_found', self.b, 'space-message', self.ref | dict(message_id=mid))
            self.reject('not_found', self.b, 'space-messages', self.ref | dict(before=mid))
            self.reject('not_found', self.b, 'send-space', data | dict(reply_to_id=mid))
        ids = [self.call(self.b, 'send-space', data, str(i))['message_id'] for i in range(20)]
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ids.append(self.call(self.c, 'send-space', data | dict(version=2))['message_id'])
        self.reject('not_found', self.b, 'message', dict(room_id=self.room, message_id=ids[0]))
        first = self.call(self.b, 'space-messages', self.ref | dict(before=0))
        self.assertEqual(first['next_before'], ids[1])
        last = self.call(self.b, 'space-messages', self.ref | dict(before=first['next_before']))
        self.assertIsNone(last['next_before'])
        self.assertEqual([i['message_id'] for i in first['items'] + last['items']], ids[::-1])
        self.assertEqual(len(self.call(self.c, 'space-messages', self.ref | dict(before=0))['items']), 1)

    def test_send_racing_join_never_widens_audience(self):
        offer = self.offer(self.aid)
        results = self.race((self.a, 'decide-space', offer | dict(response='accept')),
                            (self.b, 'send-space', self.ref | dict(version=1, body='draft')))
        page = self.ref | dict(before=0)
        self.assertFalse(self.call(self.a, 'space-messages', page)['items'])
        count = len(self.call(self.b, 'space-messages', page)['items'])
        self.assertEqual(count + results.count('space_changed'), 1)
        self.assertEqual(self.call(self.b, 'space', self.ref)['version'], 2)

    def test_no_inherited_rights_even_for_founder_or_original_voters(self):
        dm = self.call(self.b, 'dm', dict(member_id=self.cid, body='text'))
        self.reject('invalid_fields', self.b, 'create-space', self.plan | dict(room_id=dm['room_id']), 'dm')
        self.reject('not_found', self.a, 'create-space', self.plan)
        self.reject('idempotency_conflict', self.b, 'create-space', self.plan | dict(title='changed'))
        plan = self.plan | dict(body='secret', rule='majority', quorum=2, duration_seconds=60)
        poll = dict(poll_id=self.call(self.b, 'open-poll', plan)['poll_id'])
        original = self.call(self.c, 'poll', poll)
        self.assertEqual(self.call(self.b, 'space', self.ref)['member_ids'], [self.bid])
        offer = self.offer(self.aid)
        for outsider in (self.a, self.c):
            self.reject('not_found', outsider, 'space', self.ref)
            self.assertFalse(self.call(outsider, 'spaces', dict(before=0))['items'])
        self.reject('not_found', self.c, 'space-offers', dict(before=offer['offer_id']))
        self.reject('not_found', self.c, 'decide-space', offer | dict(response='accept'))
        self.reject('forbidden', self.b, 'decide-space', offer | dict(response='accept'))
        self.reject('forbidden', self.a, 'decide-space', offer | dict(response='withdraw'))
        self.assertEqual(self.call(self.a, 'lobby')['pending_space_count'], 1)
        item, = self.call(self.a, 'space-offers', dict(before=0))['items']
        self.assertEqual(set(item), {'space_id', 'title', 'maintainer_id', 'kind', 'offer_id', 'offered_at'})
        accept = (self.a, 'decide-space', offer | dict(response='accept'), 'yes')
        receipt = self.call(*accept)
        detail = self.call(self.a, 'space', self.ref)
        self.assertNotIn('room_id', detail)
        self.assertNotIn('outgoing', detail)
        self.assertCountEqual(detail['member_ids'], [self.aid, self.bid])
        self.reject('not_found', self.a, 'messages', dict(room_id=self.room, before=0))
        self.reject('not_found', self.a, 'poll', poll)
        self.reject('forbidden', self.a, 'offer-space', self.ref | dict(member_id=self.cid, version=2, kind='invite'))
        self.call(self.a, 'leave-space', self.ref | dict(version=2))
        self.assertEqual(self.call(*accept), receipt)
        self.assertNotIn('title', receipt)
        self.reject('not_found', self.a, 'space', self.ref)
        self.reject('not_found', self.a, 'spaces', dict(before=receipt['event_id']))
        self.assertEqual(self.call(self.c, 'poll', poll), original)
        self.assert_ledger(3000)

    def test_transfer_requires_consent_and_cancels_open_invitations(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        plan = self.ref | dict(version=2, title='trial', body='draft', rule='survey', duration_seconds=60)
        poll = dict(poll_id=self.call(self.b, 'open-space-poll', plan)['poll_id'])
        original = self.call(self.c, 'poll', poll)
        self.reject('space_changed', self.b, 'leave-space', self.ref | dict(version=1))
        self.reject('successor_required', self.b, 'leave-space', self.ref | dict(version=2))
        invite = self.offer(self.aid, version=2, key='pending')
        nomination = self.offer(self.cid, 'maintain', 2, 'transfer')
        self.assertEqual(len(self.call(self.b, 'space', self.ref)['outgoing']), 2)
        self.call(self.c, 'decide-space', nomination | dict(response='accept'), 'take')
        self.assertEqual(self.call(self.c, 'poll', poll), original)
        self.assertEqual(self.call(self.a, 'me')['pending_space_count'], 0)
        self.reject('not_found', self.a, 'decide-space', invite | dict(response='accept'))
        self.assertEqual(self.call(self.c, 'space', self.ref)['outgoing'], [])
        self.reject('forbidden', self.b, 'offer-space', self.ref | dict(version=3, kind='invite', member_id=self.aid))
        self.call(self.b, 'leave-space', self.ref | dict(version=3))
        self.assertEqual(self.call(self.c, 'poll', poll)['outcome'], 'cancelled')
        self.reject('not_found', self.b, 'space', self.ref)
        self.assertEqual(self.call(self.b, 'messages', dict(room_id=self.room, before=0))['room']['room_id'], self.room)
        self.assertTrue(self.call(self.c, 'leave-space', self.ref | dict(version=4))['closed'])
        self.reject('not_found', self.c, 'space', self.ref)
        self.assert_ledger(3000)

    def test_racing_acceptance_with_withdrawal_or_departure(self):
        offer = self.offer(self.aid)
        race = self.race((self.a, 'decide-space', offer | dict(response='accept')),
                         (self.b, 'decide-space', offer | dict(response='withdraw')))
        self.assertEqual(race.count('not_found'), 1)
        version = self.call(self.b, 'space', self.ref)['version']
        self.call(self.c, 'decide-space', self.offer(self.cid, version=version, key='join') | dict(response='accept'))
        nomination = self.offer(self.cid, 'maintain', version + 1, 'transfer')
        race = self.race((self.c, 'leave-space', self.ref | dict(version=version + 1)),
                         (self.c, 'decide-space', nomination | dict(response='accept'), 'yes'))
        self.assertEqual(sum(isinstance(item, dict) for item in race), 1)
        detail = self.call(self.b, 'space', self.ref)
        self.assertEqual(detail['maintainer_id'], self.cid if self.cid in detail['member_ids'] else self.bid)
        self.assertEqual(self.call(self.c, 'me')['pending_space_count'], 0)
        self.assert_ledger(3000)

    def test_seat_reservations_and_closing_with_outstanding_invitations(self):
        from unittest.mock import patch
        with patch('yonder.spaces.MAX_SEATS', 2):
            first = self.offer(self.aid)
            data = self.ref | dict(version=1, member_id=self.cid, kind='invite')
            self.reject('space_full', self.b, 'offer-space', data)
            self.reject('space_changed', self.b, 'offer-space', data | dict(member_id=self.aid))
            self.call(self.b, 'decide-space', first | dict(response='withdraw'))
            second = self.offer(self.cid, key='other')
        self.assertTrue(self.call(self.b, 'leave-space', self.ref | dict(version=1))['closed'])
        self.assertFalse(self.call(self.c, 'space-offers', dict(before=0))['items'])
        self.reject('not_found', self.c, 'decide-space', second | dict(response='accept'))
        self.assertFalse(self.call(self.b, 'spaces', dict(before=0))['items'])

    def test_identical_timestamps_paginate_by_personal_membership_and_offer(self):
        for i in range(21):
            ref = self.call(self.b, 'create-space', self.plan, str(i))['space_id']
            data = dict(space_id=ref, version=1, member_id=self.cid, kind='invite')
            self.call(self.b, 'offer-space', data, str(i))
        for actor, action, cursor, total in ((self.b, 'spaces', 'membership_id', 22),
                                             (self.c, 'space-offers', 'offer_id', 21)):
            page = self.call(actor, action, dict(before=0))
            after = dict(before=page['next_before'])
            self.reject('not_found', self.a, action, after)
            last = self.call(actor, action, after)
            ids = [item[cursor] for item in page['items'] + last['items']]
            self.assertEqual(len(ids), total)
            self.assertEqual(ids, sorted(set(ids), reverse=True))
            self.assertIsNone(last['next_before'])

    def test_restrictions_and_no_reusing_stale_invitation_or_membership(self):
        first = self.offer(self.cid)
        self.call(self.c, 'decide-space', first | dict(response='accept'))
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        second = self.offer(self.cid, version=3, key='second')
        self.reject('not_found', self.c, 'decide-space', first | dict(response='accept'), 'late')
        self.call(self.c, 'decide-space', second | dict(response='accept'), 'rejoin')
        self.reject('space_changed', self.c, 'leave-space', self.ref | dict(version=2), 'late')
        nomination = self.offer(self.cid, 'maintain', 4, 'transfer')
        self.appoint_appeals()
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=10, body='test'))
        self.reject('restricted', self.c, 'send-space', self.ref | dict(version=4, body='test'))
        self.reject('restricted', self.c, 'open-space-poll', self.ref | dict(
            version=4, title='draft', body='test', rule='survey', duration_seconds=60))
        self.reject('restricted', self.c, 'decide-space', nomination | dict(response='accept'), 'take')
        self.call(self.c, 'decide-space', nomination | dict(response='decline'), 'no')
        self.call(self.c, 'leave-space', self.ref | dict(version=4), 'bye')
        self.assertEqual(self.call(self.b, 'space', self.ref)['member_ids'], [self.bid])
