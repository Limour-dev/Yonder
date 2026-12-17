import sqlite3

from tests.contracts import ContractCase, DURATION, OPTIONS, at
from tests.guild import POST, key_hash
from yonder.store import backup, connect


class Dispute(ContractCase):
    def start(self, options=DURATION):
        self.start_contract(options)

    def submit(self):
        self.call(self.b, 'submit', self.ref | {'body': 'private delivery'})
        self.reason = self.ref | {'body': 'private objection'}

    def open_case(self):
        self.submit()
        case = self.call(self.a, 'dispute', self.reason)
        self.proposal = self.ref | {'after_id': case['event_id'], 'publisher_refund_g': 125, 'license_items': ['delivery']}

    def confirmation(self, offer):
        terms = self.ref | dict(offer_id=offer['event_id'], publisher_refund_g=offer['publisher_refund_g'])
        if offer['license_items']:
            terms['license_items'] = offer['license_items']
        return terms

    def test_paid_offer_requires_exact_ordered_scope_and_grants_only_on_payment(self):
        self.start()
        self.open_case()
        terms = self.proposal.copy()
        terms.pop('license_items')
        self.reject('invalid_fields', self.a, 'propose', terms)
        items = ['section A', 'table B']
        for bad in ([], ['A', 'A'], [' A'], ['yonder:hpke:secret'], ['x' * 129]):
            self.reject('invalid_fields', self.a, 'propose', terms | dict(license_items=bad))
        self.reject('invalid_fields', self.a, 'propose', self.proposal | dict(publisher_refund_g=500))
        offer = self.call(self.a, 'propose', terms | dict(license_items=items))
        self.assertNotIn('license', offer)
        self.assertNotIn('license', self.show())
        self.assertEqual(self.show()['offer']['license_items'], items)
        confirm = self.ref | dict(offer_id=offer['event_id'], publisher_refund_g=125)
        self.reject('invalid_fields', self.b, 'settle', confirm)
        for other in (items[:1], items[::-1], items + ['extra']):
            self.reject('state_changed', self.b, 'settle', confirm | dict(license_items=other))
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
        receipt = self.call(self.b, 'settle', confirm | dict(license_items=items))
        grant = dict(beneficiary_kind='member', beneficiary_id=self.show()['publisher'], rights='nonexclusive_use',
                     scope='listed_items_only', license_items=items, basis='settle', event_id=receipt['event_id'],
                     effective_at=self.now, version=1, **self.task, **self.ref)
        self.assertEqual(receipt['license'], grant)
        for actor in (self.a, self.b):
            self.assertEqual(self.call(actor, 'show', self.task)['license'], grant)
        self.reject('idempotency_conflict', self.b, 'settle', confirm | dict(license_items=items[::-1]))
        self.assert_ledger(2000)

    def test_cannot_dispute_after_acceptance(self):
        self.start()
        self.submit()
        self.call(self.a, 'accept', self.ref)
        self.reject('state_changed', self.b, 'dispute', self.reason)
        self.assert_ledger(2000)

    def test_publisher_objection_blocks_payment_but_not_access(self):
        # Reading the text is observable; whether it may be used is not enforced by show.
        self.call(self.c, 'join', self.invitation())
        terms = dict(review_seconds=10, fallback_seconds=30)
        post = self.call(self.a, 'post', POST | terms | dict(criteria='Return the text ABC'))
        task = dict(task_id=post['task_id'])
        ref = dict(attempt_id=self.call(self.b, 'take', task | terms | dict(version=1))['attempt_id'])
        self.call(self.b, 'submit', ref | dict(body='ABC'))
        before = self.call(self.a, 'show', task)
        self.assertEqual(before['submission']['body'], 'ABC')
        self.now = at(10, -1)
        self.call(self.a, 'dispute', ref | dict(body='rejected'))
        self.reject('unknown_action', self.b, 'claim-payment', ref)
        self.now = at(40 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        after = self.call(self.a, 'show', task)
        self.assertEqual(after['submission'], before['submission'])
        self.assertNotIn('license', after)
        self.assertEqual(after['terms']['rights'], before['terms']['rights'])
        self.assertNotIn('submission', self.call(self.c, 'show', task))
        closing = after['closing']
        self.assertEqual((closing['state'], closing['worker_reward_g'], closing['treasury_g']), ('fallback', 0, 0))
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 1000)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(3000)

    def test_private_evidence_no_unilateral_release_before_deadline(self):
        self.call(self.c, 'join', self.invitation())
        self.start()
        self.reject('state_changed', self.b, 'dispute', self.ref | {'body': 'early'})
        self.submit()
        for body in (' ', 'a\0b', 'a' * 8193):
            self.reject('invalid_text', self.b, 'dispute', self.ref | {'body': body})
        self.reject('forbidden', self.c, 'dispute', self.reason)
        self.now = at(3600)
        case = self.call(self.b, 'dispute', self.reason)
        self.assertEqual(case['state'], 'disputed')
        self.assertNotIn('private', str(case))
        self.assertEqual(self.call(self.b, 'dispute', self.reason), case)
        self.reject('state_changed', self.a, 'accept', self.ref)
        self.reject('state_changed', self.a, 'dispute', self.reason)
        proposal = self.ref | {'after_id': case['event_id'], 'publisher_refund_g': 0, 'license_items': ['private delivery']}
        self.reject('forbidden', self.c, 'propose', proposal)
        offer = self.call(self.b, 'propose', proposal)
        confirm = self.confirmation(offer)
        self.reject('forbidden', self.c, 'settle', confirm)
        self.reject('forbidden', self.b, 'settle', confirm)
        self.reject('state_changed', self.a, 'settle', confirm | {'publisher_refund_g': 1})
        self.now = at(3600 + 259199, 999999)
        self.assertEqual(self.call(None, 'scan'), 0)
        for actor in (self.a, self.b):
            row = self.call(actor, 'show', self.task)
            self.assertEqual(row['dispute']['body'], self.reason['body'])
            self.assertEqual(row['offer']['event_id'], offer['event_id'])
        public = self.call(self.c, 'show', self.task)
        self.assertEqual(public['state'], 'disputed')
        self.assertNotIn('dispute', public)
        self.assertNotIn('offer', public)
        self.assertNotIn('private', str(public))
        self.assertFalse(self.call(self.c, 'list', {'before': 0})['items'])
        self.assertFalse(self.call(self.c, 'archive', {'before': 0})['items'])
        listing, = self.call(self.c, 'court', {'before': 0})['items']
        self.assertEqual(listing['state'], 'disputed')
        self.assertNotIn('private', str(listing))
        # One microsecond short of 73 h at 10 G/day, still no release.
        remainder = 36_000_000_000 - 10
        self.assert_assets(self.a, 500, frozen=500, escrow=500, pending=30, remainder=remainder)
        self.assert_assets(self.b, 900, frozen=100, escrow=100, pending=30, remainder=remainder)
        receipt = self.call(self.a, 'settle', confirm)
        self.assertEqual(self.call(self.a, 'settle', confirm), receipt)
        self.assertFalse(self.call(self.c, 'court', {'before': 0})['items'])
        archived, = self.call(self.c, 'archive', {'before': 0})['items']
        self.assertEqual((archived['state'], archived['task_id']), ('completed', listing['task_id']))
        self.assertNotIn('private', str(archived))
        self.assert_assets(self.a, 500, pending=30, remainder=remainder)
        self.assert_assets(self.b, 1500, pending=30, remainder=remainder)
        self.assert_ledger(3000)

    def test_full_settlement_returns_extensions_without_repaying_prior_worker(self):
        self.call(self.c, 'join', self.invitation())
        self.start(OPTIONS)
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        claim = self.call(self.c, 'take', self.take | {'version': 2})
        old, self.ref = self.ref, {'attempt_id': claim['attempt_id']}
        self.call(self.c, 'extend', self.ref | {'add_deposit_g': 100})
        self.call(self.c, 'submit', self.ref | {'body': 'delivery'})
        self.reject('expired', self.b, 'dispute', old | {'body': 'stale'})
        case = self.call(self.c, 'dispute', self.ref | {'body': 'reason'})
        self.assertNotIn('dispute', self.call(self.b, 'show', self.task))
        proposal = self.ref | {'after_id': case['event_id'], 'publisher_refund_g': 500}
        for amount in (True, -1, 1.5):
            self.reject('invalid_integer', self.a, 'propose', proposal | {'publisher_refund_g': amount})
        self.reject('invalid_amount', self.a, 'propose', proposal | {'publisher_refund_g': 501})
        offer = self.call(self.a, 'propose', proposal)
        self.assertEqual((offer['worker_reward_g'], offer['total_deposit_g']), (0, 200))
        self.assertNotIn('extras_refund_g', offer)
        closed = self.call(self.c, 'settle', self.confirmation(offer))
        self.assertNotIn('license', closed)
        self.assertNotIn('license', self.show())
        self.assertEqual(self.call(self.b, 'history', dict(before=0, event_id=closed['event_id']))['items'], [])
        for actor, amount in ((self.a, 1000), (self.b, 1000), (self.c, 1000)):
            self.assertFalse(self.call(actor, 'history', dict(before=0, payments=True))['items'])
            wallet = self.call(actor, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (amount, 0))
        self.assert_ledger(3000)

    def test_counteroffer_stale_confirmation_and_concurrent_replay(self):
        self.start()
        self.open_case()
        first = self.call(self.a, 'propose', self.proposal)
        self.reject('state_changed', self.b, 'propose', self.proposal)
        counter = self.proposal | {'after_id': first['event_id'], 'publisher_refund_g': 100}
        second = self.call(self.b, 'propose', counter)
        self.reject('state_changed', self.b, 'settle', self.confirmation(first))
        self.reject('idempotency_conflict', self.a, 'propose', counter)
        confirm = self.confirmation(second)
        op = (self.a, 'settle', confirm)
        results = self.race(*[(*op, str(i)) for i in range(4)])
        self.assertEqual(results.count('state_changed'), 3)
        index = next(i for i, result in enumerate(results) if isinstance(result, dict))
        self.assertEqual(self.call(*op, str(index)), results[index])
        self.assertEqual(self.call(self.a, 'propose', self.proposal), first)
        self.assertEqual(self.call(self.a, 'show', self.task)['state'], 'completed')
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 600)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1400)
        self.assertEqual(self.call(self.a, 'ubi')['owned_g'], 600)
        self.assertEqual(self.call(self.b, 'ubi')['owned_g'], 1400)
        self.assert_ledger(2000)

    def test_replacement_and_confirmation_cannot_predate_the_offer(self):
        self.start()
        self.open_case()
        self.now = at(10)
        propose = self.a, 'propose', self.proposal
        first = self.call(*propose)
        replace = self.a, 'propose', self.proposal | dict(after_id=first['event_id']), 'replace'
        self.now = at(10, -1)
        self.assertEqual(self.call(*propose), first)
        self.reject('clock_error', self.b, 'settle', self.confirmation(first))
        self.reject('clock_error', *replace)
        self.now = at(10)
        second = self.call(*replace)
        # Equal amounts and timestamps do not make the old ID valid again.
        self.reject('state_changed', self.b, 'settle', self.confirmation(first))
        self.call(self.b, 'settle', self.confirmation(second))
        self.assert_ledger(2000)

    def test_full_refund_no_zero_transfer_and_rollback(self):
        self.start()
        self.open_case()
        proposal = self.ref | dict(after_id=self.proposal['after_id'], publisher_refund_g=500)
        offer = self.call(self.a, 'propose', proposal)
        confirm = self.confirmation(offer)
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='settle'
                          BEGIN SELECT RAISE(ABORT,'after transfers'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(self.b, 'settle', confirm)
            db.execute('DROP TRIGGER interrupt')
            self.assertEqual(self.call(self.a, 'show', self.task)['state'], 'disputed')
            self.assert_assets(self.a, 500, frozen=500, escrow=500)
            self.assert_assets(self.b, 900, frozen=100, escrow=100)
            receipt = self.call(self.b, 'settle', confirm)
            self.assertEqual(receipt['worker_reward_g'], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM transfers WHERE event_id=?',
                                        (int(receipt['event_id'], 16),)).fetchone()[0], 2)
            for table in ('disputes', 'offers'):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    db.execute(f'DELETE FROM {table}')
        for actor in (self.a, self.b):
            self.assert_assets(actor, 1000)
        self.assert_ledger(2000)

    def test_dispute_races_accept(self):
        self.start()
        self.submit()
        results = self.race((self.a, 'accept', self.ref), (self.b, 'dispute', self.reason))
        self.assertEqual(results.count('state_changed'), 1)
        state = self.call(self.a, 'show', self.task)['state']
        self.assertEqual(state, 'disputed' if results[0] == 'state_changed' else 'completed')
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500 if state == 'disputed' else 0)
        self.assert_ledger(2000)


