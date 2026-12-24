"""Reconcile signed rounds against wallet endpoints, not settlement predictions."""

from unittest.mock import patch

from yonder import statements

from .guild import GuildTest, POST


class Statements(GuildTest):
    grant_g = 10000
    policy = dict(public_fund_g=500)

    def setUp(self):
        super().setUp()
        self.call(self.c, 'join', self.invitation())

    def take(self, actor, task, version=1):
        return self.call(actor, 'take', dict(task_id=task, version=version), f'{task}-{version}')['attempt_id']

    def submit(self, actor, attempt):
        self.call(actor, 'submit', dict(attempt_id=attempt, body='delivery'), attempt)

    def settle(self, publisher, worker, attempt, refund):
        dispute = self.call(publisher, 'dispute', dict(attempt_id=attempt, body='check'), attempt)
        offer = dict(attempt_id=attempt, publisher_refund_g=refund, license_items=['page one'])
        proposed = self.call(publisher, 'propose', dict(offer, after_id=dispute['event_id']), attempt)
        return self.call(worker, 'settle', dict(offer, offer_id=proposed['event_id']), attempt)

    def check(self, actor, attempt, net, held, *tasks):
        bill = self.read(actor, 'attempt', attempt_id=attempt)['statement']
        self.assertEqual(self.read(actor, 'history', attempt_id=attempt)['statement'], bill)
        # Walk independent task histories, including the initial funding before take.
        transfers = []
        for task in tasks:
            transfers.extend(self.read(actor, 'history', task_id=task)['items'])
        delta = sum(t['available_delta_g'] for t in transfers)
        self.assertEqual((bill['settled_net_g'], bill['escrow_g'], bill['wallet_delta_g']),
                         (str(net), held, str(delta)))
        self.assertEqual(net - held, delta)
        for child in bill.get('children', {}).get('items', []):
            rows = [t for t in transfers if child['task_id'] in (t['source'], t['destination'])]
            self.assertEqual({t['event_id'] for t in rows},
                             {child['funding_event_id'], child['closing_event_id']} - {None})
            self.assertEqual(child['funding_g'], sum(t['amount_g'] for t in rows if t['kind'] == 'fund'))
            self.assertEqual(child['refund_g'], sum(t['amount_g'] for t in rows if t['kind'] == 'return'))
            self.assertEqual(child['spent_g'], sum(t['amount_g'] for t in rows if t['kind'] == 'pay'))
            self.assertEqual(child['escrow_g'], sum(t['escrow_delta_g'] for t in rows))
        return bill

    def test_receipts_sources_and_replay(self):
        task = self.call(self.a, 'post', POST)['task_id']
        for v, actor in enumerate((self.c, self.a, self.b), 1):
            self.call(actor, 'sponsor', dict(task_id=task, version=v, amount_g=10*v))
        ref = self.take(self.b, task, 4)
        self.submit(self.b, ref)
        worker = self.check(self.b, ref, 0, 130, task)
        self.assertEqual((worker['worker_reward_g'], worker['deposit_locked_g'], worker['deposit_returned_g']), (0, 100, 0))
        self.check(self.a, ref, 0, 520, task)
        receipt = self.call(self.a, 'accept', dict(attempt_id=ref))
        self.assertEqual(self.call(self.a, 'accept', dict(attempt_id=ref)), receipt)
        worker = self.check(self.b, ref, 530, 0, task)
        self.assertEqual((worker['worker_reward_g'], worker['deposit_returned_g']), (560, 100))
        self.assertEqual(worker['closing_event_id'], receipt['event_id'])
        publisher = self.check(self.a, ref, -520, 0, task)
        self.assertEqual((publisher['spent_g'], publisher['pool']['sponsored_g']), (520, 60))
        self.assertNotIn('funding_event_id', worker['pool'])
        self.assertEqual(publisher['pool']['sponsor_spent_g'], 60)
        self.assertNotIn('deposit_locked_g', publisher)
        self.assertNotIn('children', publisher)
        for actor, bill in ((self.a, publisher), (self.b, worker)):
            self.assertEqual(self.read(actor, 'show', task_id=task)['statement'], bill)
        self.assertNotIn('statement', self.read(self.c, 'show', task_id=task))
        self.assertNotIn('statement', self.read(self.c, 'history', attempt_id=ref))
        self.reject('not_found', self.c, 'attempt', dict(attempt_id=ref))
        self.assert_ledger(30500)

    def test_full_refund_no_payment_or_deposit(self):
        task = self.call(self.a, 'post', dict(POST, deposit_g=0))['task_id']
        self.call(self.c, 'sponsor', dict(task_id=task, version=1, amount_g=75))
        ref = self.take(self.b, task, 2)
        self.submit(self.b, ref)
        dispute = self.call(self.a, 'dispute', dict(attempt_id=ref, body='return all'))
        offer = dict(attempt_id=ref, publisher_refund_g=500)
        proposed = self.call(self.b, 'propose', dict(offer, after_id=dispute['event_id']))
        receipt = self.call(self.a, 'settle', dict(offer, offer_id=proposed['event_id']))
        worker = self.check(self.b, ref, 0, 0, task)
        self.assertEqual(worker['closing_event_id'], receipt['event_id'])
        self.assertFalse(self.read(self.b, 'history', attempt_id=ref)['items'])
        publisher = self.check(self.a, ref, 0, 0, task)
        self.assertEqual((publisher['funding_g'], publisher['refund_g'], publisher['spent_g']), (500, 500, 0))
        self.assertEqual(publisher['pool']['sponsor_refund_g'], 75)
        refund, = self.read(self.c, 'history', event_id=receipt['event_id'])['items']
        self.assertEqual((refund['kind'], refund['available_delta_g']), ('sponsor_refund', 75))

    def test_children_close_independently_in_one_snapshot(self):
        task = self.call(self.a, 'post', POST)['task_id']
        ref = self.take(self.b, task)
        direct = [self.call(self.b, 'post', dict(POST, reward_g=g, parent_attempt_id=ref), str(g))['task_id']
                  for g in (300, 120, 80, 40)]
        first = self.take(self.c, direct[0])
        deeper = self.call(self.c, 'post', dict(POST, reward_g=90, parent_attempt_id=first))['task_id']
        leaf = self.take(self.a, deeper)
        self.submit(self.a, leaf)
        self.call(self.c, 'accept', dict(attempt_id=leaf))
        self.submit(self.c, first)
        self.settle(self.b, self.c, first, 100)
        self.check(self.c, first, 110, 0, direct[0], deeper)
        self.call(self.b, 'cancel', dict(task_id=direct[1], version=1))
        last = self.take(self.c, direct[-1])
        self.submit(self.c, last)
        self.submit(self.b, ref)
        self.call(self.a, 'accept', dict(attempt_id=ref))
        self.assertNotIn(direct[0], str(self.check(self.a, ref, -500, 0, task)))
        bill = self.check(self.b, ref, 300, 120, task, *direct)
        self.assertNotIn(deeper, str(bill))
        self.assertEqual(bill['children']['unclosed'], dict(postings=1, reviews=1, publisher_funding_g=120))
        self.assertEqual(bill['children']['total_spent_g'], '200')
        original = statements.attempts.child_totals

        def close_between_reads(*args):
            totals = original(*args)
            self.call(self.b, 'accept', dict(attempt_id=last))
            return totals

        with patch.object(statements.attempts, 'child_totals', close_between_reads):
            self.assertEqual(self.read(self.b, 'attempt', attempt_id=ref)['statement'], bill)
        changed = self.check(self.b, ref, 260, 80, task, *direct)
        rows, cursor = [], {}
        while True:
            costs = self.read(self.b, 'attempt', attempt_id=ref, page_size=1, **cursor)['statement']['children']
            self.assertEqual(costs['total_spent_g'], '240')
            rows.extend(costs['items'])
            if not costs['next_before']:
                break
            cursor = dict(before=costs['next_before'])
        self.assertEqual(rows, changed['children']['items'])
        self.assert_ledger(30500)

    def test_reopening_retains_old_costs_not_later_sponsors_or_pay(self):
        task = self.call(self.a, 'post', dict(POST, duration_seconds=1))['task_id']
        old = self.take(self.b, task)
        child = self.call(self.b, 'post', dict(POST, parent_attempt_id=old))['task_id']
        self.call(self.b, 'abandon', dict(attempt_id=old, body='note'))
        timed = self.take(self.b, task, 2)
        self.now = '2030-01-02T03:04:06.000+00:00'
        self.call(None, 'scan')
        self.call(self.c, 'sponsor', dict(task_id=task, version=3, amount_g=20))
        new = self.take(self.b, task, 4)
        self.submit(self.b, new)
        self.call(self.a, 'accept', dict(attempt_id=new))
        self.check(self.b, old, 0, 500, child)
        sub = self.take(self.c, child)
        self.submit(self.c, sub)
        self.call(self.b, 'accept', dict(attempt_id=sub))
        self.check(self.b, old, -500, 0, child)
        self.check(self.b, timed, 0, 0)
        self.check(self.b, new, 520, 0, task)
        for ref in (old, timed):
            pool = self.check(self.a, ref, 0, 0)['pool']
            self.assertEqual((pool['status'], pool['sponsored_g']), ('carried', 0))
        self.check(self.a, new, -500, 0, task)

    def test_budget_and_sponsors_refunded_after_arbitration(self):
        jury = self.add_jury()
        reviewer = self.read(self.b, 'me')['member_id']
        budget = self.call(self.a, 'open-budget', dict(reviewer_id=reviewer, title='map', amount_g=500))['budget_id']
        task = self.call(self.b, 'post', dict(POST, budget_id=budget))['task_id']
        self.call(self.b, 'sponsor', dict(task_id=task, version=1, amount_g=20))
        self.call(self.a, 'sponsor', dict(task_id=task, version=2, amount_g=50))
        ref = self.take(self.c, task, 3)
        self.submit(self.c, ref)
        case = self.call(self.b, 'dispute', dict(attempt_id=ref, body='check'))['case_id']
        for judge in list(jury.values())[:2]:
            self.call(judge, 'vote', dict(attempt_id=ref, case_id=case, publisher_refund_g=125, performance='partial',
                                          license_items=['map'], liability='none', body='reason'))
        view = self.read(self.c, 'show', task_id=task)
        self.assertEqual(view['statement']['worker_reward_g'], 0)
        self.call(self.a, 'close-budget', dict(budget_id=budget))
        self.now = view['auto_release']['release_at']
        self.call(None, 'scan')
        worker = self.check(self.c, ref, 375, 0, task)
        reviewer = self.check(self.b, ref, 0, 0, task)
        pool = reviewer['pool']
        commitment, = self.read(self.b, 'budget', budget_id=budget)['items']
        self.assertEqual((pool['initial_funding_g'], pool['initial_refund_g'], pool['initial_refund_to']), (500, 125, 'fund'))
        self.assertEqual(commitment['refund_g'], pool['initial_refund_g'])
        self.assertEqual(commitment['closing_event_id'], worker['closing_event_id'])
        self.assertEqual((pool['initial_spent_g'], pool['sponsor_spent_g']), (commitment['spent_g'], 0))
        self.assertEqual((reviewer['funding_g'], reviewer['refund_g'], pool['sponsor_refund_g']), (20, 20, 70))
        self.assertEqual(self.read(self.a, 'history', task_id=task)['task_totals']['available_delta_g'], 0)
        self.assert_ledger(60500)


