import sqlite3
from datetime import datetime, timedelta

from tests.contracts import ContractCase, DURATION, OPTIONS, at
from tests.guild import POST, key_hash
from yonder.server import inspect_guild
from yonder.store import backup, connect


class Arbitration(ContractCase):
    policy = dict(asset_limit_g=700, gift_threshold_g=900)

    def setUp(self):
        super().setUp()
        self.jurors = [key_hash() for _ in range(3)]
        self.panel = [self.call(j, 'join', self.invitation())['member_id'] for j in self.jurors]
        for j in self.jurors:
            self.call(j, 'volunteer-jury')
        self.call(self.c, 'join', self.invitation())
        self.options = DURATION | dict(juror_ids=self.panel, review_seconds=10)

    def dispute(self):
        self.call(self.b, 'submit', self.ref | dict(body='private delivery'))
        dispute = self.call(self.b, 'dispute', self.ref | dict(body='private objection'))
        self.request = self.ref | dict(dispute_id=dispute['event_id'])
        self.proposal = self.ref | dict(after_id=dispute['event_id'], publisher_refund_g=100)

    def escalate(self):
        receipt = self.call(self.a, 'arbitrate', self.request)
        self.vote = self.ref | dict(case_id=receipt['case_id'], publisher_refund_g=125, body='private rationale')
        self.assertEqual(receipt, self.call(self.a, 'arbitrate', self.request))

    def propose(self):
        offer = self.call(self.a, 'propose', self.proposal)
        return self.ref | dict(offer_id=offer['event_id'], publisher_refund_g=100)

    def test_default_personal_draw_excludes_parties_and_proxy_and_closes_evidence(self):
        for who in (self.a, self.b, self.c):
            self.call(who, 'volunteer-jury')
        self.start_contract(DURATION)
        self.assertTrue(self.claim['jury_ready'])
        agent = self.call(self.c, 'me')['member_id']
        grant = self.call(self.b, 'delegate', self.ref | dict(agent_id=agent, permission='submit', duration_seconds=30))
        proxy = dict(delegation_id=grant['event_id'])
        self.reject('invalid_text', self.c, 'proxy-submit', proxy | dict(body=' \nyonder:hpke:v1:private'))
        self.call(self.c, 'proxy-submit', proxy | dict(body='private delivery'))
        self.reject('invalid_text', self.a, 'dispute', self.ref | dict(body='yonder:hpke:v1:private'))
        for jury in self.jurors:
            self.reject('not_found', jury, 'show', self.task)
        objection = self.ref | dict(body='private objection')
        receipt = self.call(self.a, 'dispute', objection)
        self.assertEqual(receipt, self.call(self.a, 'dispute', objection))
        self.assertEqual(self.show()['arbitration']['case_id'], receipt['event_id'])
        self.assertNotIn('private', str(self.call(self.c, 'show', self.task)))
        for jury in self.jurors:
            view = self.call(jury, 'show', self.task)
            self.assertEqual(view['submission']['body'], 'private delivery')
            self.assertEqual(view['dispute']['body'], 'private objection')
        first, second, last = self.jurors
        vote = self.ref | dict(case_id=receipt['event_id'], body='reason', publisher_refund_g=0)
        self.call(first, 'vote', vote)
        self.assertNotIn('private', str(self.call(first, 'show', self.task)))
        self.call(second, 'vote', vote)
        self.assertNotIn('private', str(self.call(last, 'show', self.task)))
        self.assertEqual(self.show()['arbitration']['status'], 'appealable')
        self.assert_ledger(6000)

    def test_all_roles_must_volunteer_at_post_and_take_including_reopened_attempts(self):
        options = self.extended_rules()
        for j in (self.jurors[0], self.reserves[0], self.reviewers[-1]):
            self.call(j, 'withdraw-jury')
            self.reject('jury_unavailable', self.a, 'post', POST | options)
            self.assert_funded_posts()
            self.call(j, 'volunteer-jury', key='again')
        post = self.call(self.a, 'post', POST | options)
        task = dict(task_id=post['task_id'])
        take = task | options | dict(version=1)
        j = self.reserves[0]
        withdrawn = self.call(j, 'withdraw-jury', key='stop')
        self.assertFalse(self.call(self.b, 'show', task)['eligible_to_take'])
        self.reject('forbidden', self.b, 'take', take)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.call(j, 'volunteer-jury', key='resume')
        self.assertEqual(self.call(j, 'withdraw-jury', key='stop'), withdrawn)
        self.assertTrue(self.call(j, 'jury', dict(before=0))['volunteering'])
        self.assertTrue(self.call(self.b, 'show', task)['eligible_to_take'])
        receipt = self.call(self.b, 'take', take)
        self.call(j, 'withdraw-jury', key='final')
        self.assertEqual(self.call(self.b, 'take', take), receipt)
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.reject('forbidden', self.b, 'take', take | dict(version=2), 'again')
        self.call(self.a, 'cancel', task | dict(version=2))
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(11000)

    def test_withdrawal_racing_take_does_not_revoke_signed_seats_and_any_seat_can_recuse(self):
        j, k, last = self.jurors
        post = self.call(self.a, 'post', POST | self.options)
        self.task = dict(task_id=post['task_id'])
        take = self.task | self.options | dict(version=1)
        leave, signed = self.race((j, 'withdraw-jury'), (self.b, 'take', take))
        self.assertFalse(leave['volunteering'])
        if signed == 'forbidden':
            self.call(j, 'volunteer-jury', key='again')
            signed = self.call(self.b, 'take', take)
            self.call(j, 'withdraw-jury', key='later')
        self.ref = dict(attempt_id=signed['attempt_id'])
        self.dispute()
        self.escalate()
        page = self.call(j, 'jury', dict(before=0))
        self.assertFalse(page['volunteering'])
        self.assertEqual(len(page['items']), 1)
        for role, actor in [('publisher', self.a), ('worker', self.b)]:
            self.assertEqual(page['items'][0][role], self.call(actor, 'me')['member_id'])
        self.assertNotIn('private', str(page))
        case = self.ref | dict(case_id=self.vote['case_id'])
        self.reject('state_changed', self.a, 'replace-juror', case | dict(juror_id=self.panel[0], reserve_id=self.panel[1]))
        departure = self.call(j, 'recuse', case)
        self.assertIsNone(departure['reserve_id'])
        self.assertEqual(self.show()['arbitration']['departures'][0]['event_id'], departure['event_id'])
        self.assertNotIn('private', str(self.call(j, 'show', self.task)))
        self.reject('state_changed', j, 'vote', self.vote)
        self.assertEqual(self.call(k, 'vote', self.vote)['state'], 'disputed')
        self.assertEqual(self.call(last, 'vote', self.vote)['state'], 'completed')
        self.assert_ledger(6000)

    def test_zero_refund_settlement_is_not_a_full_performance_award(self):
        self.start_contract(self.options)
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.ref = dict(attempt_id=self.call(self.b, 'take', self.take | dict(version=2), 'again')['attempt_id'])
        self.dispute()
        self.escalate()
        offer = self.call(self.a, 'propose', self.proposal | dict(publisher_refund_g=0))
        self.assertEqual((offer['worker_reward_g'], offer['extras_refund_g']), (500, 100))
        root = self.path.parent
        backup(self.path, root / 'vote')
        backup(self.path, root / 'partial')
        receipt = self.call(self.b, 'settle', self.ref | dict(offer_id=offer['event_id'], publisher_refund_g=0))
        self.assertEqual((receipt['worker_reward_g'], receipt['extras_refund_g']), (500, 100))
        self.assert_ledger(6000)
        for name, refund, paid, returned in [('vote', 0, 600, 0), ('partial', 125, 375, 100)]:
            self.path = root / name
            vote = self.vote | dict(publisher_refund_g=refund)
            self.call(self.jurors[0], 'vote', vote)
            result = self.call(self.jurors[1], 'vote', vote)
            self.assertEqual((result['worker_reward_g'], result.get('extras_refund_g', 0)), (paid, returned))
            self.assertEqual(self.show()['closing']['worker_reward_g'], paid)
            self.assert_assets(self.b, 900 + paid + returned, giftable=paid + returned)
            self.assert_ledger(6000)

    def test_fallback_exclusive_cutoff_before_scan_no_late_vote_or_disclosure(self):
        self.start_contract(self.options | dict(fallback_seconds=30))
        self.dispute()
        self.now = at(25)
        self.escalate()
        j, k, last = self.jurors
        receipt = self.call(j, 'vote', self.vote)
        settle = self.propose()
        self.now = at(29, 999999)
        self.assertEqual(self.call(k, 'jury', dict(before=0))['items'][0]['release_at'], at(30))
        self.assertEqual(self.call(None, 'scan'), 0)
        self.now = at(30)
        self.assertEqual(self.call(k, 'me')['jury_count'], 0)
        self.assertFalse(self.call(k, 'jury', dict(before=0))['items'])
        self.assertNotIn('private', str(self.call(k, 'show', self.task)))
        self.assertNotIn('auto_release', self.call(self.c, 'show', self.task))
        self.assertTrue(self.show()['auto_release']['due'])
        self.assertEqual(self.show()['arbitration']['status'], 'pending_release')
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
        self.assertEqual(self.call(j, 'vote', self.vote), receipt)
        self.reject('forbidden', self.c, 'settle', settle)
        results = self.race((k, 'vote', self.vote), (self.b, 'settle', settle), (None, 'scan'))
        self.assertEqual(results[:2], ['state_changed', 'state_changed'])
        self.assertEqual(self.call(None, 'scan'), 0)
        info = self.show()['arbitration']
        self.assertEqual((info['status'], info['vote_count']), ('fallback', 1))
        self.assertNotIn('ballots', info)
        closing = self.show()['closing']
        self.assertEqual((closing['state'], closing['publisher_refund_g'], closing['treasury_g']), ('fallback', 500, 0))
        self.assertEqual(self.call(self.a, 'fund', dict(before=0))['available_g'], 0)
        for actor, action, balance in ((self.a, 'outcomes', 1000), (self.b, 'attempts', 1000)):
            wallet = self.call(actor, 'wallet')
            self.assertEqual((wallet['escrow_g'], wallet['available_g']), (0, balance))
            page = self.call(actor, action, dict(before=0))
            self.assertEqual(page['counts']['fallback'], 1)
            event = page['items'][0]['closing_event_id']
            self.assertEqual(event, closing['closing_event_id'])
            history = self.call(actor, 'history', dict(before=0, event_id=event))
            self.assertEqual(history['event_task']['action'], 'fallback-dispute')
        self.assertEqual(self.call(self.b, 'credit')['credit']['samples'], 0)
        self.assert_ledger(6000)

    def test_unreferred_expiry_restore_atomic_rollback_and_reopened_deposits(self):
        self.start_contract(self.options | OPTIONS | dict(fallback_seconds=30))
        agreed = self.show()['terms']
        self.assertEqual(agreed['arbitration']['juror_ids'], self.panel)
        self.assertEqual(agreed['dispute']['visibility'], 'parties_and_pending_jurors_on_escalation')
        self.now = at(60)
        self.call(None, 'scan')
        self.ref = dict(attempt_id=self.call(self.b, 'take', self.take | dict(version=2), 'again')['attempt_id'])
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        self.dispute()
        snapshot = self.path.parent / 'copy'
        backup(self.path, snapshot)
        self.path = snapshot
        self.assertEqual(self.show()['terms'], agreed | dict(open_until=at(60 + 7 * 86400)))
        self.now = at(90)
        timers = inspect_guild(snapshot, clock=lambda: self.now)['arbitration_timers']
        self.assertEqual(timers, dict(active_count=1, due_count=1, earliest_deadline_at=at(90)))
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='fallback-dispute'
                          BEGIN SELECT RAISE(ABORT, 'interrupted'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(None, 'scan')
            db.execute('DROP TRIGGER interrupt')
        self.assert_assets(self.a, 500, frozen=500, escrow=600, giftable=100)
        self.assert_assets(self.b, 700, frozen=300, escrow=200, giftable=100)
        self.reject('state_changed', self.a, 'arbitrate', self.request)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.show()['closing']['worker_reward_g'], 0)
        self.assertEqual(self.call(self.b, 'show', self.task)['closing']['deposit_returned_g'], 200)
        self.assert_assets(self.a, 1000, giftable=100)
        self.assert_assets(self.b, 1000, giftable=100)
        self.assertEqual(inspect_guild(snapshot)['arbitration_timers']['active_count'], 0)
        self.assert_ledger(6000)

    def test_fallback_waits_for_full_appeal_window_after_split(self):
        self.options.update(fallback_seconds=10)
        self.initial_decision((0, 1, 2))
        self.now = at(10)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.show()['auto_release']['release_at'], at(20))
        self.now = at(20)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.show()['closing']['publisher_refund_g'], 500)
        self.assertEqual(len(self.show()['arbitration']['ballots']), 3)
        self.assert_ledger(11000)

    def test_fallback_automatically_honors_unappealed_majority_even_zero(self):
        self.options.update(fallback_seconds=300)
        self.initial_decision((0, 0))
        self.assertEqual(self.show()['auto_release']['basis'], 'arbitrated')
        self.now = at(20)
        self.reject('state_changed', self.a, 'appeal', self.appeal)
        self.assertEqual(self.show()['closing']['worker_reward_g'], 500)
        self.assertEqual(self.show()['arbitration']['status'], 'awarded')
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assert_ledger(11000)

    def test_appeal_restarts_once_and_split_upholds_initial_majority(self):
        self.options.update(fallback_seconds=10)
        self.initial_decision()
        self.now = at(19)
        receipt = self.call(self.b, 'appeal', self.appeal)
        self.assertEqual(receipt['release_at'], at(29))
        self.now = at(20)
        self.assertEqual(self.call(None, 'scan'), 0)
        for member, amount in zip(self.reviewers, (0, 1, 2)):
            self.call(member, 'vote', self.vote | dict(case_id=receipt['case_id'], publisher_refund_g=amount))
        self.assertEqual(self.show()['auto_release']['basis'], 'arbitrated')
        self.now = at(29)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.show()['closing']['publisher_refund_g'], 125)
        self.assertTrue(self.show()['arbitration']['upheld_initial'])
        self.assert_ledger(11000)

    def test_exhausted_reserves_do_not_extend_deadline_and_early_settlement_wins(self):
        self.options.update(fallback_seconds=30)
        self.open_extended()
        self.now = at(29)
        for juror in self.jurors:
            self.call(juror, 'recuse', self.case)
        self.assertIsNone(self.show()['arbitration']['next_reserve_id'])
        self.assertEqual(self.show()['auto_release']['release_at'], at(30))
        self.call(self.b, 'settle', self.propose())
        self.now = at(100)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.show()['closing']['state'], 'settled')
        self.assert_ledger(11000)

    def test_joint_opt_in_roles_and_plaintext_only(self):
        publisher = self.call(self.a, 'me')['member_id']
        for panel in (self.panel[:2], [self.panel[0]] * 3, self.panel[:2] + [publisher], self.panel[:2] + ['0'*32]):
            self.reject('invalid_fields', self.a, 'post', POST | self.options | dict(juror_ids=panel))
        for extra in (dict(allow_subcontract=True), dict(parent_attempt_id='a'*32), dict(target_member_id=self.panel[0])):
            self.reject('invalid_fields', self.a, 'post', POST | self.options | extra)
        self.assert_funded_posts()
        self.task = dict(task_id=self.call(self.a, 'post', POST | self.options)['task_id'])
        take = self.task | dict(version=1, review_seconds=10) | DURATION
        self.reject('state_changed', self.b, 'take', take)
        self.reject('state_changed', self.b, 'take', take | dict(juror_ids=self.panel[::-1]))
        for juror in self.jurors:
            self.assertFalse(self.call(juror, 'show', self.task)['eligible_to_take'])
            self.reject('forbidden', juror, 'take', take | self.options)
        self.ref = dict(attempt_id=self.call(self.b, 'take', take | self.options)['attempt_id'])
        self.reject('invalid_text', self.b, 'submit', self.ref | dict(body='yonder:hpke:v1:test'))
        self.call(self.b, 'submit', self.ref | dict(body='ok'))
        self.reject('invalid_text', self.b, 'dispute', self.ref | dict(body='yonder:hpke:v1:test'))
        self.call(self.a, 'accept', self.ref)
        self.assertNotIn('submission', self.call(self.jurors[0], 'show', self.task))

    def test_no_retroactive_access(self):
        self.start_contract(DURATION)
        j = self.jurors[0]
        self.call(j, 'withdraw-jury')
        self.dispute()
        self.assertFalse(self.show()['arbitration']['panel_formed'])
        self.call(j, 'volunteer-jury', key='resume')
        self.reject('state_changed', self.a, 'arbitrate', self.request)
        for member in self.jurors:
            self.assertNotIn('private', str(self.call(member, 'show', self.task)))
        self.assert_ledger(6000)

    def test_evidence_is_scoped_to_pending_seat_and_ballot_is_final(self):
        self.start_contract(self.options)
        self.dispute()
        j, k, last = self.jurors
        self.assertNotIn('private', str(self.call(j, 'show', self.task)))
        self.reject('forbidden', j, 'arbitrate', self.request)
        self.reject('state_changed', self.b, 'arbitrate', self.request | dict(dispute_id='0'*32))
        self.escalate()
        self.reject('state_changed', self.b, 'arbitrate', self.request)
        self.now = at(100)
        self.reject('state_changed', self.b, 'claim-payment', self.ref)
        self.reject('state_changed', self.a, 'accept', self.ref)
        self.reject('forbidden', j, 'propose', self.proposal)
        self.propose()
        self.assertNotIn('private', str(self.call(self.c, 'show', self.task)))
        for actor in (self.a, self.b, self.c):
            self.reject('forbidden', actor, 'vote', self.vote)
            self.assertFalse(self.call(actor, 'jury', dict(before=0))['items'])
        item, = self.call(j, 'jury', dict(before=0))['items']
        self.assertNotIn('private', str(item))
        self.assertEqual(self.call(j, 'lobby')['jury_count'], 1)
        self.reject('state_changed', j, 'vote', self.vote | dict(case_id='0'*32))
        self.reject('invalid_text', j, 'vote', self.vote | dict(body=' '))
        self.reject('invalid_amount', j, 'vote', self.vote | dict(publisher_refund_g=501))
        first = self.call(j, 'vote', self.vote)
        self.assertEqual(self.call(j, 'vote', self.vote), first)
        self.reject('idempotency_conflict', j, 'vote', self.vote | dict(body='changed'))
        self.reject('state_changed', j, 'vote', self.vote, 'again')
        self.assertNotIn('private', str(self.call(j, 'show', self.task)))
        self.assertEqual(self.call(j, 'me')['jury_count'], 0)
        evidence = self.call(k, 'show', self.task)
        self.assertEqual(evidence['submission']['body'], 'private delivery')
        self.assertEqual(evidence['dispute']['body'], 'private objection')
        self.assertNotIn('offer', evidence)
        self.assertNotIn('rationale', str(evidence))
        self.assertNotIn('ballots', self.show()['arbitration'])
        receipt = self.call(k, 'vote', self.vote)
        self.assertEqual(receipt['state'], 'completed')
        self.assertEqual(self.call(k, 'vote', self.vote), receipt)
        self.reject('state_changed', last, 'vote', self.vote)
        self.assertNotIn('private', str(self.call(last, 'show', self.task)))
        self.assertEqual(self.show()['arbitration']['status'], 'awarded')
        self.assertEqual(len(self.show()['arbitration']['ballots']), 2)
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 625)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1375)
        self.assertEqual(self.call(self.b, 'credit')['credit']['samples'], 0)
        for actor, action in ((self.a, 'outcomes'), (self.b, 'attempts')):
            page = self.call(actor, action, dict(before=0))
            self.assertEqual(page['counts']['arbitrated'], 1)
            self.assertEqual(page['items'][0]['closing_event_id'], receipt['closing_event_id'])
            history = self.call(actor, 'history', dict(before=0, event_id=receipt['closing_event_id']))
            self.assertEqual(history['event_task']['action'], 'award-dispute')
        self.assert_ledger(6000)

    def test_split_preserves_escrow_and_mutual_settlement(self):
        self.start_contract(self.options)
        self.dispute()
        self.escalate()
        for j, refund in zip(self.jurors, (500, 0, 250)):
            self.call(j, 'vote', self.vote | dict(publisher_refund_g=refund))
        self.assertEqual(self.show()['arbitration']['status'], 'split')
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        self.call(self.b, 'settle', self.propose())
        self.assertEqual(self.show()['closing']['state'], 'settled')
        self.assert_ledger(6000)

    def test_award_and_settlement_race_release_only_once(self):
        self.start_contract(self.options)
        self.dispute()
        self.escalate()
        j, k, last = self.jurors
        self.call(j, 'vote', self.vote)
        results = self.race((self.b, 'settle', self.propose()), (k, 'vote', self.vote), (last, 'vote', self.vote))
        self.assertEqual(results.count('state_changed'), 2)
        self.assertIn(self.show()['closing']['state'], ('settled', 'arbitrated'))
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 0)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 0)
        self.assert_ledger(6000)

    def test_reopened_reward_extensions_snapshot_and_atomic_rollback(self):
        self.start_contract(self.options | OPTIONS)
        self.now = at(60)
        self.call(None, 'scan')
        take = self.call(self.b, 'take', self.take | dict(version=2), 'retake')
        self.ref = dict(attempt_id=take['attempt_id'])
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        self.dispute()
        self.escalate()
        j, k, last = self.jurors
        self.reject('invalid_amount', j, 'vote', self.vote | dict(publisher_refund_g=600))
        vote = self.vote | dict(publisher_refund_g=500)
        self.call(j, 'vote', vote)
        self.call(k, 'vote', self.vote)
        snapshot = self.path.parent / 'snapshot'
        backup(self.path, snapshot)
        self.path = snapshot
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='vote'
                          BEGIN SELECT RAISE(ABORT, 'interrupted'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(last, 'vote', vote)
            db.execute('DROP TRIGGER interrupt')
        self.assertEqual(self.show()['arbitration']['vote_count'], 2)
        self.assert_assets(self.a, 500, frozen=500, escrow=600, giftable=100)
        self.assert_assets(self.b, 700, frozen=300, escrow=200, giftable=100)
        receipt = self.call(last, 'vote', vote)
        self.assertEqual((receipt['worker_reward_g'], receipt['total_deposit_g'], receipt['extras_refund_g']),
                         (0, 200, 100))
        self.assertEqual(self.show()['closing']['prior_forfeit_g'], 100)
        self.assertEqual(self.call(last, 'vote', vote), receipt)
        self.assert_assets(self.a, 1000, giftable=100)
        self.assert_assets(self.b, 1000, giftable=100)
        self.assert_ledger(6000)

    def extended_rules(self):
        self.reserves = [key_hash(), key_hash()]
        self.reviewers = [key_hash() for _ in range(3)]
        self.queue = [self.call(j, 'join', self.invitation())['member_id'] for j in self.reserves]
        self.review = [self.call(j, 'join', self.invitation())['member_id'] for j in self.reviewers]
        for j in self.reserves + self.reviewers:
            self.call(j, 'volunteer-jury')
        return self.options | dict(reserve_ids=self.queue, replacement_seconds=10,
                                   appeal_juror_ids=self.review, appeal_seconds=20)

    def open_extended(self):
        self.start_contract(self.extended_rules())
        self.dispute()
        self.escalate()
        self.case = self.ref | dict(case_id=self.vote['case_id'])

    def initial_decision(self, amounts=(125, 125)):
        self.open_extended()
        for actor, amount in zip(self.jurors, amounts):
            receipt = self.call(actor, 'vote', self.vote | dict(publisher_refund_g=amount))
            self.assertEqual(receipt['state'], 'disputed')
        info = self.show()['arbitration']
        self.assertEqual(info['status'], 'appealable')
        self.assertEqual(info['initial']['appeal_until'], at(20))
        self.assertEqual(info['initial']['decision_id'], receipt['event_id'])
        self.assert_assets(self.a, 500, frozen=500, escrow=500, giftable=100)
        self.assert_assets(self.b, 900, frozen=100, escrow=100, giftable=100)
        decision = self.ref | dict(decision_id=receipt['event_id'])
        self.appeal = decision | dict(body='private request for review')

    def assert_release(self, basis, deadline, refund, treasury, *, timers, earliest, due=0):
        info = self.show()['auto_release']
        self.assertEqual(info, dict(basis=basis, release_at=deadline, due=self.now >= deadline,
                                    publisher_refund_g=refund, treasury_g=treasury,
                                    worker_reward_g=500 - refund - treasury, total_deposit_g=100))
        report = inspect_guild(self.path, clock=lambda: self.now)
        self.assertEqual(report['arbitration_timers'], dict(active_count=timers, due_count=due,
                                                           earliest_deadline_at=earliest))
        self.assert_assets(self.a, 500, frozen=500, escrow=500, giftable=100)
        self.assert_assets(self.b, 900, frozen=100, escrow=100, giftable=100)

    def assert_released(self, state, refund, treasury, *, pending=0):
        self.assertEqual(self.call(None, 'scan'), 0)
        closing = self.show()['closing']
        worker = self.read(self.b, 'show', **self.task)['closing']
        self.assertEqual(worker['closing_event_id'], closing['closing_event_id'])
        self.assertEqual((closing['state'], closing['publisher_refund_g'], closing.get('treasury_g', 0),
                          closing['worker_reward_g'], worker['deposit_returned_g']),
                         (state, refund, treasury, 500 - refund - treasury, 100))
        self.assertEqual(self.read(self.a, 'fund', before=0)['available_g'], treasury)
        self.assert_assets(self.a, 500 + refund, pending=pending, giftable=max(0, refund - 400))
        self.assert_assets(self.b, 1500 - refund - treasury, giftable=600 - refund - treasury)
        self.assertEqual(self.read(self.b, 'credit')['credit']['samples'], 0)
        self.assertEqual(inspect_guild(self.path)['arbitration_timers']['active_count'], 0)
        self.assert_ledger(11000)

    def test_restored_first_round_split_expires_appeal_but_not_later_fallback(self):
        self.options.update(fallback_seconds=30)
        self.initial_decision((0, 125, 500))
        snapshot = self.path.parent / 'split'
        backup(self.path, snapshot)
        self.path = snapshot
        self.now = at(20)
        self.assert_release('fallback', at(30), 500, 0, timers=2, earliest=at(20), due=1)
        self.reject('state_changed', self.b, 'appeal', self.appeal)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.show()['arbitration']['status'], 'split')
        self.now = at(30)
        self.assertCountEqual(self.race((None, 'scan'), (None, 'scan')), [0, 1])
        self.assert_released('fallback', 500, 0)

    def test_same_majority_snapshot_unappealed_reversed_or_no_review_quorum(self):
        self.options.update(fallback_seconds=30)
        self.open_extended()
        j, k, last = self.jurors
        self.call(last, 'recuse', self.case)
        self.call(j, 'vote', self.vote)
        self.now = at(5)
        first = self.call(k, 'vote', self.vote)
        appeal = self.ref | dict(decision_id=first['event_id'], body='private request for review')
        root = self.path.parent
        backup(self.path, root / 'majority')
        self.path = root / 'majority'
        self.now = at(24)
        self.assert_release('arbitrated', at(25), 125, 0, timers=2, earliest=at(25))
        self.assertNotIn('private', str(self.read(self.reserves[0], 'show', **self.task)))
        backup(self.path, root / 'unappealed')
        self.path = root / 'unappealed'
        self.now = at(25)
        self.assert_release('arbitrated', at(25), 125, 0, timers=2, earliest=at(25), due=2)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.reject('state_changed', self.b, 'appeal', appeal)
        self.assert_released('arbitrated', 125, 0)

        self.path = root / 'majority'
        self.now = at(24)
        receipt = self.call(self.b, 'appeal', appeal)
        case = self.ref | dict(case_id=receipt['case_id'])
        r, s, t = self.reviewers
        self.assertEqual(self.call(r, 'recuse', case)['reserve_id'], self.queue[1])
        self.assertIsNone(self.call(s, 'recuse', case)['reserve_id'])
        vote = self.vote | case | dict(publisher_refund_g=400)
        self.call(t, 'vote', vote)
        self.now = at(30)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assert_release('arbitrated', at(54), 125, 0, timers=2, earliest=at(34))
        backup(self.path, root / 'one-vote')
        self.path = root / 'one-vote'
        self.now = at(53, 999999)
        reserve = self.reserves[1]
        info = self.show()['arbitration']
        self.assertIsNone(info['next_reserve_id'])
        self.assertFalse(info['pending_seats'][0]['can_replace'])
        for actor in self.jurors + self.reviewers + [self.reserves[0], self.c]:
            self.assertNotIn('private', str(self.read(actor, 'show', **self.task)))
        evidence = self.read(reserve, 'show', **self.task)
        self.assertEqual(evidence['arbitration']['appeal_body'], appeal['body'])
        self.assertEqual(evidence['submission']['body'], 'private delivery')
        self.assertEqual(evidence['dispute']['body'], 'private objection')
        self.assertNotIn('rationale', str(evidence))
        backup(self.path, root / 'reversed')
        self.path = root / 'reversed'
        award = self.call(reserve, 'vote', vote)
        self.assertEqual(self.call(reserve, 'vote', vote), award)
        self.assert_released('arbitrated', 400, 0)

        self.path = root / 'one-vote'
        self.now = at(54)
        self.assert_release('arbitrated', at(54), 125, 0, timers=2, earliest=at(34), due=2)
        self.assertNotIn('private', str(self.read(reserve, 'show', **self.task)))
        self.assertFalse(self.read(reserve, 'jury', before=0)['items'])
        late, *scans = self.race((reserve, 'vote', vote), (None, 'scan'), (None, 'scan'))
        self.assertEqual(late, 'state_changed')
        self.assertIn(sum(scans), (0, 1))  # The late request can itself trigger release.
        self.assertEqual(self.call(self.b, 'appeal', appeal), receipt)
        self.assertNotIn('ballots', self.show()['arbitration'])
        self.assertTrue(self.show()['arbitration']['upheld_initial'])
        self.assert_released('arbitrated', 125, 0)

    def test_reserves_and_reviewers_require_exact_consent_and_cannot_take(self):
        options = self.extended_rules()
        for extra in (dict(reserve_ids=self.panel[:1]), dict(reserve_ids=self.review[:1]),
                      dict(appeal_juror_ids=self.panel), dict(appeal_juror_ids=self.review[:2]),
                      dict(target_member_id=self.queue[0]), dict(reserve_ids=['0'*32])):
            self.reject('invalid_fields', self.a, 'post', POST | options | extra)
        for k in ('reserve_ids', 'replacement_seconds', 'appeal_juror_ids', 'appeal_seconds'):
            partial = options.copy()
            del partial[k]
            self.reject('invalid_fields', self.a, 'post', POST | partial)
        self.reject('invalid_integer', self.a, 'post', POST | options | dict(appeal_seconds=0))
        self.assert_funded_posts()
        task = dict(task_id=self.call(self.a, 'post', POST | options)['task_id'])
        take = task | dict(version=1)
        for opt in (self.options, options | dict(appeal_seconds=30), options | dict(reserve_ids=self.queue[::-1]),
                    options | dict(replacement_seconds=5), options | dict(appeal_juror_ids=self.review[::-1])):
            self.reject('state_changed', self.b, 'take', take | opt)
        for actor in self.reserves + self.reviewers:
            self.assertFalse(self.call(actor, 'show', task)['eligible_to_take'])
            self.reject('forbidden', actor, 'take', take | options)

    def test_replacement_preserves_votes_revokes_access_and_resets_wait(self):
        self.open_extended()
        j, k, last = self.jurors
        r, s = self.reserves
        self.call(j, 'vote', self.vote)
        change = self.case | dict(juror_id=self.panel[1], reserve_id=self.queue[0])
        self.reject('forbidden', self.c, 'replace-juror', change)
        self.reject('forbidden', self.a, 'recuse', self.case)
        self.reject('state_changed', r, 'recuse', self.case)
        self.assertNotIn('private', str(self.call(r, 'show', self.task)))
        self.now = at(9, 999999)
        self.reject('state_changed', self.a, 'replace-juror', change)
        self.now = at(10)
        self.reject('state_changed', self.a, 'replace-juror', change | dict(juror_id=self.panel[0]))
        self.reject('state_changed', self.a, 'replace-juror', change | dict(reserve_id=self.queue[1]))
        receipt = self.call(self.a, 'replace-juror', change)
        self.assertEqual(self.call(self.a, 'replace-juror', change), receipt)
        self.reject('state_changed', self.b, 'replace-juror', change | dict(juror_id=self.panel[2]))
        self.reject('state_changed', self.b, 'replace-juror', self.case | dict(juror_id=self.queue[0], reserve_id=self.queue[1]))
        self.reject('state_changed', k, 'vote', self.vote)
        self.assertNotIn('private', str(self.call(k, 'show', self.task)))
        self.assertEqual(self.call(k, 'me')['jury_count'], 0)
        self.assertEqual(self.call(r, 'jury', dict(before=0))['items'][0]['replaceable_at'], at(20))
        self.assertNotIn('rationale', str(self.call(r, 'show', self.task)))
        self.assertEqual(self.call(last, 'recuse', self.case)['reserve_id'], self.queue[1])
        self.assertIsNone(self.show()['arbitration']['next_reserve_id'])
        self.assertNotIn('submission', self.call(last, 'show', self.task))
        self.call(r, 'vote', self.vote)
        self.assertEqual(self.show()['arbitration']['status'], 'appealable')
        self.assertNotIn('submission', self.call(s, 'show', self.task))
        self.reject('state_changed', s, 'vote', self.vote)
        self.assert_ledger(11000)

    def test_recusal_races_vote_only_one_wins(self):
        self.open_extended()
        j = self.jurors[0]
        result = self.race((j, 'vote', self.vote), (j, 'recuse', self.case))
        self.assertEqual(result.count('state_changed'), 1)
        info = self.show()['arbitration']
        self.assertEqual(info['vote_count'] + len(info['departures']), 1)
        self.assertNotIn('submission', self.call(j, 'show', self.task))
        self.assertEqual(self.call(self.reserves[0], 'me')['jury_count'], len(info['departures']))

    def test_appeal_new_case_no_cross_round_votes_or_evidence(self):
        self.initial_decision()
        r, s, last = self.reviewers
        self.assertNotIn('private', str(self.call(r, 'show', self.task)))
        self.reject('state_changed', self.jurors[2], 'vote', self.vote)
        self.reject('forbidden', r, 'appeal', self.appeal)
        self.reject('invalid_text', self.a, 'appeal', self.appeal | dict(body='yonder:hpke:v1:test'))
        self.reject('state_changed', self.a, 'appeal', self.appeal | dict(decision_id='0'*32))
        self.now = at(19, 999999)
        receipt = self.call(self.b, 'appeal', self.appeal)
        self.assertEqual(self.call(self.b, 'appeal', self.appeal), receipt)
        self.reject('state_changed', self.a, 'appeal', self.appeal)
        case = self.ref | dict(case_id=receipt['case_id'])
        self.assertNotEqual(self.case, case)
        info = self.show()['arbitration']
        self.assertEqual((info['vote_count'], len(info['initial']['ballots'])), (0, 2))
        self.assertNotIn('ballots', info)
        self.assertNotIn('private', str(self.call(self.jurors[2], 'show', self.task)))
        self.reject('state_changed', r, 'vote', self.vote)
        self.call(r, 'recuse', case)
        r = self.reserves[0]
        evidence = self.call(r, 'show', self.task)
        self.assertEqual(evidence['arbitration']['appeal_body'], self.appeal['body'])
        self.assertNotIn('rationale', str(evidence))
        self.assertNotIn('private', str(self.call(self.c, 'show', self.task)))
        self.now = at(100)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.call(r, 'vote', self.vote | case)
        self.assertNotIn('private', str(self.call(r, 'show', self.task)))
        new_vote = self.vote | case | dict(publisher_refund_g=0)
        self.assertEqual(self.call(s, 'vote', new_vote)['state'], 'disputed')
        award = self.call(last, 'vote', new_vote)
        self.assertEqual(self.call(last, 'vote', new_vote), award)
        self.assertEqual(self.show()['closing']['closing_event_id'], award['closing_event_id'])
        self.assert_assets(self.a, 500)
        self.assert_assets(self.b, 1500, giftable=600)
        self.assertEqual(len(self.show()['arbitration']['ballots']), 3)
        self.assert_ledger(11000)

    def assert_evidence_hidden(self, actor):
        self.assertNotIn('private', str(self.read(actor, 'show', **self.task)))
        self.assertFalse(self.read(actor, 'jury', before=0)['items'])
        self.assertEqual(self.read(actor, 'me')['jury_count'], 0)

    def test_dispute_clock_covers_both_panels_and_outstanding_offer(self):
        self.start_contract(self.extended_rules())
        self.dispute()
        self.now = at(2)
        settle = self.b, 'settle', self.propose()
        self.now = at(2, -1)
        self.reject('clock_error', self.a, 'arbitrate', self.request)
        self.now = at(3)
        self.escalate()
        j, k, _ = self.jurors
        self.now = at(3, -1)
        self.assert_evidence_hidden(j)
        self.reject('clock_error', j, 'vote', self.vote)
        self.now = at(4)
        self.call(j, 'vote', self.vote)
        self.now = at(4, -1)
        self.reject('clock_error', k, 'vote', self.vote)
        self.now = at(5)
        decision = self.call(k, 'vote', self.vote)
        appeal = self.a, 'appeal', self.ref | dict(decision_id=decision['event_id'], body='private review')
        self.now = at(5, -1)
        self.reject('clock_error', *appeal)
        self.reject('clock_error', *settle)
        self.now = at(6)
        receipt = self.call(*appeal)
        case = self.ref | dict(case_id=receipt['case_id'])
        r, s, _ = self.reviewers
        self.now = at(6, -1)
        self.assertEqual(self.call(*appeal), receipt)
        self.assert_evidence_hidden(r)
        self.reject('clock_error', r, 'recuse', case)
        self.reject('clock_error', *settle)
        self.now = at(7)
        self.call(r, 'recuse', case)
        reserve = self.reserves[0]
        self.now = at(7, -1)
        self.assert_evidence_hidden(reserve)
        self.reject('clock_error', reserve, 'vote', self.vote | case)
        self.now = at(8)
        self.call(reserve, 'vote', self.vote | case)
        self.now = at(8, -1)
        self.reject('clock_error', s, 'vote', self.vote | case)
        self.reject('clock_error', *settle)
        self.now = at(8)
        self.call(*settle)
        self.assert_released('settled', 100, 0)

    def test_appeal_cutoff_automatic_finalization_and_atomic_rollback(self):
        self.initial_decision()
        self.now = at(19, 999999)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.now = at(20)
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='award-dispute'
                          BEGIN SELECT RAISE(ABORT, 'interrupted'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(None, 'scan')
            db.execute('DROP TRIGGER interrupt')
        self.assertEqual(self.show()['arbitration']['status'], 'pending_release')
        self.assert_assets(self.a, 500, frozen=500, escrow=500, giftable=100)
        self.assert_assets(self.b, 900, frozen=100, escrow=100, giftable=100)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.reject('state_changed', self.b, 'appeal', self.appeal)
        self.assert_assets(self.a, 625)
        self.assert_assets(self.b, 1375, giftable=475)
        self.now = at(20 + 86400)
        self.assert_assets(self.a, 625, pending=10)
        recipient = self.call(self.c, 'me')['member_id']
        self.reject('gift_limit', self.a, 'gift', dict(member_id=recipient, amount_g=1))
        self.reject('gift_limit', self.b, 'gift', dict(member_id=recipient, amount_g=476))
        self.call(self.b, 'gift', dict(member_id=recipient, amount_g=475))
        self.assert_assets(self.b, 900)
        self.assert_assets(self.c, 1475, giftable=575)
        self.assert_ledger(11000)

    def test_parties_can_settle_after_two_split_votes(self):
        self.initial_decision((0, 1, 2))
        receipt = self.call(self.a, 'appeal', self.appeal)
        for j, refund in zip(self.reviewers, (0, 1, 2)):
            self.call(j, 'vote', self.vote | dict(case_id=receipt['case_id'], publisher_refund_g=refund))
        self.assertEqual(self.show()['arbitration']['status'], 'split')
        self.reject('state_changed', self.b, 'appeal', self.appeal)
        self.call(self.b, 'settle', self.propose())
        self.assertEqual(self.show()['arbitration']['status'], 'settled')
        self.assert_ledger(11000)

    def test_restored_appeal_settlement_and_scan_compete_at_cutoff(self):
        self.options.update(fallback_seconds=30)
        self.open_extended()
        self.confirm = self.propose()
        self.call(self.jurors[0], 'vote', self.vote)
        self.now = at(5)
        decision = self.call(self.jurors[1], 'vote', self.vote)
        appeal = self.ref | dict(decision_id=decision['event_id'], body='private review')
        self.operations = (self.a, 'appeal', appeal), (self.b, 'settle', self.confirm), (None, 'scan')
        original = self.path
        for delta in (-1, 0, 1):
            for first in ('race', 'appeal', 'settle', 'scan'):
                with self.subTest(delta=delta, first=first):
                    self.path = original.parent / f'{delta}-{first}'
                    backup(original, self.path)
                    self.compete_at_cutoff(delta, first)
        # If only the appeal committed, the same offer can survive both old deadlines.
        self.path = original.parent / 'appealed'
        backup(original, self.path)
        self.now = at(25, -1)
        self.check_review_window(self.call(*self.operations[0]))

    def compete_at_cutoff(self, delta, first):
        self.now = at(25, delta)
        due = delta >= 0
        self.assert_release('arbitrated', at(25), 125, 0, timers=2, earliest=at(25), due=2 if due else 0)
        self.assert_evidence_hidden(self.jurors[2])
        self.assert_evidence_hidden(self.reviewers[0])
        # Force each possible first writer as well as racing all three freely.
        if first == 'scan':
            self.assertEqual(self.call(None, 'scan'), int(due))
        elif first != 'race':
            op = self.operations[0 if first == 'appeal' else 1]
            if due:
                self.reject('state_changed', *op)
            else:
                receipt = self.call(*op)
        appealed, settled, scanned = self.race(*self.operations)
        if due:
            self.assertEqual((appealed, settled), ('state_changed', 'state_changed'))
            self.assertIn(scanned, (0, 1) if first == 'race' else (0,))
            outcome = 'arbitrated', 125, 0
        else:
            self.assertEqual(scanned, 0)
            if first in ('appeal', 'settle'):
                self.assertEqual(appealed if first == 'appeal' else settled, receipt)
            if first == 'settle':
                self.assertEqual(appealed, 'state_changed')
            if appealed != 'state_changed':
                self.assertEqual(appealed['release_at'], at(55, -1))
            outcome = 'settled', 100, 0
        self.check_restored_closure(appealed, settled, outcome)

    def check_review_window(self, appealed):
        # An appeal replaces the clock but does not withdraw either party's offer.
        original = self.path
        for delta in (-1, 0):
            self.path = original.parent / f'review-{delta}'
            backup(original, self.path)
            self.now = at(30)
            self.assertEqual(self.call(None, 'scan'), 0)
            self.assert_release('arbitrated', at(55, -1), 125, 0, timers=4, earliest=at(35, -1))
            self.assertEqual(self.show()['offer']['event_id'], self.confirm['offer_id'])
            self.now = at(55, delta - 1)
            for actor in self.reviewers:
                if delta == 0:
                    self.assert_evidence_hidden(actor)
                else:
                    evidence = self.read(actor, 'show', **self.task)
                    self.assertEqual(evidence['arbitration']['case_id'], appealed['case_id'])
                    self.assertEqual(evidence['arbitration']['appeal_body'], 'private review')
                    self.assertNotIn('offer', evidence)
                    self.assertNotIn('rationale', str(evidence))
            retried, settled, scanned = self.race(*self.operations)
            self.assertEqual(retried, appealed)
            if delta == 0:
                self.assertEqual(settled, 'state_changed')
                self.assertIn(scanned, (0, 1))
                outcome = 'arbitrated', 125, 0
            else:
                self.assertEqual(scanned, 0)
                outcome = 'settled', 100, 0
            self.check_restored_closure(appealed, settled, outcome)

    def check_restored_closure(self, appealed, settled, outcome):
        closed = self.now
        snapshot = self.path.parent / ('closed-' + self.path.name)
        backup(self.path, snapshot)
        self.path = snapshot
        # One day after release the publisher is again below the UBI ceiling.
        self.now = (datetime.fromisoformat(closed) + timedelta(days=1)).isoformat(timespec='microseconds')
        self.assertEqual(self.race(*self.operations), [appealed, settled, 0])
        row = self.show()
        self.assertEqual((row['completed_at'], row['closing']['closed_at']), (closed, closed))
        event = row['closing']['closing_event_id']
        if outcome[0] == 'settled':
            self.assertEqual(event, settled['event_id'])
            self.assertEqual(settled['offer_id'], self.confirm['offer_id'])
        with connect(self.path, readonly=True) as db:
            releases = db.execute("""SELECT id FROM events WHERE object_id=?
                                   AND action IN ('settle','award-dispute','fallback-dispute')""",
                                  (self.ref['attempt_id'],))
            self.assertEqual([r[0] for r in releases], [event])
        for actor in self.reviewers:
            self.assert_evidence_hidden(actor)
        self.assert_released(*outcome, pending=10)
