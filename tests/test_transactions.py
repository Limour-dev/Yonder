"""Contracts, escrow and case boundaries, without a server or an installed client."""

import unittest
from unittest.mock import patch

from tests.contracts import ContractCase, DURATION, POST, at
from yonder import settlement
from yonder.domains import BY_ACTION
from yonder.parameters import PAGE_SIZE
from yonder.snapshots import backup
from yonder.store import Problem
from yonder.validation import validate


class TradeParameters(unittest.TestCase):
    def test_field_variants_stay_local_to_each_request(self):
        ident = '0000000000000001'
        for action, owner, data, extra, code in (
            ('post', 'contracts', POST | dict(parent_attempt_id=ident), dict(budget_id=ident), 'invalid_fields'),
            ('take', 'contracts', dict(task_id=ident, version=1), dict(review_seconds=259201), 'invalid_integer'),
            ('list', 'board', dict(before=0, min_reward_g=0), dict(sample=PAGE_SIZE + 1), 'invalid_integer'),
            ('list', 'board', dict(before=0, parent_attempt_id=ident), dict(tags=['x']), 'invalid_fields'),
            ('reviews', 'attempts', dict(before=0, parent_attempt_id=ident), dict(closed=True), 'invalid_fields'),
            ('delegate', 'delegation', dict(attempt_id=ident, agent_id=ident, permission='submit', duration_seconds=1),
             dict(add_deposit_g=1), 'invalid_fields'),
            ('history', 'economy', dict(before=0, payments=True), dict(task_id=ident), 'invalid_fields'),
            ('propose', 'disputes', dict(attempt_id=ident, after_id=ident, publisher_refund_g=0),
             dict(license_items=['x', 'x']), 'invalid_fields'),
        ):
            with self.subTest(action=action, extra=extra):
                self.assertEqual(BY_ACTION[action].__name__, 'yonder.' + owner)
                parsed = validate(action, data, 'key')
                with self.assertRaises(Problem) as failure:
                    validate(action, data | extra, 'key')
                self.assertEqual(failure.exception.code, code)
                self.assertEqual(validate(action, data, 'key'), parsed)
                for field in data:
                    if field.endswith('_id'):
                        self.assertEqual((parsed[field], data[field]), (1, ident))

    def test_paid_settlement_is_not_a_full_award(self):
        row = dict(terms='{"initial_reward_g":500}', reward_g=650, total_deposit_g=100)
        self.assertEqual(settlement.allocation(row, 0), dict(publisher_refund_g=0, worker_reward_g=500,
                                                             extras_refund_g=150, total_deposit_g=100))
        self.assertEqual(settlement.allocation(row, 0, full=True, own=[(1, 50)]),
                         dict(publisher_refund_g=0, worker_reward_g=600, own_forfeit_refund_g=50, total_deposit_g=100))


class ChildSettlement(ContractCase):
    def test_interrupted_split_then_parent_timeout_and_replay(self):
        self.call(self.c, 'join', self.invitation())
        self.start_contract(DURATION | dict(allow_subcontract=True))
        child = self.call(self.b, 'post', POST | dict(parent_attempt_id=self.ref['attempt_id']))
        task = dict(task_id=child['task_id'])
        ref = dict(attempt_id=self.call(self.c, 'take', task | dict(version=1))['attempt_id'])
        self.call(self.c, 'submit', ref | dict(body='child delivery'))
        case = self.call(self.b, 'dispute', ref | dict(body='partially usable'))
        terms = ref | dict(publisher_refund_g=125, license_items=['part one'])
        offer = self.call(self.b, 'propose', terms | dict(after_id=case['event_id']))
        confirmation = terms | dict(offer_id=offer['event_id'])
        operation = self.c, 'settle', confirmation, 'confirm'
        before = self.read(self.b, 'show', **task, with_account=True)
        transfer = settlement.transfer

        def interrupt(db, event, kind, *args):
            seq = transfer(db, event, kind, *args)
            if kind == 'pay':  # Both reward legs have run; the deposit is still locked.
                raise RuntimeError('interrupted split')
            return seq

        with patch.object(settlement, 'transfer', interrupt), self.assertRaisesRegex(RuntimeError, 'interrupted split'):
            self.call(*operation)
        self.assertEqual(self.read(self.b, 'show', **task, with_account=True), before)
        self.assertNotIn('license', before)
        self.assertEqual(self.read(self.c, 'wallet')['available_g'], 900)
        self.assert_ledger(3000)

        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.show()['state'], 'open')
        receipt, retry = self.race(operation, operation)
        self.assertEqual(receipt, retry)
        self.assertEqual(receipt['worker_reward_g'], 375)
        self.assertEqual(receipt['license']['beneficiary_id'], before['publisher'])
        self.assertNotIn('license', self.read(self.a, 'show', **task))
        restored = self.path.parent / 'restored'
        backup(self.path, restored)
        self.path = restored
        self.assertEqual(self.call(*operation), receipt)
        self.reject('idempotency_conflict', self.c, 'settle', confirmation | dict(license_items=['part two']), 'confirm')
        self.assertEqual(self.read(self.b, 'show', **task)['license'], receipt['license'])
        for actor, available in ((self.a, 500), (self.b, 625), (self.c, 1375)):
            self.assertEqual(self.read(actor, 'wallet')['available_g'], available)
        self.assert_ledger(3000)
