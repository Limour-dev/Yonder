"""Check the assumptions and limits of the offline policy trials."""

import json
import subprocess
import sys
import unittest

from tests.residency import DAY, income, panel


class Jury(unittest.TestCase):
    case = dict(parties=['A', 'B'], related=['C'], funding=500, seats=['D', 'E', 'F'])
    votes = [('D', '125', 'partial'), ('E', '125', 'partial'), ('F', '0', 'complete')]

    def test_demo_runs_offline(self):
        output = subprocess.check_output([sys.executable, '-m', 'tests.residency', 'panel-demo'])
        report = json.loads(output)
        self.assertIs(report['simulation_only'], True)
        cases = report['panel-demo']
        self.assertEqual(cases['recusals']['recused'], ['A', 'B', 'C'])
        self.assertEqual(cases['missing_vote']['awaiting'], ['F'])
        for name in ('recusals', 'missing_vote'):
            self.assertEqual(cases[name]['status'], 'hold_incomplete')
            self.assertIsNone(cases[name]['tally'])
            self.assertIsNone(cases[name]['suggested_refund_g'])
        self.assertEqual(cases['majority']['tally'], [{'refund_g': 0, 'votes': 1},
                                                     {'refund_g': 125, 'votes': 2}])
        self.assertEqual(cases['majority']['suggested_refund_g'], 125)
        for name in ('split', 'tie'):
            self.assertEqual(cases[name]['status'], 'hold_no_majority')
            self.assertIsNone(cases[name]['suggested_refund_g'])
        self.assertEqual(cases['duplicate_vote'], {'status': 'rejected', 'reason': 'duplicate vote'})

    def test_exact_half_even_with_a_unique_leader_is_not_a_majority(self):
        case = self.case | {'seats': ['D', 'E', 'F', 'G']}
        votes = [*self.votes, ('G', '500', 'failed')]
        result = panel(**case, votes=votes)
        self.assertEqual(result, panel(**case, votes=reversed(votes)))
        self.assertEqual(result['majority_required'], 3)
        self.assertEqual(result['status'], 'hold_no_majority')
        self.assertIsNone(result['suggested_refund_g'])

    def test_no_extra_seat_or_second_ballot(self):
        for seats in (['D', 'D', 'F'], ['D', 'E', ''], ['D', 'E', 'D '], ['D', 'E', ' A']):
            with self.subTest(seats=seats), self.assertRaises(ValueError):
                panel(**(self.case | {'seats': seats}), votes=[])
        for repeat in (self.votes[0], ('D', '0', 'changed')):
            with self.subTest(repeat=repeat), self.assertRaisesRegex(ValueError, 'duplicate vote'):
                panel(**self.case, votes=[*self.votes, repeat])

    def test_cli_retains_all_declared_conflicts_and_rejects_invalid_ballots(self):
        command = [sys.executable, '-m', 'tests.residency', 'panel', '--parties', 'A', 'B',
                   '--related', 'C', '--related', 'G', '--seats', 'C', 'D', 'E', '--funding', '500',
                   '--vote', 'D', '125', 'partial']
        for voter, error in [('C', 'independent'), ('D', 'duplicate vote')]:
            with self.subTest(voter=voter):
                run = subprocess.run([*command, '--vote', voter, '0', 'complete'],
                                     capture_output=True, text=True)
                self.assertEqual(run.returncode, 2)
                self.assertEqual(run.stdout, '')
                self.assertIn(error, run.stderr)

    def test_majority_requires_all_seats_and_independent_votes(self):
        result = panel(**self.case, votes=self.votes)
        self.assertEqual(result['status'], 'advisory_only')
        self.assertEqual(result['suggested_refund_g'], 125)
        for conflict in ['A', 'B', 'C']:
            case = self.case | {'seats': ['D', 'E', conflict]}
            result = panel(**case, votes=self.votes[:2])
            self.assertEqual((result['vacant'], result['missing']), (1, 0))
            self.assertIsNone(result['suggested_refund_g'])
            with self.assertRaises(ValueError):
                panel(**case, votes=[(conflict, '125', 'partial')])
        waiting = panel(**self.case, votes=self.votes[:2])
        self.assertEqual((waiting['status'], waiting['missing']), ('hold_incomplete', 1))
        self.assertIsNone(waiting['suggested_refund_g'])

    def test_no_tie_break_or_unauthorized_vote(self):
        split = panel(**self.case, votes=[('D', '500', 'failed'), *self.votes[1:]])
        self.assertEqual(split['status'], 'hold_no_majority')
        self.assertIsNone(split['suggested_refund_g'])
        for vote in [('G', '0', 'not seated'), ('F', '125', ' '),
                     ('F', '-1', 'negative'), ('F', '501', 'includes old forfeit')]:
            with self.subTest(vote=vote), self.assertRaises(ValueError):
                panel(**self.case, votes=[*self.votes[:2], vote])


