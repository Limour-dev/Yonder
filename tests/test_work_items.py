"""Space work leases, partners, dependencies and independent reviews."""

from tests.test_spaces import SpaceTest


class WorkItems(SpaceTest):
    def board_item(self, version=1, key='test'):
        plan = self.ref | dict(version=version, title='chapter one', body='read the draft', share_with_future=True)
        return dict(work_id=self.call(self.b, 'open-work', plan, key)['work_id'])

    def test_work_lease_race_renew_expire_and_same_holder_reclaim(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2)
        target = ref | dict(version=2, revision=1)
        lease = target | dict(duration_seconds=60, share_with_future=True)
        self.reject('invalid_fields', self.b, 'claim-work', target | dict(duration_seconds=60))
        self.reject('invalid_duration', self.b, 'claim-work', lease | dict(duration_seconds=604801))
        race = self.race((self.b, 'claim-work', lease), (self.c, 'claim-work', lease))
        self.assertEqual(race.count('work_changed'), 1)
        loser, holder = (self.b, self.c) if race[0] == 'work_changed' else (self.c, self.b)
        receipt = self.call(holder, 'claim-work', lease)
        self.assertIn(receipt, race)
        current = target | dict(revision=2)
        self.reject('work_changed', loser, 'return-work', current)
        self.reject('work_changed', loser, 'claim-work', lease | current)
        self.reject('invalid_duration', holder, 'renew-work', current | dict(duration_seconds=604800))
        renewed = self.call(holder, 'renew-work', current | dict(duration_seconds=30))
        self.assertEqual(renewed['expires_at'], '2030-01-02T03:05:35.000000+00:00')
        self.now = receipt['expires_at']
        note = target | dict(revision=3, kind='blocked', body='missing example', share_with_future=True)
        self.reject('work_changed', loser, 'update-work', note)
        self.reject('invalid_fields', holder, 'update-work', note | dict(share_with_future=False))
        self.reject('invalid_fields', holder, 'update-work', note | dict(kind='invalid'))
        blocked = self.call(holder, 'update-work', note)
        self.assertEqual((blocked['status'], blocked['expires_at']), ('blocked', renewed['expires_at']))
        self.now = renewed['expires_at']
        stale = target | dict(revision=4)
        for action, fields in [('return-work', {}), ('renew-work', dict(duration_seconds=1)), ('update-work', note)]:
            self.reject('work_changed', holder, action, fields | stale, 'expired')
        for row in (self.call(loser, 'work-item', ref), self.call(loser, 'space-work', self.ref | dict(before=0))['items'][0]):
            self.assertEqual((row['status'], row['claimant_id'], row['expires_at']), ('open', None, None))
        self.call(holder, 'claim-work', lease | stale, 'again')
        self.reject('work_changed', holder, 'renew-work', stale | dict(duration_seconds=30), 'old')
        self.call(holder, 'update-work', note | dict(revision=5, kind='progress', body='found it'), 'progress')
        self.assertEqual(self.call(holder, 'claim-work', lease), receipt)  # Replay cannot replace the new lease.
        self.reject('idempotency_conflict', holder, 'claim-work', lease | dict(duration_seconds=61))
        self.reject('work_changed', holder, 'update-work', note | stale, 'late')
        self.assertEqual(self.call(loser, 'work-item', ref)['note'], 'found it')
        self.call(holder, 'return-work', target | dict(revision=6))
        self.call(loser, 'claim-work', lease | dict(revision=7))
        self.reject('work_changed', holder, 'update-work', note | dict(revision=8), 'not-mine')
        self.call(loser, 'update-work', note | dict(revision=8, kind='done', body='checked'))
        self.reject('work_changed', loser, 'update-work', note | dict(revision=9), 'reopen')
        self.reject('work_changed', holder, 'claim-work', lease | dict(revision=9), 'final')
        self.assertEqual(self.call(holder, 'work-item', ref)['status'], 'done')
        self.assert_ledger(3000)

    def test_board_scope_pagination_and_exit_racing_claim(self):
        ref = self.board_item()
        plan = self.ref | dict(version=1, title='review', body='description')
        self.reject('invalid_fields', self.b, 'open-work', plan, 'missing')
        ids = [ref['work_id']] + [self.call(self.b, 'open-work', plan | dict(share_with_future=True), str(i))['work_id']
                                  for i in range(20)]
        other = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        self.reject('not_found', self.b, 'space-work', dict(space_id=other, before=ids[0]))
        page = self.ref | dict(before=0)
        offer = self.offer(self.aid)
        lease = ref | dict(version=2, revision=1, share_with_future=True, duration_seconds=10)
        for actor in (self.a, self.c):
            self.reject('not_found', actor, 'space-work', page)
            self.reject('not_found', actor, 'work-item', ref)
            self.reject('not_found', actor, 'claim-work', lease)
        self.call(self.a, 'decide-space', offer | dict(response='accept'))
        for focus in ('available', 'bottlenecks'):
            query = page | dict(focus=focus, before=ids[0])
            self.reject('not_found', self.c, 'space-work', query)
            self.reject('not_found', self.b, 'space-work', query | dict(space_id=other))
        first = self.call(self.a, 'space-work', page)
        last = self.call(self.a, 'space-work', page | dict(before=first['next_before']))
        self.assertEqual([r['work_id'] for r in first['items'] + last['items']], ids[::-1])
        self.assertNotIn('seq', last['items'][0])
        self.assertEqual(self.call(self.a, 'work-item', ref)['body'], 'read the draft')
        self.reject('space_changed', self.a, 'claim-work', lease | dict(version=1))
        race = self.race((self.a, 'claim-work', lease), (self.a, 'leave-space', self.ref | dict(version=2)))
        self.assertIsInstance(race[1], dict)
        self.assertTrue(isinstance(race[0], dict) or race[0] == 'not_found')
        self.assertEqual(self.call(self.b, 'work-item', ref)['status'], 'open')
        self.reject('not_found', self.a, 'work-item', ref)
        for focus in ('available', 'bottlenecks'):
            self.reject('not_found', self.a, 'space-work', page | dict(focus=focus))
        self.call(self.a, 'decide-space', self.offer(self.aid, version=3, key='again') | dict(response='accept'), 'again')
        self.reject('space_changed', self.a, 'claim-work', lease, 'stale')
        self.assertIsNone(self.call(self.a, 'work-item', ref)['claimant_id'])
        item = self.call(self.a, 'space-work', page | dict(focus='available'))['items'][0]
        self.assertEqual(item['work_id'], ref['work_id'])

    def test_available_oldest_posting_not_longest_vacancy(self):
        expired, returned, done = [self.board_item(key=k) for k in ('expired', 'returned', 'done')]
        lease = dict(version=1, revision=1, duration_seconds=60, share_with_future=True)
        for ref in expired, returned, done:
            until = self.call(self.b, 'claim-work', ref | lease, ref['work_id'])['expires_at']
        current = dict(version=1, revision=2)
        self.call(self.b, 'update-work', done | current | dict(kind='done', body='ok', share_with_future=True))
        newer = [self.board_item(key=str(i))['work_id'] for i in range(21)]
        page = self.ref | dict(before=0, focus='available')
        self.reject('invalid_fields', self.b, 'space-work', page | dict(focus='reviews'))
        self.assertEqual(self.call(self.b, 'space-work', page)['items'][0]['work_id'], newer[0])
        posted = self.now
        self.now = '2030-01-02T03:05:04.999999+00:00'
        self.call(self.b, 'return-work', returned | current)
        first = self.call(self.b, 'space-work', page)['items'][0]
        self.assertEqual((first['work_id'], first['created_at'], first['available_since']), (returned['work_id'], posted, None))
        self.now = until
        first = self.call(self.b, 'space-work', page)
        item = first['items'][0]
        self.assertEqual((item['work_id'], item['status'], item['available_since']), (expired['work_id'], 'open', until))
        self.assertEqual(first['items'][2]['available_since'], posted)
        # Claiming the cursor item doesn't move the posting or skip the next entry.
        self.call(self.b, 'claim-work', lease | dict(work_id=first['next_before']), 'anchor')
        last = self.call(self.b, 'space-work', page | dict(before=first['next_before']))
        self.assertEqual([r['work_id'] for r in first['items'] + last['items']],
                         [expired['work_id'], returned['work_id'], *newer])
        self.assertIsNone(last['next_before'])
        self.assertNotIn('seq', item)

    def test_partner_invitation_consent_visibility_and_withdrawal_race(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2)
        claim = ref | dict(version=2, revision=1, duration_seconds=60, share_with_future=True)
        lease = self.call(self.b, 'claim-work', claim)
        invite = ref | dict(version=2, revision=2, member_id=self.cid)
        self.reject('invalid_members', self.b, 'invite-work', invite | dict(member_id=self.bid))
        self.reject('invalid_members', self.b, 'invite-work', invite | dict(member_id=self.aid))
        self.reject('work_changed', self.c, 'invite-work', invite)
        self.call(self.b, 'invite-work', invite)
        join = claim | dict(revision=3)
        self.reject('not_found', self.a, 'join-work', join)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='more') | dict(response='accept'))
        self.reject('space_changed', self.c, 'join-work', join)
        join.update(version=3)
        current = ref | dict(version=3, revision=3)
        for actor in (self.a, self.b, self.c):
            for item in (self.call(actor, 'work-item', ref), self.call(actor, 'space-work', self.ref | dict(before=0))['items'][0]):
                expected = (None, None, None) if actor == self.a else (self.cid, 'invited', lease['expires_at'])
                self.assertEqual((item['partner_id'], item['partner_state'], item['partner_until']), expected)
        self.reject('work_changed', self.b, 'invite-work', invite | current, 'again')
        self.reject('work_changed', self.a, 'join-work', join)
        self.reject('work_changed', self.a, 'cancel-work-invite', current)
        self.reject('work_changed', self.c, 'return-work', current)
        self.reject('invalid_fields', self.c, 'join-work', join | dict(share_with_future=False))
        race = self.race((self.c, 'join-work', join), (self.b, 'cancel-work-invite', current))
        self.assertEqual(race.count('work_changed'), 1)
        item = self.call(self.a, 'work-item', ref)
        self.assertEqual(item['partner_id'], self.cid if isinstance(race[0], dict) else None)
        self.assertEqual(item['revision'], 4)

    def test_partner_shares_note_but_not_completion_dependencies_or_independent_review(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2)
        claim = ref | dict(version=2, revision=1, duration_seconds=60, share_with_future=True)
        self.call(self.b, 'claim-work', claim)
        note = ref | dict(version=2, revision=2, kind='progress', body='draft', share_with_future=True)
        saved = self.call(self.b, 'update-work', note)
        self.call(self.b, 'invite-work', ref | dict(version=2, revision=3, member_id=self.cid))
        review = ref | dict(version=2, revision=4, body='check', share_with_future=True, note_id=saved['event_id'])
        self.call(self.c, 'review-work', review)  # Neither invitation nor review means acceptance.
        self.reject('work_changed', self.c, 'update-work', note | dict(revision=4))
        join = claim | dict(revision=4, duration_seconds=120)
        joined = self.call(self.c, 'join-work', join)
        self.assertEqual(joined['partner_until'], joined['expires_at'])
        current = ref | dict(version=2, revision=5)
        self.reject('not_independent', self.c, 'review-work', review | current, 'again')
        self.reject('work_changed', self.b, 'cancel-work-invite', current)
        self.reject('work_changed', self.c, 'work-dependency', current | dict(operation='add', share_with_future=True,
                                                                             prerequisite_id=ref['work_id']))
        self.reject('work_changed', self.c, 'update-work', note | current | dict(kind='done'))
        self.call(self.c, 'update-work', note | current | dict(kind='blocked', body='wait'))
        self.reject('work_changed', self.b, 'update-work', note | current, 'stale')
        item = self.call(self.b, 'work-item', ref)
        self.assertEqual((item['status'], item['note_author_id'], item['note']), ('blocked', self.cid, 'wait'))
        self.call(self.b, 'update-work', note | dict(revision=6, kind='done'), 'final')
        self.assertEqual(self.call(self.c, 'join-work', join), joined)
        self.assertIsNone(self.call(self.c, 'work-item', ref)['partner_id'])
        self.reject('work_changed', self.c, 'update-work', note | dict(revision=7), 'closed')
        self.assert_ledger(3000)

    def test_partner_expiry_does_not_release_lead_or_revive_after_renewal(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2)
        target = ref | dict(version=2)
        lease = target | dict(revision=1, duration_seconds=60, share_with_future=True)
        first = self.call(self.b, 'claim-work', lease)
        invite = target | dict(member_id=self.cid, revision=2)
        self.call(self.b, 'invite-work', invite)
        self.call(self.b, 'renew-work', target | dict(revision=3, duration_seconds=90))
        self.now = first['expires_at']
        self.reject('work_changed', self.c, 'join-work', lease | dict(revision=4))
        self.call(self.b, 'invite-work', invite | dict(revision=4), 'again')
        joined = self.call(self.c, 'join-work', lease | dict(revision=5))
        later = self.call(self.b, 'renew-work', target | dict(revision=6, duration_seconds=30), 'later')
        self.assertEqual(later['partner_until'], joined['partner_until'])
        renewed = self.call(self.c, 'renew-work', target | dict(revision=7, duration_seconds=10))
        self.assertLess(joined['partner_until'], renewed['partner_until'])
        self.assertLess(renewed['partner_until'], renewed['expires_at'])
        self.now = renewed['partner_until']
        self.reject('work_changed', self.c, 'renew-work', target | dict(revision=8, duration_seconds=1), 'late')
        item = self.call(self.b, 'space-work', self.ref | dict(before=0))['items'][0]
        self.assertEqual((item['claimant_id'], item['partner_id']), (self.bid, None))
        self.call(self.b, 'invite-work', invite | dict(revision=8), 'new')
        self.call(self.c, 'join-work', lease | dict(revision=9), 'new')
        self.now = renewed['expires_at']
        item = self.call(self.c, 'work-item', ref)
        self.assertEqual((item['status'], item['partner_id']), ('open', None))
        self.call(self.b, 'claim-work', lease | dict(revision=10), 'next')
        self.reject('work_changed', self.c, 'return-work', target | dict(revision=11))

    def test_partner_leaving_space_drops_invitations_and_claims_not_notes(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        active, pending = self.board_item(2), self.board_item(2, 'pending')
        lease = dict(version=2, revision=1, duration_seconds=60, share_with_future=True)
        for ref in (active, pending):
            self.call(self.b, 'claim-work', ref | lease, ref['work_id'])
            self.call(self.b, 'invite-work', ref | dict(version=2, revision=2, member_id=self.cid), ref['work_id'])
        self.call(self.c, 'join-work', active | lease | dict(revision=3))
        self.call(self.c, 'update-work', active | dict(version=2, revision=4, kind='progress', body='ok', share_with_future=True))
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        self.reject('not_found', self.c, 'work-item', active)
        self.call(self.c, 'decide-space', self.offer(self.cid, version=3, key='again') | dict(response='accept'), 'again')
        self.reject('work_changed', self.c, 'join-work', pending | lease | dict(version=4, revision=4), 'old')
        item = self.call(self.c, 'work-item', active)
        self.assertEqual((item['claimant_id'], item['partner_id'], item['note_author_id']), (self.bid, None, self.cid))
        self.assert_ledger(3000)

    def test_dependencies_follow_live_work_across_expiry_and_handoff(self):
        ref, other = self.board_item(), self.board_item(key='other')
        claim = dict(version=1, revision=1, duration_seconds=60, share_with_future=True)
        link = ref | dict(version=1, revision=2, operation='add', prerequisite_id=other['work_id'], share_with_future=True)
        self.reject('work_changed', self.b, 'work-dependency', link | dict(revision=1))
        lease = self.call(self.b, 'claim-work', ref | claim)
        self.reject('invalid_fields', self.b, 'work-dependency', link | dict(share_with_future=False))
        self.reject('invalid_fields', self.b, 'work-dependency', link | dict(operation='swap'))
        receipt = self.call(self.b, 'work-dependency', link)
        self.assertEqual((receipt['revision'], receipt['expires_at']), (3, lease['expires_at']))
        self.reject('work_changed', self.b, 'work-dependency', link, 'stale')
        self.reject('duplicate_dependency', self.b, 'work-dependency', link | dict(revision=3), 'dup')
        done = dict(version=1, revision=3, kind='done', body='checked', share_with_future=True)
        self.reject('unfinished_prerequisites', self.b, 'update-work', ref | done)
        self.call(self.b, 'update-work', ref | done | dict(kind='blocked'), 'blocked')
        self.call(self.b, 'claim-work', other | claim, 'other')
        self.now = lease['expires_at']
        self.reject('work_changed', self.b, 'work-dependency', link | dict(revision=4, operation='remove'), 'late')
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        item = self.call(self.c, 'work-item', ref)
        first, = item['prerequisites']
        self.assertEqual((first['status'], first['claimant_id'], first['work_id']), ('open', None, other['work_id']))
        self.assertNotIn('body', first)
        page = self.ref | dict(before=0)
        self.assertEqual(self.call(self.c, 'space-work', page)['items'][1]['pending_prerequisites'], 1)
        self.call(self.c, 'claim-work', ref | claim | dict(version=2, revision=4))
        self.reject('space_changed', self.c, 'work-dependency', link | dict(revision=5))
        self.reject('work_changed', self.b, 'work-dependency', link | dict(version=2, revision=5), 'wrong')
        self.call(self.b, 'claim-work', other | claim | dict(version=2, revision=2), 'again')
        self.call(self.b, 'update-work', other | done | dict(version=2))
        self.assertEqual(self.call(self.c, 'space-work', page)['items'][1]['pending_prerequisites'], 0)
        item = self.call(self.c, 'work-item', ref)
        self.assertEqual((item['status'], item['revision'], item['note_kind']), ('claimed', 5, 'blocked'))
        self.assertEqual(item['prerequisites'][0]['status'], 'done')
        self.call(self.c, 'update-work', ref | done | dict(version=2, revision=5))
        self.assertEqual(self.call(self.b, 'work-dependency', link), receipt)
        self.reject('idempotency_conflict', self.b, 'work-dependency', link | dict(operation='remove'))
        self.assert_ledger(3000)

    def test_dependency_scope_bound_and_concurrent_cycles(self):
        a, b, c = [self.board_item(key=k)['work_id'] for k in 'abc']
        claim = dict(version=1, revision=1, duration_seconds=60, share_with_future=True)
        for ref in (a, b, c):
            self.call(self.b, 'claim-work', claim | dict(work_id=ref), ref)
        data = dict(version=1, revision=2, operation='add', share_with_future=True)
        link = data | dict(work_id=a, prerequisite_id=b)
        self.reject('not_found', self.a, 'work-dependency', link)
        self.reject('dependency_cycle', self.b, 'work-dependency', link | dict(prerequisite_id=a))
        space = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        plan = dict(space_id=space, version=1, title='secret', body='text', share_with_future=True)
        outside = self.call(self.b, 'open-work', plan, 'outside')['work_id']
        self.reject('not_found', self.b, 'work-dependency', link | dict(prerequisite_id=outside))
        self.call(self.b, 'work-dependency', link)
        race = self.race((self.b, 'work-dependency', data | dict(work_id=b, prerequisite_id=c), 'bc'),
                         (self.b, 'work-dependency', data | dict(work_id=c, prerequisite_id=a), 'ca'))
        self.assertEqual(race.count('dependency_cycle'), 1)
        self.assertEqual(sum(isinstance(result, dict) for result in race), 1)
        self.call(self.b, 'work-dependency', link | dict(revision=3, operation='remove'), 'remove')
        self.assertFalse(self.call(self.b, 'work-item', dict(work_id=a))['prerequisites'])
        for i in range(10):
            extra = self.board_item(key=str(i))['work_id']
            self.call(self.b, 'work-dependency', link | dict(revision=4+i, prerequisite_id=extra), str(i))
        self.reject('dependency_limit', self.b, 'work-dependency', link | dict(revision=14), 'limit')
        self.assertEqual(len(self.call(self.b, 'work-item', dict(work_id=a))['prerequisites']), 10)

    def test_reviews_bind_exact_note_and_revision_without_taking_or_extending_work(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2)
        page = ref | dict(before=0)
        target = ref | dict(version=2, share_with_future=True)
        self.call(self.c, 'claim-work', target | dict(revision=1, duration_seconds=60))
        review = target | dict(revision=2, note_id=ref['work_id'], body='reproduced')
        self.reject('work_changed', self.b, 'review-work', review)
        note = target | dict(revision=2, kind='blocked', body='original text')
        self.call(self.c, 'update-work', note)
        item = self.call(self.b, 'work-item', ref)
        review.update(revision=3, note_id=item['note_id'])
        self.reject('not_found', self.a, 'work-reviews', page)
        self.reject('not_found', self.a, 'review-work', review)
        self.reject('not_independent', self.c, 'review-work', review)
        self.reject('space_changed', self.b, 'review-work', review | dict(version=1))
        self.reject('work_changed', self.b, 'review-work', review | dict(note_id=ref['work_id']))
        self.reject('invalid_fields', self.b, 'review-work', review | dict(share_with_future=False))
        self.reject('invalid_text', self.b, 'review-work', review | dict(body='x' * 1001))
        receipt = self.call(self.b, 'review-work', review)
        self.assertNotIn(review['body'], str(receipt))
        self.assertEqual(self.call(self.c, 'work-item', ref), item)
        opinion, = self.call(self.c, 'work-reviews', page)['items']
        self.assertTrue(opinion['current'])
        self.assertEqual((opinion['reviewer_id'], opinion['note_author_id']), (self.bid, self.cid))
        self.call(self.c, 'renew-work', ref | dict(version=2, revision=3, duration_seconds=10))
        self.assertFalse(self.call(self.c, 'work-reviews', page)['items'][0]['current'])
        race = self.race((self.b, 'review-work', review | dict(revision=4), 'race'),
                         (self.c, 'update-work', note | dict(revision=4, kind='done', body='new text'), 'finish'))
        self.assertIsInstance(race[1], dict)
        self.assertTrue(isinstance(race[0], dict) or race[0] == 'work_changed')
        final = self.call(self.b, 'work-item', ref)
        self.assertNotEqual(item['note_id'], final['note_id'])  # Same actor and clock.
        self.reject('work_changed', self.b, 'review-work', review | dict(revision=5), 'wrong-note')
        self.assertEqual(self.call(self.b, 'review-work', review), receipt)
        self.reject('idempotency_conflict', self.b, 'review-work', review | dict(body='changed'))
        latest = review | dict(revision=5, note_id=final['note_id'], body='counterexample')
        self.reject('not_independent', self.c, 'review-work', latest)
        self.call(self.b, 'review-work', latest, 'final')
        opinions = self.call(self.c, 'work-reviews', page)['items']
        self.assertTrue(opinions[0]['current'])
        self.assertTrue(all(not r['current'] and r['note_id'] == item['note_id'] for r in opinions[1:]))
        self.assertNotIn(note['body'], str(opinions))
        self.assertEqual(self.call(self.c, 'work-item', ref), final)
        self.assert_ledger(3000)

    def test_review_history_paging_membership_and_new_claimant(self):
        ref = self.board_item()
        self.call(self.b, 'claim-work', ref | dict(version=1, revision=1, duration_seconds=60, share_with_future=True))
        note = dict(kind='progress', body='draft', version=1, revision=2, share_with_future=True)
        event = self.call(self.b, 'update-work', ref | note)['event_id']
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        review = ref | dict(version=2, revision=3, note_id=event, body='verify', share_with_future=True)
        ids = [self.call(self.c, 'review-work', review, str(i))['review_id'] for i in range(21)]
        page = ref | dict(before=0)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='next') | dict(response='accept'))
        first = self.call(self.a, 'work-reviews', page)
        cursor = dict(before=first['next_before'])
        last = self.call(self.a, 'work-reviews', ref | cursor)
        self.assertEqual([r['review_id'] for r in first['items'] + last['items']], ids[::-1])
        self.assertNotIn('seq', last['items'][0])
        other = self.call(self.b, 'open-work', self.ref | dict(version=3, title='other', body='new', share_with_future=True), 'other')
        self.reject('not_found', self.a, 'work-reviews', cursor | dict(work_id=other['work_id']))
        self.call(self.c, 'leave-space', self.ref | dict(version=3))
        self.reject('not_found', self.c, 'work-reviews', page)
        self.reject('not_found', self.c, 'review-work', review, 'late')
        self.assertEqual(self.call(self.c, 'review-work', review, '0')['review_id'], ids[0])
        self.assertEqual(self.call(self.b, 'work-reviews', page)['items'][0]['reviewer_id'], self.cid)
        self.call(self.b, 'return-work', ref | dict(version=4, revision=3))
        self.call(self.a, 'claim-work', ref | dict(version=4, revision=4, duration_seconds=60, share_with_future=True))
        self.reject('not_independent', self.a, 'review-work', review | dict(version=4, revision=5))

    def test_restricted_volunteer_can_still_release(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2) | dict(version=2)
        self.call(self.c, 'claim-work', ref | dict(revision=1, duration_seconds=30, share_with_future=True))
        self.appoint_appeals()
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=10, body='test'))
        target = ref | dict(revision=2)
        self.reject('restricted', self.c, 'renew-work', target | dict(duration_seconds=10))
        self.reject('restricted', self.c, 'update-work', target | dict(kind='done', body='text', share_with_future=True))
        self.reject('restricted', self.c, 'review-work', target | dict(note_id=ref['work_id'], body='text', share_with_future=True))
        self.reject('restricted', self.c, 'work-dependency', target | dict(operation='add', prerequisite_id=ref['work_id'],
                                                                          share_with_future=True))
        self.reject('restricted', self.c, 'invite-work', target | dict(member_id=self.bid))
        self.reject('restricted', self.c, 'checkpoint-work', target | dict(body='delta', share_with_future=True))
        self.reject('restricted', self.c, 'offer-transfer', target | dict(member_id=self.bid))
        self.reject('restricted', self.c, 'accept-transfer', target | dict(duration_seconds=10, share_with_future=True))
        self.assertEqual(self.call(self.c, 'return-work', target)['status'], 'open')
        self.call(self.b, 'claim-work', ref | dict(revision=3, duration_seconds=30, share_with_future=True))
        self.call(self.b, 'invite-work', ref | dict(revision=4, member_id=self.cid))
        self.reject('restricted', self.c, 'join-work', ref | dict(revision=5, duration_seconds=10, share_with_future=True))
        self.call(self.c, 'cancel-work-invite', ref | dict(revision=5))


