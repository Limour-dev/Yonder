from tests.contracts import ContractCase, DURATION, OPTIONS, at
from tests.guild import POST, key_hash
from yonder.store import backup


ALLOW = {'allow_subcontract': True}


class Subcontract(ContractCase):
    # Paying the child leaves B above the stop line; losing the parent deposit crosses it.
    policy = dict(asset_limit_g=750, gift_threshold_g=900)

    def start(self, options=DURATION):
        self.call(self.c, 'join', self.invitation())
        self.start_contract(options | ALLOW)
        self.link = {'parent_attempt_id': self.ref['attempt_id']}
        self.child = POST | self.link | {'reward_g': 200, 'deposit_g': 50}

    def test_tree_shortage_is_rechecked_but_does_not_block_private_stakes(self):
        self.start()
        self.assertFalse(self.claim['jury_ready'])
        self.assertEqual(self.show()['terms']['arbitration']['draw'], 'volunteer-pool-v1')
        for actor in (self.a, self.b, self.c):
            self.call(actor, 'volunteer-jury')
        # The target could make three only by judging their own work.
        self.add_jury(2)
        target = self.read(self.c, 'me')['member_id']
        post = self.child | dict(target_member_id=target)
        receipt = self.call(self.b, 'post', post)
        self.assertFalse(receipt['jury_ready'])
        task = dict(task_id=receipt['task_id'])
        view = self.read(self.c, 'show', **task)
        self.assertTrue(view['eligible_to_take'])
        self.assertFalse(view['jury_ready'])
        extra, = self.add_jury(1).values()
        self.assertTrue(self.read(self.c, 'show', **task)['jury_ready'])
        self.assertEqual(self.call(self.b, 'post', post), receipt)
        self.call(extra, 'withdraw-jury')
        take = self.call(self.c, 'take', task | dict(version=1))
        self.assertFalse(take['jury_ready'])
        work = dict(attempt_id=take['attempt_id'])
        self.reject('invalid_text', self.c, 'submit', work | dict(body='yonder:hpke:v1:test'))
        self.call(self.c, 'submit', work | dict(body='private'))
        dispute = self.call(self.b, 'dispute', work | dict(body='incomplete'))
        self.assertEqual(dispute['case_id'], dispute['event_id'])
        self.assertFalse(self.read(self.c, 'show', **task)['arbitration']['panel_formed'])
        self.assertNotIn('submission', self.read(self.a, 'show', **task))
        self.call(self.b, 'submit', self.ref | dict(body='parent delivery'))
        self.call(self.a, 'accept', self.ref)
        self.now = at(259200)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.read(self.c, 'show', **task)['closing']['worker_reward_g'], 0)
        self.assert_ledger(6000)

    def test_child_jurors_cannot_join_sibling_delegate_or_fund_reopened_root(self):
        self.start()
        jury = self.add_jury()
        juror, first = next(iter(jury.items()))
        sibling = dict(task_id=self.call(self.b, 'post', self.child, 'sibling')['task_id'])
        task = dict(task_id=self.call(self.b, 'post', self.child)['task_id'])
        work = dict(attempt_id=self.call(self.c, 'take', task | dict(version=1))['attempt_id'])
        self.call(self.c, 'submit', work | dict(body='child private'))
        case = self.call(self.b, 'dispute', work | dict(body='incomplete'))
        self.call(first, 'vote', work | dict(case_id=case['case_id'], publisher_refund_g=0, body='complete'))
        self.assertNotIn('submission', self.read(first, 'show', **task))
        self.reject('forbidden', self.b, 'delegate', self.ref | dict(agent_id=juror, permission='submit', duration_seconds=5))
        self.assertFalse(self.read(first, 'show', **sibling)['eligible_to_take'])
        self.reject('forbidden', first, 'take', sibling | dict(version=1))
        self.call(self.b, 'abandon', self.ref | dict(body='parent failed'))
        self.add_jury(1)  # enough for public backing even excluding first
        restored = self.path.parent / 'disputed-child'
        backup(self.path, restored)
        self.path = restored
        view = self.read(first, 'show', **self.task)
        self.assertFalse(view['eligible_to_take'] or view['sponsorship_open'])
        sponsor = self.task | dict(version=2, amount_g=10)
        self.reject('state_changed', first, 'sponsor', sponsor)
        self.reject('forbidden', first, 'take', self.take | dict(version=2))
        proposal = work | dict(publisher_refund_g=0)
        offer = self.call(self.b, 'propose', proposal | dict(after_id=case['event_id']))
        self.call(self.c, 'settle', proposal | dict(offer_id=offer['event_id']))
        self.assertTrue(self.read(first, 'show', **self.task)['eligible_to_take'])
        self.call(first, 'sponsor', sponsor)
        self.assert_ledger(7000)

    def test_sibling_take_and_child_dispute_cannot_give_one_member_both_roles(self):
        self.start()
        jury = self.add_jury()
        first = next(iter(jury.values()))
        sibling = self.call(self.b, 'post', self.child, 'sibling')
        task = dict(task_id=self.call(self.b, 'post', self.child)['task_id'])
        work = dict(attempt_id=self.call(self.c, 'take', task | dict(version=1))['attempt_id'])
        self.call(self.c, 'submit', work | dict(body='private'))
        taken, dispute = self.race((first, 'take', dict(task_id=sibling['task_id'], version=1)),
                                   (self.b, 'dispute', work | dict(body='incomplete')))
        self.assertEqual(dispute['case_id'], dispute['event_id'])
        seated = self.read(self.b, 'show', **task)['arbitration']['panel_formed']
        if seated:
            self.assertEqual(taken, 'forbidden')
        else:
            self.assertEqual(taken['state'], 'working')
        self.assertEqual('submission' in self.read(first, 'show', **task), seated)
        self.assert_ledger(6000)

    def test_subcontract_requires_both_parties_consent(self):
        for value in (1, False, 'true'):
            self.reject('invalid_fields', self.a, 'post', POST | {'allow_subcontract': value})
        allowed = self.call(self.a, 'post', POST | ALLOW, 'allowed')
        denied = self.call(self.a, 'post', POST)
        take = {'task_id': denied['task_id'], 'version': 1}
        self.reject('state_changed', self.b, 'take', take | ALLOW)
        self.reject('state_changed', self.b, 'take', take | {'task_id': allowed['task_id']})
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        claim = self.call(self.b, 'take', take)
        self.reject('state_changed', self.b, 'post', POST | {'parent_attempt_id': claim['attempt_id']})
        self.assert_ledger(2000)

    def test_only_current_worker_can_fund_from_available_balance(self):
        self.start()
        self.reject('not_found', self.c, 'show', self.task)
        for actor in (self.a, self.b):
            self.assertEqual(self.call(actor, 'show', self.task)['can_subcontract'], actor == self.b)
        self.reject('invalid_text', self.b, 'post', POST | {'parent_attempt_id': None})
        self.reject('not_found', self.b, 'post', POST | {'parent_attempt_id': self.task['task_id']})
        for actor in (self.a, self.c):
            self.reject('forbidden', actor, 'post', self.child, 'unauthorized-child')
        self.reject('insufficient_funds', self.b, 'post', self.child | {'reward_g': 901})
        self.assertEqual(self.call(self.a, 'list', self.link | {'before': 0})['items'], [])
        receipts = self.race(*[(self.b, 'post', self.child)] * 4)
        self.assertEqual(receipts, [receipts[0]] * 4)
        self.assertEqual(receipts[0]['parent_attempt_id'], self.ref['attempt_id'])
        self.reject('idempotency_conflict', self.b, 'post', self.child | {'parent_attempt_id': '0' * 32})
        row = self.call(self.a, 'show', self.task)
        self.assertEqual((row['reward_g'], row['deadline_at']), (500, at(60)))
        self.assert_assets(self.a, 500, frozen=500, escrow=500, giftable=100)
        self.assert_assets(self.b, 700, frozen=300, escrow=300, giftable=100)
        self.assert_ledger(3000)

    def test_execution_clock_includes_child_publication_not_later_child_activity(self):
        self.start(OPTIONS)
        self.check_backdated_child(at(0, -1))
        self.now = at(10)
        older = self.call(self.b, 'post', self.child | DURATION)
        self.now = at(20)
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        self.check_backdated_child(at(20, -1))
        self.now = at(30)
        posted = self.call(self.b, 'post', self.child, 'second')
        # Reopening an older child writes another contract row, not a new publication.
        self.now = at(31)
        take = self.call(self.c, 'take', DURATION | dict(task_id=older['task_id'], version=1))
        self.call(self.c, 'abandon', dict(attempt_id=take['attempt_id'], body='child note'))
        self.check_backdated_child(at(30, -1))
        self.assertEqual(self.call(self.b, 'post', self.child, 'second'), posted)
        for action, data in [('extend', self.ref | dict(add_deposit_g=200)),
                             ('submit', self.ref | dict(body='work')), ('abandon', self.ref | dict(body='note'))]:
            with self.subTest(action=action):
                self.reject('clock_error', self.b, action, data, 'backdated')
        self.now = at(30)
        self.assertTrue(self.read(self.b, 'show', **self.task)['can_subcontract'])
        self.call(self.b, 'post', self.child, 'backdated')
        self.call(self.b, 'submit', self.ref | dict(body='work'), 'backdated')
        self.assert_ledger(3000)

    def check_backdated_child(self, when):
        self.now = when
        show = self.read(self.b, 'show', **self.task)
        self.assertFalse(show['can_subcontract'] or show['can_abandon'])
        self.assertNotIn('next_extension', show)
        self.reject('clock_error', self.b, 'post', self.child, 'backdated')

    def test_restored_child_post_competes_with_submission_abandonment_and_timeout(self):
        self.start()
        self.replacement = key_hash()
        self.call(self.replacement, 'join', self.invitation())
        self.now = at(30)
        self.original_child = self.call(self.b, 'post', self.child, 'original')
        operations = ((self.b, 'post', self.child), (self.b, 'submit', self.ref | dict(body='work')),
                      (self.b, 'abandon', self.ref | dict(body='note')), (None, 'scan'))
        original = self.path
        for delta in (-1, 0, 1):
            for first in (None, *operations):
                name = first[1] if first else 'race'
                with self.subTest(delta=delta, first=name):
                    self.path = original.parent / f'{delta}-{name}'
                    backup(original, self.path)
                    self.now = at(60, delta)
                    self.compete_for_parent(operations, first, delta >= 0)

    def compete_for_parent(self, operations, first, due):
        self.assertEqual(self.read(self.b, 'show', **self.task)['can_subcontract'], not due)
        if first:
            if first[1] == 'scan':
                self.assertEqual(self.call(*first), int(due))
            elif due:
                self.reject('expired', *first)  # even a rejected child can trigger timeout
            else:
                receipt = self.call(*first)
        post, submit, abandon, scan = results = self.race(*operations)
        if due:
            self.assertEqual(results[:3], ['expired'] * 3)
            self.assertIn(scan, (0,) if first else (0, 1))
        else:
            self.assertEqual(scan, 0)
            self.assertEqual([submit, abandon].count('state_changed'), 1)
            if first and first[1] != 'scan':
                self.assertEqual(results[operations.index(first)], receipt)
                if first[1] != 'post':
                    self.assertEqual(post, 'state_changed')
        children = [self.original_child]
        if isinstance(post, dict):
            self.assertEqual(post['parent_attempt_id'], self.ref['attempt_id'])
            children.insert(0, post)
        else:
            self.assertEqual(post, 'expired' if due else 'state_changed')
        query = self.link | dict(before=0)
        postings = self.read(self.b, 'postings', **query)
        self.assertEqual([p['task_id'] for p in postings['items']], [p['task_id'] for p in children])
        funded = 200 * len(children)
        submitted = isinstance(submit, dict)
        parent = self.show()
        self.assertEqual((parent['state'], parent['version'], parent['reward_g']),
                         ('submitted', 1, 500) if submitted else ('open', 2, 600))
        # One microsecond left rounds the unused part of the deposit down to zero.
        record = self.read(self.b, 'attempt', **self.ref)
        self.assertEqual(record['state'], 'submitted' if submitted else 'timed_out' if due else 'abandoned')
        frozen = funded + (100 if submitted else 0)
        self.assert_assets(self.b, 900 - funded, frozen=funded + 100, escrow=frozen, giftable=100)
        self.assert_assets(self.a, 500, frozen=500, escrow=parent['reward_g'], giftable=100)
        self.assert_ledger(4000)

        restored = self.path.with_name(self.path.name + '-restored')
        backup(self.path, restored)
        self.path = restored
        self.now = at(61)
        if submitted:
            self.call(self.a, 'accept', self.ref)
        else:
            self.check_replacement(children[0], query)
        self.assertEqual(self.race(*operations), results[:3] + [0])
        self.assertEqual(self.call(self.b, 'post', self.child, 'original'), self.original_child)
        if submitted:
            self.assert_assets(self.b, 1500 - funded, frozen=funded, escrow=funded, giftable=600)
        else:
            self.assert_assets(self.b, 900 - funded, frozen=funded - 100, escrow=funded - 200)
        self.assert_ledger(4000)

    def check_replacement(self, child, query):
        new = self.call(self.replacement, 'take', self.take | dict(version=2))
        current = dict(parent_attempt_id=new['attempt_id'], before=0)
        self.reject('forbidden', self.replacement, 'post', self.child)
        self.assertEqual(self.read(self.replacement, 'list', **current)['items'], [])
        task = dict(task_id=child['task_id'])
        taken = self.call(self.c, 'take', task | dict(version=1))
        ref = dict(attempt_id=taken['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='private child work'))
        self.reject('not_found', self.replacement, 'show', task)
        self.reject('forbidden', self.replacement, 'accept', ref)
        self.call(self.b, 'accept', ref)
        self.assertNotIn('submission', self.read(self.replacement, 'show', **task))
        self.assertEqual(self.read(self.b, 'outcomes', **query)['total_spent_g'], '200')
        self.assertEqual(self.read(self.b, 'outcomes', **current)['total_spent_g'], '0')
        self.assert_assets(self.c, 1200, giftable=300)
        self.assert_assets(self.replacement, 900, frozen=100, escrow=100, giftable=100)

    def test_filter_before_paging_and_never_include_unrelated_jobs(self):
        self.start()
        children = [self.call(self.b, 'post', self.child | {'reward_g': 1}, str(i))['task_id']
                    for i in range(21)]
        self.call(self.b, 'post', POST, 'unrelated')
        first = self.call(self.a, 'list', self.link | {'before': 0})
        second = self.call(self.a, 'list', self.link | {'before': first['next_before']})
        self.assertEqual([row['task_id'] for row in first['items'] + second['items']], children[::-1])
        self.assertIsNone(second['next_before'])
        query = self.link | {'before': 0}
        active = self.call(self.b, 'postings', query)
        self.assertEqual(active['counts'], dict(open=21, working=0, pending_timeout=0))
        more = self.call(self.b, 'postings', query | {'before': active['next_before']})
        self.assertEqual([row['task_id'] for row in active['items'] + more['items']], children[::-1])
        self.assertEqual((more['total'], more['next_before']), (21, None))
        self.assertEqual(self.call(self.b, 'postings', {'before': 0})['total'], 22)
        self.reject('invalid_text', self.b, 'postings', query | {'parent_attempt_id': None})

    def test_child_reviews_filter_before_counting_and_paging(self):
        self.start()
        query = self.link | {'before': 0}
        jobs = []
        for i in range(22):
            # Same publisher, worker and title; the newest submission is unrelated.
            terms = self.link if i < 21 else {}
            task = self.call(self.b, 'post', POST | terms | {'reward_g': 2, 'deposit_g': 1}, str(i))
            take = self.call(self.c, 'take', {'task_id': task['task_id'], 'version': 1}, str(i))
            ref = {'attempt_id': take['attempt_id']}
            self.call(self.c, 'submit', ref | {'body': 'private delivery'}, str(i))
            jobs.append(ref['attempt_id'])
        self.assertEqual(self.call(self.a, 'list', query)['items'], [])
        self.assertEqual(len(self.call(self.c, 'list', query)['items']), 20)
        first = self.call(self.b, 'reviews', query)
        self.assertEqual(first['counts'], {'submitted': 21, 'disputed': 0})
        self.assertEqual([r['attempt_id'] for r in first['items']], jobs[1:21][::-1])
        self.assertNotIn('private delivery', str(first))
        summary = self.call(self.b, 'situation')['reviews']
        self.assertEqual(summary['counts'], first['counts'])
        self.assertEqual(summary['items'], first['items'][:5])
        tail = self.call(self.b, 'reviews', query | {'before': summary['next_before']})
        self.assertEqual([r['attempt_id'] for r in tail['items']], jobs[:16][::-1])
        self.assertEqual(self.call(self.b, 'me')['review_counts']['submitted'], 22)
        self.call(self.b, 'accept', {'attempt_id': jobs[1]})
        second = self.call(self.b, 'reviews', query | {'before': first['next_before']})
        self.assertEqual(second['total'], 20)
        self.assertEqual([r['attempt_id'] for r in second['items']], jobs[:1])
        self.assertIsNone(second['next_before'])
        self.assertEqual(self.call(self.b, 'work', {'before': 0})['items'][0]['child_reviews'], 20)
        self.assert_ledger(3000)

    def test_child_outcomes_scope_totals_and_cursor_to_the_original_attempt(self):
        self.start()
        query = self.link | {'before': 0}
        opts = DURATION
        post = self.call(self.b, 'post', self.child | opts)
        task = {'task_id': post['task_id']}
        self.call(self.c, 'take', task | opts | {'version': 1})
        self.assertEqual(self.call(self.b, 'outcomes', query)['total_spent_g'], '0')
        siblings = [self.call(self.b, 'post', self.child | {'reward_g': 1}, str(i)) for i in range(20)]
        self.now = at(60)
        pending = self.call(self.b, 'postings', query)
        self.assertEqual(pending['counts'], dict(open=20, working=0, pending_timeout=1))
        escrow = dict(postings=21, reviews=0, publisher_funding_g=220, prior_forfeit_g=0)
        self.assertEqual(self.call(self.b, 'outcomes', query)['unclosed'], escrow)
        empty = dict.fromkeys(escrow, 0)
        for actor in (self.a, self.c):
            self.assertEqual(self.call(actor, 'postings', query)['total'], 0)
            self.assertEqual(self.call(actor, 'outcomes', query)['unclosed'], empty)
        self.call(None, 'scan')
        again = self.call(self.b, 'take', self.take | {'version': 2}, 'again')
        new_link = {'parent_attempt_id': again['attempt_id']}
        reopened = self.call(self.b, 'postings', query)
        self.assertEqual(reopened['counts'], dict(open=21, working=0, pending_timeout=0))
        escrow.update(prior_forfeit_g=50)
        self.assertEqual(self.call(self.b, 'outcomes', query)['unclosed'], escrow)
        self.assert_assets(self.a, 500, frozen=500, escrow=600, giftable=100)
        # B still owns the previous parent deposit, C the previous child deposit.
        self.assert_assets(self.b, 580, frozen=420, escrow=370, giftable=100)
        self.assert_assets(self.c, 950, frozen=50, giftable=100)
        claim = self.call(self.c, 'take', task | opts | {'version': 2}, 'again')
        ref = {'attempt_id': claim['attempt_id']}
        self.assertEqual(self.call(self.b, 'postings', query)['counts']['working'], 1)
        self.call(self.c, 'submit', ref | {'body': 'private delivery'})
        escrow.update(postings=20, reviews=1)
        self.assertEqual(self.call(self.b, 'outcomes', query)['unclosed'], escrow)
        case = self.call(self.b, 'dispute', ref | {'body': 'private reason'})
        disputed = self.call(self.b, 'outcomes', query)
        self.assertEqual(disputed['unclosed'], escrow)
        self.assertNotIn('private', str(disputed))
        refund = ref | {'publisher_refund_g': 25}
        offer = self.call(self.c, 'propose', refund | {'after_id': case['event_id']})
        paid = self.call(self.b, 'settle', refund | {'offer_id': offer['event_id']})
        self.assert_assets(self.b, 605, frozen=220, escrow=120)
        self.assert_assets(self.c, 1175, giftable=275)
        # Only the newest cancellation belongs to the retake.
        siblings.append(self.call(self.b, 'post', self.child | new_link, 'new'))
        self.assertEqual(self.call(self.b, 'outcomes', query)['unclosed'],
                         dict(postings=20, reviews=0, publisher_funding_g=20, prior_forfeit_g=0))
        self.assertEqual(self.call(self.b, 'postings', query)['total'], 20)
        self.assertEqual(self.call(self.b, 'postings', query | new_link)['total'], 1)
        for i, child in enumerate(siblings):
            self.call(self.b, 'cancel', {'task_id': child['task_id'], 'version': 1}, str(i))
        self.assert_assets(self.b, 625, frozen=200, escrow=100)
        first = self.call(self.b, 'outcomes', query)
        self.assertEqual(first['counts'], dict(accepted=0, settled=1, claimed=0, arbitrated=0, fallback=0, cancelled=20))
        self.assertEqual((first['total'], first['total_spent_g']), (21, '175'))
        self.assertEqual(len(first['items']), 20)
        self.assertTrue(all(row['state'] == 'cancelled' and row['publisher_spent_g'] == 0
                            and row['parent_attempt_id'] == self.ref['attempt_id'] for row in first['items']))
        second = self.call(self.b, 'outcomes', query | {'before': first['next_before']})
        self.assertEqual((second['next_before'], second['total_spent_g']), (None, '175'))
        self.assertEqual(second['unclosed'], empty)
        self.assertNotIn('unclosed', self.call(self.b, 'outcomes', {'before': 0}))
        row, = second['items']
        self.assertEqual((row['closing_event_id'], row['worker_reward_g'], row['publisher_spent_g']),
                         (paid['event_id'], 175, 175))
        self.assertEqual(paid['extras_refund_g'], 50)
        self.assertNotIn('private', str(second))
        self.assertEqual(self.call(self.b, 'outcomes', query | new_link)['total_spent_g'], '0')
        self.assertEqual(self.call(self.b, 'outcomes', {'before': 0})['total'], 22)
        for actor in (self.a, self.c):
            empty = self.call(actor, 'outcomes', query)
            self.assertEqual((empty['items'], empty['total'], empty['total_spent_g']), ([], 0, '0'))
        self.reject('invalid_text', self.b, 'outcomes', query | {'parent_attempt_id': None})
        self.assert_ledger(3000)

    def test_work_counts_only_direct_unresolved_deliveries_from_this_round(self):
        self.start()
        query = {'before': 0}
        options = DURATION
        child = self.call(self.b, 'post', self.child | options)
        claim = self.call(self.c, 'take', {'task_id': child['task_id'], 'version': 1} | options)
        ref = {'attempt_id': claim['attempt_id']}
        self.assertEqual(self.call(self.c, 'work', query)['items'][0]['parent_attempt_id'], self.ref['attempt_id'])
        self.assertEqual(self.call(self.b, 'work', query)['items'][0]['child_reviews'], 0)
        self.call(self.c, 'submit', ref | {'body': 'private delivery'})
        self.call(self.b, 'dispute', ref | {'body': 'private reason'})
        waiting, = self.call(self.b, 'work', query)['items']
        self.assertNotIn('private', str(waiting))
        self.assertEqual(waiting['child_reviews'], 1)
        lobby = self.call(self.b, 'lobby', {'skip_tasks': True})
        self.assertEqual(lobby['work']['first']['child_reviews'], 1)
        self.assertNotIn('private', str(lobby))
        pending = self.call(self.b, 'reviews', query | self.link)
        self.assertEqual(pending['counts'], {'submitted': 0, 'disputed': 1})
        self.assertEqual(pending['items'][0]['attempt_id'], ref['attempt_id'])
        self.assertNotIn('private', str(pending))
        summary = self.call(self.b, 'situation')
        self.assertEqual(summary['current'], {k: v for k, v in waiting.items() if k != 'seq'})
        self.assertEqual(summary['reviews']['items'], pending['items'])
        self.assertNotIn('private', str(summary))
        self.assertNotIn('claimable_at', summary['reviews']['items'][0])
        for actor in (self.a, self.c):
            self.assertEqual(self.call(actor, 'reviews', query | self.link)['total'], 0)
            self.assertIsNone(self.call(actor, 'situation')['current'])
            self.assertNotIn('reviews', self.call(actor, 'situation'))
            self.reject('invalid_fields', actor, 'situation', self.link)
        self.reject('invalid_fields', self.c, 'deliveries', query | self.link)
        self.assertEqual(self.call(self.c, 'work', query)['total'], 0)
        self.now = at(60)
        self.call(None, 'scan')
        again = self.call(self.b, 'take', self.take | {'version': 2}, 'again')
        current, = self.call(self.b, 'work', query)['items']
        self.assertEqual((current['attempt_id'], current['child_reviews']), (again['attempt_id'], 0))
        self.assertEqual(self.call(self.b, 'lobby')['work']['first']['child_reviews'], 0)
        self.assertEqual(self.call(self.b, 'reviews', query)['total'], 1)
        self.assertEqual(self.call(self.b, 'reviews', query | self.link), pending)
        self.assertEqual(self.call(self.b, 'reviews', query | {'parent_attempt_id': again['attempt_id']})['total'], 0)
        summary = self.call(self.b, 'situation')
        self.assertEqual(summary['current']['attempt_id'], again['attempt_id'])
        self.assertEqual(summary['reviews']['items'], [])
        self.assert_ledger(3000)

    def test_paid_pending_and_reopened_siblings_when_parent_never_retaken(self):
        self.start()

        def child(key):
            post = self.call(self.b, 'post', self.child | DURATION, key)
            task = dict(task_id=post['task_id'])
            taken = self.call(self.c, 'take', task | DURATION | dict(version=1), key)
            return task, dict(attempt_id=taken['attempt_id'])

        paid, first = child('paid')
        self.call(self.c, 'submit', first | dict(body='paid work'))
        receipt = self.call(self.b, 'accept', first)
        pending, second = child('pending')
        self.call(self.c, 'submit', second | dict(body='unreviewed work'), 'second')
        reopened, last = child('timeout')
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 2)  # parent and last child only
        snapshot = self.path.parent / 'siblings'
        backup(self.path, snapshot)
        self.path = snapshot
        self.now = at(60 + 365 * 86400)
        self.assertEqual(self.call(None, 'scan'), 2)
        self.assertEqual(self.call(self.b, 'accept', first), receipt)
        for task, state, reward in ((paid, 'completed', 200), (pending, 'submitted', 200), (reopened, 'cancelled', 250)):
            row = self.read(self.b, 'show', **task)
            self.assertEqual((row['parent_attempt_id'], row['state'], row['reward_g']),
                             (self.ref['attempt_id'], state, reward))
        for owner, task in ((self.a, self.task), (self.b, reopened)):
            self.reject('state_changed', owner, 'cancel', task | dict(version=2))
        self.reject('forbidden', self.a, 'accept', second)
        rows = self.read(self.b, 'history', **reopened, before=0)['items']
        self.assertEqual([(r['kind'], r['reference'], r['amount_g']) for r in rows],
                         [('forfeit_refund', last['attempt_id'], 50), ('return', 'reward:' + reopened['task_id'], 200),
                          ('forfeit', last['attempt_id'], 50), ('fund', reopened['task_id'], 200)])
        query = self.link | dict(before=0)
        outcomes = self.read(self.b, 'outcomes', **query)
        self.assertEqual(outcomes['total_spent_g'], '200')
        self.assertEqual(outcomes['unclosed'], dict(postings=0, reviews=1, publisher_funding_g=200, prior_forfeit_g=0))
        self.assert_assets(self.a, 1000, giftable=100)
        self.assert_assets(self.b, 600, frozen=200, escrow=200)
        self.assert_assets(self.c, 1150, frozen=50, escrow=50, giftable=300)
        self.assert_ledger(3000)

        # Either party can still finish the submitted child, never both.
        accept = self.b, 'accept', second, 'second'
        claim = self.c, 'claim-payment', second
        results = self.race(accept, claim)
        self.assertEqual(results.count('state_changed'), 1)
        for operation, result in zip((accept, claim), results):
            if result != 'state_changed':
                self.assertEqual(self.call(*operation), result)
        outcomes = self.read(self.b, 'outcomes', **query)
        self.assertEqual(outcomes['total_spent_g'], '400')
        self.assertEqual(outcomes['unclosed'], dict(postings=0, reviews=0, publisher_funding_g=0, prior_forfeit_g=0))
        self.assert_assets(self.a, 1000, giftable=100)
        self.assert_assets(self.b, 600)
        self.assert_assets(self.c, 1400, giftable=500)
        self.assert_ledger(3000)

    def test_paid_child_survives_parent_timeout_and_retake(self):
        self.start()
        post = self.call(self.b, 'post', self.child)
        task = {'task_id': post['task_id']}
        claim = self.call(self.c, 'take', task | {'version': 1})
        ref = {'attempt_id': claim['attempt_id']}
        self.call(self.c, 'submit', ref | {'body': 'child only'})
        self.reject('forbidden', self.a, 'accept', ref)
        self.assert_assets(self.b, 700, frozen=300, escrow=300, giftable=100)
        self.assert_assets(self.c, 950, frozen=50, escrow=50, giftable=100)
        paid = self.call(self.b, 'accept', ref)
        self.assert_assets(self.b, 700, frozen=100, escrow=100)
        self.assert_assets(self.c, 1200, giftable=300)
        recipient = self.call(self.c, 'me')['member_id']
        self.reject('gift_limit', self.b, 'gift', dict(member_id=recipient, amount_g=1))
        self.now = at(60)
        self.assertFalse(self.call(self.b, 'show', self.task)['can_subcontract'])
        self.reject('expired', self.b, 'post', self.child, 'late')
        self.assertEqual(self.call(None, 'scan'), 0)
        parent = self.call(self.a, 'show', self.task)
        self.assertEqual((parent['version'], parent['reward_g'], parent['state']), (2, 600, 'open'))
        self.assertEqual(self.call(self.b, 'post', self.child), post)
        self.assertEqual(self.call(self.b, 'accept', ref), paid)
        self.reject('state_changed', self.b, 'accept', ref, 'duplicate')
        self.assert_assets(self.a, 500, frozen=500, escrow=600, giftable=100)
        self.assert_assets(self.b, 700, frozen=100)
        self.assert_assets(self.c, 1200, giftable=300)
        retry = self.call(self.b, 'take', self.take | {'version': 2}, 'again')
        for actor, scope, count, available, escrow in (
            (self.a, self.task, 2, -500, 600),  # Reopened pool includes B's first deposit.
            (self.b, self.task, 3, -200, 100),  # Second deposit still locked; no child payment.
            (self.b, task, 2, -200, 0),
            (self.c, task, 3, 200, 0),
        ):
            totals = self.call(actor, 'history', scope | {'before': 0})['task_totals']
            self.assertEqual(totals, dict(transfer_count=count, available_delta_g=available,
                                          escrow_delta_g=escrow, net_delta_g=available + escrow))
        self.reject('expired', self.b, 'post', self.child, 'late')
        new_link = {'before': 0, 'parent_attempt_id': retry['attempt_id']}
        self.assertEqual(self.call(self.b, 'list', new_link)['items'], [])
        row = self.call(self.a, 'show', task)
        self.assertEqual((row['parent_task_id'], row['parent_version']), (self.task['task_id'], 1))
        self.assertEqual(row['state'], 'completed')
        self.assertNotIn('submission', row)
        self.assertEqual(self.call(self.c, 'show', task)['submission']['body'], 'child only')
        second = dict(attempt_id=retry['attempt_id'])
        self.call(self.b, 'submit', second | dict(body='parent'))
        self.now = at(60 + 86400)
        self.assert_assets(self.b, 600, frozen=200, escrow=100)
        self.assert_assets(self.a, 500, frozen=500, escrow=600, giftable=100)
        self.call(self.a, 'accept', second)
        self.assert_assets(self.a, 500)
        self.assert_assets(self.b, 1300, giftable=400)
        self.assert_assets(self.c, 1200, giftable=300)
        self.assert_ledger(3000)

        # No unissued income accrued on the refundable previous deposit.
        gift = dict(member_id=recipient, amount_g=400)
        self.reject('gift_limit', self.b, 'gift', gift | dict(amount_g=401))
        self.call(self.b, 'gift', gift)
        self.assert_assets(self.b, 900)
        self.assert_assets(self.c, 1600, giftable=700)
        self.reject('ubi_limit', self.b, 'claim-ubi', dict(amount_g=1))
        self.assert_ledger(3000)

    def test_submitted_and_disputed_parent_cannot_spawn_or_read_across_contracts(self):
        self.start(OPTIONS)
        self.call(self.b, 'extend', self.ref | {'add_deposit_g': 100})
        self.now = at(70)
        task = {'task_id': self.call(self.b, 'post', self.child)['task_id']}
        self.call(self.b, 'submit', self.ref | {'body': 'private work'})
        self.assertFalse(self.call(self.b, 'show', self.task)['can_subcontract'])
        self.reject('state_changed', self.b, 'post', self.child, 'next')
        self.call(self.a, 'dispute', self.ref | {'body': 'private reason'})
        self.reject('state_changed', self.b, 'post', self.child, 'next')
        self.assertNotIn('private', str(self.call(self.c, 'show', self.task)))
        self.assertNotIn('private', str(self.call(self.c, 'show', task)))
        self.assertEqual(self.call(self.b, 'show', self.task)['dispute']['body'], 'private reason')
        self.assert_ledger(3000)

    def test_recursive_links_and_child_reopen_after_parent_abandonment(self):
        self.start(OPTIONS)
        post = self.call(self.b, 'post', self.child | DURATION | ALLOW)
        task = {'task_id': post['task_id']}
        claim = self.call(self.c, 'take', task | DURATION | ALLOW | {'version': 1})
        self.now = at(30)
        self.call(self.b, 'abandon', self.ref | {'body': 'private failure'})
        self.reject('state_changed', self.b, 'post', self.child, 'late')
        self.assertFalse(self.call(self.c, 'failures', self.task | {'before': 0})['items'])
        grandchild = POST | {'parent_attempt_id': claim['attempt_id']}
        posted = self.call(self.c, 'post', grandchild)
        self.assert_assets(self.a, 500, frozen=500, escrow=550, giftable=100)
        self.assert_assets(self.b, 750, frozen=250, escrow=200, giftable=100)
        self.assert_assets(self.c, 450, frozen=550, escrow=550, giftable=100)
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        listing = self.call(self.a, 'list', self.link | {'before': 0})['items']
        self.assertEqual([item['task_id'] for item in listing], [task['task_id']])
        row = self.call(self.c, 'show', task)
        self.assertEqual((row['version'], row['reward_g'], row['parent_attempt_id']),
                         (2, 250, self.ref['attempt_id']))
        self.assertEqual(self.call(self.a, 'show', self.task)['reward_g'], 550)
        self.assert_assets(self.b, 750, frozen=250, escrow=250, giftable=100)
        self.assert_assets(self.c, 450, frozen=550, escrow=500, giftable=100)

        # A can earn the grandchild independently while both ancestors remain open.
        taken = self.call(self.a, 'take', dict(task_id=posted['task_id'], version=1))
        ref = dict(attempt_id=taken['attempt_id'])
        self.assert_assets(self.a, 400, frozen=600, escrow=650, giftable=100)
        self.call(self.a, 'submit', ref | dict(body='grandchild'))
        self.call(self.c, 'accept', ref)
        self.now = at(60 + 86400)
        self.assert_assets(self.a, 1000, frozen=500, escrow=550, giftable=600)
        self.assert_assets(self.b, 750, frozen=250, escrow=250, giftable=100)
        self.assert_assets(self.c, 450, frozen=50, pending=10)
        self.assert_ledger(3000)
