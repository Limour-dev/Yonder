"""Withdrawal and automatic exit of open commissions, including reopens."""

from tests.contracts import ContractCase, DUE, DURATION, NOTE, POST, at
from yonder.server import inspect_guild
from yonder.store import backup

DAY = 86400


class Cancellation(ContractCase):
    policy = dict(asset_limit_g=1005, gift_threshold_g=1100)

    def test_initial_window_versions_and_batched_expiry_after_restore(self):
        target = self.read(self.b, 'me')['member_id']
        order = POST | dict(target_member_id=target, priority_seconds=15 * DAY, reward_g=10)
        tasks = [dict(task_id=self.call(self.a, 'post', order, str(i))['task_id']) for i in range(22)]
        self.now = at(14 * DAY, -1)
        self.call(self.b, 'decline-priority', tasks[0] | dict(version=1))
        self.assertEqual(self.read(self.a, 'show', **tasks[0])['terms']['open_until'], at(14 * DAY))
        self.now = at(14 * DAY)
        self.assertFalse(self.read(self.b, 'list', before=0)['items'])
        self.reject('expired', self.b, 'take', tasks[0] | dict(version=2))
        self.reject('expired', self.b, 'decline-priority', tasks[1] | dict(version=1), 'late')
        self.reject('expired', self.a, 'cancel', tasks[0] | dict(version=2))
        self.assertEqual(inspect_guild(self.path, clock=lambda: self.now)['waiting_timers'],
                         dict(active_count=22, due_count=22, earliest_open_until=at(14 * DAY),
                              escrow_g=220, due_refund_g=220))
        self.assertEqual(self.call(None, 'scan'), 20)
        restored = self.path.parent / 'batch'
        backup(self.path, restored)
        self.path = restored
        self.assertEqual(self.call(None, 'scan'), 2)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assert_assets(self.a, 1000, pending=5)
        self.assert_ledger(2000)

    def test_attempt_cap_and_extension_authority(self):
        for field in ('duration_seconds', 'extension_seconds'):
            self.reject('invalid_duration', self.a, 'post', POST | {field: 7 * DAY + 1})
        agent = self.call(self.c, 'join', self.invitation())['member_id']
        self.start_contract(dict(duration_seconds=6 * DAY, extension_seconds=DAY))
        extend = self.ref | dict(add_deposit_g=100)
        self.assertEqual(self.call(self.b, 'extend', extend)['deadline_at'], at(7 * DAY))
        self.assertNotIn('next_extension', self.read(self.b, 'show', **self.task))
        self.reject('state_changed', self.b, 'extend', self.ref | dict(add_deposit_g=200), 'more')
        self.reject('state_changed', self.b, 'delegate', self.ref | dict(permission='extend', agent_id=agent,
                    duration_seconds=30, add_deposit_g=200))
        self.now = at(14 * DAY)  # scanner missed the entire successor window
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.show()['state'], 'cancelled')
        self.assert_assets(self.b, 1000, pending=5)
        self.assert_ledger(3000)

    def test_last_possible_take_and_terminal_exit(self):
        options = dict(duration_seconds=5 * DAY, extension_seconds=DAY)
        task = dict(task_id=self.call(self.a, 'post', POST | options)['task_id'])
        self.now = at(13 * DAY)
        self.call(self.b, 'take', task | options | dict(version=1))
        self.now = at(18 * DAY)
        self.call(None, 'scan')
        self.now = at(19 * DAY)
        self.call(self.b, 'take', task | options | dict(version=2), 'second')
        self.now = at(24 * DAY)
        self.call(None, 'scan')
        self.assertEqual(self.read(self.b, 'show', **task)['terms']['open_until'], at(25 * DAY, 1))
        base = self.path
        for mode in ('miss', 'submit', 'abandon', 'timeout'):
            self.path = base.parent / mode
            backup(base, self.path)
            self.now = at(25 * DAY, int(mode == 'miss'))
            take = self.b, 'take', task | options | dict(version=3), 'third'
            if mode == 'miss':
                self.reject('expired', *take)
                self.assertEqual(self.call(None, 'scan'), 1)
            else:
                receipt = self.call(*take)
                self.assertEqual(receipt['deadline_at'], at(30 * DAY))
                ref = dict(attempt_id=receipt['attempt_id'])
                self.reject('state_changed', self.b, 'extend', ref | dict(add_deposit_g=100))
                self.now = at(30 * DAY, -1)
                if mode != 'timeout':
                    self.call(self.b, mode, ref | dict(body='private'))
                self.now = at(31 * DAY)
                self.assertEqual(self.call(None, 'scan'), int(mode == 'timeout'))
                if mode == 'submit':
                    self.call(self.a, 'accept', ref)
                self.assertEqual(self.call(*take), receipt)
            closed = self.read(self.a, 'show', **task)
            self.assertEqual(closed['state'], 'completed' if mode == 'submit' else 'cancelled')
            self.assertEqual(closed['version'], 3)
            self.assert_assets(self.b, 1500 if mode == 'submit' else 1000, pending=5,
                               giftable=405 if mode == 'submit' else 0)
            self.assert_ledger(2000)

    def test_cancel_before_first_take_is_final_and_returns_only_once(self):
        target = self.call(self.a, 'me')['member_id']
        post = self.call(self.b, 'post', POST | {'target_member_id': target, 'priority_seconds': 60})
        task = {'task_id': post['task_id']}
        request = task | {'version': 1}
        self.assertFalse(self.call(self.a, 'show', task)['can_cancel'])
        self.assertTrue(self.call(self.b, 'postings', {'before': 0})['items'][0]['can_cancel'])
        self.reject('forbidden', self.a, 'cancel', request)  # Neither founder nor target may intervene.
        self.reject('invalid_key', self.b, 'cancel', request, '')
        self.reject('invalid_fields', self.b, 'cancel', request | {'publisher_refund_g': 1})
        self.reject('state_changed', self.b, 'cancel', request | {'version': 2})
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 500)

        self.now = at(1)
        receipt = self.call(self.b, 'cancel', request)
        self.assertEqual(receipt['publisher_refund_g'], 500)
        self.now = at(2)
        self.assertEqual(receipt, self.call(self.b, 'cancel', request))
        self.reject('idempotency_conflict', self.b, 'cancel', request | {'version': 2})
        self.reject('state_changed', self.b, 'cancel', request, 'again')
        for op in ('take', 'decline-priority'):
            self.reject('state_changed', self.a, op, request)
        row = self.call(self.a, 'show', task)
        self.assertEqual((row['state'], row['cancelled_at']), ('cancelled', receipt['at']))
        self.assertIsNone(row['completed_at'])
        self.assertIsNone(row['attempt_id'])
        self.assertFalse(row['eligible_to_take'] or row['can_decline_priority'])
        self.assertNotIn('member_filter', row['terms'])
        self.assertFalse(self.call(self.b, 'show', task)['can_cancel'])
        history = self.call(self.b, 'history', {'before': 0})['items']
        self.assertEqual([t['kind'] for t in history], ['return', 'fund', 'grant'])
        refund, fund = history[:2]
        self.assertEqual(refund['event_id'], receipt['event_id'])
        self.assertEqual((refund['source'], refund['destination'], refund['amount_g']),
                         (fund['destination'], fund['source'], fund['amount_g']))
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(2000)

    def test_funding_and_cancellation_refer_to_distinct_versions_after_priority_decline(self):
        target = self.call(self.b, 'me')['member_id']
        post = self.call(self.a, 'post', POST | dict(target_member_id=target, priority_seconds=60))
        task = dict(task_id=post['task_id'])
        self.call(self.b, 'decline-priority', task | dict(version=1))
        cancel = self.call(self.a, 'cancel', task | dict(version=2))
        for receipt, action in ((post, 'post'), (cancel, 'cancel')):
            query = dict(before=0, event_id=receipt['event_id'])
            page = self.call(self.a, 'history', query)
            expected = dict(action=action, title=POST['title'], version=receipt['version'],
                            current_version=2, attempt_id=None, parent_attempt_id=None)
            self.assertEqual(page['event_task'], task | expected)
            self.assertNotIn('event_task', self.call(self.b, 'history', query))
        ledger = self.call(self.a, 'history', task | dict(before=0))
        self.assertEqual([(r['event_task']['version'], r['event_task']['attempt_id'], r['kind'])
                          for r in ledger['items']], [(2, None, 'return'), (1, None, 'fund')])

    def test_cancel_and_take_have_one_winner(self):
        post = self.call(self.a, 'post', POST)
        request = {'task_id': post['task_id'], 'version': 1}
        cancel, take = self.race((self.a, 'cancel', request), (self.b, 'take', request))
        self.assertEqual([cancel, take].count('state_changed'), 1)
        state = self.call(self.a, 'show', {'task_id': post['task_id']})['state']
        if cancel == 'state_changed':
            self.assertEqual(state, 'working')
            expected = (500, 100)
        else:
            self.assertEqual(state, 'cancelled')
            expected = (0, 0)
        self.assertEqual(tuple(self.call(actor, 'wallet')['escrow_g'] for actor in (self.a, self.b)), expected)
        self.assert_ledger(2000)

    def test_cancel_only_after_timeout_refunds_worker_once(self):
        self.start_contract(DURATION)
        self.reject('state_changed', self.a, 'cancel', self.task | {'version': 1})
        self.now = DUE
        self.call(None, 'scan')
        self.assertTrue(self.show()['can_cancel'])
        self.assert_assets(self.b, 1000, remainder=600_000_000)
        self.assertEqual(self.read(self.b, 'credit')['credit']['samples'], 0)
        self.assertEqual(self.show()['terms']['non_delivery'], 'refund_without_fault_v1')
        request = self.a, 'cancel', self.task | {'version': 2}
        receipt = self.call(*request)
        self.assertEqual(self.call(*request), receipt)
        self.assertEqual(receipt['publisher_refund_g'], 500)
        self.assertEqual(self.show()['closing']['prior_forfeit_g'], 0)
        for actor in (self.a, self.b):
            self.assert_assets(actor, 1000, remainder=600_000_000)
        self.assert_ledger(2000)

    def test_full_deposit_return_allows_reopened_cancellation(self):
        self.start_contract(DURATION)
        self.call(self.b, 'abandon', self.ref | {'body': NOTE})
        self.assertEqual(self.show()['reward_g'], 500)
        self.assertTrue(self.show()['can_cancel'])
        self.call(self.a, 'cancel', self.task | {'version': 2})
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 0)
        self.assert_ledger(2000)

    def test_untaken_child_can_be_cancelled_independently(self):
        self.start_contract(DURATION | {'allow_subcontract': True})
        child = self.call(self.b, 'post', POST | {'parent_attempt_id': self.ref['attempt_id']})
        request = {'task_id': child['task_id'], 'version': 1}
        self.reject('forbidden', self.a, 'cancel', request)
        self.call(self.b, 'cancel', request)
        self.assertEqual(self.show()['state'], 'working')
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        self.assert_ledger(2000)
