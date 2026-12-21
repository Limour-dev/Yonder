"""Exclusive contracts: draw at opening, then independently on recusal and appeal."""
import sqlite3

from tests.contracts import ContractCase, DURATION, at, ballot
from tests.guild import POST
from yonder.server import inspect_guild
from yonder.snapshots import backup
from yonder.store import connect


class Arbitration(ContractCase):
    def setUp(self):
        super().setUp()
        self.pool = self.add_jury()
        self.jurors = list(self.pool.values())
        self.call(self.c, 'join', self.invitation())
        self.options = DURATION | dict(review_seconds=10, fallback_seconds=30)

    def open(self, *, automatic=False):
        self.start_contract(self.options)
        delivery = self.ref | dict(body='private delivery')
        self.call(self.b, 'submit', delivery)
        if automatic:
            self.now = at(14)
            self.assertEqual(self.call(None, 'scan'), 1)
            case = self.show()['dispute']['event_id']
            self.assertEqual(self.show()['dispute']['initial_until'], at(40))
            self.assertEqual(self.show()['auto_release']['release_at'], at(40 + 172800))
        else:
            request = self.b, 'dispute', self.ref | dict(body='private objection')
            receipt = self.call(*request)
            self.assertEqual(receipt, self.call(*request))
            case = receipt['event_id']
        self.assertEqual(self.show()['arbitration']['case_id'], case)
        self.case = self.ref | dict(case_id=case)
        self.vote = self.case | ballot(125) | dict(body='private rationale')

    def offer(self, amount=100):
        terms = self.ref | dict(publisher_refund_g=amount, license_items=['delivery'])
        receipt = self.call(self.a, 'propose', terms | dict(after_id=self.case['case_id']))
        return self.b, 'settle', terms | dict(offer_id=receipt['event_id'])

    def initial(self, amounts=(125, 125)):
        self.open()
        for actor, amount in zip(self.jurors, amounts):
            receipt = self.call(actor, 'vote', self.case | ballot(amount) | dict(body='private rationale'))
            self.assertEqual(receipt['state'], 'disputed')
        info = self.show()['arbitration']
        self.assertEqual(info['status'], 'appealable')
        self.assertEqual(info['initial']['appeal_until'], at(172800))
        self.assertEqual(info['initial']['decision_id'], receipt['event_id'])
        self.assertEqual(len(info['ballots']), len(amounts))
        self.assert_escrow()
        self.assertNotIn('license', self.show())
        self.appeal = self.ref | dict(decision_id=receipt['event_id'], body='private appeal')

    def assert_escrow(self):
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)

    def hidden(self, actor):
        self.assertNotIn('private', str(self.call(actor, 'show', self.task)))
        self.assertFalse(self.read(actor, 'jury', before=0)['items'])

    def closed(self, state, refund, supply=6000):
        self.assertEqual(self.call(None, 'scan'), 0)
        closing = self.show()['closing']
        worker = self.read(self.b, 'show', **self.task)['closing']
        self.assertEqual(worker['closing_event_id'], closing['closing_event_id'])
        self.assertEqual('license' in self.show(), refund < 500)
        if refund < 500:
            grant = self.show()['license']
            self.assertEqual(grant['event_id'], closing['closing_event_id'])
            self.assertEqual(grant['scope'], 'whole_delivery' if not refund and state == 'arbitrated' else 'listed_items_only')
            self.assertEqual(grant, self.read(self.b, 'show', **self.task)['license'])
            self.assertNotIn('license', self.call(self.c, 'show', self.task))
        self.assertEqual((closing['state'], closing['publisher_refund_g'], closing['worker_reward_g'],
                          worker['deposit_returned_g']), (state, refund, 500 - refund, 100))
        for actor, amount in ((self.a, 500 + refund), (self.b, 1500 - refund)):
            wallet = self.read(actor, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (amount, 0))
        self.assertEqual(self.read(self.a, 'fund', before=0)['available_g'], 0)
        self.assertEqual(self.read(self.b, 'credit')['credit']['samples'], int(state == 'arbitrated' and refund == 0))
        self.assertEqual(inspect_guild(self.path)['arbitration_timers']['active_count'], 0)
        self.assert_ledger(supply)

    def test_amount_alone_and_inconsistent_verdict_cannot_cast_a_vote(self):
        self.open()
        request = self.case | dict(publisher_refund_g=125, body='why')
        for invalid in [request, request | dict(performance='partial', liability='none'),
                        self.vote | dict(performance='full'), self.vote | dict(publisher_refund_g=500),
                        self.vote | dict(liability='intentional_false'), self.vote | dict(deduction_g=1),
                        self.vote | dict(performance='rejected', publisher_refund_g=500)]:
            self.reject('invalid_fields', self.jurors[0], 'vote', invalid)
        for items in ([], [' '], [1], ['a', 'a'], ['a\nb'], ['yonder:hpke:sealed'], ['a'*129], list(map(str, range(17)))):
            self.reject('invalid_fields', self.jurors[0], 'vote', self.vote | dict(license_items=items))
        self.assertEqual(self.show()['arbitration']['vote_count'], 0)
        self.assert_escrow()
        self.assert_ledger(6000)

    def test_no_composite_majority_across_price_and_scope(self):
        self.open()
        for actor, refund, items in zip(self.jurors, [125, 125, 100], [['a', 'b'], ['b', 'a'], ['a', 'b']]):
            self.call(actor, 'vote', self.vote | dict(publisher_refund_g=refund, license_items=items))
        info = self.show()['arbitration']
        self.assertEqual(len(info['ballots']), 3)
        self.assertIsNone(info['initial']['publisher_refund_g'])
        self.assertNotIn('verdict', info['initial'])
        self.now = at(172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.closed('fallback', 500)

    def test_liability_requires_a_final_whole_majority_even_at_identical_refund(self):
        self.open()
        ordinary = self.case | ballot(500) | dict(body='insufficient evidence of intent')
        breach = ordinary | dict(liability='intentional_false', body='fabricated evidence')
        first, second, third = self.jurors
        self.call(first, 'vote', ordinary)
        self.call(second, 'vote', breach)
        self.assertNotIn('initial', self.show()['arbitration'])
        receipt = self.call(third, 'vote', breach | dict(body='independent reason'))
        self.assertEqual(self.show()['arbitration']['initial']['verdict'], receipt['verdict'])
        self.assertEqual(self.read(self.b, 'credit')['credit']['samples'], 0)
        snapshot = self.path.parent / 'initial'
        backup(self.path, snapshot)
        self.now = at(172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.show()['arbitration']['verdict'], receipt['verdict'])
        self.assertEqual(self.read(self.b, 'credit')['credit'], dict(version=2, level='unrated', samples=1, score=0))
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(6000)

        self.path, self.now = snapshot, at(1)
        reviewers = list(self.add_jury().values())
        appeal = self.call(self.b, 'appeal', self.ref | dict(decision_id=receipt['event_id'], body='review'))
        for actor in reviewers[:2]:
            self.call(actor, 'vote', ordinary | dict(case_id=appeal['case_id']))
        self.assertEqual(self.show()['arbitration']['verdict']['liability'], 'none')
        self.closed('arbitrated', 500, 9000)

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
        self.hidden(self.c)
        for jury in self.jurors:
            view = self.call(jury, 'show', self.task)
            self.assertEqual(view['submission']['body'], 'private delivery')
            self.assertEqual(view['dispute']['body'], 'private objection')
        first, second, last = self.jurors
        seat = self.call(first, 'jury', dict(before=0))['items'][0]
        self.assertEqual(self.call(first, 'lobby')['collaboration']['jury'],
                         {key: seat[key] for key in ('case_id', 'attempt_id', 'release_at')})
        vote = self.ref | dict(case_id=receipt['event_id'], body='reason', **ballot(0))
        self.call(first, 'vote', vote)
        self.hidden(first)
        self.assertNotIn('collaboration', self.call(first, 'lobby'))
        self.call(second, 'vote', vote)
        self.hidden(last)
        self.assertEqual(self.show()['arbitration']['status'], 'appealable')
        self.assertEqual(self.read(self.b, 'credit')['credit']['samples'], 0)
        self.now = self.show()['arbitration']['initial']['appeal_until']
        self.assertEqual(self.call(None, 'scan'), 1)
        self.closed('arbitrated', 0)
        self.assertEqual(self.read(self.b, 'attempts', before=0)['credit']['score'], 100)
        self.assert_ledger(6000)

    def test_named_panel_manual_referral_and_forced_replacement_are_not_authority(self):
        for key in ('juror_ids', 'reserve_ids', 'appeal_juror_ids'):
            self.reject('invalid_fields', self.a, 'post', POST | {key: list(self.pool)})
        self.reject('invalid_integer', self.a, 'post', POST | dict(review_seconds=259201))
        self.reject('invalid_integer', self.a, 'post', POST | dict(fallback_seconds=259201))
        posted = self.call(self.a, 'post', POST)
        take = dict(task_id=posted['task_id'], version=1)
        self.reject('invalid_fields', self.b, 'take', take | dict(juror_ids=list(self.pool)))
        ref = dict(attempt_id=self.call(self.b, 'take', take)['attempt_id'])
        self.call(self.b, 'submit', ref | dict(body='private delivery'))
        dispute = self.call(self.a, 'dispute', ref | dict(body='reason'))
        self.reject('unknown_action', self.a, 'arbitrate', ref | dict(dispute_id=dispute['event_id']))
        self.reject('unknown_action', self.a, 'replace-juror', ref | dict(case_id=dispute['case_id']))
        self.assert_ledger(6000)

    def test_no_partial_panel_or_retroactive_access(self):
        self.call(self.jurors[0], 'withdraw-jury')
        self.open(automatic=True)
        self.assertFalse(self.claim['jury_ready'])
        self.assertFalse(self.show()['arbitration']['panel_formed'])
        self.call(self.jurors[0], 'volunteer-jury', key='again')
        for actor in self.jurors:
            self.hidden(actor)
            self.reject('forbidden', actor, 'vote', self.vote)
        self.now = at(40)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.show()['arbitration']['status'], 'appealable')
        self.assert_escrow()
        self.now = at(40 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.closed('fallback', 500)

    def test_expiry_draw_recusal_preserves_votes_without_extending_or_reusing_seats(self):
        self.open(automatic=True)
        first, second, last = self.jurors
        self.call(first, 'withdraw-jury')
        for actor in (self.a, self.b, self.c):
            self.reject('forbidden', actor, 'vote', self.vote)
        self.reject('invalid_text', first, 'vote', self.vote | dict(body=' yonder:hpke:bad'))
        self.reject('invalid_amount', first, 'vote', self.vote | dict(publisher_refund_g=501))
        self.reject('state_changed', first, 'vote', self.vote | dict(case_id='7' * 16))
        first_vote = self.call(first, 'vote', self.vote)
        self.hidden(first)
        self.reject('state_changed', first, 'vote', self.vote, 'again')
        self.reject('state_changed', first, 'recuse', self.case)
        self.assertNotIn('ballots', self.show()['arbitration'])
        self.assertNotIn('private rationale', str(self.call(last, 'show', self.task)))
        self.call(self.c, 'volunteer-jury')
        self.hidden(self.c)
        self.now = at(15)
        departure = self.call(second, 'recuse', self.case)
        self.assertEqual(self.call(second, 'recuse', self.case), departure)
        self.assertEqual(departure['reserve_id'], self.read(self.c, 'me')['member_id'])
        self.hidden(second)
        self.reject('state_changed', second, 'vote', self.vote)
        self.now = at(15, -1)
        self.hidden(self.c)
        self.reject('clock_error', last, 'vote', self.vote)
        self.now = at(39, 999)
        view = self.call(self.c, 'show', self.task)
        self.assertEqual(view['arbitration']['release_at'], at(40))
        self.assertIsNone(view['dispute']['actor'])
        self.assertIsNone(self.call(last, 'recuse', self.case)['reserve_id'])
        self.hidden(last)
        self.now = at(40)
        self.hidden(self.c)
        self.assertEqual(self.call(first, 'vote', self.vote), first_vote)
        self.reject('state_changed', self.c, 'vote', self.vote)
        self.assert_escrow()
        self.now = at(40 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.closed('fallback', 500)

    def test_missing_votes_appealable_without_scan_and_only_fresh_seats_can_finish(self):
        self.open()
        vote, pending, idle = self.jurors
        self.call(vote, 'vote', self.vote)
        reviewers = list(self.add_jury().values())
        appeal = self.ref | dict(decision_id=self.case['case_id'], body='private appeal')
        self.now = at(30, -1)
        self.assertNotIn('initial', self.show()['arbitration'])
        self.reject('state_changed', self.a, 'appeal', appeal)
        self.now = at(30)
        self.hidden(idle)
        self.reject('state_changed', pending, 'vote', self.vote)
        self.reject('state_changed', idle, 'recuse', self.case)
        info = self.show()['arbitration']
        self.assertTrue(info['initial']['expired'])
        self.assertEqual(info['initial']['appeal_until'], at(172830))
        self.assertNotIn('ballots', info)
        self.assert_ledger(9000)
        snapshot = self.path.parent / 'unresolved'
        backup(self.path, snapshot)
        self.path = snapshot
        self.now = at(172830, -1)
        results = self.race((self.a, 'appeal', appeal), (self.b, 'appeal', appeal), (None, 'scan'))
        self.assertEqual(results.count('state_changed'), 1)
        self.assertEqual(results[-1], 0)
        receipt = next(r for r in results if isinstance(r, dict))
        self.assertEqual(receipt['release_at'], at(172860, -1))
        for actor in self.jurors:
            self.hidden(actor)
        self.assert_ledger(9000)
        for reviewer in reviewers[:2]:
            self.assertNotIn('private rationale', str(self.call(reviewer, 'show', self.task)))
            self.call(reviewer, 'vote', self.vote | dict(case_id=receipt['case_id']))
        self.closed('arbitrated', 125, 9000)

    def test_late_automatic_opening_empty_panel_can_appeal_but_not_extend_past_11_days(self):
        self.call(self.jurors[0], 'withdraw-jury')
        self.start_contract(DURATION)
        self.call(self.b, 'submit', self.ref | dict(body='private delivery'))
        self.now = at(8 * 86400, -1)
        self.assertEqual(self.call(None, 'scan'), 1)
        info = self.show()['arbitration']
        self.assertEqual(info['status'], 'appealable')
        self.assertFalse(info['panel_formed'])
        self.assertEqual(info['initial']['appeal_until'], at(8 * 86400))
        self.call(self.jurors[0], 'volunteer-jury', key='again')
        appeal = self.ref | dict(decision_id=info['initial']['decision_id'], body='private appeal')
        receipt = self.call(self.b, 'appeal', appeal)
        self.assertEqual(receipt['release_at'], at(11 * 86400, -1))
        self.assertTrue(self.show()['arbitration']['panel_formed'])
        self.now = at(11 * 86400, -2)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assert_escrow()
        self.now = at(11 * 86400, -1)
        self.hidden(self.jurors[0])
        self.assertEqual(self.call(None, 'scan'), 1)
        self.closed('fallback', 500)

    def test_early_split_starts_48_hours_not_an_extra_wait_until_initial_deadline(self):
        self.options = DURATION
        self.initial((0, 1, 2))
        self.assertEqual(self.show()['auto_release']['release_at'], at(172800))
        self.now = at(172800)
        self.reject('state_changed', self.a, 'appeal', self.appeal)
        self.closed('fallback', 500)

    def test_recusal_races_vote_only_one_wins(self):
        self.open()
        actor = self.jurors[0]
        self.call(self.c, 'volunteer-jury')
        results = self.race((actor, 'vote', self.vote), (actor, 'recuse', self.case))
        self.assertEqual(results.count('state_changed'), 1)
        self.hidden(actor)
        self.assertEqual(bool(self.read(self.c, 'jury', before=0)['items']), results[0] == 'state_changed')
        self.assert_ledger(6000)

    def test_appeal_fresh_evidence_and_restore_with_upheld_reversed_or_split_result(self):
        self.initial()
        for actor in self.jurors:
            self.hidden(actor)
        self.reject('forbidden', self.c, 'appeal', self.appeal)
        self.reject('invalid_text', self.a, 'appeal', self.appeal | dict(body='yonder:hpke:bad'))
        self.reject('state_changed', self.b, 'appeal', self.appeal | dict(decision_id=self.case['case_id']))
        reviewers = list(self.add_jury().values())
        self.now = at(172799)
        result = self.call(self.b, 'appeal', self.appeal)
        self.assertEqual(result['release_at'], at(172829))
        self.reject('state_changed', self.a, 'appeal', self.appeal)
        for actor in self.jurors:
            self.hidden(actor)
        for actor in reviewers:
            view = self.call(actor, 'show', self.task)
            self.assertEqual(view['arbitration']['appeal_body'], 'private appeal')
            self.assertNotIn('private rationale', str(view))
        vote = self.vote | dict(case_id=result['case_id'])
        self.reject('state_changed', reviewers[0], 'vote', self.vote)
        self.reject('state_changed', self.jurors[2], 'vote', vote)
        review = dict(attempt_id=self.ref['attempt_id'], case_id=result['case_id'], body='review')
        self.call(reviewers[0], 'vote', review | ballot(0))
        source = self.path
        for branch, amounts in enumerate(((), (1, 2), (0,))):
            self.path = source.parent / f'review-{branch}'
            backup(source, self.path)
            self.now = at(172828)
            self.assertEqual(self.call(self.b, 'appeal', self.appeal), result)
            for actor, refund in zip(reviewers[1:], amounts):
                self.call(actor, 'vote', review | ballot(refund))
            if amounts != (0,):
                self.assert_escrow()
                self.now = at(172829)
                self.assertEqual(self.call(None, 'scan'), 1)
            self.assertEqual(self.show()['arbitration']['upheld_initial'], amounts != (0,))
            for actor in reviewers:
                self.hidden(actor)
            self.closed('arbitrated', 0 if amounts == (0,) else 125, 9000)

    def test_split_without_reviewers_cannot_turn_into_an_award(self):
        self.initial((0, 100, 500))
        self.now = at(172800, -1)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.call(self.a, 'appeal', self.appeal)
        self.assertFalse(self.show()['arbitration']['panel_formed'])
        self.now = at(172830)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.closed('fallback', 500)

    def test_unappealed_majority_atomic_rollback_and_retry(self):
        self.initial((0, 0))
        self.now = at(172800)
        with connect(self.path) as db:
            db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action=5
                          BEGIN SELECT RAISE(ABORT,'after transfers'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(None, 'scan')
            db.execute('DROP TRIGGER interrupt')
        self.assert_escrow()
        self.assert_ledger(6000)
        self.reject('state_changed', self.b, 'appeal', self.appeal)
        self.closed('arbitrated', 0)

    def test_restored_appeal_settlement_and_scan_compete_at_cutoff(self):
        self.initial()
        settle = self.offer()
        appeal = self.a, 'appeal', self.appeal
        source = self.path
        for delta in (-1, 0, 1):
            for first in (None, appeal, settle, (None, 'scan')):
                name = f'{delta}-{first and first[1]}'
                self.path = source.parent / name
                backup(source, self.path)
                self.now = at(172800, delta)
                if first:
                    self.race(first)
                results = self.race(appeal, settle, (None, 'scan'))
                if delta >= 0:
                    self.assertEqual(results[:2], ['state_changed'] * 2)
                    self.closed('arbitrated', 125)
                else:
                    self.assertIsInstance(results[1], dict)
                    self.closed('settled', 100)
                restored = source.parent / ('restored-' + name)
                backup(self.path, restored)
                self.path = restored
                self.assertEqual(self.race(appeal, settle), results[:2])
                self.assert_ledger(6000)

    def test_appeal_award_races_settlement_and_preserves_one_release(self):
        self.initial()
        settle = self.offer(0)
        reviewers = list(self.add_jury().values())
        appeal = self.call(self.a, 'appeal', self.appeal)
        vote = self.vote | dict(case_id=appeal['case_id'])
        self.call(reviewers[0], 'vote', vote)
        results = self.race((reviewers[1], 'vote', vote), settle)
        self.assertEqual(results.count('state_changed'), 1)
        if results[0] == 'state_changed':
            self.closed('settled', 0, 9000)
        else:
            self.closed('arbitrated', 125, 9000)
