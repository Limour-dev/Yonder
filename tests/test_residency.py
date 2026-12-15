"""Check the assumptions and limits of the offline policy trials."""

import unittest

from tests.residency import DAY, income, panel


class Jury(unittest.TestCase):
    case = dict(parties=['A', 'B'], related=['C'], funding=500, seats=['D', 'E', 'F'])
    votes = [('D', '125', 'partial'), ('E', '125', 'partial'), ('F', '0', 'complete')]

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
        for vote in [('D', '0', 'repeat'), ('G', '0', 'not seated'), ('F', '125', ' '),
                     ('F', '-1', 'negative'), ('F', '501', 'includes old forfeit')]:
            with self.subTest(vote=vote), self.assertRaises(ValueError):
                panel(**self.case, votes=[*self.votes[:2], vote])
        with self.assertRaises(ValueError):
            panel(**(self.case | {'seats': ['D', 'D', 'F']}), votes=[])


class BasicIncome(unittest.TestCase):
    policy = dict(daily=10, cap=300, limit=3000)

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
