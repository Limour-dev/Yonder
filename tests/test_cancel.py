"""Publisher cancellation is limited to a pool that has never backed an attempt."""

from tests.contracts import ContractCase, DUE, DURATION, NOTE, POST, at


class Cancellation(ContractCase):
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

    def test_no_cancel_during_work_or_after_timeout(self):
        self.start_contract(DURATION)
        self.reject('state_changed', self.a, 'cancel', self.task | {'version': 1})
        self.now = DUE
        self.call(None, 'scan')
        self.reject('state_changed', self.a, 'cancel', self.task | {'version': 2})
        self.assertFalse(self.show()['can_cancel'])
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 600)
        self.assert_ledger(2000)

    def test_full_deposit_return_does_not_restore_cancellation_right(self):
        self.start_contract(DURATION)
        self.call(self.b, 'abandon', self.ref | {'body': NOTE})
        self.assertEqual(self.show()['reward_g'], 500)
        self.assertFalse(self.show()['can_cancel'])
        self.reject('state_changed', self.a, 'cancel', self.task | {'version': 2})
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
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