class SettlementCompetition(ContractCase):
    policy = dict(public_fund_g=900, asset_limit_g=400, gift_threshold_g=600)

    def setUp(self):
        super().setUp()
        self.call(self.c, 'join', self.invitation())
        reviewer = self.read(self.b, 'me')['member_id']
        budget = self.call(self.a, 'open-budget', dict(title='test', reviewer_id=reviewer, amount_g=700))
        self.project = dict(budget_id=budget['budget_id'])
        self.add_jury()
        self.cases = {}
        terms = DURATION | dict(fallback_seconds=30)
        for key, source in [('personal', {}), ('official', self.project)]:
            post = self.call(self.b, 'post', POST | terms | source | dict(reward_g=501), key)
            task = dict(task_id=post['task_id'])
            self.call(self.a, 'sponsor', task | dict(version=1, amount_g=49), key)
            taken = self.call(self.c, 'take', task | terms | dict(version=2), key)
            ref = dict(attempt_id=taken['attempt_id'])
            self.call(self.c, 'submit', ref | dict(body='private delivery'), key)
            case = self.call(self.b, 'dispute', ref | dict(body='private objection'), key)
            scope = ref | dict(license_items=['private delivery'])
            propose = self.b, 'propose', scope | dict(after_id=case['event_id'], publisher_refund_g=125), key
            offer = self.call(*propose)
            replace = self.b, 'propose', scope | dict(after_id=offer['event_id'], publisher_refund_g=300), key + '-new'
            confirm = self.c, 'settle', scope | dict(offer_id=offer['event_id'], publisher_refund_g=125), key
            self.cases[key] = task, propose, offer, replace, confirm
        self.call(self.a, 'close-budget', self.project)
        self.snapshot = self.path

    def test_replacing_offer_races_confirmation_and_scan(self):
        # Free scheduling, plus deterministic orders including lost replies.
        for delta in (-1, 0, 1):
            last = 'reconfirm' if delta < 0 else 'scan'
            for first in ('race', 'confirm', 'replace', last):
                with self.subTest(microseconds=delta, first=first):
                    self.compete(delta, first)

    def race_offers(self, delta, first):
        operations, committed = [], {}
        for key, (*_, replace, confirm) in self.cases.items():
            operations.extend((replace, confirm))
            if first in ('confirm', 'replace', 'reconfirm'):
                op = confirm if first == 'confirm' else replace
                if delta < 0:
                    committed[key] = self.call(*op)
                else:
                    # The first late member request commits only the system release.
                    self.reject('state_changed', *op)
        if first == 'scan':
            self.assertEqual(self.call(None, 'scan'), 2)
        *results, scanned = self.race(*operations, (None, 'scan'))
        if delta < 0 or first != 'race':
            self.assertEqual(scanned, 0)
        else:
            self.assertIn(scanned, (0, 1, 2))
        pairs = dict(zip(self.cases, zip(results[::2], results[1::2]), strict=True))
        for key, (new, settled) in pairs.items():
            self.assertEqual((new, settled).count('state_changed'), 1 if delta < 0 else 2)
            if delta < 0:
                winner = new if settled == 'state_changed' else settled
                self.assertIsInstance(winner, dict)
                if key in committed:
                    self.assertEqual(winner, committed[key])
        return pairs

    def compete(self, delta, first):
        self.path = self.snapshot.parent / f'{first}-{delta}'
        backup(self.snapshot, self.path)
        self.now = at(30 + 172800, delta)
        self.assert_assets(self.b, 499, frozen=501, escrow=550, giftable=400)
        self.assert_assets(self.c, 800, frozen=200, escrow=200, giftable=400)
        pairs = self.race_offers(delta, first)
        retries, closures = [], {}
        for key, (task, propose, offer, replace, confirm) in self.cases.items():
            new, settled = pairs[key]
            retries.extend([(propose, offer), (replace, new), (confirm, settled)])
            if isinstance(new, dict):
                self.assertEqual(new['at'], self.now)
                row = self.read(self.c, 'show', **task)
                self.assertEqual((row['state'], row['auto_release']['release_at']), ('disputed', at(30 + 172800)))
                self.assertEqual(row['offer']['event_id'], new['event_id'])
                self.reject('state_changed', *confirm)
                if first == 'reconfirm':
                    mismatch = confirm[2] | dict(offer_id=new['event_id'])
                    self.reject('state_changed', self.c, 'settle', mismatch, key + '-new')
                    revised = confirm[2] | dict(offer_id=new['event_id'], publisher_refund_g=300)
                    op = self.c, 'settle', revised, key + '-new'
                    settled = self.call(*op)
                    retries.append((op, settled))
                offer = new
            if isinstance(settled, dict):
                refund = 300 if first == 'reconfirm' else 125
                self.assertEqual((settled['offer_id'], settled['publisher_refund_g'], settled['at']),
                                 (offer['event_id'], refund, self.now))
                closures[key] = refund, settled['event_id']
        if delta < 0:
            self.now = at(30 + 172800)
            self.assertEqual(self.call(None, 'scan'), 2 - len(closures))
        closed = self.path.parent / ('closed-' + self.path.name)
        backup(self.path, closed)
        self.path = closed
        self.now = at(40 + 172800)
        self.assertEqual(self.race(*(op for op, _ in retries)), [result for _, result in retries])
        self.assertEqual(self.call(None, 'scan'), 0)
        self.check_closures(closures, delta)

    def check_closures(self, closures, delta):
        rewards = 0
        for key, (task, *_) in self.cases.items():
            refund, event = closures.get(key, (501, None))
            reward = 501 - refund
            rewards += reward
            row = self.read(self.b, 'show', **task)
            closing = row['closing']
            closed = at(30 + 172800, delta if event else max(0, delta))
            self.assertEqual((row['completed_at'], closing['closed_at']), (closed, closed))
            self.assertEqual(closing['state'], 'settled' if event else 'fallback')
            if event:
                self.assertEqual(closing['closing_event_id'], event)
            self.assertEqual((closing['publisher_refund_g'], closing['worker_reward_g'], closing.get('treasury_g', 0)),
                             (refund, reward, 0))
            self.assertEqual(self.read(self.c, 'show', **task)['closing']['deposit_returned_g'], 100)
        personal = closures.get('personal', (501,))[0]
        public = closures.get('official', (501,))[0]
        item, = self.read(self.a, 'budget', **self.project, before=0)['items']
        self.assertEqual((item['refund_to'], item['refund_g']), ('0000000000000002', public))
        fund = self.read(self.a, 'fund', before=0)
        self.assertEqual((fund['available_g'], fund['spent_g'], fund['budgeted_g'], fund['escrow_g']),
                         (399 + public, 501 - public, 0, 0))
        for actor, amount in [(self.a, 1000), (self.b, 499 + personal), (self.c, 1000 + rewards)]:
            self.assert_assets(actor, amount, giftable=max(0, amount - 600))
        self.assert_ledger(6900)


