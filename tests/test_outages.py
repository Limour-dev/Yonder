"""Verified server downtime, independent of the member's own absence."""

from unittest.mock import patch

from tests.contracts import ContractCase, OPTIONS, at, ballot
from tests.guild import NOW, POST
from yonder import names, outages, store
from yonder.server import inspect_guild
from yonder.service import execute
from yonder.transitions import expire_due

DAY = 86400


class Outages(ContractCase):
    rare_names = ('星',)

    def resume(self, start, end, expected=0):
        self.now = end
        self.assertEqual(expire_due(self.path, clock=lambda: end, outage_start=start), expected)
        return inspect_guild(self.path, clock=lambda: end)

    def test_execution_replay_ubi_and_expired_authority(self):
        agent = self.call(self.c, 'join', self.invitation())['member_id']
        self.start_contract(OPTIONS)
        grant = self.call(self.b, 'delegate', self.ref | dict(permission='submit', agent_id=agent, duration_seconds=30))
        report = self.resume(at(9, 123), at(DAY + 9, 456))
        self.assertEqual(report['timers']['earliest_deadline_at'], at(DAY + 60, 333))
        self.assertEqual(self.show()['terms']['execution_until'], at(31 * DAY, 333))
        self.assertEqual(self.read(self.b, 'ubi')['pending_g'], 10)
        self.reject('state_changed', self.c, 'proxy-submit', dict(delegation_id=grant['event_id'], body='late'))
        self.assertEqual(self.call(self.b, 'take', self.take), self.claim)
        extension = self.b, 'extend', self.ref | dict(add_deposit_g=100)
        receipt = self.call(*extension)
        self.assertEqual(receipt['deadline_at'], at(DAY + 90, 333))
        snapshot = self.path.parent / 'copy'
        store.backup(self.path, snapshot)
        self.path = snapshot
        with self.assertRaises(ValueError):
            self.resume(at(9, 123), at(2 * DAY))
        report = self.resume(at(DAY + 61), at(2 * DAY + 61))
        self.assertEqual(report['outages']['compensated_us'], 2 * DAY * 10**6 + 333)
        self.assertEqual(self.call(*extension), receipt)
        self.assertEqual(self.show()['initial_deadline_at'], at(DAY + 60, 333))
        self.assertEqual(self.read(self.b, 'work', before=0)['items'][0]['deadline_at'], at(2 * DAY + 90, 333))
        self.now = at(2 * DAY + 90, 332)
        self.call(self.b, 'submit', self.ref | dict(body='on time'))
        paid = self.call(self.a, 'accept', self.ref)
        self.assertEqual(paid['license']['effective_at'], self.now)
        self.assert_ledger(3000)

    def test_priority_waiting_exact_expiry_and_reopen(self):
        target = self.call(self.b, 'me')['member_id']
        self.call(self.c, 'join', self.invitation())
        post = self.call(self.a, 'post', POST | dict(target_member_id=target, priority_seconds=60, **OPTIONS))
        self.task = dict(task_id=post['task_id'])
        report = self.resume(at(59), at(20 * DAY + 59))
        self.assertEqual(report['waiting_timers']['earliest_open_until'], at(34 * DAY))
        self.assertEqual(report['waiting_timers']['due_count'], 0)
        take = self.c, 'take', self.task | OPTIONS | dict(version=1)
        self.reject('forbidden', *take)
        self.now = at(20 * DAY + 60)
        claim = self.call(*take)
        self.assertEqual(claim['deadline_at'], at(20 * DAY + 120))
        # Already due at outage start. Do not revive it or consume the next window.
        self.resume(claim['deadline_at'], at(40 * DAY + 120), expected=1)
        self.assertEqual(self.show()['terms']['open_until'], at(47 * DAY + 120))
        self.now = at(47 * DAY + 120)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assert_ledger(3000)

    def test_review_initial_appeal_and_final_vote_deadlines(self):
        panel = list(self.add_jury().values())
        self.start_contract(OPTIONS | dict(review_seconds=10, fallback_seconds=30))
        self.call(self.b, 'submit', self.ref | dict(body='proof'))
        self.resume(at(8), at(108))
        self.assertEqual(self.show()['review_seconds_left'], 2)
        self.now = at(110)
        self.reject('state_changed', self.a, 'accept', self.ref)
        case = self.show()['dispute']['event_id']
        report = self.resume(at(111), at(211))
        self.assertEqual(report['arbitration_timers']['earliest_deadline_at'], at(240))
        vote = self.ref | ballot(0) | dict(case_id=case, body='ok')
        for juror in panel[:2]:
            self.assertEqual(self.read(juror, 'jury', before=0)['items'][0]['release_at'], at(240))
            decision = self.call(juror, 'vote', vote)
        self.resume(at(212), at(3 * DAY + 212))
        self.assertEqual(self.show()['arbitration']['initial']['appeal_until'], at(5 * DAY + 211))
        appeal = self.call(self.a, 'appeal', self.ref | dict(decision_id=decision['event_id'], body='review'))
        self.resume(at(3 * DAY + 213), at(4 * DAY + 213))
        self.assertEqual(self.show()['auto_release']['release_at'], at(4 * DAY + 242))
        self.assertEqual(appeal['release_at'], at(3 * DAY + 242))
        self.now = at(4 * DAY + 242)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.show()['license']['effective_at'], self.now)
        self.assert_ledger(5000)

    def test_penalty_excludes_offline_time_and_freezes_evidence(self):
        self.add_jury()
        self.resume(at(1), at(101))
        self.start_contract(OPTIONS | dict(penalty=True))
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        self.resume(at(111), at(211))
        self.now = at(216)
        claim = self.call(self.b, 'abandon', self.ref | dict(body='stop'))['penalty_claim']
        self.assertEqual([s['cap_g'] for s in claim['segments']], [25, 0])
        self.assertEqual(claim['segments'][0]['deadline'], at(261))
        self.assertEqual(claim['ended_at'], self.now)
        self.resume(at(217), at(317))
        self.assertEqual(self.show()['penalty_claim'], claim)
        self.assert_ledger(5000)

    def test_bounty_and_legacy_auction(self):
        with patch.object(names, 'BIDDING_OPEN', True):
            auction = self.read(self.b, 'rare-names', before=0)['items'][0]['auction_id']
            self.call(self.b, 'bid-name', dict(auction_id=auction, amount_g=10))
        post = self.call(self.a, 'post-bounty', dict(title='text', criteria='text', reward_g=100))
        ref = dict(bounty_id=post['bounty_id'])
        report = self.resume(at(10), at(20 * DAY + 10))
        self.assertEqual(report['auctions']['earliest_close_at'], at(21 * DAY))
        self.assertEqual(self.read(self.b, 'me')['leading_bid']['closes_at'], at(21 * DAY))
        self.call(self.b, 'enter-bounty', ref | dict(body='entry'))
        self.now = at(21 * DAY)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.read(self.b, 'me')['name'], '星')
        self.resume(at(35 * DAY), at(40 * DAY))
        terms = self.read(self.b, 'bounty', **ref)['terms']
        self.assertEqual((terms['entry_until'], terms['review_until']), (at(34 * DAY), at(42 * DAY)))
        self.now = at(42 * DAY)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_ledger(2000)

    def test_bad_interval_failed_sweep_and_runtime_clock_latch(self):
        self.start_contract(OPTIONS)
        for start in [at(-1), at(100), at(101), 'bad']:
            with self.assertRaises(ValueError):
                self.resume(start, at(100))
        with patch('yonder.names.sweep', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.resume(at(65), at(100))
        report = inspect_guild(self.path, clock=lambda: self.now)
        self.assertEqual((report['outages']['intervals'], report['timers']['due_count']), (0, 1))
        for jump in (at(-1), at(100)):
            with patch.object(outages, 'utc_now', side_effect=[jump, at(1)]):
                clock = outages.Guard(NOW)
                with self.assertRaises(store.Problem):
                    execute(self.path, self.b, 'submit', self.ref | dict(body='late'), 'key', clock=clock)
                with self.assertRaises(store.Problem):
                    expire_due(self.path, clock=clock)
        self.assertEqual(self.show()['state'], 'working')
        self.resume(at(10), at(100))
        self.assert_ledger(2000)