class LeadLease(SpaceTest):
    def setUp(self):
        super().setUp()
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        self.plan_work = self.ref | dict(version=2, title='intro', body='check links', share_with_future=True)
        self.work = dict(work_id=self.call(self.b, 'open-work', self.plan_work)['work_id'])
        self.page = self.work | dict(before=0)
        self.lease = dict(duration_seconds=60, share_with_future=True)
        self.until = self.call(self.b, 'claim-work', self.target(1) | self.lease)['expires_at']
        self.delta = dict(body='missing references', share_with_future=True)
        self.offer_to_c = self.target(3) | dict(member_id=self.cid)

    def target(self, revision):
        return self.work | dict(version=2, revision=revision)


class WorkReady(LeadLease):
    def prerequisite(self, key):
        work = self.call(self.c, 'open-work', self.plan_work, key)
        ref = dict(work_id=work['work_id'], version=2)
        self.call(self.c, 'claim-work', ref | self.lease | dict(revision=1), key)
        return ref | self.delta | dict(revision=2, kind='done')

    def link(self, revision, prerequisite, operation='add'):
        data = self.target(revision) | dict(prerequisite_id=prerequisite['work_id'], operation=operation,
                                            share_with_future=True)
        return self.call(self.b, 'work-dependency', data, str(revision))['event_id']

    def ready(self, actor):
        return self.call(actor, 'work-ready', dict(before=0))['items']

    def test_bottlenecks_follow_direct_links_without_revealing_transfers(self):
        first = self.prerequisite('first')
        second = self.prerequisite('second')
        page = self.ref | dict(before=0, focus='bottlenecks')
        self.link(2, first)
        self.link(3, second)
        edge = dict(work_id=second['work_id'], prerequisite_id=first['work_id'], version=2, revision=2,
                    operation='add', share_with_future=True)
        self.call(self.c, 'work-dependency', edge)
        self.call(self.c, 'work-dependency', edge)  # Replay does not count twice.
        checkpoint = self.delta | dict(work_id=first['work_id'], version=2, revision=2)
        self.call(self.c, 'checkpoint-work', checkpoint)
        offer = dict(work_id=first['work_id'], version=2, revision=3, member_id=self.bid)
        transfer = self.call(self.c, 'offer-transfer', offer)['event_id']
        self.assertEqual(self.call(self.b, 'space-work', page)['items'][0]['transfer_id'], transfer)
        self.reject('not_found', self.a, 'space-work', page)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='watch') | dict(response='accept'))
        item, = self.call(self.a, 'space-work', page)['items']
        self.assertEqual((item['work_id'], item['unfinished_dependents'], item['revision']), (first['work_id'], 2, 4))
        self.assertCountEqual(item['example_dependent_ids'], [self.work['work_id'], second['work_id']])
        for field in 'successor_id', 'transfer_id', 'transfer_until':
            self.assertIsNone(item[field])
        self.assertNotIn('wait_id', item)
        self.assertFalse(self.call(self.a, 'space-work', page | dict(focus='available'))['items'])
        self.call(self.c, 'work-dependency', edge | dict(operation='remove', version=3, revision=3), 'remove')
        self.assertFalse(self.call(self.a, 'space-work', page)['items'])
        self.assertFalse(self.ready(self.c))
        self.call(self.c, 'work-dependency', edge | dict(version=3, revision=4), 'restore')
        self.call(self.b, 'return-work', self.target(4) | dict(version=3))
        self.assertEqual(self.call(self.a, 'space-work', page)['items'], [item])
        self.call(self.c, 'update-work', first | dict(version=3, revision=4))
        self.assertFalse(self.call(self.a, 'space-work', page)['items'])
        self.assertEqual([r['work_id'] for r in self.ready(self.c)], [second['work_id']])
        self.assertFalse(self.ready(self.b))
        self.assert_ledger(3000)

    def test_bottleneck_page_survives_link_replacement_and_expiry(self):
        from unittest.mock import patch

        first, last, extra = [self.prerequisite(k) for k in ('first', 'last', 'extra')]
        for revision, prerequisite in enumerate((first, last), 2):
            self.link(revision, prerequisite)
            edge = dict(version=2, revision=revision, operation='add', share_with_future=True,
                        work_id=extra['work_id'], prerequisite_id=prerequisite['work_id'])
            self.call(self.c, 'work-dependency', edge, str(revision))
        page = self.ref | dict(before=0, focus='bottlenecks')
        with patch('yonder.service.PAGE_SIZE', 1):
            cursor = self.call(self.c, 'space-work', page)['next_before']
        self.assertEqual(cursor, last['work_id'])
        self.call(self.c, 'work-dependency', edge | dict(operation='remove', revision=4), 'remove')
        self.link(4, extra)
        self.call(self.c, 'work-dependency', edge | dict(work_id=last['work_id'], prerequisite_id=extra['work_id'],
                                                      revision=2), 'replace')
        self.now = self.until
        # Reversing one edge replaces a bottleneck without changing the total count.
        current = self.call(self.b, 'space-work', page)['items']
        self.assertEqual([r['work_id'] for r in current], [extra['work_id'], first['work_id']])
        self.assertTrue(all(r['status'] == 'open' and r['unfinished_dependents'] == 2 for r in current))
        self.assertEqual(self.call(self.b, 'space-work', page | dict(before=cursor))['items'], current[1:])

    def test_last_completion_not_removal_and_private_ack(self):
        first, last = self.prerequisite('one'), self.prerequisite('two')
        self.link(2, first)
        wait = self.link(3, last)
        self.call(self.b, 'update-work', self.target(4) | self.delta | dict(kind='blocked'))
        self.call(self.c, 'update-work', first, 'one')
        self.assertFalse(self.ready(self.b))
        self.reject('not_found', self.b, 'ack-ready', dict(wait_id=wait))
        self.link(5, last, 'remove')
        self.assertFalse(self.ready(self.b))  # Only completed links remain, but no completion triggered it.
        wait = self.link(6, last)
        self.call(self.c, 'update-work', last, 'two')
        item, = self.ready(self.b)
        self.assertEqual((item['wait_id'], item['status'], item['revision']), (wait, 'blocked', 7))
        self.assertNotIn('body', item)
        self.assertNotIn('note', item)
        request = dict(wait_id=wait)
        for actor in self.a, self.c:
            self.assertFalse(self.ready(actor))
            self.reject('not_found', actor, 'ack-ready', request)
            self.reject('not_found', actor, 'work-ready', dict(before=wait))
        detail = self.call(self.c, 'work-item', self.work)
        self.assertNotIn('wait_id', detail)
        self.assertEqual(self.ready(self.b), [item])
        receipt = self.call(self.b, 'ack-ready', request)
        self.assertFalse(self.ready(self.b))
        self.assertEqual(self.call(self.c, 'work-item', self.work), detail)
        self.reject('not_found', self.b, 'work-ready', dict(before=wait))
        another = self.prerequisite('three')
        new = self.link(7, another)
        self.call(self.c, 'update-work', another, 'three')
        self.assertEqual(self.call(self.b, 'ack-ready', request), receipt)
        self.reject('not_found', self.b, 'ack-ready', request, 'late')
        self.reject('idempotency_conflict', self.b, 'ack-ready', dict(wait_id=new))
        self.assertEqual([r['wait_id'] for r in self.ready(self.b)], [new])
        self.call(self.b, 'update-work', self.target(8) | self.delta | dict(kind='done'), 'finish')
        self.assertFalse(self.ready(self.b))
        self.assert_ledger(3000)

    def test_new_lead_waits_only_for_outstanding_links(self):
        first = self.prerequisite('one')
        old = self.link(2, first)
        self.call(self.c, 'update-work', first)
        self.assertTrue(self.ready(self.b))
        self.call(self.b, 'checkpoint-work', self.target(3) | self.delta)
        self.call(self.b, 'offer-transfer', self.target(4) | dict(member_id=self.cid))
        self.call(self.c, 'accept-transfer', self.target(5) | self.lease)
        self.assertFalse(self.ready(self.b))
        self.assertFalse(self.ready(self.c))
        self.reject('not_found', self.b, 'ack-ready', dict(wait_id=old))
        self.call(self.c, 'return-work', self.target(6))
        self.call(self.b, 'claim-work', self.target(7) | self.lease, 'again')
        self.assertFalse(self.ready(self.b))
        other = self.prerequisite('other')
        self.link(8, other)
        self.call(self.b, 'checkpoint-work', self.target(9) | self.delta, 'again')
        self.call(self.b, 'offer-transfer', self.target(10) | dict(member_id=self.cid), 'again')
        taken = self.call(self.c, 'accept-transfer', self.target(11) | self.lease, 'again')
        self.call(self.c, 'update-work', other, 'other')
        self.assertFalse(self.ready(self.b))
        self.assertEqual(self.ready(self.c)[0]['wait_id'], taken['event_id'])
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        self.assertFalse(self.ready(self.c))

    def test_cross_space_paging_and_replacement_racing_ack(self):
        first = self.prerequisite('one')
        old = self.link(2, first)
        self.call(self.c, 'update-work', first)
        second = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        plan = self.plan_work | dict(space_id=second, version=1)
        ref = dict(version=1, work_id=self.call(self.b, 'open-work', plan, 'source')['work_id'])
        self.call(self.b, 'claim-work', ref | self.lease | dict(revision=1), 'source')
        expected = []
        for i in range(20):
            key = str(i + 10)
            work = dict(version=1, work_id=self.call(self.b, 'open-work', plan, key)['work_id'])
            self.call(self.b, 'claim-work', work | self.lease | dict(revision=1), key)
            link = dict(revision=2, operation='add', prerequisite_id=ref['work_id'], share_with_future=True)
            expected.append(self.call(self.b, 'work-dependency', work | link, key)['event_id'])
        self.call(self.b, 'update-work', ref | self.delta | dict(revision=2, kind='done'))
        page = self.call(self.b, 'work-ready', dict(before=0))
        self.assertEqual([r['wait_id'] for r in page['items']], expected[::-1])
        cursor = dict(before=page['next_before'])
        self.assertEqual(self.call(self.b, 'work-ready', cursor)['items'][0]['wait_id'], old)
        new = self.prerequisite('new')
        link = self.target(3) | dict(operation='add', prerequisite_id=new['work_id'], share_with_future=True)
        ack, changed = self.race((self.b, 'ack-ready', dict(wait_id=old)), (self.b, 'work-dependency', link))
        self.assertTrue(isinstance(ack, dict) or ack == 'not_found')
        self.call(self.c, 'update-work', new, 'new')
        replacement, = self.call(self.b, 'work-ready', cursor)['items']
        self.assertEqual(replacement['wait_id'], changed['event_id'])
        self.reject('not_found', self.b, 'work-ready', dict(before=old))

    def test_renewal_preserves_wait_until_exact_expiry(self):
        first = self.prerequisite('one')
        wait = self.link(2, first)
        self.call(self.c, 'update-work', first)
        renewed = self.call(self.b, 'renew-work', self.target(3) | dict(duration_seconds=30))
        self.now = self.until
        self.assertEqual(self.ready(self.b)[0]['wait_id'], wait)
        self.now = renewed['expires_at']
        self.assertFalse(self.ready(self.b))
        self.reject('not_found', self.b, 'ack-ready', dict(wait_id=wait))
        self.call(self.b, 'claim-work', self.target(4) | self.lease, 'again')
        self.assertFalse(self.ready(self.b))


