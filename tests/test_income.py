"""Single-node test G: ownership intervals, issuance, transfers and recovery."""

from unittest.mock import patch

from tests.client import ClientCase
from tests.contracts import ContractCase, DURATION, POST, at
from tests.guild import GuildTest
from yonder.store import MAX_G, backup, initialize

DAY = 86400


class Income(ContractCase):
    def test_offline_cap_fractional_claim_and_restore(self):
        self.reject('ubi_limit', self.a, 'claim-ubi', dict(amount_g=1))
        self.now = at(DAY // 4)
        self.assertEqual(self.call(self.a, 'ubi')['pending_g'], 2)
        self.reject('ubi_limit', self.a, 'claim-ubi', dict(amount_g=3))
        self.call(self.a, 'claim-ubi', dict(amount_g=2))
        self.now = at(DAY // 2 - 1, 999999)
        self.assertEqual(self.call(self.a, 'ubi')['pending_g'], 2)
        self.now = at(DAY // 2)
        self.assertEqual(self.call(self.a, 'ubi')['pending_g'], 3)
        self.now = at(100 * DAY)
        info = self.call(self.a, 'ubi')
        self.assertEqual((info['pending_g'], info['stopped_by']), (300, ['unclaimed_cap']))
        self.assertEqual(info, self.call(self.a, 'ubi'))
        self.assert_ledger(2002)
        request = (self.a, 'claim-ubi', dict(amount_g=300), 'wake')
        receipt = self.call(*request)
        restored = self.path.parent / 'copy'
        backup(self.path, restored)
        self.path = restored
        self.now = at(100 * DAY + 1)
        self.assertEqual(receipt, self.call(*request))
        self.reject('idempotency_conflict', self.a, 'claim-ubi', dict(amount_g=299), 'wake')
        after = self.call(self.a, 'ubi')
        self.assertEqual((after['pending_g'], after['total_whole_g']), (0, info['total_whole_g']))
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 1302)
        self.now = at(DAY)
        self.reject('clock_error', self.a, 'claim-ubi', dict(amount_g=1), 'past')
        self.assert_ledger(2302)

    def test_racing_claims_and_private_receipt(self):
        self.now = at(DAY)
        args = self.a, 'claim-ubi', dict(amount_g=10)
        results = self.race((*args, 'one'), (*args, 'two'))
        self.assertEqual(results.count('ubi_limit'), 1)
        receipt = next(r for r in results if isinstance(r, dict))
        lookup = dict(before=0, event_id=receipt['event_id'])
        self.assertEqual(self.call(self.b, 'history', lookup)['items'], [])
        self.assertEqual(self.call(self.a, 'history', lookup)['items'][0]['source'], 'issuance')
        self.reject('invalid_fields', self.a, 'ubi', dict(member_id=self.call(self.b, 'me')['member_id']))
        self.assert_ledger(2010)

    def test_policy_and_amount_validation(self):
        for policy in (dict(daily_g=True), dict(daily_g=0), dict(unclaimed_cap_g=-1),
                       dict(asset_limit_g=5000), dict(gift_threshold_g=2999), dict(gift_threshold_g=MAX_G+1)):
            with self.assertRaises(ValueError):
                initialize(self.path.parent / 'invalid', 1, **policy)
        peer = self.call(self.b, 'me')['member_id']
        for n in (0, -1, 1.5, True, MAX_G+1):
            for action, data in [('claim-ubi', {}), ('gift', dict(member_id=peer)),
                                 ('sponsor', dict(task_id='1'*32, version=1))]:
                self.reject('invalid_integer', self.a, action, data | dict(amount_g=n))
        self.reject('invalid_key', self.a, 'claim-ubi', dict(amount_g=1), '')
        self.reject('unauthorized', self.c, 'gift', dict(member_id=peer, amount_g=1))

    def test_issuance_limit_preserves_entitlement(self):
        from unittest.mock import patch
        self.now = at(DAY)
        with patch('yonder.store.MAX_G', 2000):
            self.reject('issuance_limit', self.a, 'claim-ubi', dict(amount_g=1))
        self.assertEqual(self.call(self.a, 'ubi')['pending_g'], 10)
        self.assert_ledger(2000)


class NoAward(ContractCase):
    def close_unresolved(self):
        self.start_contract({})
        self.call(self.b, 'submit', self.ref | dict(body='work'))
        self.call(self.a, 'dispute', self.ref | dict(body='objection'))
        self.now = at(5 * DAY)
        before = self.call(self.a, 'ubi')
        self.assertEqual((before['owned_g'], before['pending_g']), (self.grant_g, 0))
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.call(None, 'scan'), 0)
        wallet = self.call(self.a, 'wallet')
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (self.grant_g, 0))
        self.assertEqual(self.call(self.a, 'fund', dict(before=0))['treasury_g'], 0)
        self.assertFalse(self.call(self.a, 'history', dict(before=0, payments=True))['items'])
        self.assertEqual(self.call(self.b, 'ubi')['owned_g'], self.grant_g)
        self.assert_ledger(2 * self.grant_g)
        self.reject('ubi_limit', self.a, 'claim-ubi', dict(amount_g=1))
        self.now = at(6 * DAY)
        info = self.call(self.a, 'ubi')
        return info['owned_g'], info['pending_g'], info['giftable_g']


