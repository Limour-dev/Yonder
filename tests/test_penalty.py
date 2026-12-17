"""Explicit non-delivery claims: hold escrow until a final whole verdict."""
from tests.contracts import ContractCase, OPTIONS, at, ballot
from tests.guild import POST
from yonder.store import connect


TERMS = OPTIONS | dict(penalty=True, fallback_seconds=30)


class Penalty(ContractCase):
    policy = dict(asset_limit_g=700, gift_threshold_g=900)

    def setUp(self):
        super().setUp()
        self.jury = list(self.add_jury().values())

    def test_screen_before_either_signature_and_require_explicit_consent(self):
        juror = self.jury[0]
        self.reject('jury_unavailable', self.a, 'post', POST | TERMS | dict(
            target_member_id=self.call(juror, 'me')['member_id']))
        receipt = self.call(self.a, 'post', POST | TERMS)
        self.task = dict(task_id=receipt['task_id'])
        take = self.task | TERMS | dict(version=1)
        self.reject('forbidden', juror, 'take', take)
        self.reject('state_changed', self.b, 'take', self.task | OPTIONS | dict(version=1, fallback_seconds=30))
        self.call(juror, 'withdraw-jury')
        self.assertFalse(self.call(self.b, 'show', self.task)['eligible_to_take'])
        self.reject('forbidden', self.b, 'take', take)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(5000)

    def vote(self, juror, amount, liability='breach'):
        case = self.show()['arbitration']['case_id']
        data = self.ref | dict(case_id=case, performance='missing', publisher_refund_g=0,
                               deduction_g=amount, liability=liability, body='reason')
        receipt = self.call(juror, 'vote', data)
        self.assertEqual(receipt, self.call(juror, 'vote', data))
        return receipt

    def test_segment_caps_private_note_and_retake_returns_own_stake_once(self):
        self.start_contract(TERMS)
        for amount in (100, 200):
            self.call(self.b, 'extend', self.ref | dict(add_deposit_g=amount), str(amount))
        self.now = at(61, 1)
        request = self.b, 'abandon', self.ref | dict(body='private failure')
        case = self.call(*request)
        self.assertEqual(case, self.call(*request))
        claim = case['penalty_claim']
        self.assertEqual([s['cap_g'] for s in claim['segments']], [100, 4, 0])
        self.assertEqual(claim['cap_g'], 104)
        self.assertEqual(self.read(self.b, 'attempt', **self.ref)['state'], 'disputed')
        for actor, queue in [(self.a, 'reviews'), (self.b, 'deliveries')]:
            row, = self.read(actor, queue, before=0)['items']
            self.assertIsNone(row['submitted_at'])
        juror = self.jury[0]
        evidence = self.call(juror, 'show', self.task)
        self.assertNotIn('private failure', str(evidence))
        self.assertNotIn('submission', evidence)
        self.assertEqual(evidence['penalty_claim'], claim)
        self.reject('state_changed', self.a, 'accept', self.ref)
        self.reject('state_changed', self.b, 'propose', self.ref | dict(after_id=case['case_id'], publisher_refund_g=0))
        request = self.ref | dict(case_id=case['case_id'], body='invalid')
        self.reject('invalid_fields', juror, 'vote', request | ballot(0))
        for amount, liability in [(105, 'breach'), (1, 'none'), (0, 'intentional_false')]:
            self.reject('invalid_fields', juror, 'vote', request | dict(performance='missing', publisher_refund_g=0,
                                                                       liability=liability, deduction_g=amount))
        for key, amount in zip(self.jury, (104, 103, 104)):
            self.vote(key, amount)
        self.assertNotIn('penalty_claim', self.call(juror, 'show', self.task))
        self.assertEqual(self.show()['auto_release']['deduction_g'], 104)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 400)
        self.assertEqual(self.call(self.b, 'credit')['credit']['samples'], 0)
        self.assert_ledger(5000)
        self.now = at(172861, 1)
        self.assertEqual(sum(self.race((None, 'scan'), (None, 'scan'))), 1)
        self.assertEqual(self.show()['reward_g'], 604)
        row = self.read(self.b, 'attempt', **self.ref)
        self.assertEqual((row['state'], row['deposit_returned_g'], row['forfeit_g']), ('abandoned', 296, 104))
        self.assertEqual(self.call(self.b, 'ubi')['owned_g'], 1000)
        self.assertEqual(self.call(self.b, 'credit')['credit']['samples'], 1)
        self.assert_ledger(5000)
        retake = self.call(self.b, 'take', self.take | dict(version=2), 'retake')
        ref = dict(attempt_id=retake['attempt_id'])
        self.call(self.b, 'submit', ref | dict(body='done'))
        paid = self.call(self.a, 'accept', ref)
        self.assertEqual((paid['worker_reward_g'], paid['own_forfeit_refund_g']), (500, 104))
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assertEqual(self.call(self.b, 'credit')['credit']['score'], 50)
        self.assert_ledger(5000)

    def timeout(self):
        self.now = at(70)
        self.assertEqual(self.call(None, 'scan'), 1)
        case = self.show()
        self.assertEqual(case['dispute']['initial_until'], at(90))
        self.assertEqual(case['penalty_claim']['cap_g'], 100)
        self.assert_ledger(5000)

    def test_timeout_no_panel_no_fault_late_scan_does_not_reset_wait(self):
        self.start_contract(TERMS)
        self.call(self.jury[0], 'withdraw-jury')
        self.timeout()
        self.now = at(172900)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.show()['terms']['open_until'], at(172890 + 604800))
        self.assertEqual(self.call(self.b, 'credit')['credit']['samples'], 0)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(5000)

    def test_timeout_appeal_changes_deduction_then_cancel_returns_each_source(self):
        self.start_contract(TERMS)
        self.timeout()
        for juror in self.jury[:2]:
            first = self.vote(juror, 0, 'none')
        panel = list(self.add_jury().values())
        self.call(self.a, 'appeal', self.ref | dict(decision_id=first['event_id'], body='appeal'))
        for juror in panel[:2]:
            result = self.vote(juror, 100)
        self.assertEqual(result['reopening']['forfeit_g'], 100)
        self.assertEqual(self.show()['reward_g'], 600)
        self.assert_ledger(8000)
        self.call(self.a, 'cancel', self.task | dict(version=2))
        for key in (self.a, self.b):
            self.assertEqual(self.call(key, 'wallet')['available_g'], 1000)
        self.assertEqual(self.call(self.b, 'credit')['credit']['samples'], 1)
        self.assert_ledger(8000)

    def sponsored_successor(self):
        self.start_contract(TERMS)
        self.timeout()
        for juror in self.jury[:2]:
            self.vote(juror, 100)
        self.now = at(172870)
        self.call(None, 'scan')
        self.call(self.a, 'sponsor', self.task | dict(version=2, amount_g=70))
        self.call(self.c, 'join', self.invitation())
        worker = self.call(self.c, 'take', self.take | dict(version=3))
        ref = dict(attempt_id=worker['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='done'))
        return ref

    def test_full_price_settlement_returns_sponsorship_and_penalty_separately(self):
        ref = self.sponsored_successor()
        dispute = self.call(self.c, 'dispute', ref | dict(body='verify'))
        terms = ref | dict(publisher_refund_g=0, license_items=['part'])
        offer = self.call(self.c, 'propose', terms | dict(after_id=dispute['event_id']))
        confirm = terms | dict(offer_id=offer['event_id'])
        paid = self.call(self.a, 'settle', confirm)
        self.assertEqual(paid, self.call(self.a, 'settle', confirm))
        self.assertEqual((paid['worker_reward_g'], paid['extras_refund_g']), (500, 170))
        self.assertEqual(self.show()['license']['license_items'], ['part'])
        for actor, expected in ((self.a, 500), (self.b, 1000), (self.c, 1500)):
            self.assertEqual(self.call(actor, 'ubi')['owned_g'], expected)
            self.assertEqual(self.call(actor, 'wallet')['available_g'], expected)
        self.assert_ledger(6000)

    def test_sponsorship_and_penalty_go_to_different_successor_on_full_performance(self):
        ref = self.sponsored_successor()
        self.call(self.a, 'accept', ref)
        self.assertEqual(self.show()['closing']['worker_reward_g'], 670)
        grant = self.show()['license']
        self.assertEqual((grant['scope'], grant['basis'], grant['version']), ('whole_delivery', 'accept', 3))
        self.assertEqual(grant['attempt_id'], ref['attempt_id'])
        self.assertNotIn('license', self.call(self.b, 'show', self.task))
        for actor, expected in ((self.a, 430), (self.b, 900), (self.c, 1670)):
            self.assertEqual(self.call(actor, 'ubi')['owned_g'], expected)
            self.assertEqual(self.call(actor, 'wallet')['available_g'], expected)
        self.assert_ledger(6000)

    def test_no_reopening_full_return_preserves_final_breach(self):
        self.start_contract(TERMS)
        self.timeout()
        for juror in self.jury[:2]:
            self.vote(juror, 100)
        self.now = at(30 * 86400)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.show()['closing']['state'], 'cancelled')
        for key in (self.a, self.b):
            self.assertEqual(self.call(key, 'wallet')['available_g'], 1000)
        self.assertEqual(self.call(self.b, 'credit')['credit']['samples'], 1)
        old = self.read(self.b, 'attempt', **self.ref)
        self.assertEqual((old['verdict']['liability'], old['verdict']['deduction_g'], old['forfeit_g']), ('breach', 100, 0))
        with connect(self.path, readonly=True) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM submissions').fetchone()[0], 0)
        self.assert_ledger(5000)