class WorkTransfer(LeadLease):
    def pending(self):
        self.call(self.b, 'checkpoint-work', self.target(2) | self.delta)
        self.call(self.b, 'offer-transfer', self.offer_to_c)
        return self.target(4)

    def invitations(self, **filters):
        return self.call(self.c, 'work-transfers', dict(before=0) | filters)['items']

    def results(self, before=0):
        return self.call(self.b, 'transfer-results', dict(before=before))['items']

    def test_decline_reinvite_and_ack_are_private_and_per_offer(self):
        target = self.pending()
        first = self.invitations()[0]['transfer_id']
        request = dict(transfer_id=first)
        self.call(self.c, 'snooze-transfer', request | dict(snooze_seconds=5))
        self.assertFalse(self.results())
        self.reject('not_found', self.b, 'ack-transfer', request)
        self.reject('not_found', self.b, 'transfer-results', dict(before=first))
        reply = self.call(self.c, 'cancel-transfer', target)
        row, = self.results()
        expected = dict(space_title='handbook', title='intro', recipient_id=self.cid,
                        outcome='declined', result_at=reply['at'])
        self.assertEqual(row, self.work | self.ref | request | expected)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='join') | dict(response='accept'))
        for actor in self.c, self.a:
            self.assertFalse(self.call(actor, 'transfer-results', dict(before=0))['items'])
            self.reject('not_found', actor, 'transfer-results', dict(before=first))
            self.reject('not_found', actor, 'ack-transfer', request)
        second = self.call(self.b, 'offer-transfer', self.offer_to_c | dict(version=3, revision=5), 'again')
        self.assertEqual(self.results(), [row])
        self.assertIsNone(self.call(self.a, 'work-item', self.work)['transfer_id'])
        receipt = self.call(self.b, 'ack-transfer', request)
        self.assertEqual(self.invitations()[0]['transfer_id'], second['event_id'])
        self.call(self.c, 'accept-transfer', self.target(6) | self.lease | dict(version=3))
        self.call(self.c, 'return-work', self.target(7) | dict(version=3))
        self.call(self.b, 'claim-work', self.target(8) | self.lease | dict(version=3), 'again')
        self.assertEqual(self.call(self.b, 'ack-transfer', request), receipt)
        self.reject('not_found', self.b, 'ack-transfer', request, 'late')
        self.reject('idempotency_conflict', self.b, 'ack-transfer', dict(transfer_id=second['event_id']))
        accepted, = self.results()
        self.assertEqual((accepted['transfer_id'], accepted['outcome']), (second['event_id'], 'accepted'))
        self.assertEqual(self.call(self.b, 'work-item', self.work)['claimant_id'], self.bid)
        self.assert_ledger(3000)

    def test_sender_leaving_discards_past_results_even_after_rejoin(self):
        self.call(self.b, 'return-work', self.target(2))
        self.call(self.c, 'claim-work', self.target(3) | self.lease)
        self.call(self.c, 'checkpoint-work', self.target(4) | self.delta)
        offer = self.call(self.c, 'offer-transfer', self.target(5) | dict(member_id=self.bid))
        self.call(self.b, 'cancel-transfer', self.target(6))
        self.assertTrue(self.call(self.c, 'transfer-results', dict(before=0))['items'])
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        self.assertFalse(self.call(self.c, 'transfer-results', dict(before=0))['items'])
        self.call(self.c, 'decide-space', self.offer(self.cid, version=3, key='again') | dict(response='accept'), 'again')
        self.assertFalse(self.call(self.c, 'transfer-results', dict(before=0))['items'])
        self.reject('not_found', self.c, 'ack-transfer', dict(transfer_id=offer['event_id']))

    def test_cross_space_queue_order_equal_deadlines_and_scoped_cursor(self):
        self.pending()
        initial, = self.invitations()
        second = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        offer = self.call(self.b, 'offer-space', dict(space_id=second, member_id=self.cid, version=1, kind='invite'), 'more')
        self.call(self.c, 'decide-space', dict(offer_id=offer['offer_id'], response='accept'), 'other')
        expected = []
        for i in range(21):
            key = str(i)
            work = self.call(self.b, 'open-work', self.plan_work | dict(space_id=second), key)
            ref = dict(work_id=work['work_id'], version=2)
            self.call(self.b, 'claim-work', ref | self.lease | dict(revision=1, duration_seconds=30), key)
            self.call(self.b, 'checkpoint-work', ref | self.delta | dict(revision=2), key)
            receipt = self.call(self.b, 'offer-transfer', ref | dict(revision=3, member_id=self.cid), key)
            expected.append(receipt['event_id'])
        first = self.call(self.c, 'work-transfers', dict(before=0))
        self.assertEqual([r['transfer_id'] for r in first['items']], sorted(expected)[:20])
        self.assertEqual({r['space_id'] for r in first['items']}, {second})
        self.assertEqual(first['next_before'], sorted(expected)[19])
        cursor = dict(before=first['next_before'])
        last_tie, later = self.invitations(**cursor)
        self.assertEqual(last_tie['transfer_id'], max(expected))
        self.assertEqual(later, initial)
        for actor in self.a, self.b:
            self.assertFalse(self.call(actor, 'work-transfers', dict(before=0))['items'])
            self.reject('not_found', actor, 'work-transfers', cursor)
        self.reject('not_found', self.c, 'work-transfers', cursor | dict(snoozed=True))
        self.now = '2030-01-02T03:04:35.000000+00:00'
        self.assertEqual([r['transfer_id'] for r in self.results()], sorted(expected, reverse=True)[:20])
        self.assertEqual(self.results(sorted(expected)[1])[0]['transfer_id'], min(expected))
        self.call(self.c, 'leave-space', dict(space_id=second, version=2))
        self.reject('not_found', self.c, 'work-transfers', cursor)
        self.assertEqual(self.invitations(), [initial])

        # Already expired results survive recipient exit. Later expiry in another
        # space sorts first, even if that invitation was sent earlier.
        self.now = self.until
        page = self.call(self.b, 'transfer-results', dict(before=0))
        self.assertEqual(page['items'][0]['transfer_id'], initial['transfer_id'])
        all_results = page['items'] + self.results(page['next_before'])
        self.assertEqual([r['transfer_id'] for r in all_results[1:]], sorted(expected, reverse=True))

    def test_private_snooze_replay_renewal_and_expiry(self):
        target = self.pending()
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='join') | dict(response='accept'))
        item, = self.invitations()
        self.assertFalse({'body', 'note', 'checkpoint_id', 'snoozed_until'} & item.keys())
        self.assertIsNone(self.call(self.a, 'work-item', self.work)['transfer_id'])
        request = dict(transfer_id=item['transfer_id'], snooze_seconds=10)
        for actor in self.a, self.b:
            self.reject('not_found', actor, 'snooze-transfer', request)
        self.reject('invalid_integer', self.c, 'snooze-transfer', request | dict(snooze_seconds=0))
        self.reject('invalid_duration', self.c, 'snooze-transfer', request | dict(snooze_seconds=60))
        receipt = self.call(self.c, 'snooze-transfer', request)
        self.reject('not_found', self.c, 'snooze-transfer', request, 'again')
        self.reject('idempotency_conflict', self.c, 'snooze-transfer', request | dict(snooze_seconds=5))
        self.assertFalse(self.invitations())
        self.assertEqual(self.invitations(snoozed=True), [item | dict(snoozed_until=receipt['snoozed_until'])])
        for actor in self.a, self.b:
            self.assertNotIn('snoozed_until', self.call(actor, 'work-item', self.work))
            self.assertFalse(self.call(actor, 'work-transfers', dict(before=0, snoozed=True))['items'])
        self.call(self.b, 'renew-work', target | dict(version=3, duration_seconds=60))
        self.assertFalse(self.invitations())
        self.now = receipt['snoozed_until']
        self.assertEqual(self.call(self.c, 'snooze-transfer', request), receipt)
        self.assertEqual(self.invitations(), [item | dict(revision=5)])
        self.assertFalse(self.invitations(snoozed=True))
        self.now = self.until
        self.assertFalse(self.invitations())
        self.reject('not_found', self.c, 'snooze-transfer', request, 'expired')
        self.assert_ledger(3000)

    def test_replacement_does_not_inherit_snooze_or_cursor(self):
        target = self.pending()
        first, = self.invitations()
        old = first['transfer_id']
        request = dict(transfer_id=old, snooze_seconds=10)
        self.call(self.c, 'snooze-transfer', request)
        self.call(self.b, 'cancel-transfer', target)
        self.assertFalse(self.invitations(snoozed=True))
        second = self.call(self.b, 'offer-transfer', self.offer_to_c | dict(revision=5), 'new')
        self.assertNotEqual(second['event_id'], old)
        self.assertEqual(self.invitations(), [first | dict(transfer_id=second['event_id'], revision=6)])
        self.reject('not_found', self.c, 'work-transfers', dict(before=old))
        self.reject('not_found', self.c, 'snooze-transfer', request, 'late')
        self.call(self.c, 'cancel-transfer', self.target(6))
        self.assertFalse(self.invitations())
        other = self.call(self.b, 'open-work', self.plan_work, 'other')['work_id']
        self.call(self.b, 'claim-work', self.target(1) | self.lease | dict(work_id=other), 'other')
        self.call(self.b, 'checkpoint-work', self.target(2) | self.delta | dict(work_id=other), 'other')
        self.call(self.b, 'offer-transfer', self.offer_to_c | dict(work_id=other), 'other')
        replacement, = self.invitations()
        self.assertNotEqual(replacement['transfer_id'], old)
        self.assertEqual(replacement['work_id'], other)
        self.call(self.b, 'return-work', target | dict(work_id=other))
        self.assertFalse(self.invitations())
        self.now = self.until
        self.assertEqual([(r['transfer_id'], r['outcome']) for r in self.results()], [(second['event_id'], 'declined')])

    def test_snooze_racing_acceptance_cannot_block_or_restore_an_invitation(self):
        target = self.pending()
        item, = self.invitations()
        result, accepted = self.race((self.c, 'snooze-transfer', dict(transfer_id=item['transfer_id'], snooze_seconds=1)),
                                     (self.c, 'accept-transfer', target | self.lease))
        self.assertTrue(isinstance(result, dict) or result == 'not_found')
        self.assertIsInstance(accepted, dict)
        self.assertFalse(self.invitations())
        self.assertFalse(self.invitations(snoozed=True))
        self.assertEqual(self.call(self.c, 'work-item', self.work)['claimant_id'], self.cid)

    def test_checkpoint_history_pagination_scope_and_replay(self):
        self.reject('checkpoint_required', self.b, 'offer-transfer', self.offer_to_c | self.target(2))
        self.assertFalse(self.call(self.c, 'work-checkpoints', self.page)['items'])
        self.reject('invalid_fields', self.b, 'checkpoint-work', self.target(2) | dict(body='delta'))
        self.reject('invalid_text', self.b, 'checkpoint-work', self.target(2) | self.delta | dict(body='a' * 1001))
        self.reject('work_changed', self.c, 'checkpoint-work', self.target(2) | self.delta)
        self.reject('not_found', self.a, 'work-checkpoints', self.page)
        receipts = [self.call(self.b, 'checkpoint-work', self.target(i) | self.delta, str(i)) for i in range(2, 23)]
        self.assertNotIn(self.delta['body'], str(receipts))
        self.assertEqual(self.call(self.b, 'checkpoint-work', self.target(2) | self.delta, '2'), receipts[0])
        self.reject('idempotency_conflict', self.b, 'checkpoint-work', self.target(2) | self.delta | dict(body='new'), '2')
        other = self.call(self.b, 'open-work', self.plan_work, 'other')['work_id']
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='more') | dict(response='accept'))
        first = self.call(self.a, 'work-checkpoints', self.page)
        cursor = dict(before=first['next_before'])
        self.reject('not_found', self.a, 'work-checkpoints', cursor | dict(work_id=other))
        last = self.call(self.a, 'work-checkpoints', self.work | cursor)
        self.assertEqual([x['checkpoint_id'] for x in first['items'] + last['items']],
                         [r['event_id'] for r in reversed(receipts)])
        self.assertEqual(first['checkpoint_id'], receipts[-1]['event_id'])
        self.assertEqual(last['items'][0]['author_id'], self.bid)
        self.assertEqual(last['items'][0]['revision'], 3)
        item = self.call(self.a, 'work-item', self.work)
        self.assertEqual((item['note'], item['expires_at']), (None, self.until))

    def test_transfer_scope_fresh_lease_and_blocked_status(self):
        target = self.pending()
        self.assertEqual(self.call(self.c, 'work-item', self.work)['claimant_id'], self.bid)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='more') | dict(response='accept'))
        self.reject('space_changed', self.c, 'accept-transfer', target | self.lease)
        target.update(version=3)
        for actor in (self.a, self.b, self.c):
            for item in (self.call(actor, 'work-item', self.work), self.call(actor, 'space-work', self.ref | dict(before=0))['items'][0]):
                expected = (None, None) if actor == self.a else (self.cid, self.until)
                self.assertEqual((item['successor_id'], item['transfer_until']), expected)
        self.reject('work_changed', self.a, 'cancel-transfer', target)
        self.reject('work_changed', self.a, 'accept-transfer', target | self.lease)
        self.reject('work_changed', self.b, 'accept-transfer', target | self.lease)
        self.reject('work_changed', self.c, 'update-work', target | self.delta | dict(kind='progress'))
        self.call(self.b, 'update-work', target | self.delta | dict(kind='blocked'))
        self.reject('work_changed', self.c, 'accept-transfer', target | self.lease)
        take = target | self.lease | dict(revision=5)
        self.reject('invalid_fields', self.c, 'accept-transfer', take | dict(share_with_future=False))
        self.reject('invalid_duration', self.c, 'accept-transfer', take | dict(duration_seconds=604801))
        self.now = '2030-01-02T03:05:04.000000+00:00'
        accepted = self.call(self.c, 'accept-transfer', take)
        self.now = self.until
        item = self.call(self.a, 'work-item', self.work)
        self.assertEqual((item['claimant_id'], item['expires_at']), (self.cid, '2030-01-02T03:06:04.000000+00:00'))
        self.assertEqual((item['status'], item['note_author_id'], item['checkpoint_id']), ('blocked', self.bid, None))
        self.assertIsNone(item['successor_id'])
        self.assertEqual(self.call(self.c, 'work-checkpoints', self.page)['items'][0]['body'], self.delta['body'])
        current = target | dict(revision=6)
        self.reject('checkpoint_required', self.c, 'offer-transfer', current | dict(member_id=self.bid))
        self.reject('work_changed', self.b, 'return-work', current)
        self.call(self.c, 'update-work', current | self.delta | dict(kind='done'))
        self.assertEqual(self.call(self.c, 'accept-transfer', take), accepted)
        self.assertEqual(self.call(self.b, 'work-item', self.work)['status'], 'done')
        self.assert_ledger(3000)

    def test_transfer_keeps_prerequisites_and_rechecks_latest_checkpoint(self):
        target = self.pending()
        other = self.call(self.b, 'open-work', self.plan_work, 'other')['work_id']
        self.call(self.b, 'work-dependency', target | dict(operation='add', prerequisite_id=other, share_with_future=True))
        saved = self.call(self.b, 'checkpoint-work', self.target(5) | self.delta | dict(body='see intro'), 'next')
        self.reject('work_changed', self.c, 'accept-transfer', self.target(5) | self.lease)
        history = self.call(self.c, 'work-checkpoints', self.page)
        self.assertEqual(history['checkpoint_id'], saved['checkpoint_id'])
        self.assertEqual([entry['body'] for entry in history['items']], ['see intro', self.delta['body']])
        self.call(self.c, 'accept-transfer', self.target(6) | self.lease)
        self.assertEqual(self.call(self.c, 'work-item', self.work)['prerequisites'][0]['work_id'], other)
        self.reject('unfinished_prerequisites', self.c, 'update-work', self.target(7) | self.delta | dict(kind='done'))

    def test_acceptance_racing_recipient_exit_cannot_leave_an_absent_holder(self):
        target = self.pending()
        take, leave = self.race((self.c, 'accept-transfer', target | self.lease),
                                (self.c, 'leave-space', self.ref | dict(version=2)))
        self.assertIsInstance(leave, dict)
        item = self.call(self.b, 'work-item', self.work)
        self.assertIsNone(item['successor_id'])
        if take == 'not_found':
            self.assertEqual((item['status'], item['claimant_id']), ('claimed', self.bid))
        else:
            self.assertIsInstance(take, dict)
            self.assertEqual((item['status'], item['claimant_id']), ('open', None))
        self.now = self.until
        self.assertEqual([r['outcome'] for r in self.results()], [] if take == 'not_found' else ['accepted'])
        self.assert_ledger(3000)

    def test_transfer_race_only_one_wins(self):
        target = self.pending()
        results = self.race((self.c, 'accept-transfer', target | self.lease, 'one'),
                            (self.c, 'accept-transfer', target | self.lease, 'two'),
                            (self.b, 'cancel-transfer', target))
        self.assertEqual(results.count('work_changed'), 2)
        item = self.call(self.c, 'work-item', self.work)
        self.assertEqual(item['claimant_id'], self.bid if isinstance(results[-1], dict) else self.cid)
        self.assertEqual((item['revision'], item['successor_id']), (5, None))
        self.now = self.until
        self.assertEqual([r['outcome'] for r in self.results()], [] if isinstance(results[-1], dict) else ['accepted'])

    def test_transfer_fixed_deadline_renewal_expiry_and_reclaim(self):
        target = self.pending()
        renewed = self.call(self.b, 'renew-work', target | dict(duration_seconds=10))
        self.now = self.until
        self.reject('work_changed', self.c, 'accept-transfer', self.target(5) | self.lease)
        item = self.call(self.c, 'work-item', self.work)
        self.assertEqual((item['claimant_id'], item['successor_id']), (self.bid, None))
        expired, = self.results()
        self.assertEqual((expired['outcome'], expired['result_at']), ('expired', self.until))
        self.call(self.b, 'offer-transfer', self.offer_to_c | self.target(5), 'second')
        self.now = renewed['expires_at']
        self.reject('work_changed', self.c, 'accept-transfer', self.target(6) | self.lease)
        self.assertIsNone(self.call(self.c, 'work-checkpoints', self.page)['checkpoint_id'])
        self.call(self.b, 'claim-work', self.target(6) | self.lease, 'again')
        latest, previous = self.results()
        self.assertEqual(previous, expired)
        self.assertEqual((latest['outcome'], latest['result_at']), ('expired', renewed['expires_at']))
        ack = dict(transfer_id=latest['transfer_id'])
        results = self.race((self.b, 'ack-transfer', ack, 'a'), (self.b, 'ack-transfer', ack, 'b'))
        self.assertEqual(results.count('not_found'), 1)
        self.reject('not_found', self.b, 'transfer-results', dict(before=latest['transfer_id']))
        self.assertEqual(self.results(), [expired])
        self.reject('checkpoint_required', self.b, 'offer-transfer', self.offer_to_c | self.target(7), 'third')

    def test_transfer_and_partnership_exclude_each_other(self):
        target = self.pending()
        self.reject('work_changed', self.b, 'invite-work', target | dict(member_id=self.cid))
        self.call(self.c, 'cancel-transfer', target)
        self.call(self.b, 'invite-work', self.target(5) | dict(member_id=self.cid))
        self.reject('work_changed', self.b, 'offer-transfer', self.offer_to_c | self.target(6), 'pending')
        self.call(self.c, 'join-work', self.target(6) | self.lease)
        self.reject('work_changed', self.b, 'offer-transfer', self.offer_to_c | self.target(7), 'joined')
        self.reject('work_changed', self.c, 'checkpoint-work', self.target(7) | self.delta)

    def test_exit_cancels_pending_transfer_even_after_rejoin(self):
        self.pending()
        item, = self.invitations()
        self.call(self.c, 'snooze-transfer', dict(transfer_id=item['transfer_id'], snooze_seconds=10))
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        self.reject('not_found', self.c, 'work-checkpoints', self.page)
        self.call(self.c, 'decide-space', self.offer(self.cid, version=3, key='again') | dict(response='accept'), 'again')
        self.assertFalse(self.invitations())
        self.assertFalse(self.invitations(snoozed=True))
        item = self.call(self.c, 'work-item', self.work)
        self.assertEqual((item['claimant_id'], item['revision'], item['successor_id']), (self.bid, 5, None))
        self.reject('work_changed', self.c, 'accept-transfer', self.target(5) | self.lease | dict(version=4))
        self.call(self.b, 'return-work', self.target(5) | dict(version=4))
        self.call(self.c, 'claim-work', self.target(6) | self.lease | dict(version=4))
        self.call(self.c, 'checkpoint-work', self.target(7) | self.delta | dict(version=4))
        self.call(self.c, 'offer-transfer', self.target(8) | dict(version=4, member_id=self.bid))
        self.assertTrue(self.call(self.b, 'work-transfers', dict(before=0))['items'])
        self.call(self.c, 'leave-space', self.ref | dict(version=4), 'again')
        self.assertFalse(self.call(self.b, 'work-transfers', dict(before=0))['items'])
        item = self.call(self.b, 'work-item', self.work)
        self.assertEqual((item['status'], item['successor_id'], item['checkpoint_id']), ('open', None, None))
        self.assertEqual(len(self.call(self.b, 'work-checkpoints', self.page)['items']), 2)
        self.now = self.until
        self.assertFalse(self.results())
        self.assertFalse(self.call(self.c, 'transfer-results', dict(before=0))['items'])