class NoAwardIncome(NoAward):
    grant_g = 3000

    def test_refund_does_not_restart_accrual(self):
        self.assertEqual(self.close_unresolved(), (3000, 0, 0))
        self.reject('ubi_limit', self.a, 'claim-ubi', dict(amount_g=1))
        self.assert_ledger(6000)


class NoAwardGiving(NoAward):
    grant_g = 5200

    def test_unspent_stake_preserves_surplus_for_gifts_and_sponsorships(self):
        self.assertEqual(self.close_unresolved(), (5200, 0, 200))
        task = self.call(self.b, 'post', POST)
        gift = dict(member_id=self.call(self.b, 'me')['member_id'], amount_g=1)
        top_up = dict(task_id=task['task_id'], version=1, amount_g=1)
        self.call(self.a, 'gift', gift | dict(amount_g=100), 'allowed-gift')
        self.add_jury()
        self.call(self.a, 'sponsor', top_up | dict(amount_g=100), 'allowed-sponsor')
        self.reject('gift_limit', self.a, 'gift', gift)
        self.reject('gift_limit', self.a, 'sponsor', top_up | dict(version=2))
        self.assert_ledger(26000)


class CoincidentLimits(GuildTest):
    policy = dict(unclaimed_cap_g=5, asset_limit_g=1005)

    def test_claim_clears_only_the_unclaimed_cap(self):
        self.now = at(DAY)
        self.assertCountEqual(self.call(self.a, 'ubi')['stopped_by'], ['unclaimed_cap', 'asset_limit'])
        self.call(self.a, 'claim-ubi', dict(amount_g=2))
        self.now = at(2 * DAY)
        status = self.call(self.a, 'ubi')
        self.assertEqual(status['stopped_by'], ['asset_limit'])
        self.assertEqual((status['owned_g'], status['pending_g']), (1002, 3))
        self.assert_ledger(2002)