class ReviewWindow(ContractCase):
    options = DURATION | {'review_seconds': 300}

    def test_review_clock_cannot_precede_submission_or_objection(self):
        self.start_contract(self.options)
        self.now = at(5)
        delivery = self.ref | dict(body='private delivery')
        submitted = self.call(self.b, 'submit', delivery)
        self.now = at(5, -1)
        self.assertEqual(self.call(self.b, 'submit', delivery), submitted)
        objection = self.a, 'dispute', self.ref | dict(body='private reason')
        self.reject('clock_error', self.a, 'accept', self.ref)
        self.reject('unknown_action', self.b, 'claim-payment', self.ref)
        self.reject('clock_error', *objection)
        self.now = at(10)
        case = self.call(*objection)
        offer = self.b, 'propose', self.ref | dict(after_id=case['event_id'], publisher_refund_g=100, license_items=['part'])
        self.now = at(10, -1)
        self.assertEqual(self.call(*objection), case)
        self.reject('clock_error', *offer)
        self.now = at(10)
        proposal = self.call(*offer)
        self.call(self.a, 'settle', self.ref | dict(offer_id=proposal['event_id'], publisher_refund_g=100, license_items=['part']))
        self.assert_ledger(2000)

    def test_default_periods_and_automatic_case_without_volunteers(self):
        self.start_contract({})
        terms = self.show()['terms']
        self.assertEqual(terms['duration_seconds'], 86400)
        self.assertEqual(terms['extension_seconds'], 86400)
        self.assertEqual(terms['review_seconds'], 259200)
        self.assertEqual(terms['dispute']['fallback_seconds'], 259200)
        self.call(self.b, 'submit', self.ref | {'body': 'text'})
        self.now = at(259200)
        self.assertEqual(self.show()['state'], 'submitted')
        self.assert_assets(self.a, 500, frozen=500, escrow=500, pending=30)
        self.assert_assets(self.b, 900, frozen=100, escrow=100, pending=30)
        self.reject('unknown_action', self.b, 'claim-payment', self.ref)
        self.assertTrue(self.show()['review_expired'])
        self.reject('state_changed', self.a, 'accept', self.ref)
        case = self.show()
        self.assertIsNone(case['dispute']['actor'])
        self.assertFalse(case['arbitration']['panel_formed'])
        self.assertEqual(case['auto_release']['release_at'], at(518400 + 172800))
        self.assertEqual(self.call(None, 'scan'), 0)
        self.now = at(518400 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.show()['closing']['state'], 'fallback')
        for actor in (self.a, self.b):
            self.assert_assets(actor, 1000, pending=80)
        self.assert_ledger(2000)

    def test_lobby_separates_ready_and_upcoming_even_beyond_first_page(self):
        self.call(self.c, 'join', self.invitation())

        def deliver(key, seconds=None, publisher=None, worker=None):
            publisher, worker = publisher or self.a, worker or self.b
            options = DURATION.copy()
            if seconds:
                options['review_seconds'] = seconds
            post = POST | options | {'reward_g': 10, 'deposit_g': 1}
            task = self.call(publisher, 'post', post, key)['task_id']
            take = self.call(worker, 'take', options | {'task_id': task, 'version': 1}, key)
            ref = {'attempt_id': take['attempt_id']}
            receipt = self.call(worker, 'submit', ref | {'body': 'private delivery'}, key)
            return ref | {'task_id': task, 'review_until': receipt['review_until']}

        def windows(actor):
            return self.call(actor, 'lobby')['review_windows']

        later = deliver('long', 300)
        first = deliver('short', 60)
        tied = deliver('tie', 60)
        reverse = deliver('reverse', 30, self.b, self.a)
        defaults = [deliver(str(i)) for i in range(20)]
        self.now = at(59, 999999)
        self.assertEqual(windows(self.a), {'publisher': {'upcoming': first | {'count': 23}},
                                           'worker': {'ready': reverse | {'count': 1}}})
        self.now = at(60)
        expected = {'ready': first | {'count': 2}, 'upcoming': later | {'count': 21}}
        self.assertEqual(windows(self.a)['publisher'], expected)
        self.assertEqual(windows(self.b)['worker'], expected)
        self.assertEqual(windows(self.c), {'publisher': {}, 'worker': {}})
        for actor, action in ((self.a, 'reviews'), (self.b, 'deliveries')):
            page = self.call(actor, action, {'before': 0})
            self.assertTrue(page['next_before'])
            self.assertTrue(all(row['review_until'] == at(259200) for row in page['items']))
            rows = self.call(actor, action, {'before': page['next_before']})['items']
            self.assertEqual([row['review_expired'] for row in rows], [True, True, False])
            self.assertEqual([row['review_seconds_left'] for row in rows], [0, 0, 240])
            self.assertNotIn('can_claim_payment', rows[0])
        self.reject('state_changed', self.a, 'dispute', {'attempt_id': first['attempt_id'], 'body': 'private reason'})
        self.assertEqual(windows(self.b)['worker']['ready'], tied | {'count': 1})
        self.assertEqual(self.call(None, 'scan'), 2)
        self.assertEqual(windows(self.a)['publisher'], {'upcoming': later | {'count': 21}})
        self.call(self.a, 'accept', {'attempt_id': later['attempt_id']})
        remaining = {'upcoming': defaults[0] | {'count': 20}}
        self.assertEqual(windows(self.b)['worker'], remaining)
        self.assertEqual(windows(self.a)['publisher'], remaining)
        self.assert_ledger(3000)


