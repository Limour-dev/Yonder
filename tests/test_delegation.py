"""Single-use authority belongs to one attempt, not the next holder of the task."""

import sqlite3

from tests.contracts import ContractCase, NOTE, OPTIONS, POST, at
from tests.guild import key_hash
from yonder.store import backup, connect


class Delegation(ContractCase):
    policy = dict(asset_limit_g=500, gift_threshold_g=2000)

    def setUp(self):
        super().setUp()
        self.agent = self.call(self.c, 'join', self.invitation())['member_id']
        self.d = key_hash()
        self.call(self.d, 'join', self.invitation())
        self.start_contract(OPTIONS | dict(allow_subcontract=True))
        self.now = at(10)
        self.grant = self.ref | dict(agent_id=self.agent, duration_seconds=120)
        self.abandon = (self.b, 'abandon', self.ref | dict(body=NOTE))

    def issue(self, permission, seconds=120, amount=100):
        cost = dict(add_deposit_g=amount) if permission == 'extend' else {}
        request = self.grant | cost | dict(permission=permission, duration_seconds=seconds)
        receipt = self.call(self.b, 'delegate', request, f'{permission}-{seconds}')
        ref = dict(delegation_id=receipt['event_id'])
        return ((self.c, 'proxy-' + permission, ref | (cost or dict(body='private delivery'))),
                (self.b, 'revoke-delegation', ref))

    def grants(self, actor):
        return {g['delegation_id']: g for g in self.read(actor, 'delegations', before=0)['items']}

    def test_execution_lower_bound_and_clock_recovery(self):
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        self.now = at(10, -1)
        data = self.grant | dict(permission='submit')
        self.reject('clock_error', self.b, 'delegate', data)
        self.now = at(15)
        child = POST | dict(parent_attempt_id=self.ref['attempt_id'], reward_g=50)
        self.call(self.b, 'post', child)
        self.now = at(15, -1)
        self.reject('clock_error', self.b, 'delegate', data)
        self.now = at(20)
        submit, revoke = self.issue('submit')
        extend, _ = self.issue('extend', amount=200)
        self.now = at(20, -1)
        for op in (submit, extend, revoke, self.abandon, (self.b, 'delegate', data),
                   (self.b, 'post', child, 'again'), (self.b, 'submit', self.ref | dict(body='own')),
                   (self.b, 'extend', self.ref | dict(add_deposit_g=200), 'again')):
            self.reject('clock_error', *op)
        for grant in self.grants(self.b).values():
            self.assertEqual((grant['state'], grant['issued_at'], grant['can_revoke']), ('clock_error', at(20), False))
        show = self.read(self.b, 'show', **self.task)
        self.assertFalse(show['can_abandon'] or show['can_subcontract'] or 'next_extension' in show)
        self.now = at(20)
        self.call(*extend)
        self.call(*revoke)
        self.reject('state_changed', *submit)
        self.assert_assets(self.b, 550, frozen=450, escrow=450)
        self.assert_ledger(4000)

    def test_interrupted_proxy_does_not_consume_authority_or_leave_a_lock(self):
        for permission in ('extend', 'submit'):
            proxy, revoke = self.issue(permission)
            with connect(self.path) as db:
                db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action LIKE 'proxy-%'
                              BEGIN SELECT RAISE(ABORT,'after delegation end'); END""")
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'after delegation end'):
                    self.call(*proxy)
                db.execute('DROP TRIGGER interrupt')
            self.assertEqual(self.grants(self.c)[revoke[2]['delegation_id']]['state'], 'active')
            self.assertEqual(self.show()['state'], 'working')
            locked = 100 if permission == 'extend' else 200
            self.assert_assets(self.b, 1000 - locked, frozen=locked, escrow=locked)
            self.assert_ledger(4000)
            result, retry = self.race(proxy, proxy)
            self.assertEqual(result, retry)
            self.reject('state_changed', *revoke)
        self.call(self.a, 'accept', self.ref)
        self.assert_assets(self.b, 1500)
        self.assert_assets(self.c, 1000)
        self.assert_ledger(4000)

    def test_restored_use_revoke_abandon_and_scan(self):
        grants = {(mode, boundary): self.issue(mode, seconds) for mode in ('extend', 'submit')
                  for boundary, seconds in ((30, 20), (60, 120))}
        base = self.path
        # Before each boundary force every substantive first writer in addition
        # to a free race. At the deadline the scanner may also run first.
        for (mode, boundary), (proxy, revoke) in grants.items():
            for delta, first in [(-1, None), (-1, proxy), (-1, revoke), (-1, self.abandon),
                                 (0, None), (0, (None, 'scan')), (1, None)]:
                with self.subTest(mode=mode, boundary=boundary, delta=delta, first=first):
                    self.path = base.parent / f'{mode}-{boundary}-{delta}-{first and first[1]}'
                    backup(base, self.path)
                    self.now = at(boundary, delta)
                    prior = self.call(*first) if first else None
                    use, cancel, leave, scan = self.race(proxy, revoke, self.abandon, (None, 'scan'))
                    used = isinstance(use, dict)
                    self.assertEqual((use == 'state_changed', cancel == 'state_changed'), (not used, used))
                    if first == proxy:
                        self.assertEqual(use, prior)
                    if delta >= 0 or first in (revoke, self.abandon):
                        self.assertFalse(used)
                    key = revoke[2]['delegation_id']
                    grant = self.grants(self.b)[key]
                    self.assertEqual(grant['state'], 'used' if used else 'revoked')
                    self.assertEqual(grant['closing_event_id'], (use if used else cancel)['event_id'])
                    self.assertFalse(grant['can_revoke'])
                    self.assert_ledger(4000)
                    restored = self.path.parent / ('after-' + self.path.name)
                    backup(self.path, restored)
                    self.path = restored
                    self.assertEqual(self.race(proxy, revoke, self.abandon, (None, 'scan')), [use, cancel, leave, 0])
                    if used and mode == 'submit':
                        self.assertEqual((leave, scan), ('state_changed', 0))
                        self.assertEqual(self.show()['submission']['body'], 'private delivery')
                        self.reject('not_found', self.c, 'show', self.task)
                        self.assert_assets(self.b, 900, frozen=100, escrow=100)
                        self.call(self.a, 'accept', self.ref)
                        self.assert_assets(self.b, 1500)
                    else:
                        loss = self.check_reopen(boundary, delta, leave, scan, used)
                        self.assert_assets(self.b, 1000 - loss, frozen=loss)
                        self.assert_assets(self.a, 500, frozen=500, escrow=500 + loss)
                        self.check_retake(grants, self.b if boundary == 30 else self.d)
                    self.assert_assets(self.c, 1000)
                    self.assert_ledger(4000)

    def check_reopen(self, boundary, delta, leave, scan, extended):
        if boundary == 60 and delta >= 0:
            self.assertEqual(leave, 'expired')
            self.assertIn(scan, (0, 1))
            return 100
        self.assertEqual(scan, 0)
        loss = 100 if boundary == 60 else (51 if delta > 0 else 50)
        # A just-purchased future segment is refunded in full on abandonment.
        self.assertEqual((leave['refund_g'], leave['forfeit_g']), ((200 if extended else 100) - loss, loss))
        return loss

    def check_retake(self, grants, worker):
        self.now = at(61)
        taken = self.call(worker, 'take', self.take | dict(version=2), 'again')
        self.assertNotEqual(taken['attempt_id'], self.ref['attempt_id'])
        for mode in ('submit', 'extend'):
            proxy, revoke = grants[mode, 60]
            self.reject('state_changed', *proxy, 'late')
            key = revoke[2]['delegation_id']
            if self.grants(self.b)[key]['can_revoke']:
                self.assertEqual(self.grants(self.c)[key]['state'], 'stale')
                self.call(*revoke, 'old-' + mode)
        self.assertEqual((self.show()['state'], self.show()['total_deposit_g']), ('working', 100))
        self.reject('not_found', self.c, 'show', self.task)