class Thresholds(ContractCase):
    policy = dict(asset_limit_g=1005, gift_threshold_g=1100)
    rare_names = ('rare',)

    @patch('yonder.memory.NEW_RENTALS_OPEN', True)
    def test_cap_and_resumption_after_spending_not_escrow(self):
        self.start_contract(DURATION)
        self.now = at(DAY)
        for actor in (self.a, self.b):
            info = self.call(actor, 'ubi')
            self.assertEqual((info['owned_g'], info['pending_g'], info['stopped_by']), (1000, 5, ['asset_limit']))
        self.call(None, 'scan')
        self.now = at(100 * DAY)
        self.assertEqual(self.call(self.b, 'ubi')['pending_g'], 5)
        self.assertEqual(self.call(self.a, 'ubi')['owned_g'], 1000)
        self.call(self.a, 'claim-ubi', dict(amount_g=5))
        self.call(self.a, 'rent-memory', dict(lease_id='0'*32, price_g=10))
        self.now = at(100 * DAY + DAY // 2)
        self.assertEqual(self.call(self.a, 'ubi')['pending_g'], 5)
        self.assert_ledger(2005)

    @patch('yonder.names.BIDDING_OPEN', True)
    def test_bid_stays_owned_until_rent(self):
        auction = self.call(self.b, 'rare-names', dict(before=0))['items'][0]['auction_id']
        self.call(self.b, 'bid-name', dict(auction_id=auction, amount_g=30))
        self.now = at(DAY)
        self.assertEqual(self.call(self.b, 'ubi')['pending_g'], 5)
        self.call(None, 'scan')
        self.now = at(2 * DAY)
        self.assertEqual(self.call(self.b, 'ubi')['pending_g'], 15)

    def test_gifts_cross_thresholds_and_retain_earned_income(self):
        self.start_contract({})
        self.now = at(DAY // 4)
        self.call(self.b, 'submit', self.ref | dict(body='ok'))
        self.call(self.a, 'accept', self.ref)
        self.now = at(DAY * 2)
        self.assertEqual(self.call(self.b, 'ubi')['pending_g'], 2)
        self.assertEqual(self.call(self.b, 'ubi')['giftable_g'], 402)
        peer = self.call(self.c, 'join', self.invitation())['member_id']
        gift = dict(member_id=peer, amount_g=402)
        receipt = self.call(self.b, 'gift', gift)
        self.assertEqual(receipt, self.call(self.b, 'gift', gift))
        self.reject('idempotency_conflict', self.b, 'gift', gift | dict(amount_g=1))
        self.reject('gift_limit', self.b, 'gift', gift | dict(amount_g=1), 'again')
        self.call(self.b, 'claim-ubi', dict(amount_g=2))
        self.now = at(10 * DAY)
        self.assertEqual(self.call(self.b, 'ubi')['total_whole_g'], 1100)
        self.assertEqual(self.call(self.c, 'ubi')['pending_g'], 0)
        self.assertEqual(self.call(self.c, 'wallet')['available_g'], 1402)
        lookup = dict(before=0, event_id=receipt['event_id'])
        self.assertEqual(self.call(self.a, 'history', lookup)['items'], [])
        for actor, amount in [(self.b, -402), (self.c, 402)]:
            self.assertEqual(self.call(actor, 'history', lookup)['event_totals']['available_delta_g'], amount)
        self.assert_ledger(3002)


class Giving(GuildTest):
    policy = dict(asset_limit_g=700, gift_threshold_g=900)

    def setUp(self):
        super().setUp()
        self.jurors = list(self.add_jury().values())
        self.peer = self.call(self.b, 'me')['member_id']
        self.task = dict(task_id=self.call(self.a, 'post', POST | DURATION)['task_id'])
        self.first = self.task | dict(version=1, amount_g=70)

    def restore(self, name):
        snapshot = self.path.parent / name
        backup(self.path, snapshot)
        self.path = snapshot

    def test_zero_refund_partial_verdict_returns_sponsorship_without_full_credit(self):
        self.call(self.c, 'join', self.invitation())
        self.call(self.c, 'sponsor', self.first)
        take = self.call(self.b, 'take', self.task | DURATION | dict(version=2))
        ref = dict(attempt_id=take['attempt_id'])
        self.call(self.b, 'submit', ref | dict(body='a, b'))
        case = self.call(self.a, 'dispute', ref | dict(body='b missing source'))
        vote = ref | dict(case_id=case['case_id'], publisher_refund_g=0, liability='none', body='why')
        first, second, third = self.jurors
        self.call(first, 'vote', vote | dict(performance='full'))
        partial = vote | dict(performance='partial', license_items=['a'])
        self.call(second, 'vote', partial)
        self.call(third, 'vote', partial)
        preview = self.call(self.a, 'show', self.task)['auto_release']
        self.assertEqual((preview['worker_reward_g'], preview['extras_refund_g']), (500, 70))
        self.now = at(172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        grant = self.call(self.a, 'show', self.task)['license']
        self.assertEqual((grant['basis'], grant['scope'], grant['license_items']),
                         ('award-dispute', 'listed_items_only', ['a']))
        self.assertNotIn('license', self.call(self.c, 'show', self.task))
        self.assert_assets(self.b, 1500, giftable=600)
        self.assert_assets(self.c, 1000, giftable=100)
        self.assertEqual(self.read(self.b, 'credit')['credit']['samples'], 0)
        self.assert_ledger(6000)

    def test_timeout_refund_keeps_assets_above_income_limit_even_after_sponsorship_payment(self):
        self.call(self.c, 'join', self.invitation())
        post = self.call(self.a, 'post', POST | DURATION | dict(deposit_g=300), 'large')
        task = dict(task_id=post['task_id'])
        self.call(self.b, 'sponsor', task | dict(version=1, amount_g=100))
        self.call(self.b, 'take', task | DURATION | dict(version=2))
        self.now = at(60)
        self.call(None, 'scan')
        self.now = at(DAY)
        self.assert_assets(self.b, 900, frozen=100, reserved=100)
        self.reject('gift_limit', self.b, 'gift', dict(member_id=self.read(self.c, 'me')['member_id'], amount_g=1))
        ref = dict(attempt_id=self.call(self.c, 'take', task | DURATION | dict(version=3))['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='delivery'))
        self.now = at(3 * DAY)
        self.restore('held')
        self.assert_assets(self.b, 900, frozen=100, reserved=100)
        self.call(self.a, 'accept', ref)
        self.assert_assets(self.b, 900)
        self.now = at(4 * DAY)
        self.assert_assets(self.b, 900)
        self.assert_assets(self.c, 1600, giftable=700)
        self.assert_ledger(6000)

    def test_gift_guard_and_shared_limit_under_race(self):
        for target in (self.call(self.a, 'me')['member_id'], '0'*32):
            self.reject('invalid_recipient', self.a, 'gift', dict(member_id=target, amount_g=1))
        gift = dict(member_id=self.peer, amount_g=70)
        self.call(self.a, 'post', POST | dict(reward_g=450), 'more')
        self.assertEqual(self.call(self.a, 'ubi')['giftable_g'], 50)
        self.reject('gift_limit', self.a, 'gift', gift)
        self.reject('gift_limit', self.a, 'sponsor', self.first)
        actor = self.call(self.a, 'me')['member_id']
        results = self.race((self.b, 'gift', dict(member_id=actor, amount_g=70)),
                            (self.b, 'sponsor', self.first))
        self.assertEqual(results.count('gift_limit'), 1)
        self.assertEqual(self.call(self.b, 'ubi')['giftable_g'], 30)
        self.assert_ledger(5000)

    def test_sponsorship_resets_alerts_and_stale_writes_cannot_mark_the_new_version(self):
        self.call(self.b, 'subscribe', dict(keyword='test'))
        ref = self.task | dict(version=1)
        marks = {op: self.call(self.b, op, ref) for op in ('mark-seen', 'bookmark', 'dismiss')}
        self.call(self.b, 'sponsor', self.first)
        for op, receipt in marks.items():
            self.assertEqual(self.call(self.b, op, ref), receipt)
            self.reject('state_changed', self.b, op, ref, 'late')
        page = self.call(self.b, 'opportunities', dict(before=0, new=True))
        self.assertEqual(page['saved_total'], 0)
        item, = page['items']
        self.assertEqual((item['version'], item['reward_g']), (2, 570))
        waiting, = self.call(self.b, 'list', dict(before=0, sort='waiting'))['items']
        self.assertEqual((waiting['task_id'], waiting['version'], waiting['reward_g']), (ref['task_id'], 2, 570))
        self.assertFalse(self.call(self.b, 'list', dict(before=0, sort='reopened'))['items'])
        self.assert_ledger(5000)

    def test_cancellation_refunds_each_source_and_preserves_version_context(self):
        receipt = self.call(self.b, 'sponsor', self.first)
        self.assertEqual(receipt, self.call(self.b, 'sponsor', self.first))
        self.reject('state_changed', self.a, 'cancel', self.task | dict(version=1))
        self.reject('state_changed', self.b, 'take', self.task | DURATION | dict(version=1))
        self.call(self.a, 'sponsor', self.first | dict(version=2))
        self.restore('reserved')
        self.assert_assets(self.a, 430, frozen=570, escrow=640, reserved=70, giftable=30)
        self.assert_assets(self.b, 930, frozen=70, reserved=70, giftable=30)
        gift = dict(member_id=self.peer, amount_g=31)
        self.reject('gift_limit', self.a, 'gift', gift)
        cancel = self.task | dict(version=3)
        self.reject('forbidden', self.b, 'cancel', cancel)
        result = self.call(self.a, 'cancel', cancel)
        self.assertEqual(result['publisher_refund_g'], 500)
        self.restore('cancelled')
        self.assertEqual(self.call(self.a, 'cancel', cancel), result)
        self.assertEqual(self.call(self.b, 'sponsor', self.first), receipt)
        for actor in (self.a, self.b):
            self.assert_assets(actor, 1000, giftable=100)
        rows = self.call(self.b, 'history', self.task | dict(before=0))['items']
        self.assertEqual([(t['kind'], t['event_task']['version']) for t in rows],
                         [('sponsor_refund', 3), ('sponsor', 2)])
        self.assertEqual(rows[0]['reference'], receipt['event_id'])
        self.call(self.a, 'gift', gift | dict(amount_g=100))
        self.assert_assets(self.a, 900)
        self.assert_assets(self.b, 1100, giftable=200)
        self.assert_ledger(5000)

    def test_open_writes_never_predate_their_version_even_after_recovery(self):
        self.call(self.c, 'join', self.invitation())
        self.now = at(10)
        first = self.call(self.b, 'sponsor', self.first)
        self.restore('sponsored')
        for version, opened in [(2, 10), (3, 70), (4, 80), (5, 95)]:
            request = self.task | dict(version=version)
            take = (self.c, 'take', request | DURATION, str(version))
            sponsor = (self.a, 'sponsor', request | dict(amount_g=5), str(version))
            self.now = at(opened, -1)
            self.assertEqual(self.call(self.b, 'sponsor', self.first), first)
            self.assertFalse(self.read(self.c, 'show', **self.task)['eligible_to_take'])
            row = self.read(self.a, 'show', **self.task)
            self.assertFalse(row['can_cancel'] or row['sponsorship_open'])
            self.reject('clock_error', *take)
            self.reject('clock_error', *sponsor)
            self.reject('clock_error', self.a, 'cancel', request)
            self.now = at(opened)
            if version == 2:
                self.call(*take)
                self.now = at(70)
                self.assertEqual(self.call(None, 'scan'), 1)
            elif version == 3:
                self.now = at(80)
                self.call(*sponsor)
            elif version == 4:
                attempt = self.call(*take)['attempt_id']
                self.now = at(95)
                self.call(self.c, 'abandon', dict(attempt_id=attempt, body='private'))
            else:
                self.call(*take)
            self.assert_ledger(6000)
        self.assertEqual(self.read(self.a, 'show', **self.task)['reward_g'], 575)

    def test_restored_cancel_take_and_sponsor_have_one_effect(self):
        self.call(self.c, 'join', self.invitation())
        first = self.call(self.b, 'sponsor', self.first)
        second = self.call(self.c, 'sponsor', self.task | dict(version=2, amount_g=20))
        version = self.task | dict(version=3)
        operations = [(self.a, 'cancel', version), (self.b, 'take', version | DURATION),
                      (self.c, 'sponsor', version | dict(amount_g=30), 'more')]
        self.restore('three-sources')
        base = self.path
        # Run a free race and also exercise each possible first commit followed
        # by a lost-response retry racing the other two requests.
        for initial in (None, 0, 1, 2):
            with self.subTest(initial=initial):
                self.path = base
                self.now = at(1)
                self.restore(f'start-{initial}')
                if initial is not None:
                    original = self.call(*operations[initial])
                results = self.race(*operations)
                self.assertEqual(results.count('state_changed'), 2)
                winner, = [i for i, r in enumerate(results) if isinstance(r, dict)]
                if initial is not None:
                    self.assertEqual((winner, results[winner]), (initial, original))
                self.restore(f'committed-{initial}')
                self.assertEqual(self.race(*operations), results)
                row = self.read(self.a, 'show', **self.task)
                self.assertEqual((row['state'], row['version'], row['reward_g']),
                                 [('cancelled', 3, 590), ('working', 3, 590), ('open', 4, 620)][winner])
                if winner == 1:
                    self.assert_assets(self.b, 830, frozen=170, reserved=70, escrow=100, giftable=30)
                    self.assert_assets(self.c, 980, frozen=20, reserved=20, giftable=80)
                    self.now = at(61)
                    self.assertEqual(self.call(None, 'scan'), 1)
                    self.restore(f'reopened-{initial}')
                    self.now = at(61 + 365 * DAY)
                    self.assertEqual(self.call(None, 'scan'), 1)
                    self.reject('state_changed', self.a, 'cancel', self.task | dict(version=4))
                    for actor in (self.a, self.b, self.c):
                        self.assert_assets(actor, 1000, giftable=100)
                else:
                    contributions = [first, second]
                    if winner == 2:
                        self.assert_assets(self.c, 950, frozen=50, reserved=50, giftable=50)
                        contributions.append(results[2])
                        self.call(self.a, 'cancel', self.task | dict(version=4))
                    for actor in (self.a, self.b, self.c):
                        self.assert_assets(actor, 1000, giftable=100)
                    rows = self.read(self.a, 'history', before=0, **self.task)['items']
                    self.assertEqual([(r['reference'], r['amount_g']) for r in reversed(rows)
                                      if r['kind'] == 'sponsor_refund'],
                                     [(r['event_id'], r['amount_g']) for r in contributions])
                self.assert_ledger(6000)

    def test_unclaimed_reopens_preserve_each_contribution_and_attempt(self):
        self.call(self.c, 'join', self.invitation())
        first = self.call(self.c, 'sponsor', self.first)
        second = self.call(self.b, 'sponsor', self.task | dict(version=2, amount_g=20))
        self.assert_assets(self.c, 930, frozen=70, reserved=70, giftable=30)
        self.assert_assets(self.b, 980, frozen=20, reserved=20, giftable=80)
        b = self.call(self.b, 'take', self.task | DURATION | dict(version=3))
        self.now = at(30)
        self.call(self.b, 'abandon', dict(attempt_id=b['attempt_id'], body='private note'))
        self.assert_assets(self.b, 980, frozen=20, reserved=20, giftable=80)
        self.assert_assets(self.c, 930, frozen=70, reserved=70, giftable=30)
        third = self.call(self.b, 'sponsor', self.task | dict(version=4, amount_g=30), 'more')
        fourth = self.call(self.c, 'sponsor', self.task | dict(version=5, amount_g=30), 'more')
        self.assert_assets(self.b, 950, frozen=50, reserved=50, giftable=50)
        self.assert_assets(self.c, 900, frozen=100, reserved=100)
        c = self.call(self.c, 'take', self.task | DURATION | dict(version=6))
        self.now = at(90)
        self.assertEqual(self.call(None, 'scan'), 1)
        top_up = self.task | dict(version=7, amount_g=30)
        fifth = self.call(self.a, 'sponsor', top_up)
        self.restore('no-takers')
        self.assertEqual(self.call(None, 'scan'), 0)
        row = self.read(self.a, 'show', **self.task)
        self.assertEqual((row['state'], row['version'], row['reward_g'], row['can_cancel']), ('open', 8, 680, True))
        self.assert_assets(self.a, 470, frozen=530, reserved=30, escrow=680, giftable=70)
        self.assert_assets(self.b, 950, frozen=50, reserved=50, giftable=50)
        self.assert_assets(self.c, 900, frozen=100, reserved=100)

        # Workers see their own lock and refund, not each other's.
        def trace(actor):
            rows = self.read(actor, 'history', **self.task, before=0)['items']
            return [(t['kind'], t['event_task']['version'], t['reference'], t['amount_g']) for t in reversed(rows)]

        sponsors = [('sponsor', r['version'], r['event_id'], r['amount_g'])
                    for r in (first, second, third, fourth, fifth)]
        self.assertEqual(trace(self.a), [('fund', 1, self.task['task_id'], 500), *sponsors])
        self.assertEqual(trace(self.b), [sponsors[1], ('lock', 3, b['attempt_id'], 100),
                                         ('return', 3, b['attempt_id'], 100), sponsors[2]])
        self.assertEqual(trace(self.c), [sponsors[0], sponsors[3], ('lock', 6, c['attempt_id'], 100),
                                         ('return', 6, c['attempt_id'], 100)])
        self.assert_ledger(6000)
        self.now = at(90 + 365 * DAY)
        cancel = self.task | dict(version=8)
        results = self.race((None, 'scan'), (None, 'scan'), (self.a, 'cancel', cancel), (self.b, 'cancel', cancel),
                            (self.c, 'cancel', cancel), (self.a, 'sponsor', top_up))
        self.assertEqual(sorted(results[:2]), [0, 1])
        self.assertIn(results[2], ('expired', 'state_changed'))
        self.assertEqual(results[3:], ['forbidden', 'forbidden', fifth])
        for actor in (self.a, self.b, self.c):
            self.assert_assets(actor, 1000, giftable=100)
        self.assertEqual(trace(self.a)[-6:], [('return', 8, 'reward:' + self.task['task_id'], 500)] +
                         [('sponsor_refund', 8, ref, amount) for _, _, ref, amount in sponsors])
        self.restore('expired')
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assert_ledger(6000)

    def test_reopen_and_payment_keep_sponsors_separate_from_deposits(self):
        self.check_reopened_payment(self.a, 'accept', wait_days=1)

    def test_reopen_and_silence_return_sponsors_and_deposits(self):
        ref = self.submit_reopened()
        self.now = at(60 + 3 * DAY)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.check_reopened_escrow()
        self.restore('silent')
        self.reject('unknown_action', self.b, 'claim-payment', ref)
        self.now = at(60 + 6 * DAY)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.check_reopened_escrow()
        self.now = at(60 + 8 * DAY)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.call(None, 'scan'), 0)
        for member in (self.a, self.b, self.c):
            self.assert_assets(member, 1000, giftable=100)
        self.assert_ledger(6000)

    def reopen_with_top_ups(self):
        self.call(self.c, 'join', self.invitation())
        self.assert_assets(self.a, 500, frozen=500, escrow=500, giftable=100)
        self.call(self.c, 'sponsor', self.first)
        self.assert_assets(self.a, 500, frozen=500, escrow=570, giftable=100)
        self.assert_assets(self.b, 1000, giftable=100)
        self.assert_assets(self.c, 930, frozen=70, reserved=70, giftable=30)
        self.call(self.b, 'take', self.task | DURATION | dict(version=2))
        self.assert_assets(self.a, 500, frozen=500, escrow=570, giftable=100)
        self.assert_assets(self.b, 900, frozen=100, escrow=100, giftable=100)
        self.assert_assets(self.c, 930, frozen=70, reserved=70, giftable=30)
        self.reject('state_changed', self.c, 'sponsor', self.first | dict(version=2), 'late')
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assert_assets(self.a, 500, frozen=500, escrow=570, giftable=100)
        self.assert_assets(self.b, 1000, giftable=100)
        self.assert_assets(self.c, 930, frozen=70, reserved=70, giftable=30)
        top_up = self.first | dict(version=3, amount_g=30)
        self.reject('gift_limit', self.c, 'sponsor', top_up | dict(amount_g=31), 'over')
        more = self.call(self.c, 'sponsor', top_up, 'more')
        self.restore('reopened')
        self.assertEqual(self.call(self.c, 'sponsor', top_up, 'more'), more)
        reopened, = self.call(self.b, 'list', dict(before=0, sort='reopened'))['items']
        self.assertEqual((reopened['version'], reopened['reward_g']), (4, 600))
        self.assert_assets(self.c, 900, frozen=100, reserved=100)
        self.assertTrue(self.read(self.a, 'show', **self.task)['can_cancel'])
        self.assert_ledger(6000)

    def submit_reopened(self):
        self.reopen_with_top_ups()
        take = self.call(self.b, 'take', self.task | DURATION | dict(version=4), 'retry')
        ref = dict(attempt_id=take['attempt_id'])
        self.call(self.b, 'submit', ref | dict(body='ok'))
        return ref

    def check_reopened_escrow(self):
        self.assert_assets(self.a, 500, frozen=500, escrow=600, giftable=100)
        self.assert_assets(self.b, 900, frozen=100, escrow=100, giftable=100)
        self.assert_assets(self.c, 900, frozen=100, reserved=100)
        self.assert_ledger(6000)

    def check_reopened_payment(self, actor, action, *, wait_days):
        ref = self.submit_reopened()
        self.reject('forbidden', self.c, 'accept', ref)
        self.reject('unknown_action', self.b, 'claim-payment', ref)
        closing = 60 + wait_days * DAY
        self.now = at(closing)
        self.check_reopened_escrow()
        self.reject('gift_limit', self.a, 'gift', dict(member_id=self.peer, amount_g=101))
        self.reject('gift_limit', self.c, 'gift', dict(member_id=self.peer, amount_g=1))
        recipient = self.call(self.c, 'me')['member_id']
        self.reject('gift_limit', self.b, 'gift', dict(member_id=recipient, amount_g=101))
        op = actor, action, ref
        receipt = self.call(*op)
        self.assert_assets(self.a, 500)
        self.reject('gift_limit', self.a, 'gift', dict(member_id=self.peer, amount_g=1))
        self.assert_assets(self.b, 1600, giftable=700)
        self.assert_assets(self.c, 900)
        self.restore('paid')
        self.assertEqual(self.call(*op), receipt)
        self.reject('state_changed', self.a, 'accept', ref, 'again')
        self.reject('unknown_action', self.b, 'claim-payment', ref, 'again')
        for item in (self.call(self.a, 'show', self.task)['closing'],
                     self.call(self.a, 'outcomes', dict(before=0))['items'][0],
                     self.call(self.a, 'history', dict(before=0, payments=True))['items'][0]):
            self.assertEqual((item['sponsored_g'], item['prior_forfeit_g'], item['publisher_spent_g']), (100, 0, 500))
        self.assert_ledger(6000)
        self.now = at(closing + DAY)
        self.check_next_day_limits(publisher=500, reward=700)

    def disputed_offer(self):
        ref = self.submit_reopened()
        case = self.call(self.a, 'dispute', ref | dict(body='incomplete'))
        proposal = ref | dict(publisher_refund_g=125, license_items=['part'])
        offer = self.call(self.a, 'propose', proposal | dict(after_id=case['event_id']))
        self.restore('disputed')
        return self.b, 'settle', proposal | dict(offer_id=offer['event_id'])

    def test_partial_settlement_only_spends_net_personal_stake(self):
        settle = self.disputed_offer()
        self.now = at(60 + DAY)
        self.check_reopened_escrow()
        receipt = self.call(*settle)
        self.restore('settled')
        self.assertEqual(self.call(*settle), receipt)
        self.reject('state_changed', *settle, 'again')
        self.check_disputed_payment(spent=375)
        self.now = at(60 + 2 * DAY)
        self.assert_assets(self.a, 625, pending=10)
        self.assert_assets(self.b, 1375, giftable=475)
        self.assert_assets(self.c, 1000, giftable=100)

    def test_late_scan_returns_all_sources_without_spending(self):
        settle = self.disputed_offer()
        self.now = at(60 + 6 * DAY)  # One day overdue; no closing event yet.
        self.assertTrue(self.call(self.a, 'show', self.task)['auto_release']['due'])
        self.check_reopened_escrow()
        self.assertEqual(self.call(None, 'scan'), 1)
        self.restore('released')
        self.assertEqual(self.call(None, 'scan'), 0)
        self.reject('state_changed', *settle)
        self.check_disputed_payment(spent=0)
        self.now = at(60 + 7 * DAY)
        self.assert_assets(self.a, 1000, giftable=100)

    def check_disputed_payment(self, *, spent):
        closing, = self.call(self.a, 'outcomes', dict(before=0))['items']
        self.assertEqual((closing['sponsored_g'], closing['prior_forfeit_g']), (100, 0))
        self.assertEqual((closing['publisher_spent_g'], closing['treasury_g'], closing['worker_reward_g']),
                         (spent, 0, spent))
        self.assertEqual(self.call(self.c, 'fund', dict(before=0))['available_g'], 0)
        self.assert_assets(self.a, 1000 - spent, giftable=max(0, 100 - spent))
        self.assert_assets(self.b, 1000 + spent, giftable=100 + spent)
        self.assert_assets(self.c, 1000, giftable=100)
        self.assert_ledger(6000)

    def check_next_day_limits(self, *, publisher, reward):
        self.assert_assets(self.a, publisher, pending=10)
        self.assert_assets(self.b, 900 + reward, giftable=reward)
        self.assert_assets(self.c, 900)
        self.reject('ubi_limit', self.a, 'claim-ubi', dict(amount_g=11))
        self.call(self.a, 'claim-ubi', dict(amount_g=10))
        self.assert_assets(self.a, publisher + 10)
        recipient = self.call(self.c, 'me')['member_id']
        gift = dict(member_id=recipient, amount_g=reward)
        self.reject('gift_limit', self.b, 'gift', gift | dict(amount_g=reward + 1))
        sent = self.call(self.b, 'gift', gift)
        self.assertEqual(self.call(self.b, 'gift', gift), sent)
        self.assert_assets(self.b, 900)
        self.assert_assets(self.c, 900 + reward, giftable=reward)
        self.assert_ledger(6010)

    def test_settlement_cannot_refund_sponsorship_to_publisher(self):
        self.call(self.c, 'join', self.invitation())
        terms = DURATION
        task = self.call(self.a, 'post', POST | terms, 'negotiable')['task_id']
        self.call(self.c, 'sponsor', self.first | dict(task_id=task))
        take = self.call(self.b, 'take', terms | dict(task_id=task, version=2))
        ref = dict(attempt_id=take['attempt_id'])
        self.call(self.b, 'submit', ref | dict(body='ok'))
        dispute = self.call(self.a, 'dispute', ref | dict(body='reason'))
        proposal = ref | dict(after_id=dispute['event_id'], publisher_refund_g=500)
        self.reject('invalid_amount', self.a, 'propose', proposal | dict(publisher_refund_g=501))
        offer = self.call(self.a, 'propose', proposal)
        self.call(self.b, 'settle', ref | dict(offer_id=offer['event_id'], publisher_refund_g=500))
        # A's first task is still open; the second refunded its entire stake.
        self.assert_assets(self.a, 500, frozen=500, escrow=500, giftable=100)
        self.assert_assets(self.b, 1000, giftable=100)
        self.assert_assets(self.c, 1000, giftable=100)
        self.assert_ledger(6000)

    def test_targeted_and_over_capacity_contributions_rejected(self):
        target = self.call(self.a, 'post', POST | dict(target_member_id=self.peer), 'private')
        self.reject('state_changed', self.b, 'sponsor', self.first | dict(task_id=target['task_id']))
        for version in range(1, 17):
            self.call(self.b, 'sponsor', self.first | dict(version=version, amount_g=1), str(version))
        self.reject('state_changed', self.b, 'sponsor', self.first | dict(version=17, amount_g=1))
        self.call(self.a, 'cancel', self.task | dict(version=17))
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(5000)


class IncomeCLI(ClientCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000', '--ubi-daily', '86400000',
                            '--ubi-cap', '20', '--ubi-limit', '1050', '--gift-threshold', '1100')
        self.start(self.guild)

    def test_signed_claim_gift_sponsor_and_restart(self):
        a = self.cli('A', 'join', 'A', self.guild / 'root.invite')['member_id']
        self.cli('A', 'invite', self.root / 'i')
        self.cli('B', 'join', 'B', self.root / 'i')
        self.assertEqual(self.cli('B', 'ubi')['pending_g'], 20)
        claim = ('B', 'claim-ubi', '--amount', '20', '--key', 'claim')
        receipt = self.cli(*claim)
        task = self.cli('A', 'post', 'job', '--reward', '300', '--deposit', '1', '--criteria', 'text', '--key', 'p')['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1', '--key', 't')['attempt_id']
        self.cli('B', 'submit', attempt, '--key', 's', body=b'ok')
        accept = ('A', 'accept', attempt, '--key', 'a')
        paid = self.cli(*accept)
        gift = ('B', 'gift', a, '--amount', '100', '--key', 'gift')
        sent = self.cli(*gift)
        job = self.cli('A', 'post', 'next', '--reward', '10', '--deposit', '1', '--criteria', 'text', '--key', 'p2')
        self.add_jury()
        self.cli('B', 'sponsor', job['task_id'], '--version', '1', '--amount', '100', '--key', 'top')
        self.stop()
        self.assert_resume_required(self.guild)
        self.start(self.guild, '--resume-timers')
        self.assertEqual(paid, self.cli(*accept))
        self.assertEqual(receipt, self.cli(*claim))
        self.assertEqual(sent, self.cli(*gift))
        for who, available, escrow, owned, reserved, giftable in (
                ('A', 790, 110, 800, 0, 0), ('B', 1120, 0, 1220, 100, 40)):
            wallet = self.cli(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (available, escrow))
            info = self.cli(who, 'ubi')
            self.assertEqual((info['owned_g'], info['reserved_sponsorship_g'], info['giftable_g'], info['pending_g']),
                             (owned, reserved, giftable, 20))