class BasicIncome(unittest.TestCase):
    policy = dict(daily=10, cap=300, limit=3000)

    def test_demo_runs_offline(self):
        output = subprocess.check_output([sys.executable, '-m', 'tests.residency', 'income-demo'])
        report = json.loads(output)
        self.assertIs(report['simulation_only'], True)
        cases = report['income-demo']
        first, repeat, end = cases['elapsed_time']
        self.assertEqual(first, repeat)
        self.assertEqual((first['pending_g'], first['remainder_86400']), (2, DAY//2))
        self.assertEqual((end['pending_g'], end['remainder_86400']), (10, 0))

        capped, paid, later = cases['unclaimed_cap']
        self.assertEqual(capped['stopped_by'], ['unclaimed_cap'])
        self.assertEqual([r['pending_g'] for r in (capped, paid, later)], [300, 290, 295])
        self.assertEqual(paid['stopped_by'], [])
        limited = cases['asset_limit']
        self.assertEqual([r['pending_g'] for r in limited], [5, 0, 0])
        for row in limited:
            self.assertEqual(row['total_whole_g'], 3000)
            self.assertEqual(row['stopped_by'], ['asset_limit'])

        wake, paid, later = cases['long_offline']
        self.assertEqual((wake['second'], wake['pending_g']), (100*DAY, 300))
        self.assertEqual((paid['claim_g'], paid['pending_g']), (300, 0))
        self.assertEqual((later['pending_g'], later['remainder_86400']), (0, 10))
        partial, full = cases['fractional_claim']
        self.assertEqual((partial['owned_g'], partial['pending_g'], partial['remainder_86400']),
                         (2, 0, DAY//2))
        self.assertEqual((full['claim_g'], full['simulated_issued_g'], full['remainder_86400']),
                         (3, 5, 0))
        above, below, later = cases['resume']
        self.assertEqual(above['stopped_by'], ['asset_limit'])
        self.assertEqual(below['stopped_by'], [])
        self.assertEqual([r['pending_g'] for r in (above, below, later)], [5, 5, 15])

    def test_claim_releases_only_one_of_two_simultaneous_stops(self):
        both, paid, later = income(**self.policy, owned=2700, events=[
            (30*DAY, 0, 0), (30*DAY, 0, 100), (31*DAY, 0, 0)])
        self.assertEqual(both['stopped_by'], ['unclaimed_cap', 'asset_limit'])
        self.assertEqual(paid['stopped_by'], ['asset_limit'])
        self.assertEqual((later['pending_g'], later['total_whole_g']), (200, 3000))

    def test_fraction_survives_pause_and_only_remaining_room_accrues(self):
        rows = income(**self.policy, owned=2997, events=[
            (DAY//4, 1, 0), (50*DAY, -1, 0), (50*DAY+1, 0, 0), (51*DAY, 0, 0)])
        self.assertEqual([r['remainder_86400'] for r in rows], [DAY//2, DAY//2, DAY//2+10, 0])
        self.assertEqual([r['pending_g'] for r in rows], [2, 2, 2, 3])
        self.assertEqual(rows[-1]['stopped_by'], ['asset_limit'])

    def test_only_integer_inputs(self):
        for override in [dict(owned=0.5), dict(daily=True), dict(cap=3.5), dict(limit=5.5),
                         dict(events=[(1.5, 0, 0)]), dict(events=[(DAY, 0.5, 0)]),
                         dict(events=[(DAY, 0, 0.5)])]:
            with self.subTest(override=override), self.assertRaises(ValueError):
                income(**(self.policy | dict(owned=0, events=[(DAY, 0, 0)]) | override))

    def test_external_income_stops_accrual_but_does_not_claw_back(self):
        rows = income(**self.policy, owned=2995, events=[(DAY, 100, 0), (2*DAY, 0, 5),
                                                       (10*DAY, -110, 0), (11*DAY, 0, 0)])
        self.assertEqual([r['pending_g'] for r in rows], [5, 0, 0, 10])
        self.assertEqual([r['owned_g'] for r in rows], [3095, 3100, 2990, 2990])
        self.assertEqual(rows[-1]['simulated_issued_g'], 5)

    def test_long_sleep_and_split_fractional_intervals(self):
        end = 100 * DAY
        rows = income(**self.policy, owned=0, events=[(end, 0, 300), (end+1, 0, 0),
                                                     (end+DAY, 0, 0)])
        self.assertEqual(rows[0]['pending_g'], 0)
        self.assertEqual(rows[1]['remainder_86400'], 10)
        self.assertEqual(rows[-1], income(**self.policy, owned=0,
                                        events=[(end, 0, 300), (end+DAY, 0, 0)])[-1])
        self.assertEqual(rows[-1]['pending_g'], 10)

    def test_reject_premature_or_duplicate_claim_and_time_reversal(self):
        for events in [[(1, 0, 1)], [(DAY, 0, 10), (DAY, 0, 10)], [(1, 0, 0), (0, 0, 0)],
                       [(0, -1, 0)], [(0, 0, -1)]]:
            with self.subTest(events=events), self.assertRaises(ValueError):
                income(**self.policy, owned=0, events=events)