class ReviewCompetition(ContractCase):
    policy = dict(asset_limit_g=700, gift_threshold_g=900)

    def setUp(self):
        super().setUp()
        self.first, self.second = key_hash(), key_hash()
        for member in (self.first, self.second, self.c):
            self.call(member, 'join', self.invitation())
        terms = DURATION | dict(review_seconds=300, fallback_seconds=30)
        self.task = dict(task_id=self.call(self.a, 'post', POST | terms)['task_id'])
        self.add_jury()
        self.call(self.first, 'sponsor', self.task | dict(version=1, amount_g=70))
        self.call(self.b, 'take', self.task | terms | dict(version=2))
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.call(self.second, 'sponsor', self.task | dict(version=3, amount_g=30))
        take = self.call(self.c, 'take', self.task | terms | dict(version=4))
        ref = dict(attempt_id=take['attempt_id'])
        self.call(self.c, 'extend', ref | dict(add_deposit_g=100))
        self.now = at(65)
        submitted = self.call(self.c, 'submit', ref | dict(body='private delivery'))
        self.assertEqual(submitted['review_until'], at(365))
        self.operations = [(self.a, 'accept', ref), (self.a, 'dispute', ref | dict(body='private reason'))]
        self.snapshot = self.path.parent / 'submitted'
        backup(self.path, self.snapshot)

    def restore(self, source, name):
        self.path = source.parent / name
        backup(source, self.path)

    def check_escrow(self, state):
        row = self.show()
        self.assertEqual((row['state'], row['completed_at']), (state, None))
        self.assert_assets(self.a, 500, frozen=500, escrow=600, giftable=100)
        self.assert_assets(self.c, 800, frozen=200, escrow=200, giftable=100)
        self.assert_ledger(8000)

    def test_late_scan_rolls_back_both_events_then_refunds_every_source(self):
        self.now = at(500 + 172800)
        with connect(self.path) as db:
            db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='fallback-dispute'
                          BEGIN SELECT RAISE(ABORT,'after transfers'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(None, 'scan')
            db.execute('DROP TRIGGER interrupt')
        self.check_escrow('submitted')
        self.assertEqual(self.call(None, 'scan'), 2)
        self.check_closed(False)

    def test_accept_dispute_and_scan_compete_at_cutoff_after_restore(self):
        for delta in (-1, 0, 1):
            for first in (None, 0, 1):
                with self.subTest(delta=delta, first=first):
                    self.restore(self.snapshot, f'branch-{first}-{delta}')
                    self.now = at(365, delta)
                    self.assertEqual(self.show()['review_expired'], delta >= 0)
                    self.assertEqual(self.show()['review_seconds_left'], 0)
                    if first is not None and delta < 0:
                        self.call(*self.operations[first])
                    accepted, disputed, scanned = self.race(*self.operations, (None, 'scan'))
                    if delta >= 0:
                        self.assertEqual((accepted, disputed), ('state_changed', 'state_changed'))
                        self.assertIsNone(self.show()['dispute']['actor'])
                        self.assertIn(scanned, (0, 1))
                    else:
                        self.assertEqual(scanned, 0)
                        self.assertEqual([accepted, disputed].count('state_changed'), 1)
                    paid = isinstance(accepted, dict)
                    if not paid:
                        self.check_escrow('disputed')
                        self.assertTrue(self.show()['arbitration']['panel_formed'])
                        self.now = at(395 + 172800, min(0, delta))
                        self.assertEqual(self.show()['auto_release']['release_at'], self.now)
                        self.assertEqual(self.call(None, 'scan'), 1)
                    self.restore(self.path, f'closed-{first}-{delta}')
                    self.assertEqual(self.race(*self.operations), [accepted, disputed])
                    self.check_closed(paid)

    def check_closed(self, paid):
        self.assertEqual(self.call(None, 'scan'), 0)
        outcome, = self.read(self.a, 'outcomes', before=0)['items']
        self.assertEqual(outcome['state'], 'accepted' if paid else 'fallback')
        self.assertEqual((outcome['sponsored_g'], outcome['prior_forfeit_g'], outcome['publisher_spent_g'],
                          outcome['treasury_g'], outcome['worker_reward_g']), (100, 0, 500 * paid, 0, 600 * paid))
        self.assertEqual(self.read(self.c, 'show', **self.task)['closing']['deposit_returned_g'], 200)
        self.assert_assets(self.a, 1000 - 500 * paid, giftable=0 if paid else 100)
        self.assert_assets(self.b, 1000, giftable=100)
        self.assert_assets(self.c, 1000 + 600 * paid, giftable=100 + 600 * paid)
        self.assert_assets(self.first, 1000 - 70 * paid, giftable=100 - 70 * paid)
        self.assert_assets(self.second, 1000 - 30 * paid, giftable=100 - 30 * paid)
        self.assert_ledger(8000)
