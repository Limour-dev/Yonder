"""Ledger defects on disposable copies that still pass SQLite's structural checks."""

import json
from unittest.mock import patch

from tests.contracts import ContractCase, DURATION, POST, at
from yonder import audit, income, store
from yonder.common import invite_file


class LedgerAudit(ContractCase):
    policy = dict(asset_limit_g=500, gift_threshold_g=600)

    def damaged(self, problem, sql, params=(), *, rows=1):
        target = self.path.parent / ('copy-' + store.uid())
        store.backup(self.path, target)
        with store.connect(target) as db:
            db.execute('BEGIN')
            guards = db.execute("""SELECT name,sql FROM sqlite_master WHERE type='trigger'
                                   AND tbl_name IN ('accounts','events','transfers','contracts',
                                                    'submissions','budgets','bounty_entries')""").fetchall()
            for name, _ in guards:
                db.execute('DROP TRIGGER ' + name)
            self.assertEqual(db.execute(sql, params).rowcount, rows)
            for _, guard in guards:
                db.execute(guard)
            db.commit()
        with store.connect(target, readonly=True) as db:
            db.execute('BEGIN')
            store.check_database(db)
            with self.assertRaisesRegex(audit.AuditError, problem) as failure:
                audit.verify(db)
            self.assertNotIn('private-marker', str(failure.exception))
            self.assertEqual(db.total_changes, 0)

    def test_same_read_snapshot_during_commit(self):
        with store.connect(self.path, readonly=True) as db:
            with self.assertRaisesRegex(audit.AuditError, 'snapshot'):
                audit.verify(db)
            db.execute('BEGIN')
            self.assertEqual(db.execute('SELECT count(*) FROM members').fetchone()[0], 2)
            self.call(self.c, 'join', self.invitation())
            self.assertEqual(audit.verify(db), 2000)
            self.assertEqual(db.total_changes, 0)
        self.assert_ledger(3000)

    def test_overdraft_even_when_later_receipts_cover_it(self):
        a, b = [self.read(key, 'me')['member_id'] for key in (self.a, self.b)]
        first = self.call(self.a, 'gift', dict(member_id=b, amount_g=1))
        self.call(self.b, 'gift', dict(member_id=a, amount_g=2))
        # Final balances would be +1 and +1999; the first debit still fails.
        self.damaged('overdraft at transfer 3', 'UPDATE transfers SET amount_g=1001 WHERE event_id=?',
                     (first['event_id'],))
        self.assert_ledger(2000)

    def test_balanced_wrong_owner_recipient_event_and_reference(self):
        self.start_contract(DURATION)
        self.call(self.b, 'submit', self.ref | dict(body='private-marker'))
        self.call(self.a, 'accept', self.ref)
        a = self.read(self.a, 'me')['member_id']
        self.damaged('account kind or owner', "UPDATE accounts SET owner=? WHERE kind='deposit'", (a,))
        for change, params in [('destination=?', ('wallet:' + a,)), ('reference=?', ('private-marker',)),
                               ('event_id=?', (self.claim['event_id'],))]:
            with self.subTest(change=change):
                self.damaged('receipt mismatch', f"UPDATE transfers SET {change} WHERE kind='pay'", params)
        self.damaged('missing transfer', "DELETE FROM transfers WHERE kind='return'")
        self.damaged('invalid financial record', "UPDATE events SET result='private-marker' WHERE action='take'")
        self.damaged('terminal task', "UPDATE tasks SET state='submitted',completed_at=NULL")
        self.assert_ledger(2000)

    def test_reservations_reopen_and_active_deposit_are_distinct(self):
        task = dict(task_id=self.call(self.a, 'post', POST | DURATION)['task_id'])
        self.call(self.b, 'sponsor', task | dict(version=1, amount_g=75))
        self.assert_ledger(2000)
        self.call(self.b, 'take', task | DURATION | dict(version=2))
        self.assert_ledger(2000)
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_ledger(2000)  # 675 held, only 500 still belongs to the publisher
        self.damaged('escrow balance', 'UPDATE contracts SET reward_g=500 WHERE version=3')
        self.damaged('open task', "UPDATE tasks SET state='cancelled',cancelled_at=?", (self.now,))
        self.call(self.b, 'take', task | DURATION | dict(version=3), 'again')
        self.assert_ledger(2000)

    def test_reopened_funding_must_match_even_skipped_versions(self):
        self.start_contract(DURATION)
        self.now = at(60)
        self.call(None, 'scan')
        self.call(self.b, 'sponsor', self.task | dict(version=2, amount_g=50))
        self.call(self.a, 'sponsor', self.task | dict(version=3, amount_g=25))
        self.assert_ledger(2000)
        # The final pool still holds 675. No one took the intervening versions.
        self.damaged('escrow balance', 'UPDATE contracts SET reward_g=650 WHERE version=2')
        self.damaged('sponsorship terms', '''UPDATE contracts SET terms=(SELECT terms FROM contracts
                     WHERE version=4) WHERE version=3''')
        with store.connect(self.path, readonly=True) as db:
            raw, = db.execute("SELECT result FROM events WHERE action='timeout'").fetchone()
        altered = json.loads(raw) | dict(version=4)
        self.damaged('contract version', "UPDATE events SET result=? WHERE action='timeout'", (json.dumps(altered),))

    def test_zero_forfeit_does_not_allow_rolling_back_the_version(self):
        self.start_contract(DURATION)
        self.call(self.b, 'abandon', self.ref | dict(body='private-marker'))
        self.assert_ledger(2000)
        self.damaged('current contract version', 'UPDATE tasks SET version=1')

    def test_reopened_child_cannot_move_to_another_attempt(self):
        self.start_contract(DURATION | dict(allow_subcontract=True))
        post = self.call(self.b, 'post', POST | DURATION | dict(parent_attempt_id=self.ref['attempt_id']))
        child = post['task_id']
        self.call(self.a, 'take', DURATION | dict(task_id=child, version=1))
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 2)
        retake = self.call(self.b, 'take', self.take | dict(version=2), 'again')
        # A real attempt by the same contractor, but not the one that funded this child.
        for version in (1, 2):
            with self.subTest(version=version):
                self.damaged('contract origin', 'UPDATE contracts SET parent_attempt_id=? WHERE task_id=? AND version=?',
                             (retake['attempt_id'], child, version))
        self.assert_ledger(2000)

    def test_proxy_receipts_must_use_the_matching_grant(self):
        agent = self.call(self.c, 'join', self.invitation())['member_id']
        self.start_contract(DURATION)
        grant = self.ref | dict(agent_id=agent, duration_seconds=30)
        for permission, amount in [('extend', dict(add_deposit_g=100)), ('submit', {})]:
            with self.subTest(permission=permission):
                delegated = self.call(self.b, 'delegate', grant | amount | dict(permission=permission), permission)
                action = 'proxy-' + permission
                args = dict(delegation_id=delegated['delegation_id']) | (amount or dict(body='private-marker'))
                self.call(self.c, action, args)
                self.damaged('task delegation', 'UPDATE events SET result=replace(result,?,?) WHERE action=?',
                             (delegated['delegation_id'], '0' * 32, action))
        self.assert_ledger(3000)

    def closed_budget_task(self):
        self.path = self.path.parent / 'funded'
        store.initialize(self.path, 1000, clock=lambda: self.now, public_fund_g=500)
        self.assert_ledger(500)
        self.call(self.a, 'join', dict(invite=invite_file(self.path / 'root.invite')))
        reviewer = self.call(self.b, 'join', self.invitation())['member_id']
        budget = self.call(self.a, 'open-budget', dict(title='test', reviewer_id=reviewer, amount_g=500))['budget_id']
        task = self.call(self.b, 'post', POST | dict(budget_id=budget))['task_id']
        close = self.call(self.a, 'close-budget', dict(budget_id=budget))
        self.assertEqual(close['released_g'], 0)
        self.assert_ledger(2500)
        return budget, task

    def test_budget_actions_require_the_bootstrap_member_even_without_a_release(self):
        self.closed_budget_task()
        # A valid credential belonging to the reviewer does not authorize either action.
        for action in ('open-budget', 'close-budget'):
            with self.subTest(action=action):
                self.damaged('budget authorizer', '''UPDATE events SET (actor,credential_id)=(
                    SELECT actor,credential_id FROM events WHERE action='post') WHERE action=?''', (action,))
        self.damaged('budget mandate', "UPDATE budgets SET title='private-marker'")

    def test_restored_submission_must_not_resume_execution_or_change_claim_time(self):
        _, task = self.closed_budget_task()
        self.call(self.c, 'join', self.invitation())
        take = self.call(self.c, 'take', dict(task_id=task, version=1))
        ref = dict(attempt_id=take['attempt_id'])
        with self.subTest(change='premature stop'):
            self.damaged('active task', "UPDATE tasks SET state='submitted'")
        self.call(self.c, 'submit', ref | dict(body='private-marker'))
        with self.subTest(change='resume execution'):
            self.damaged('active task', "UPDATE tasks SET state='working'")
        with self.subTest(change='missing delivery'):
            self.damaged('submission', 'DELETE FROM submissions')
        with self.subTest(change='early claim'):
            self.damaged('submission', 'UPDATE submissions SET claimable_at=?', (at(1),))
        with self.subTest(change='missing receipt'):
            self.damaged('submission', "DELETE FROM events WHERE action='submit'")
        self.call(self.b, 'accept', ref)
        self.damaged('submission', 'DELETE FROM submissions')
        self.assert_ledger(3500)

    def test_zero_release_still_changes_refund_destination(self):
        # All receipts share a timestamp; closing the empty budget has no transfer.
        budget, task = self.closed_budget_task()
        self.call(self.b, 'cancel', dict(task_id=task, version=1))
        self.assert_ledger(2500)
        self.damaged('receipt mismatch', "UPDATE transfers SET destination=? WHERE kind='return'",
                     ('budget:' + budget,))

    def test_bounty_queue_must_match_entries_and_publisher_decisions(self):
        self.call(self.c, 'join', self.invitation())
        post = self.call(self.a, 'post-bounty', dict(title='test', criteria='text', reward_g=200))
        ref = dict(bounty_id=post['bounty_id'])
        first, second = [self.call(k, 'enter-bounty', ref | dict(body='private-marker')) for k in (self.b, self.c)]
        for change in ('seq=3', "author=(SELECT publisher FROM bounties)"):
            with self.subTest(change=change):
                self.damaged('bounty entry', f'UPDATE bounty_entries SET {change} WHERE seq=1')
        with self.subTest(change='missing pending entry'):
            self.damaged('bounty entry', 'DELETE FROM bounty_entries WHERE seq=2')
        with self.subTest(change='unreceipted entry'):
            self.damaged('bounty entry', "UPDATE events SET action='chat' WHERE id=?", (second['entry_id'],))
        reject = ref | dict(entry_id=first['entry_id'], body='private-marker')
        self.call(self.a, 'reject-entry', reject)
        with self.subTest(change='review by entrant'):
            self.damaged('bounty publisher', '''UPDATE events SET (actor,credential_id)=(
                SELECT actor,credential_id FROM events WHERE id=?) WHERE action=?''',
                         (first['entry_id'], 'reject-entry'))
        with self.subTest(change='reject a different entry'):
            self.damaged('bounty rejection', "UPDATE events SET object_id=? WHERE action='reject-entry'",
                         (second['entry_id'],))
        with self.subTest(change='empty reason'):
            self.damaged('bounty rejection', "UPDATE events SET result=replace(result,'private-marker','') "
                         "WHERE action='reject-entry'")
        self.call(self.a, 'award-bounty', ref | dict(entry_id=second['entry_id']))
        # The payment still agrees with the award receipt, but not with the queue.
        self.damaged('bounty head', "DELETE FROM events WHERE action='reject-entry'")
        self.assert_ledger(3000)

    def test_bounty_refund_requires_an_empty_queue_at_closure(self):
        post = self.call(self.a, 'post-bounty', dict(title='test', criteria='text', reward_g=200))
        ref = dict(bounty_id=post['bounty_id'])
        entry = self.call(self.b, 'enter-bounty', ref | dict(body='private-marker'))
        self.call(self.a, 'reject-entry', ref | dict(entry_id=entry['entry_id'], body='private-marker'))
        self.call(self.a, 'cancel-bounty', ref)
        for change in ('DELETE FROM events', 'UPDATE events SET rowid=rowid+100'):
            with self.subTest(change=change):
                self.damaged('bounty refund', change + " WHERE action='reject-entry'")
        # Replay both the submission and its rejection after closure, in the same relative order.
        self.damaged('inactive bounty', "UPDATE events SET rowid=rowid+100 WHERE action IN "
                     "('enter-bounty','reject-entry')", rows=2)
        self.assert_ledger(2000)

    def test_projections_cannot_supply_their_own_expectations(self):
        self.start_contract(DURATION)
        real_balance, real_status = store.balance, income.status
        publisher = self.read(self.a, 'me')['member_id']

        def swapped(db, actor, now):
            status = real_status(db, actor, now)
            status['owned_g'] += 1 if actor == publisher else -1
            return status

        def off_by_one(db, key):
            return real_balance(db, key) + (key == 'name_fees')

        with patch.object(store, 'balance', off_by_one), self.assertRaisesRegex(audit.AuditError, 'account projection'):
            self.assert_ledger(2000)
        with patch.object(income, 'status', swapped), self.assertRaisesRegex(audit.AuditError, 'ownership projection'):
            self.assert_ledger(2000)
        self.assert_ledger(2000)
