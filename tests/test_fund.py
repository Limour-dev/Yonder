"""Public stakes never belong to the founder or the designated reviewer."""

from tests.client import ClientCase
from tests.contracts import DURATION, POST, at, ballot
from tests.guild import GuildTest, key_hash
from yonder.store import MAX_G, backup, initialize


class Fund(GuildTest):
    policy = dict(public_fund_g=900, asset_limit_g=500, gift_threshold_g=600)

    def setUp(self):
        super().setUp()
        self.call(self.c, 'join', self.invitation())
        self.jury = self.add_jury()
        self.reviewer = self.call(self.b, 'me')['member_id']
        self.opening = dict(title='建设', reviewer_id=self.reviewer, amount_g=700)

    def test_budget_handover_never_grants_self_allocation_or_changes_reviewer(self):
        founder = self.call(self.a, 'me')['member_id']
        self.reject('invalid_reviewer', self.a, 'open-budget', self.opening | dict(reviewer_id=founder))
        self.allocate()
        self.call(self.a, 'set-duty', dict(duty='budget', member_id=self.call(self.c, 'me')['member_id']))
        self.reject('forbidden', self.a, 'close-budget', self.project)
        self.reject('forbidden', self.c, 'post', self.post)
        self.call(self.b, 'post', self.post)
        self.assertEqual(self.call(self.c, 'close-budget', self.project)['released_g'], 200)
        self.assert_ledger(6900)

    def allocate(self):
        self.receipt = self.call(self.a, 'open-budget', self.opening)
        self.project = {'budget_id': self.receipt['budget_id']}
        self.post = POST | DURATION | self.project

    def report(self):
        return self.call(self.c, 'budget', self.project | dict(before=0))

    def check_fund(self, available, budgeted, escrow, spent, *, treasury=0, supply=3900):
        info = self.call(self.c, 'fund', dict(before=0))
        self.assertEqual((info['initial_g'], info['treasury_g']), (900, treasury))
        self.assertEqual([info[key] for key in ('available_g', 'budgeted_g', 'escrow_g', 'spent_g')],
                         [available, budgeted, escrow, spent])
        self.assertEqual(available + budgeted + escrow + spent, 900 + treasury)
        self.assert_ledger(supply + 3000)

    def test_pool_gate_rechecks_actual_worker_sponsor_and_authorizer_under_lock(self):
        self.allocate()
        self.call(self.a, 'volunteer-jury')
        self.call(self.b, 'volunteer-jury')
        member, volunteer = next(iter(self.jury.items()))
        self.call(volunteer, 'withdraw-jury')
        self.reject('jury_unavailable', self.b, 'post', self.post)
        self.check_fund(200, 700, 0, 0)
        self.call(volunteer, 'volunteer-jury', key='back')
        self.reject('jury_unavailable', self.b, 'post', self.post | dict(target_member_id=member))
        task = dict(task_id=self.call(self.b, 'post', self.post)['task_id'])
        take = task | DURATION | dict(version=1)
        view = self.read(volunteer, 'show', **task)
        self.assertFalse(view['eligible_to_take'] or view['sponsorship_open'])
        self.reject('forbidden', volunteer, 'take', take)
        self.reject('jury_unavailable', volunteer, 'sponsor', task | dict(version=1, amount_g=10))
        self.assert_assets(volunteer, 1000, giftable=400)
        leave, result = self.race((volunteer, 'withdraw-jury', {}, 'again'), (self.c, 'take', take))
        self.assertFalse(leave['volunteering'])
        if result == 'forbidden':
            self.assertFalse(self.read(self.c, 'show', **task)['eligible_to_take'])
            self.call(volunteer, 'volunteer-jury', key='retry')
            result = self.call(self.c, 'take', take)
            self.call(volunteer, 'withdraw-jury', key='final')
        ref = dict(attempt_id=result['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='private'))
        dispute = self.call(self.b, 'dispute', ref | dict(body='missing'))
        self.assertFalse(self.read(self.b, 'show', **task)['arbitration']['panel_formed'])
        self.call(volunteer, 'volunteer-jury', key='late')
        self.reject('unknown_action', self.b, 'arbitrate', ref | dict(dispute_id=dispute['event_id']))
        for j in self.jury.values():
            self.assertNotIn('submission', self.read(j, 'show', **task))
        self.now = at(259200)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.read(self.b, 'show', **task)['arbitration']['status'], 'appealable')
        self.now = at(259200 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.check_fund(200, 700, 0, 0)

    def test_empty_review_still_closes_on_appeal_clock_with_original_award(self):
        self.allocate()
        task = dict(task_id=self.call(self.b, 'post', self.post)['task_id'])
        ref = dict(attempt_id=self.call(self.c, 'take', task | DURATION | dict(version=1))['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='private'))
        case = self.call(self.b, 'dispute', ref | dict(body='missing'))
        vote = ref | dict(case_id=case['case_id'], **ballot(200), body='incomplete')
        for juror in list(self.jury.values())[:2]:
            decision = self.call(juror, 'vote', vote)
        self.now = at(10)
        appeal = self.call(self.b, 'appeal', ref | dict(decision_id=decision['event_id'], body='review'))
        info = self.read(self.b, 'show', **task)['arbitration']
        self.assertEqual(info['case_id'], appeal['case_id'])
        self.assertFalse(info['panel_formed'])
        self.now = at(9)
        proposal = ref | dict(after_id=case['event_id'], publisher_refund_g=100)
        self.reject('clock_error', self.b, 'propose', proposal)
        self.now = at(259209)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.now = at(259210)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertTrue(self.read(self.c, 'show', **task)['arbitration']['upheld_initial'])
        self.check_fund(200, 400, 0, 300)

    def test_grandchild_excludes_root_funding_and_revoked_parent_proxy(self):
        self.allocate()
        tree = dict(allow_subcontract=True)
        for key in (self.a, self.b, self.c):
            self.call(key, 'volunteer-jury')
        related = self.add_jury(4)
        sponsor, worker, proxy, last = related.values()
        root = dict(task_id=self.call(self.b, 'post', POST | self.project | tree)['task_id'])
        self.call(sponsor, 'sponsor', root | dict(amount_g=10, version=1))
        main = self.call(self.c, 'take', root | tree | dict(version=2))
        child = self.call(self.c, 'post', POST | tree | dict(parent_attempt_id=main['attempt_id']))
        middle = self.call(worker, 'take', tree | dict(task_id=child['task_id'], version=1))
        grant = self.call(worker, 'delegate', dict(attempt_id=middle['attempt_id'], agent_id=self.read(proxy, 'me')['member_id'],
                                                  permission='submit', duration_seconds=30))
        self.call(worker, 'revoke-delegation', dict(delegation_id=grant['delegation_id']))
        leaf = self.call(worker, 'post', POST | dict(parent_attempt_id=middle['attempt_id']))
        task = dict(task_id=leaf['task_id'])
        departed = next(iter(self.jury.values()))
        self.call(departed, 'withdraw-jury')
        # Only two remain. The leaf is self-funded, not a budget task.
        self.assertFalse(self.read(last, 'show', **task)['jury_ready'])
        work = dict(attempt_id=self.call(last, 'take', task | dict(version=1))['attempt_id'])
        self.call(departed, 'volunteer-jury', key='back')
        self.call(last, 'submit', work | dict(body='leaf only'))
        self.call(worker, 'dispute', work | dict(body='incomplete'))
        for key in (self.a, self.b, self.c, sponsor, proxy):
            self.assertNotIn('submission', self.read(key, 'show', **task))
        for key in self.jury.values():
            self.assertEqual(self.read(key, 'show', **task)['submission']['body'], 'leaf only')
        self.assert_ledger(10900)

    def test_sponsored_draw_filters_grants_and_children_then_redraws_without_repeats(self):
        agents = self.add_jury(2)
        agent, child_worker = agents
        for key in (self.a, self.b, self.c):
            self.call(key, 'volunteer-jury')
        options = dict(allow_subcontract=True)
        task = dict(task_id=self.call(self.a, 'post', POST | options)['task_id'])
        self.call(self.c, 'sponsor', task | dict(version=1, amount_g=20))
        ref = dict(attempt_id=self.call(self.b, 'take', task | options | dict(version=2))['attempt_id'])
        grant = self.call(self.b, 'delegate', ref | dict(agent_id=agent, permission='submit', duration_seconds=30))
        self.call(self.b, 'revoke-delegation', dict(delegation_id=grant['delegation_id']))
        child = POST | dict(parent_attempt_id=ref['attempt_id'], reward_g=100)
        sub = self.call(self.b, 'post', child)
        self.call(agents[child_worker], 'take', dict(task_id=sub['task_id'], version=1))
        other = self.call(self.b, 'post', child, 'other')
        self.call(self.b, 'submit', ref | dict(body='private'))
        request = ref | dict(body='incomplete')
        dispute = self.call(self.a, 'dispute', request)
        self.assertEqual(dispute, self.call(self.a, 'dispute', request))
        case = ref | dict(case_id=dispute['event_id'])
        for j in [self.c, *agents.values()]:
            self.assertNotIn('submission', self.read(j, 'show', **task))
            self.assertFalse(self.read(j, 'jury', before=0)['items'])
        first, second, third = self.jury.values()
        for j in self.jury.values():
            self.assertTrue(self.read(j, 'show', **task)['arbitration']['can_vote'])
        self.reject('forbidden', first, 'take', dict(task_id=other['task_id'], version=1))
        reserve, = self.add_jury(1).items()
        left = self.call(first, 'recuse', case)
        self.assertEqual(left['reserve_id'], reserve[0])
        self.assertNotIn('submission', self.read(first, 'show', **task))
        vote = case | dict(**ballot(500), body='refund')
        self.call(reserve[1], 'vote', vote)
        decision = self.call(second, 'vote', vote)
        reviewers = self.add_jury()
        appeal = self.call(self.b, 'appeal', ref | dict(decision_id=decision['event_id'], body='complete'))
        for j in [first, second, third, reserve[1]]:
            self.assertNotIn('submission', self.read(j, 'show', **task))
        review = vote | dict(case_id=appeal['case_id'], **ballot(0), body='accept')
        for j in list(reviewers.values())[:2]:
            result = self.call(j, 'vote', review)
        self.assertEqual(result['worker_reward_g'], 520)
        self.assert_ledger(12900)

    def test_genesis_and_allocation_limits(self):
        for n in (-1, 1.5, True, MAX_G):
            with self.assertRaises(ValueError):
                initialize(self.path.parent / 'invalid', 1, public_fund_g=n)
        self.check_fund(900, 0, 0, 0)
        self.reject('forbidden', self.b, 'open-budget', self.opening)
        self.reject('invalid_reviewer', self.a, 'open-budget', self.opening | dict(reviewer_id='7'*16))
        for n in (0, -1, 1.5, True, MAX_G+1):
            self.reject('invalid_integer', self.a, 'open-budget', self.opening | dict(amount_g=n))
        args = self.a, 'open-budget', self.opening
        self.assertEqual(self.race((*args, 'one'), (*args, 'two')).count('insufficient_funds'), 1)
        self.assertEqual(len(self.call(self.b, 'fund', dict(before=0))['items']), 1)
        self.check_fund(200, 700, 0, 0)

    def test_active_budget_task_hidden_from_unrelated_member(self):
        self.allocate()
        stranger = key_hash()
        self.call(stranger, 'join', self.invitation())
        query = self.project | dict(before=0)
        task = dict(task_id=self.call(self.b, 'post', self.post)['task_id'])
        taken = self.call(self.c, 'take', task | DURATION | dict(version=1))
        self.assertFalse(self.call(stranger, 'budget', query)['items'])
        self.call(self.c, 'submit', dict(attempt_id=taken['attempt_id'], body='private'))
        self.assertFalse(self.call(stranger, 'budget', query)['items'])
        for member in (self.a, self.b, self.c):
            item, = self.call(member, 'budget', query)['items']
            self.assertEqual(item['state'], 'submitted')

    def test_delegated_review_accept_and_replay_after_restore(self):
        self.allocate()
        self.reject('forbidden', self.a, 'post', self.post)
        self.reject('forbidden', self.c, 'post', self.post)
        self.reject('invalid_fields', self.b, 'post', self.post | dict(parent_attempt_id='1'*16))
        posted = self.call(self.b, 'post', self.post)
        task = dict(task_id=posted['task_id'])
        self.check_fund(200, 200, 500, 0)
        self.assertEqual(self.call(self.c, 'list', dict(before=0))['items'][0]['official'], posted['official'])
        take = task | DURATION | dict(version=1)
        for actor in (self.a, self.b):
            self.reject('forbidden', actor, 'take', take)
            self.assertEqual(self.call(actor, 'wallet')['escrow_g'], 0)
        ref = dict(attempt_id=self.call(self.c, 'take', take)['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='private'))
        self.assert_assets(self.c, 900, frozen=100, escrow=100, giftable=400)
        self.reject('forbidden', self.a, 'accept', ref)
        self.reject('not_found', self.a, 'show', task)
        self.assertNotIn('private', str(self.report()))
        closed = self.call(self.b, 'accept', ref)
        snapshot = self.path.parent / 'copy'
        backup(self.path, snapshot)
        self.path = snapshot
        self.assertEqual(self.receipt, self.call(self.a, 'open-budget', self.opening))
        self.reject('idempotency_conflict', self.a, 'open-budget', self.opening | dict(amount_g=5))
        self.assertEqual(posted, self.call(self.b, 'post', self.post))
        self.assertEqual(closed, self.call(self.b, 'accept', ref))
        self.assertEqual(self.report()['items'][0]['closing_event_id'], closed['event_id'])
        self.assertEqual(self.call(self.b, 'outcomes', dict(before=0))['items'][0]['budget_id'], self.project['budget_id'])
        self.assertEqual(self.call(self.b, 'show', task)['closing']['publisher_spent_g'], 500)
        self.assertFalse(self.call(self.b, 'history', task | dict(before=0))['items'])
        self.assert_assets(self.a, 1000, giftable=400)
        self.assert_assets(self.b, 1000, giftable=400)
        self.assert_assets(self.c, 1500, giftable=900)
        self.assertEqual(self.call(self.c, 'history', dict(before=0, payments=True))['items'][0]['deposit_returned_g'], 100)
        self.check_fund(200, 200, 0, 500)

    def test_closed_budget_retake_does_not_cover_original_workers_child(self):
        self.allocate()
        successor = key_hash()
        self.call(successor, 'join', self.invitation())
        terms = DURATION | dict(allow_subcontract=True)
        task = self.call(self.b, 'post', self.post | terms)
        take = terms | dict(task_id=task['task_id'])
        first = self.call(self.c, 'take', take | dict(version=1))
        child = POST | dict(parent_attempt_id=first['attempt_id'], reward_g=650, deposit_g=50)
        posted = self.call(self.c, 'post', child)
        work = self.call(successor, 'take', dict(task_id=posted['task_id'], version=1))
        ref = dict(attempt_id=work['attempt_id'])
        self.call(successor, 'submit', ref | dict(body='child'))
        self.call(self.a, 'close-budget', self.project)
        # The child costs more than the entire parent reward, but is fully self-funded.
        self.assert_assets(self.c, 250, frozen=750, escrow=750, giftable=250)
        self.assert_assets(successor, 950, frozen=50, escrow=50, giftable=400)
        self.check_fund(400, 0, 500, 0, supply=4900)

        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_assets(self.c, 350, frozen=650, escrow=650, giftable=350)
        self.reject('gift_limit', self.c, 'gift', dict(member_id=self.reviewer, amount_g=351))
        again = self.call(successor, 'take', take | dict(version=2), 'parent')
        self.assert_assets(successor, 850, frozen=150, escrow=150, giftable=400)
        parent = dict(attempt_id=again['attempt_id'])
        self.call(successor, 'submit', parent | dict(body='parent'), 'parent')
        paid = self.call(self.b, 'accept', parent)
        self.assert_assets(successor, 1450, frozen=50, escrow=50, giftable=900)
        self.check_fund(400, 0, 0, 500, supply=4900)

        snapshot = self.path.parent / 'parent-paid'
        backup(self.path, snapshot)
        self.path = snapshot
        self.now = at(3 * 86400, -1)
        self.assertEqual(self.call(self.b, 'accept', parent), paid)
        self.assert_assets(self.c, 350, frozen=650, escrow=650, giftable=350)
        claim = self.c, 'accept', ref
        collected = self.call(*claim)
        self.assertEqual(self.call(*claim), collected)
        self.now = at(4 * 86400)
        self.assert_assets(self.c, 350, pending=10, remainder=10)
        self.assert_assets(successor, 2150, giftable=1550)
        for actor in (self.a, self.b):
            self.assert_assets(actor, 1000, giftable=400)
        self.check_fund(400, 0, 0, 500, supply=4900)

    def test_racing_posts_close_and_refund_sponsored_stake(self):
        self.allocate()
        args = self.b, 'post', self.post
        result = self.race((*args, 'p1'), (*args, 'p2'))
        self.assertEqual(result.count('insufficient_funds'), 1)
        task = dict(task_id=self.report()['items'][0]['task_id'])
        self.call(self.c, 'sponsor', task | dict(version=1, amount_g=30))
        self.reject('forbidden', self.b, 'close-budget', self.project)
        self.reject('forbidden', self.a, 'cancel', task | dict(version=2))
        close = self.a, 'close-budget', self.project
        receipt = self.call(*close)
        self.assertEqual(receipt['released_g'], 200)
        self.assertEqual(receipt, self.call(*close))
        self.reject('budget_closed', *close, 'again')
        self.reject('budget_closed', *args, 'again')
        self.check_fund(400, 0, 500, 0)
        self.assert_assets(self.a, 1000, giftable=400)
        self.assert_assets(self.b, 1000, giftable=400)
        self.assert_assets(self.c, 970, frozen=30, reserved=30, giftable=370)
        self.call(self.b, 'cancel', task | dict(version=2))
        self.assertEqual(self.report()['budget']['released_g'], 700)
        self.assertEqual(self.report()['items'][0]['refund_to'], '0000000000000002')
        for actor in (self.a, self.b, self.c):
            self.assert_assets(actor, 1000, giftable=400)
        self.check_fund(900, 0, 0, 0)

    def test_closed_budget_stalled_tasks_and_concurrent_exits_after_restore(self):
        self.allocate()
        previous = key_hash()
        self.call(previous, 'join', self.invitation())

        def post(amount):
            receipt = self.call(self.b, 'post', self.post | dict(reward_g=amount), str(amount))
            return dict(task_id=receipt['task_id'])

        waiting, reopened, submitted = post(150), post(200), post(300)
        first = self.call(self.a, 'sponsor', waiting | dict(version=1, amount_g=20))
        second = self.call(self.c, 'sponsor', waiting | dict(version=2, amount_g=10))
        self.call(self.a, 'sponsor', submitted | dict(version=1, amount_g=40), 'before')
        lost = self.call(previous, 'take', reopened | DURATION | dict(version=1))
        prior = self.call(previous, 'take', submitted | DURATION | dict(version=2), 'second')
        close = self.a, 'close-budget', self.project
        closed = self.call(*close)
        self.assertEqual(closed['released_g'], 50)
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 2)
        self.call(self.a, 'sponsor', reopened | dict(version=2, amount_g=30), 'after')
        work = self.call(self.c, 'take', submitted | DURATION | dict(version=3))
        ref = dict(attempt_id=work['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='private-marker'))
        snapshot = self.path.parent / 'stalled'
        backup(self.path, snapshot)
        self.path = snapshot
        self.now = at(60 + 2 * 86400)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.call(*close), closed)

        # A can see public commitments, but cannot replace the missing reviewer or worker.
        report = self.read(self.a, 'budget', **self.project, before=0)
        self.assertNotIn('private-marker', str(report))
        self.assertEqual([(r['state'], r['escrow_g'], r['reward_g']) for r in report['items']],
                         [('submitted', 300, 340), ('open', 200, 230), ('open', 150, 180)])
        for task in (waiting, reopened):
            self.reject('forbidden', self.a, 'cancel', task | dict(version=3))
            self.reject('forbidden', self.a, 'take', task | DURATION | dict(version=3))
        self.reject('not_found', self.a, 'show', submitted)
        self.reject('forbidden', self.a, 'accept', ref)
        self.reject('unknown_action', self.a, 'claim-payment', ref)
        self.reject('forbidden', self.a, 'dispute', ref | dict(body='objection'))
        self.assertFalse(self.read(self.c, 'show', **submitted)['review_expired'])
        self.assert_assets(self.a, 910, frozen=90, reserved=90, giftable=310)
        self.assert_assets(self.c, 890, frozen=110, reserved=10, escrow=100, giftable=390)
        self.assert_assets(previous, 1000, giftable=400)
        self.check_fund(250, 0, 650, 0, supply=4900)

        # Two pairs of independent cancellations and acceptances race.
        cancel = self.b, 'cancel', waiting | dict(version=3)
        self.assertTrue(self.read(self.b, 'show', **reopened)['can_cancel'])
        exits = [(*cancel, 'one'), (*cancel, 'two'), (self.b, 'accept', ref), (self.b, 'accept', ref, 'again')]
        results = self.race(*exits)
        for pair in (results[:2], results[2:]):
            self.assertEqual(pair.count('state_changed'), 1)
        cancelled, paid = [r for r in results if isinstance(r, dict)]
        for args, result in zip(exits, results):
            if isinstance(result, dict):
                self.assertEqual(self.call(*args), result)
        self.assertEqual(self.call(None, 'scan'), 0)
        report = self.report()
        self.assertEqual(report['budget']['released_g'], 200)
        self.assertEqual([r['closing_event_id'] for r in report['items']],
                         [paid['event_id'], None, cancelled['event_id']])
        self.assertEqual([(r['state'], r['escrow_g'], r['spent_g'], r['refund_g'], r['refund_to'])
                          for r in report['items']], [('completed', 0, 300, 0, None), ('open', 200, 0, 0, None),
                                                     ('cancelled', 0, 0, 150, '0000000000000002')])
        for actor, receipt in ((self.a, first), (self.c, second)):
            refund, original = self.read(actor, 'history', **waiting, before=0)['items']
            self.assertEqual((refund['kind'], refund['reference'], refund['amount_g']),
                             ('sponsor_refund', original['event_id'], receipt['amount_g']))
            self.assertEqual(original['event_id'], receipt['event_id'])
        for task, attempt in ((reopened, lost), (submitted, prior)):
            returned, lock = self.read(previous, 'history', **task, before=0)['items']
            self.assertEqual((returned['kind'], returned['reference'], returned['amount_g']),
                             ('return', attempt['attempt_id'], 100))
            self.assertEqual(lock['kind'], 'lock')
        payment, = self.read(self.c, 'history', before=0, payments=True)['items']
        self.assertEqual((payment['amount_g'], payment['deposit_returned_g']), (340, 100))
        self.assert_assets(self.a, 930, frozen=30, reserved=30, giftable=330)
        self.assert_assets(self.b, 1000, giftable=400)
        self.assert_assets(self.c, 1340, giftable=740)
        self.assert_assets(previous, 1000, giftable=400)
        self.check_fund(400, 0, 200, 300, supply=4900)

        # The reviewer need not return to refund the reopened pool.
        self.now = at(60 + 365 * 86400)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.call(None, 'scan'), 0)
        report = self.report()
        self.assertEqual(report['budget']['released_g'], 400)
        task = report['items'][1]
        self.assertEqual((task['state'], task['refund_to'], task['refund_g']), ('cancelled', '0000000000000002', 200))
        self.assert_assets(self.a, 960, giftable=360)
        self.assert_assets(previous, 1000, giftable=400)
        self.check_fund(600, 0, 0, 300, supply=4900)

    def test_official_default_fallback_returns_odd_initial_reward_to_open_budget(self):
        self.allocate()
        posted = self.call(self.b, 'post', POST | self.project | dict(reward_g=501))
        task = dict(task_id=posted['task_id'])
        ref = dict(attempt_id=self.call(self.c, 'take', task | dict(version=1))['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='delivery'))
        self.call(self.b, 'dispute', ref | dict(body='objection'))
        preview = self.call(self.c, 'show', task)['auto_release']
        self.assertEqual((preview['publisher_refund_g'], preview['worker_reward_g'], preview['treasury_g']), (501, 0, 0))
        self.now = at(259200 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.report()['items'][0]['refund_to'], self.project['budget_id'])
        self.assert_assets(self.a, 1000, giftable=400)
        self.assert_assets(self.b, 1000, giftable=400)
        self.assert_assets(self.c, 1000, giftable=400)
        self.check_fund(200, 700, 0, 0)

    def test_personal_fallback_cannot_fund_official_claim_after_budget_closure(self):
        task = dict(task_id=self.call(self.a, 'post', POST)['task_id'])
        self.call(self.c, 'sponsor', task | dict(version=1, amount_g=50))
        ref = dict(attempt_id=self.call(self.b, 'take', task | dict(version=2))['attempt_id'])
        self.call(self.b, 'submit', ref | dict(body='delivery'))
        self.call(self.a, 'dispute', ref | dict(body='objection'))
        self.now = at(259200 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertFalse(self.call(self.a, 'history', dict(before=0, payments=True))['items'])
        for actor in (self.a, self.b, self.c):
            self.assert_assets(actor, 1000, giftable=400)
        self.check_fund(900, 0, 0, 0)
        # The seed fund is still the allocation limit.
        self.reject('insufficient_funds', self.a, 'open-budget', self.opening | dict(amount_g=901))
        self.opening['amount_g'] = 900
        self.allocate()
        official = self.call(self.b, 'post', self.post | dict(reward_g=500))
        take = DURATION | dict(task_id=official['task_id'], version=1)
        work = dict(attempt_id=self.call(self.c, 'take', take)['attempt_id'])
        self.call(self.c, 'submit', work | dict(body='done'))
        self.check_fund(0, 400, 500, 0)
        close = self.a, 'close-budget', self.project
        closed = self.call(*close)
        self.assertEqual(closed['released_g'], 400)
        self.now = at(2 * 259200 + 172800, -1)
        self.check_fund(400, 0, 500, 0)
        self.assert_assets(self.a, 1000, giftable=400)
        self.assert_assets(self.b, 1000, giftable=400)
        self.assert_assets(self.c, 900, frozen=100, escrow=100, giftable=400)
        self.reject('gift_limit', self.a, 'gift', dict(member_id=self.reviewer, amount_g=401))
        founder = self.call(self.a, 'me')['member_id']
        self.reject('gift_limit', self.b, 'gift', dict(member_id=founder, amount_g=401))
        claim = self.b, 'accept', work
        paid = self.call(*claim)
        snapshot = self.path.parent / 'paid'
        backup(self.path, snapshot)
        self.path = snapshot
        self.assertEqual(self.call(*close), closed)
        self.assertEqual(self.call(*claim), paid)
        self.reject('state_changed', *claim, 'again')
        self.assertEqual(self.report()['items'][0]['closing_event_id'], paid['event_id'])
        self.assert_assets(self.a, 1000, giftable=400)
        self.assert_assets(self.b, 1000, giftable=400)
        self.assert_assets(self.c, 1500, giftable=900)
        self.check_fund(400, 0, 0, 500)

    def test_unreviewed_official_submission_expiry_vs_worker_dispute(self):
        self.allocate()
        previous = key_hash()
        self.call(previous, 'join', self.invitation())
        terms = DURATION | dict(review_seconds=100, fallback_seconds=10)
        post = self.call(self.b, 'post', self.post | terms | dict(criteria='Give two examples'))
        task = dict(task_id=post['task_id'])
        self.call(self.a, 'sponsor', task | dict(version=1, amount_g=50))
        self.assert_assets(self.a, 950, frozen=50, reserved=50, giftable=350)
        self.call(previous, 'take', task | terms | dict(version=2))
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        ref = dict(attempt_id=self.call(self.c, 'take', task | terms | dict(version=3))['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='?'))
        self.reject('unknown_action', self.c, 'claim-payment', ref)
        snapshot = self.path.parent / 'submitted'
        backup(self.path, snapshot)

        self.call(self.a, 'close-budget', self.project)
        self.now = at(160)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertIsNone(self.call(self.c, 'show', task)['dispute']['actor'])
        self.assert_assets(self.c, 900, frozen=100, escrow=100, giftable=400)
        self.check_fund(400, 0, 500, 0, supply=4900)
        self.now = at(170 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.report()['items'][0]['refund_to'], '0000000000000002')
        for actor in (self.a, self.b, previous, self.c):
            self.assert_assets(actor, 1000, giftable=400)
        self.check_fund(900, 0, 0, 0, supply=4900)

        # Same submission, but the worker objects immediately. No agreement or ruling.
        self.path = snapshot
        self.now = at(60)
        self.call(self.c, 'dispute', ref | dict(body='private objection'))
        self.call(self.a, 'close-budget', self.project)
        self.check_fund(400, 0, 500, 0, supply=4900)
        self.now = at(70 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.reject('unknown_action', self.c, 'claim-payment', ref)
        closed = self.call(self.b, 'show', task)['closing']
        self.assertEqual((closed['state'], closed['publisher_refund_g'], closed['worker_reward_g']),
                         ('fallback', 500, 0))
        self.assertEqual((closed['prior_forfeit_g'], closed['sponsored_g']), (0, 50))
        self.assertEqual(self.call(self.c, 'show', task)['closing']['deposit_returned_g'], 100)
        self.assertEqual(self.report()['items'][0]['refund_to'], '0000000000000002')
        self.assertNotIn('private', str(self.report()))
        self.assertEqual(self.report()['budget']['released_g'], 700)
        for actor in (self.a, self.b, previous, self.c):
            self.assert_assets(actor, 1000, giftable=400)
        self.assertEqual(self.call(self.c, 'credit')['credit']['samples'], 0)
        self.check_fund(900, 0, 0, 0, supply=4900)

    def test_reopen_and_settlement_return_deposit_and_sponsorship_separately(self):
        self.allocate()
        task = dict(task_id=self.call(self.b, 'post', self.post)['task_id'])
        take = task | DURATION
        self.call(self.c, 'take', take | dict(version=1))
        self.now = at(60)
        self.call(None, 'scan')
        self.call(self.a, 'sponsor', task | dict(version=2, amount_g=50))
        self.check_fund(200, 200, 500, 0)
        self.assertEqual(self.call(self.c, 'show', task)['terms']['official']['reviewer_id'], self.reviewer)
        ref = dict(attempt_id=self.call(self.c, 'take', take | dict(version=3), 'again')['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='delivery'))
        dispute = self.call(self.b, 'dispute', ref | dict(body='short'))
        self.assertEqual(self.report()['items'][0]['state'], 'disputed')
        proposal = ref | dict(publisher_refund_g=300, license_items=['part'])
        offer = self.call(self.b, 'propose', proposal | dict(after_id=dispute['event_id']))
        self.assert_assets(self.a, 950, frozen=50, reserved=50, giftable=350)
        self.assert_assets(self.b, 1000, giftable=400)
        self.assert_assets(self.c, 900, frozen=100, escrow=100, giftable=400)
        settle = self.c, 'settle', proposal | dict(offer_id=offer['event_id'])
        receipt = self.call(*settle)
        self.check_fund(200, 500, 0, 200)
        self.assertEqual(self.report()['items'][0]['refund_to'], self.project['budget_id'])
        self.call(self.a, 'close-budget', self.project)
        self.assertEqual(self.call(*settle), receipt)
        self.assertEqual(receipt['extras_refund_g'], 50)
        rule = self.call(self.c, 'show', task)['terms']['license_rule']
        self.assertEqual((rule['beneficiary_kind'], rule['beneficiary_id']), ('guild', receipt['guild_id']))
        self.assertEqual(receipt['license']['beneficiary_id'], receipt['guild_id'])
        self.assertEqual(receipt['license']['license_items'], ['part'])
        self.assertNotIn('license', self.call(self.a, 'show', task))
        self.assert_assets(self.a, 1000, giftable=400)
        self.assert_assets(self.b, 1000, giftable=400)
        self.assert_assets(self.c, 1200, giftable=600)
        self.check_fund(700, 0, 0, 200)

    def test_budget_authorizer_cannot_volunteer_for_any_seat_on_own_budget(self):
        self.allocate()
        jurors = [key_hash() for _ in range(5)]
        members = [self.call(j, 'join', self.invitation())['member_id'] for j in jurors]
        for j in [self.a, *jurors]:
            self.call(j, 'volunteer-jury')
        root = self.call(self.a, 'me')['member_id']
        for options in (dict(juror_ids=[root, *members[:2]]),
                        dict(juror_ids=members[:3], reserve_ids=[root], replacement_seconds=10),
                        dict(juror_ids=members[:3], appeal_juror_ids=[root, *members[3:]], appeal_seconds=10)):
            self.reject('invalid_fields', self.b, 'post', self.post | options)
        self.check_fund(200, 700, 0, 0, supply=8900)

    def test_official_full_refund_vs_unanswered_worker_appeal(self):
        self.allocate()
        candidates = self.jury | self.add_jury()
        terms = dict(fallback_seconds=30)
        post = self.call(self.b, 'post', POST | self.project | terms | dict(reward_g=501))
        task = dict(task_id=post['task_id'])
        ref = dict(attempt_id=self.call(self.c, 'take', task | terms | dict(version=1))['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='?'))
        dispute = self.call(self.b, 'dispute', ref | dict(body='incomplete'))
        jurors = [j for j in candidates.values() if self.call(j, 'jury', dict(before=0))['items']]
        self.assertEqual(len(jurors), 3)
        vote = ref | dict(case_id=dispute['case_id'], **ballot(501, 501), body='refund in full')
        self.call(jurors[0], 'vote', vote)
        decision = self.call(jurors[1], 'vote', vote)
        snapshot = self.path.parent / 'appealable'
        backup(self.path, snapshot)

        self.now = at(172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        unappealed = self.call(self.b, 'show', task)
        self.assertEqual((unappealed['closing']['state'], unappealed['closing']['worker_reward_g']), ('arbitrated', 0))
        self.assert_assets(self.c, 1000, giftable=400)
        self.check_fund(200, 700, 0, 0, supply=6900)

        # An unanswered appeal cannot turn a refund into a public payout.
        self.path = snapshot
        self.now = at(172799)
        appeal = ref | dict(decision_id=decision['event_id'], body='reconsider')
        self.assertEqual(self.call(self.c, 'appeal', appeal)['release_at'], at(172829))
        self.now = at(172800)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.check_fund(200, 199, 501, 0, supply=6900)
        self.now = at(172829)
        self.assertEqual(self.call(None, 'scan'), 1)
        upheld = self.call(self.b, 'show', task)
        self.assertEqual(upheld['arbitration']['vote_count'], 0)
        self.assertTrue(upheld['arbitration']['upheld_initial'])
        self.assertEqual((upheld['closing']['state'], upheld['closing']['worker_reward_g']), ('arbitrated', 0))
        for result in (unappealed, upheld):
            self.assertEqual(result['submission']['body'], '?')
            self.assertEqual(result['terms']['rights'], 'nonexclusive_use')
        self.assertNotIn('submission', self.call(jurors[0], 'show', task))
        self.assert_assets(self.c, 1000, giftable=400)
        self.check_fund(200, 700, 0, 0, supply=6900)

    def test_full_award_after_closure_returns_to_fund(self):
        self.check_closed_budget_award(refund=500, spent=0)

    def test_partial_award_after_closure_splits_stake(self):
        self.check_closed_budget_award(refund=125, spent=375)

    def test_zero_refund_award_after_closure_pays_full_stake(self):
        self.check_closed_budget_award(refund=0, spent=500)

    def check_closed_budget_award(self, *, refund, spent):
        self.allocate()
        jurors = list(self.jury.values())
        terms = DURATION
        task = self.call(self.b, 'post', self.post | terms)['task_id']
        ref = dict(attempt_id=self.call(self.c, 'take', terms | dict(task_id=task, version=1))['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='work'))
        dispute = self.call(self.b, 'dispute', ref | dict(body='missing part'))
        case = dispute
        self.call(self.a, 'close-budget', self.project)
        vote = ref | dict(case_id=case['case_id'], **ballot(refund), body='incomplete')
        self.call(jurors[0], 'vote', vote)
        self.check_fund(400, 0, 500, 0, supply=3900)
        self.assert_assets(self.a, 1000, giftable=400)
        self.assert_assets(self.b, 1000, giftable=400)
        self.assert_assets(self.c, 900, frozen=100, escrow=100, giftable=400)
        award = self.call(jurors[1], 'vote', vote)
        self.now = at(172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        item = self.report()['items'][0]
        self.assertEqual(item['closing_event_id'], self.call(self.b, 'show', dict(task_id=task))['closing']['closing_event_id'])
        self.assertEqual((item['refund_g'], item['spent_g']), (refund, spent))
        self.assertEqual(item['refund_to'], '0000000000000002' if refund else None)
        self.assertEqual(self.call(jurors[1], 'vote', vote), award)
        self.assert_assets(self.a, 1000, giftable=400)
        self.assert_assets(self.b, 1000, giftable=400)
        self.assert_assets(self.c, 1000 + spent, giftable=400 + spent)
        self.check_fund(400 + refund, 0, 0, spent, supply=3900)

    def test_paging_does_not_change_totals(self):
        self.allocate()
        for i in range(21):
            self.call(self.a, 'open-budget', self.opening | dict(amount_g=1), str(i))
            self.call(self.b, 'post', self.post | dict(reward_g=1), str(i))
        for action, params in [('fund', {}), ('budget', self.project)]:
            first = self.call(self.c, action, params | dict(before=0))
            more = self.call(self.c, action, params | dict(before=first['next_before']))
            self.assertIsNone(more['next_before'])
            self.assertEqual(len(first['items']), 20)
            self.assertEqual(len(more['items']), 2 if action == 'fund' else 1)
            self.assertEqual(first.get('budget', first)['escrow_g'], 21)
            self.assertEqual(more.get('budget', more)['escrow_g'], 21)
        self.check_fund(179, 700, 21, 0)


class FundCLI(ClientCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000', '--public-fund', '50')
        self.start(self.guild)

    def test_signed_budget_lifecycle_and_restart(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'review.invite')
        reviewer = self.cli('B', 'join', 'B', self.root / 'review.invite')['member_id']
        self.add_jury()
        budget = self.cli('A', 'open-budget', '手册', '--amount', '50', '--reviewer-id', reviewer, '--key', 'o')['budget_id']
        post = ('B', 'post', '初稿', '--budget-id', budget, '--criteria', '文字', '--reward', '50',
                '--deposit', '10', '--duration-seconds', '60', '--key', 'p')
        task = self.cli(*post)
        self.stop()
        self.start(self.guild, '--resume-timers')
        self.assertEqual(task, self.cli(*post))
        self.assertEqual(self.cli('A', 'close-budget', budget, '--key', 'c')['released_g'], 0)
        self.cli('B', 'cancel', task['task_id'], '--version', '1', '--key', 'x')
        self.assertEqual(self.cli('A', 'budget', budget)['budget']['released_g'], 50)
        self.assertEqual(self.cli('A', 'fund')['available_g'], 50)