class Turnover(GuildTest):
    grant_g = 4 * 10**14

    def test_reused_g_exceed_browser_precision_without_losing_a_unit(self):
        parent = self.call(self.a, 'post', POST)['task_id']
        ref = self.call(self.b, 'take', dict(task_id=parent, version=1))['attempt_id']
        recipient = self.read(self.b, 'me')['member_id']
        amount = self.grant_g - 101
        paid = 0
        for n in range(25):
            child = self.call(self.b, 'post', dict(POST, reward_g=amount, parent_attempt_id=ref), str(n))['task_id']
            sub = self.call(self.a, 'take', dict(task_id=child, version=1), child)['attempt_id']
            self.call(self.a, 'submit', dict(attempt_id=sub, body='text'), sub)
            self.call(self.b, 'accept', dict(attempt_id=sub), sub)
            paid -= self.read(self.b, 'history', task_id=child)['task_totals']['available_delta_g']
            self.call(self.a, 'gift', dict(member_id=recipient, amount_g=amount), child)
        self.assertNotEqual(int(float(paid)), paid)
        bill = self.read(self.b, 'attempt', attempt_id=ref)['statement']
        self.assertEqual(bill['children']['total_spent_g'], str(paid))
        self.assertEqual(bill['settled_net_g'], str(-paid))
        self.assertEqual(bill['wallet_delta_g'], str(-paid - 100))
        self.assertEqual(self.read(self.b, 'outcomes', parent_attempt_id=ref)['total_spent_g'], str(paid))
