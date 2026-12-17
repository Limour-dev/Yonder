"""Online backup across expiry, access changes, closures and auctions, including failed publication."""

from contextlib import contextmanager, redirect_stderr
from functools import partial
from io import StringIO
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import backup
from tests.contracts import ContractCase, OPTIONS, at
from tests.guild import GuildTest, POST, key_hash
from yonder import audit, server, service, store, transitions
from yonder.common import digest, invite_code


class OnlineBackup(unittest.TestCase):
    def check_snapshot(self, committed):
        ready, copied = Event(), Event()
        original_copy, expire = store.backup, transitions.expire_due
        scans = 0

        def copy(directory, target):
            self.assertTrue(ready.wait(10), 'second scan did not reach commit')
            try:
                original_copy(directory, target)
            finally:
                copied.set()

        @contextmanager
        def pause(connection):
            with connection as db:
                def commit():
                    self.assertTrue(db.in_transaction)
                    self.assertEqual(db.execute("SELECT count(*) FROM events WHERE action='timeout'").fetchone()[0], 40)
                    if committed:
                        db.commit()
                    ready.set()
                    self.assertTrue(copied.wait(10), 'backup did not complete')
                    if not committed:
                        db.commit()

                yield SimpleNamespace(execute=db.execute, commit=commit)

        def scan(directory, *, clock, connection=None):
            nonlocal scans
            scans += 1
            return expire(directory, clock=clock, connection=pause(connection) if scans == 2 else connection)

        with (tempfile.TemporaryDirectory() as tmp, patch.object(store, 'backup', copy),
              patch.object(transitions, 'expire_due', scan)):
            report = backup.drill(Path(tmp), posts=4, history=1)
        self.assertEqual(report['live_posts'], 6)
        self.assertEqual(report['write_connection']['requests'], 15)
        self.assertTrue(report['backup']['scan_acquired_during_backup'])
        self.assertGreaterEqual(report['backup']['write_wait_ms']['count'], 2)
        self.assertEqual(report['recovery'], dict(saved_posts=3, omitted_posts=3,
                                                  due_count=5 if committed else 25,
                                                  restored_batches=[5, 0, 0] if committed else [20, 5, 0]))

    def test_copy_with_uncommitted_expiries(self):
        self.check_snapshot(False)

    def test_copy_with_committed_expiries(self):
        self.check_snapshot(True)


class BackupWindow(GuildTest):
    def backup_during(self, target, *operation):
        # The live receipt arrives before backup returns but after SQLite has copied the pages.
        check = store.check_database

        def validate(snapshot):
            nonlocal receipt
            receipt = self.call(*operation)
            check(snapshot)

        receipt = None
        with patch.object(store, 'check_database', validate):
            store.backup(self.path, target)
        return receipt

    def items(self, actor, action, **filters):
        page = self.read(actor, action, before=0, **filters)
        self.assertIsNone(page['next_before'])
        return page['items']


class AccessRecovery(BackupWindow):
    def test_rotation_and_revocation_across_publication_windows(self):
        before, middle, after = (self.path.parent / name for name in ('before', 'middle', 'after'))
        me = self.call(self.a, 'me')
        old = me['credential_id']
        used = self.call(self.a, 'invites', {'before': 0})['items'][0]['invite_id']
        code = invite_code()
        invite = self.call(self.a, 'invite', {'invite_hash': digest(code)})['invite_id']
        rotation = self.backup_during(before, self.a, 'rotate',
                                      dict(credential_id=old, new_key_hash=self.c), old)
        new = rotation['credential_id']
        self.backup_during(middle, self.c, 'revoke-invite', {'invite_id': invite})
        store.backup(self.path, after)

        for path, active, rejected, credentials, state in (
            (before, self.a, self.c, {old: 'active', new: 'missing'}, 'unused'),
            (middle, self.c, self.a, {old: 'revoked', new: 'active'}, 'unused'),
            (after, self.c, self.a, {old: 'revoked', new: 'active'}, 'revoked'),
        ):
            with self.subTest(snapshot=path.name), patch.object(self, 'path', path):
                report = json.loads(subprocess.check_output([
                    sys.executable, '-m', 'yonder.server', 'inspect', path,
                    '--credential-id', old, '--credential-id', new, '--invite-id', used, '--invite-id', invite,
                ], timeout=10))
                self.assertEqual(report['credential_states'], credentials)
                self.assertEqual(report['invite_states'], {used: 'used', invite: state})
                for private in (self.a, self.c, code, digest(code)):
                    self.assertNotIn(private, str(report))
                self.assertEqual(self.call(active, 'me'), me | {'credential_id': old if active == self.a else new})
                self.reject('unauthorized', rejected, 'me')
                items = self.call(active, 'invites', {'before': 0})['items']
                self.assertEqual({i['invite_id']: i['state'] for i in items}, report['invite_states'])
                self.assert_ledger(2000)

                # Only exercise registration on a disposable fork, never as part of inspection.
                fork = path.with_name(path.name + '-fork')
                store.backup(path, fork)
                with patch.object(self, 'path', fork):
                    if state == 'unused':
                        self.call(key_hash(), 'join', {'invite': code})
                    self.reject('invalid_invite', key_hash(), 'join', {'invite': code})
                    self.assert_ledger(3000 if state == 'unused' else 2000)

    def test_inspect_issuance_and_receipt_share_read_snapshot(self):
        invite = self.invitation()
        event = 'b' * 32

        def join():
            with patch.object(service, 'uid', return_value=event):
                self.call(self.c, 'join', invite)
            return self.now

        before = server.inspect_guild(self.path, clock=join, event_ids=[event])
        after = server.inspect_guild(self.path, event_ids=[event])
        self.assertEqual((before['issued_g'], before['event_states']), (2000, {event: 'missing'}))
        self.assertEqual((after['issued_g'], after['event_states']), (3000, {event: 'present'}))

    def test_inspect_uses_one_read_snapshot_and_only_requested_ids(self):
        old = self.call(self.a, 'me')['credential_id']
        invite = self.call(self.a, 'invite', {'invite_hash': digest(invite_code())})['invite_id']
        revocation = 'a' * 32

        def change_access():
            with patch.object(service, 'uid', return_value=revocation):
                self.call(self.a, 'revoke-invite', {'invite_id': invite})
            self.call(self.a, 'rotate', dict(credential_id=old, new_key_hash=self.c))
            return self.now

        ids = dict(credential_ids=[old], invite_ids=[invite, old], event_ids=[revocation])
        first = server.inspect_guild(self.path, clock=change_access, **ids)
        self.assertEqual(first['credential_states'], {old: 'active'})
        self.assertEqual(first['invite_states'], {invite: 'unused', old: 'missing'})
        self.assertEqual(first['event_states'], {revocation: 'missing'})
        second = server.inspect_guild(self.path, **ids)
        self.assertEqual(second['credential_states'], {old: 'revoked'})
        self.assertEqual(second['invite_states'], {invite: 'revoked', old: 'missing'})
        self.assertEqual(second['event_states'], {revocation: 'present'})
        plain = server.inspect_guild(self.path)
        self.assertNotIn('credential_states', plain)
        self.assertNotIn('invite_states', plain)
        self.assertNotIn('event_states', plain)
        self.assertNotIn('bid_states', plain)
        self.assertNotIn('attempt_states', plain)
        self.assertNotIn('task_states', plain)

    def test_inspect_rejects_secrets_without_echoing_them(self):
        for option, value in (('--credential-id', self.a), ('--invite-id', invite_code()),
                              ('--event-id', self.b), ('--bid-id', self.a), ('--attempt-id', self.b),
                              ('--task-id', self.a)):
            args = ['yonder.server', 'inspect', str(self.path), option, value]
            with (patch.object(sys, 'argv', args), redirect_stderr(StringIO()) as errors,
                  self.assertRaises(SystemExit) as failure):
                server.main()
            self.assertEqual(failure.exception.code, 1)
            self.assertNotIn(value, errors.getvalue())


class PriorityRecovery(BackupWindow):
    def test_decline_then_cancel(self):
        self.check_decline('cancel')

    def test_decline_then_another_member_takes(self):
        self.check_decline('take')

    def check_decline(self, action):
        before, middle, after = (self.path.parent / name for name in ('before', 'middle', 'after'))
        target = self.read(self.b, 'me')['member_id']
        excluded = self.call(self.c, 'join', self.invitation())['member_id']
        d = key_hash()
        self.call(d, 'join', self.invitation())
        post = self.call(self.a, 'post', POST | dict(target_member_id=target, priority_seconds=60,
                                                    excluded_member_ids=[excluded]))
        task = post['task_id']
        first, second = (dict(task_id=task, version=v) for v in (1, 2))
        self.now = at(10)
        decline = self.b, 'decline-priority', first
        declined = self.backup_during(before, *decline)
        self.now = at(20)
        cancel = action == 'cancel'
        final = (self.a if cancel else d, action, second)
        receipt = self.backup_during(middle, *final)
        store.backup(self.path, after)
        event = receipt['event_id']
        attempt = receipt.get('attempt_id')
        events = [post['event_id'], declined['event_id'], event]

        for path, version, state, saved in ((before, 1, 'open', 1), (middle, 2, 'open', 2),
                                            (after, 2, 'cancelled' if cancel else 'working', 3)):
            with self.subTest(snapshot=path.name), patch.object(self, 'path', path):
                done = path == after
                refund = 500 if done and cancel else 0
                locked = 100 if done and not cancel else 0
                self.now = at(60)  # Natural expiry must not mask an earlier decline.
                report = server.inspect_guild(path, clock=lambda: self.now, task_ids=[task], event_ids=events)
                self.assertEqual(report['event_states'], {e: 'present' if e in events[:saved] else 'missing'
                                                          for e in events})
                self.assertEqual(report['task_states'], {task: dict(
                    state=state, version=version, can_cancel=not done, attempt_id=attempt if done else None,
                    reward_g=500, publisher_refund_g=refund, priority_until=at(60),
                    priority_state='expired' if path == before else 'declined',
                    priority_declined_at=None if path == before else at(10))})
                for private in (target, excluded, 'member_filter', POST['title'], POST['criteria']):
                    self.assertNotIn(private, str(report))
                if locked:
                    self.reject('not_found', self.c, 'show', {'task_id': task})
                else:
                    self.assertFalse(self.read(self.c, 'show', task_id=task)['eligible_to_take'])
                self.assertEqual(self.read(d, 'show', task_id=task)['eligible_to_take'], not done)
                self.assertEqual(self.items(self.b, 'attempts'), [])
                self.assertEqual([r['attempt_id'] for r in self.items(d, 'attempts')], [attempt] if locked else [])
                self.assertEqual([(r['closing_event_id'], r['publisher_refund_g'])
                                  for r in self.items(self.a, 'outcomes')], [(event, 500)] if refund else [])
                for actor, escrow, transfers in (
                    (self.a, 500 - refund, [('return', 'reward:' + task, 500)] if refund else []),
                    (self.b, 0, []), (self.c, 0, []), (d, locked, [('lock', attempt, 100)] if locked else []),
                ):
                    wallet = self.read(actor, 'wallet')
                    self.assertEqual((wallet['available_g'], wallet['escrow_g']), (1000 - escrow, escrow))
                    self.assertEqual(self.items(actor, 'history', event_id=declined['event_id']), [])
                    rows = self.items(actor, 'history', event_id=event)
                    self.assertEqual([(r['kind'], r['reference'], r['amount_g']) for r in rows], transfers)

                # Only probe stale requests on disposable copies. An omitted decline leaves v1 live.
                fork = path.with_name(path.name + '-fork')
                store.backup(path, fork)
                with patch.object(self, 'path', fork):
                    if path == before:
                        self.call(self.b, 'take', first)
                        self.assertEqual(self.read(self.b, 'wallet')['escrow_g'], 100)
                    else:
                        self.assertEqual(self.call(*decline), declined)
                        self.reject('state_changed', self.b, 'take', first)
                        self.reject('state_changed', self.a, 'cancel', first, 'stale')
                        self.assertEqual(self.read(self.b, 'wallet')['escrow_g'], 0)
                        if done:
                            self.assertEqual(self.call(*final), receipt)
                    self.assert_ledger(4000)

    def test_natural_expiry_does_not_change_version_or_end_permanent_targeting(self):
        target = self.read(self.b, 'me')['member_id']
        self.call(self.c, 'join', self.invitation())
        data = POST | dict(target_member_id=target)
        permanent = self.call(self.a, 'post', data)['task_id']
        limited = self.call(self.a, 'post', data | dict(priority_seconds=60), 'limited')['task_id']
        for self.now, expected in ((at(60, -1), 'active'), (at(60), 'expired')):
            report = server.inspect_guild(self.path, clock=lambda: self.now, task_ids=[limited, permanent])
            states = report['task_states']
            self.assertEqual(states[permanent]['priority_state'], 'none')
            self.assertEqual((states[limited]['priority_state'], states[limited]['version']), (expected, 1))
            self.assertFalse(self.read(self.c, 'show', task_id=permanent)['eligible_to_take'])
            self.assertEqual(self.read(self.c, 'show', task_id=limited)['eligible_to_take'], expected == 'expired')

    def test_window_and_execution_deadlines_are_independent(self):
        target = self.read(self.b, 'me')['member_id']
        post = self.call(self.a, 'post', POST | dict(target_member_id=target, priority_seconds=120,
                                                    duration_seconds=60))
        task = post['task_id']
        take = self.call(self.b, 'take', dict(task_id=task, version=1, duration_seconds=60))
        self.now = at(60)
        report = server.inspect_guild(self.path, clock=lambda: self.now, task_ids=[task])
        row = report['task_states'][task]
        self.assertEqual((row['state'], row['priority_state'], row['attempt_id']),
                         ('pending_timeout', 'active', take['attempt_id']))
        self.assertEqual(self.call(None, 'scan'), 1)
        self.call(self.b, 'decline-priority', dict(task_id=task, version=2))
        live = server.inspect_guild(self.path, clock=lambda: self.now, task_ids=[task])
        self.assertTrue(live['task_states'][task]['can_cancel'])
        report = json.loads(subprocess.check_output([
            sys.executable, '-m', 'yonder.server', 'inspect', self.path,
            '--task-id', task, '--task-id', take['attempt_id'], '--attempt-id', take['attempt_id'],
        ], timeout=10))
        self.assertEqual(report['attempt_states'][take['attempt_id']]['reopened_version'], 2)
        self.assertEqual(report['task_states'], {
            take['attempt_id']: {'state': 'missing'},
            task: dict(state='open', version=3, can_cancel=at(60) <= report['as_of'] < at(60 + 7 * 86400), reward_g=600, publisher_refund_g=0,
                       attempt_id=None, priority_state='declined', priority_until=at(120), priority_declined_at=at(60)),
        })


class OutcomeRecovery(BackupWindow):
    def test_accept_and_cancel_across_publication_windows(self):
        before, middle, after = (self.path.parent / name for name in ('before', 'middle', 'after'))
        first = self.call(self.a, 'post', POST, 'first')
        second = self.call(self.a, 'post', POST | {'reward_g': 200}, 'second')
        task, other = first['task_id'], second['task_id']
        attempt = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        submitted = self.call(self.b, 'submit', dict(attempt_id=attempt, body='private delivery'))
        accepted = self.backup_during(before, self.a, 'accept', dict(attempt_id=attempt))
        cancelled = self.backup_during(middle, self.a, 'cancel', dict(task_id=other, version=1))
        store.backup(self.path, after)
        payment, refund = accepted['event_id'], cancelled['event_id']

        # Each successive snapshot includes one more closure, in commit order.
        closures = [(task, payment, 'accepted', 500, 0), (other, refund, 'cancelled', 0, 200)]
        pay = (payment, 'pay', task, 500)
        reward_return = (refund, 'return', 'reward:' + other, 200)
        deposit_return = (payment, 'return', attempt, 100)
        for path, closed, publisher_wallet, worker_wallet in (
            (before, 0, (300, 700), (900, 100)),
            (middle, 1, (300, 200), (1500, 0)),
            (after, 2, (500, 0), (1500, 0)),
        ):
            paid, returned = closed >= 1, closed == 2
            with self.subTest(snapshot=path.name), patch.object(self, 'path', path):
                report = json.loads(subprocess.check_output([
                    sys.executable, '-m', 'yonder.server', 'inspect', path,
                    '--event-id', submitted['event_id'], '--event-id', payment, '--event-id', refund,
                ], timeout=10))
                self.assertEqual(report['event_states'], {
                    submitted['event_id']: 'present', payment: 'present' if paid else 'missing',
                    refund: 'present' if returned else 'missing',
                })
                self.assertNotIn('private delivery', str(report))
                self.assertNotIn(attempt, str(report))
                with store.connect(path, readonly=True) as db:
                    rows = db.execute("SELECT result FROM events WHERE action IN ('accept','cancel')")
                    self.assertCountEqual([json.loads(row[0]) for row in rows], [accepted, cancelled][:closed])

                reviews = self.items(self.a, 'reviews')
                self.assertEqual([(r['task_id'], r['attempt_id'], r['state']) for r in reviews],
                                 [] if paid else [(task, attempt, 'submitted')])
                postings = self.items(self.a, 'postings')
                self.assertEqual([(r['task_id'], r['state']) for r in postings], [] if returned else [(other, 'open')])
                outcomes = self.items(self.a, 'outcomes')
                self.assertEqual([(r['task_id'], r['closing_event_id'], r['state'], r['worker_reward_g'],
                                   r['publisher_refund_g']) for r in outcomes],
                                 list(reversed(closures[:closed])))
                work, = self.items(self.b, 'attempts')
                self.assertEqual((work['task_id'], work['attempt_id']), (task, attempt))
                self.assertEqual((work['state'], work['closing_event_id'], work['worker_reward_g'],
                                  work['deposit_returned_g']),
                                 ('accepted', payment, 500, 100) if paid else ('submitted', None, 0, 0))

                publisher_transfers = [pay, reward_return][:closed]
                for actor, balances, transfers in (
                    (self.a, publisher_wallet, list(reversed(publisher_transfers))),
                    (self.b, worker_wallet, [deposit_return, pay] if paid else []),
                ):
                    wallet = self.read(actor, 'wallet')
                    self.assertEqual((wallet['available_g'], wallet['escrow_g']), balances)
                    self.assertEqual([(r['event_id'], r['kind'], r['reference'], r['amount_g'])
                                      for r in self.items(actor, 'history') if r['kind'] in ('pay', 'return')],
                                     transfers)
                self.assert_ledger(2000)

    def test_partial_refund_across_publication_window(self):
        self.check_settlement(refund=125, payout=375)

    def test_full_refund_without_payment_across_publication_window(self):
        self.check_settlement(refund=500, payout=0)

    def test_full_refund_with_prior_forfeit_across_publication_window(self):
        self.check_settlement(refund=500, payout=0, reopen=True)

    def check_settlement(self, refund, payout, *, reopen=False):
        before, after = self.path.parent / 'before', self.path.parent / 'after'
        self.call(self.c, 'join', self.invitation())
        options = OPTIONS
        task = self.call(self.a, 'post', POST | options)['task_id']
        take = dict(task_id=task, version=1) | options
        if reopen:
            previous = self.call(self.c, 'take', take)['attempt_id']
            self.now = at(60)
            self.assertEqual(self.call(None, 'scan'), 1)
            take['version'] = 2
        attempt = self.call(self.b, 'take', take)['attempt_id']
        ref = {'attempt_id': attempt}
        self.call(self.b, 'extend', ref | {'add_deposit_g': 100})
        self.call(self.b, 'submit', ref | {'body': 'private delivery'})
        case = self.call(self.a, 'dispute', ref | {'body': 'private objection'})
        terms = ref | {'publisher_refund_g': refund}
        offer = self.call(self.a, 'propose', terms | {'after_id': case['event_id']})['event_id']
        receipt = self.backup_during(before, self.b, 'settle', terms | {'offer_id': offer})
        store.backup(self.path, after)
        event = receipt['event_id']
        self.assertEqual((receipt['offer_id'], receipt['publisher_refund_g'], receipt['worker_reward_g'],
                          receipt['total_deposit_g']), (offer, refund, payout, 200))

        # A proposal has the same allocation as the final receipt but moves no money.
        pay = [('pay', task, payout)] if payout else []
        prior = 100 if reopen else 0
        returned = [('forfeit_refund', previous, prior)] if reopen else []
        for path, settled in ((before, False), (after, True)):
            with self.subTest(snapshot=path.name), patch.object(self, 'path', path):
                report = server.inspect_guild(path, clock=lambda: at(3600), event_ids=[offer, event],
                                              attempt_ids=[attempt], task_ids=[task])
                current = report['task_states'][task]
                self.assertEqual((current['state'], current['priority_state'], current['publisher_refund_g']),
                                 ('completed', 'none', refund) if settled else ('disputed', 'none', 0))
                self.assertEqual(report['attempt_states'][attempt]['worker_reward_g'], payout if settled else 0)
                self.assertEqual(report['event_states'], {offer: 'present', event: 'present' if settled else 'missing'})
                self.assertEqual(report['timers']['active_count'], 0)
                self.assertNotIn('private', str(report))
                reviews = self.items(self.a, 'reviews')
                self.assertEqual([(r['attempt_id'], r['state']) for r in reviews],
                                 [] if settled else [(attempt, 'disputed')])
                outcomes = self.items(self.a, 'outcomes')
                self.assertEqual([(r['attempt_id'], r['state'], r['closing_event_id'], r['publisher_refund_g'],
                                   r['publisher_spent_g'], r['prior_forfeit_g'], r['worker_reward_g']) for r in outcomes],
                                 [(attempt, 'settled', event, refund, 500 - refund, prior, payout)] if settled else [])
                work, = self.items(self.b, 'attempts')
                self.assertEqual((work['attempt_id'], work['state'], work['closing_event_id'],
                                  work['worker_reward_g'], work['deposit_returned_g']),
                                 (attempt, 'settled', event, payout, 200) if settled else
                                 (attempt, 'disputed', None, 0, 0))

                for actor, balances, transfers in (
                    (self.a, (500 + refund, 0) if settled else (500, 500 + prior),
                     pay + returned + [('return', 'reward:' + task, refund)]),
                    (self.b, (1000 + payout, 0) if settled else (800, 200), [('return', attempt, 200)] + pay),
                    (self.c, (1000 if settled else 1000 - prior, 0), returned),
                ):
                    wallet = self.read(actor, 'wallet')
                    self.assertEqual((wallet['available_g'], wallet['escrow_g']), balances)
                    self.assertEqual(self.items(actor, 'history', event_id=offer), [])
                    rows = self.items(actor, 'history', event_id=event)
                    self.assertEqual(rows, [r for r in self.items(actor, 'history') if r['event_id'] == event])
                    self.assertEqual([(r['kind'], r['reference'], r['amount_g']) for r in rows],
                                     transfers if settled else [])
                self.assert_ledger(3000)


class AttemptRecovery(BackupWindow, ContractCase):
    def test_extension_and_abandonment_across_publication_windows(self):
        before, middle, after = (self.path.parent / name for name in ('before', 'middle', 'after'))
        self.start_contract(OPTIONS)
        attempt = self.ref['attempt_id']
        first = self.call(self.b, 'extend', self.ref | {'add_deposit_g': 100})
        self.now = at(60)
        second = self.backup_during(before, self.b, 'extend', self.ref | {'add_deposit_g': 200}, 'more')
        self.now = at(75, 1)
        closed = self.backup_during(middle, self.b, 'abandon', self.ref | {'body': 'private note'})
        store.backup(self.path, after)
        # First interval exhausted; floor just under half of 100, plus all of the future 200.
        self.assertEqual((closed['refund_g'], closed['forfeit_g'], closed['version'], closed['reward_g']),
                         (249, 151, 2, 651))
        events = [r['event_id'] for r in (first, second, closed)]
        self.now = at(90)  # first extension ends exactly here
        for path, state, deposit, deadline, saved in (
            (before, 'pending_timeout', 200, at(90), 1),
            (middle, 'working', 400, at(120), 2),
            (after, 'abandoned', 400, at(120), 3),
        ):
            with self.subTest(snapshot=path.name), patch.object(self, 'path', path):
                done = path == after
                report = server.inspect_guild(path, clock=lambda: self.now, attempt_ids=[attempt], event_ids=events)
                self.assertEqual(report['event_states'], {e: 'present' if e in events[:saved] else 'missing'
                                                          for e in events})
                self.assertEqual(report['timers']['due_deposit_g'], 200 if path == before else 0)
                self.assertEqual(report['timers']['active_deposit_g'], 0 if done else deposit)
                expected = dict(state=state, version=1, deadline_at=deadline, total_deposit_g=deposit,
                                parent_attempt_id=None, worker_reward_g=0,
                                deposit_returned_g=249 if done else 0, forfeit_g=151 if done else 0)
                self.assertEqual(report['attempt_states'], {attempt: expected | dict(
                    reopened_version=2 if done else None, reopened_reward_g=651 if done else None)})
                work, = self.items(self.b, 'attempts')
                self.assertEqual({k: work[k] for k in expected}, expected)
                self.assertEqual(work['closing_event_id'], events[-1] if done else None)
                posting, = self.items(self.a, 'postings')
                self.assertEqual((posting['state'], posting['version'], posting['reward_g']),
                                 ('open', 2, 651) if done else (state, 1, 500))
                for index, amount in enumerate((100, 200)):
                    locks = self.items(self.b, 'history', event_id=events[index])
                    reference = attempt + ':' + at(60 + 30 * index)
                    self.assertEqual([(r['kind'], r['reference'], r['amount_g']) for r in locks],
                                     [('lock', reference, amount)] if index < saved else [])
                for actor, balances, changes in (
                    (self.a, (500, 651 if done else 500), [('forfeit', 151)]),
                    (self.b, (849, 0) if done else (1000 - deposit, deposit), [('forfeit', 151), ('return', 249)]),
                ):
                    wallet = self.read(actor, 'wallet')
                    self.assertEqual((wallet['available_g'], wallet['escrow_g']), balances)
                    rows = self.items(actor, 'history', event_id=events[-1])
                    self.assertEqual([(r['kind'], r['amount_g']) for r in rows], changes if done else [])
                self.assert_ledger(2000)

        stale = server.inspect_guild(middle, clock=lambda: at(120), attempt_ids=[attempt])
        self.assertEqual(stale['attempt_states'][attempt]['state'], 'pending_timeout')
        self.assertEqual(stale['timers']['due_deposit_g'], 400)

        # Another failure changes the current reward, not the first round's reopening.
        later = self.call(self.b, 'take', self.take | {'version': 2}, 'again')['attempt_id']
        self.now = at(150)
        self.assertEqual(self.call(None, 'scan'), 1)
        result = json.loads(subprocess.check_output([
            sys.executable, '-m', 'yonder.server', 'inspect', self.path, '--attempt-id', attempt,
            '--attempt-id', later, '--attempt-id', events[0], '--event-id', events[-1],
        ], timeout=10))
        self.assertEqual(result['attempt_states'], {
            attempt: dict(state='abandoned', version=1, deadline_at=at(120), total_deposit_g=400,
                          parent_attempt_id=None, worker_reward_g=0,
                          deposit_returned_g=249, forfeit_g=151, reopened_version=2, reopened_reward_g=651),
            later: dict(state='timed_out', version=2, deadline_at=at(150), total_deposit_g=100,
                        parent_attempt_id=None, worker_reward_g=0,
                        deposit_returned_g=0, forfeit_g=100, reopened_version=3, reopened_reward_g=751),
            events[0]: {'state': 'missing'},
        })
        self.assertEqual(result['event_states'], {events[-1]: 'present'})
        self.assertNotIn('private note', str(result))
        self.assertNotIn(self.task['task_id'], str(result))

    def test_submission_in_inspection_window_stops_only_the_next_snapshot(self):
        self.start_contract(OPTIONS)
        attempt = self.ref['attempt_id']
        task = self.call(self.a, 'post', POST, 'default')['task_id']
        other = self.call(self.b, 'take', dict(task_id=task, version=1), 'default')['attempt_id']

        def submit():
            self.call(self.b, 'submit', self.ref | {'body': 'private delivery'})
            return at(60)

        for clock, state, due in ((submit, 'pending_timeout', 1), (lambda: at(60), 'submitted', 0)):
            report = server.inspect_guild(self.path, clock=clock, attempt_ids=[attempt, other])
            self.assertEqual(report['timers']['due_count'], due)
            self.assertEqual(report['attempt_states'][attempt]['state'], state)
            self.assertEqual(report['attempt_states'][other]['state'], 'working')
            self.assertEqual(report['attempt_states'][other]['deadline_at'], at(86400))
            self.assertNotIn('private delivery', str(report))


class SubcontractRecovery(BackupWindow, ContractCase):
    policy = dict(asset_limit_g=750, gift_threshold_g=900)

    def test_paid_child_across_parent_abandonment(self):
        self.check_reopening('abandoned', refund=50)

    def test_paid_child_across_parent_timeout(self):
        self.check_reopening('timed_out', refund=0)

    def check_reopening(self, state, refund):
        before, paid, reopened = (self.path.parent / name for name in ('before', 'paid', 'reopened'))
        self.call(self.c, 'join', self.invitation())
        self.start_contract(OPTIONS | {'allow_subcontract': True})
        parent = self.ref['attempt_id']
        child = self.call(self.b, 'post', POST | dict(parent_attempt_id=parent, reward_g=200, deposit_g=50))
        task = child['task_id']
        work = self.call(self.c, 'take', dict(task_id=task, version=1))['attempt_id']
        self.call(self.c, 'submit', dict(attempt_id=work, body='private delivery'))
        payment = self.backup_during(before, self.b, 'accept', {'attempt_id': work})['event_id']
        if state == 'abandoned':
            self.now = at(30)
            self.backup_during(paid, self.b, 'abandon', self.ref | {'body': 'private failure'})
        else:
            self.now = at(60)
            self.assertEqual(self.backup_during(paid, None, 'scan'), 1)
        failure = self.items(self.b, 'attempts')[0]['closing_event_id']
        store.backup(self.path, reopened)

        self.now = at(60)
        for path, contractor_balance in ((before, (700, 300)), (paid, (700, 100)), (reopened, (700 + refund, 0))):
            with self.subTest(snapshot=path.name), patch.object(self, 'path', path):
                accepted = path != before
                failed = path == reopened
                report = server.inspect_guild(path, clock=lambda: self.now, attempt_ids=[parent, work],
                                              event_ids=[payment, failure])
                self.assertEqual(report['event_states'], {payment: 'present' if accepted else 'missing',
                                                          failure: 'present' if failed else 'missing'})
                self.assertNotIn('private', str(report))
                self.assertNotIn(task, str(report))
                sub = report['attempt_states'][work]
                record, = self.items(self.c, 'attempts')
                for row in (sub, record):
                    self.assertEqual((row['parent_attempt_id'], row['state'], row['worker_reward_g'],
                                      row['deposit_returned_g']),
                                     (parent, 'accepted', 200, 50) if accepted else (parent, 'submitted', 0, 0))
                self.assertEqual(record['closing_event_id'], payment if accepted else None)
                outcomes = self.items(self.b, 'outcomes')
                self.assertEqual([(r['parent_attempt_id'], r['attempt_id'], r['closing_event_id'],
                                   r['publisher_spent_g']) for r in outcomes],
                                 [(parent, work, payment, 200)] if accepted else [])
                main = report['attempt_states'][parent]
                lost = 100 - refund if failed else 0
                self.assertEqual((main['state'], main['forfeit_g'], main['deposit_returned_g']),
                                 (state, lost, refund) if failed else ('pending_timeout', 0, 0))
                self.assertEqual((main['reopened_version'], main['reopened_reward_g']),
                                 (2, 500 + lost) if failed else (None, None))
                self.assertEqual(report['timers']['due_deposit_g'], 0 if failed else 100)
                self.assert_assets(self.a, 500, frozen=500, escrow=500 + lost, giftable=100)
                available, frozen = contractor_balance
                self.assert_assets(self.b, available, frozen=frozen + lost, escrow=frozen, giftable=0 if accepted else 100)
                if accepted:
                    self.assert_assets(self.c, 1200, giftable=300)
                else:
                    self.assert_assets(self.c, 950, frozen=50, escrow=50, giftable=100)
                pay = [('pay', task, 200)] if accepted else []
                returned = [('return', work, 50)] if accepted else []
                self.check_transfers(payment, [], pay, returned + pay)
                forfeit = [('forfeit', parent, lost)] if failed else []
                returned = [('return', parent, refund)] if failed and refund else []
                self.check_transfers(failure, forfeit, forfeit + returned, [])
                self.assert_ledger(3000)

        # Resume only the complete backup. The same member earns the new reward, not the failed attempt.
        self.path = reopened
        saved = server.inspect_guild(reopened, clock=lambda: self.now, attempt_ids=[parent, work])
        again = self.call(self.b, 'take', self.take | {'version': 2}, 'again')['attempt_id']
        self.assertEqual(self.items(self.b, 'list', parent_attempt_id=again), [])
        original, = self.items(self.b, 'list', parent_attempt_id=parent)
        self.assertEqual((original['task_id'], original['state']), (task, 'completed'))
        self.call(self.b, 'submit', dict(attempt_id=again, body='retry'))
        self.call(self.a, 'accept', {'attempt_id': again})
        report = server.inspect_guild(self.path, clock=lambda: self.now, attempt_ids=[parent, work, again])
        attempts = report['attempt_states']
        self.assertEqual({i: attempts[i] for i in (parent, work)}, saved['attempt_states'])
        self.assertEqual(attempts[parent]['worker_reward_g'], 0)
        self.assertEqual(attempts[again]['worker_reward_g'], 600 - refund)
        self.assert_assets(self.a, 500)
        self.assert_assets(self.b, 1300, giftable=400)
        self.assert_assets(self.c, 1200, giftable=300)
        self.assert_ledger(3000)

    def check_transfers(self, event, publisher, contractor, subcontractor):
        for actor, expected in ((self.a, publisher), (self.b, contractor), (self.c, subcontractor)):
            rows = self.items(actor, 'history', event_id=event)
            self.assertEqual([(r['kind'], r['reference'], r['amount_g']) for r in rows], expected)


class AuctionRecovery(BackupWindow):
    rare_names = ('远方',)
    policy = dict(asset_limit_g=950, gift_threshold_g=970)

    def setUp(self):
        super().setUp()
        lot, = self.items(self.a, 'rare-names')
        self.auction = lot['auction_id']
        lease = self.read(self.a, 'me')['name_lease']['lease_id']
        first = self.call(self.a, 'bid-name', dict(auction_id=self.auction, amount_g=40, replace_lease_id=lease))
        self.first = first['event_id']
        self.higher = dict(auction_id=self.auction, amount_g=70)

    def test_outbid_and_award_across_publication_windows(self):
        before, pending, after = (self.path.parent / name for name in ('before', 'pending', 'after'))
        self.now = at(86400, -1)
        top = self.backup_during(before, self.b, 'bid-name', self.higher)['event_id']
        self.now = at(86400)
        self.assertEqual(self.backup_during(pending, None, 'scan'), 1)
        award = self.read(self.b, 'me')['name_lease']['lease_id']
        store.backup(self.path, after)

        # Inspect at cutoff without awarding either earlier copy's leader.
        for path, first_state, top_state, escrow in (
            (before, 'pending_award', 'missing', 40),
            (pending, 'outbid', 'pending_award', 70),
            (after, 'outbid', 'won', 0),
        ):
            with self.subTest(snapshot=path.name), patch.object(self, 'path', path):
                report = server.inspect_guild(path, clock=lambda: self.now, bid_ids=[self.first, top],
                                              event_ids=[self.first, top, award])
                self.assertEqual(report['bid_states'], {self.first: first_state, top: top_state})
                self.assertEqual(report['event_states'], {
                    self.first: 'present', top: 'missing' if path == before else 'present',
                    award: 'present' if path == after else 'missing',
                })
                due = 1 if escrow else 0
                self.assertEqual(report['auctions'], dict(active_count=due, due_count=due, escrow_g=escrow,
                                                          earliest_close_at=self.now if escrow else None))
                self.check_bid(self.a, self.first, 40, first_state, top)
                self.check_bid(self.b, top, 70, top_state, award)
                self.assertEqual(self.items(self.a, 'history', event_id=award), [])
                self.assertEqual(self.items(self.b, 'history', event_id=self.first), [])
                with store.connect(path, readonly=True) as db:
                    self.assertEqual(store.balance(db, 'name_fees'), 70 if path == after else 0)
                self.assert_ledger(2000)

        report = json.loads(subprocess.check_output([
            sys.executable, '-m', 'yonder.server', 'inspect', after,
            '--bid-id', self.first, '--bid-id', top, '--bid-id', award, '--event-id', award,
        ], timeout=10))
        self.assertEqual(report['bid_states'], {self.first: 'outbid', top: 'won', award: 'missing'})
        self.assertEqual(report['event_states'], {award: 'present'})
        self.assertNotIn(self.auction, str(report))
        self.assertNotIn('远方', str(report))

    def check_bid(self, actor, bid, amount, state, resolution):
        pending = state == 'pending_award'
        resolved = state in ('outbid', 'won')
        me = self.read(actor, 'me')
        self.assertEqual(me['unread_name_notices'], int(resolved))
        self.assertEqual(me['leading_bid']['amount_g'] if me['leading_bid'] else None, amount if pending else None)
        lot, = self.items(actor, 'rare-names')
        self.assertEqual(lot['leading'], pending)
        held = amount if pending else 0
        if state == 'won':
            self.assert_assets(actor, 1000 - amount)
        else:
            self.assert_assets(actor, 1000 - held, frozen=held, escrow=held, giftable=30)
        funding = self.items(actor, 'history', event_id=bid)
        self.assertEqual([(r['kind'], r['destination'], r['amount_g']) for r in funding],
                         [] if state == 'missing' else [('name_bid', 'bid:' + bid, amount)])
        notices = self.items(actor, 'name-notices')
        rows = self.items(actor, 'history', event_id=resolution)
        if not resolved:
            self.assertEqual((notices, rows), ([], []))
            return
        notice, = notices
        row, = rows
        self.assertEqual((notice['kind'], notice['bid_id'], notice['auction_id'], notice['resolution_event_id']),
                         (state, bid, self.auction, resolution))
        self.assertEqual((row['seq'], row['source'], row['amount_g']), (notice['seq'], 'bid:' + bid, amount))
        if state == 'won':
            self.assertEqual((row['kind'], row['reference'], row['destination']),
                             ('name_rent', resolution, 'name_fees'))
            self.assertEqual(me['name_lease']['lease_id'], resolution)
        else:
            self.assertEqual((row['kind'], row['reference'], row['destination']),
                             ('name_refund', bid, 'wallet:' + me['member_id']))

    def test_bid_states_share_inspection_snapshot(self):
        def outbid():
            self.call(self.b, 'bid-name', self.higher)
            return self.now

        report = server.inspect_guild(self.path, clock=outbid, bid_ids=[self.first])
        self.assertEqual(report['bid_states'], {self.first: 'leading'})
        self.assertEqual(report['auctions']['escrow_g'], 40)
        self.assertEqual(server.inspect_guild(self.path, bid_ids=[self.first])['bid_states'], {self.first: 'outbid'})

    def test_missing_leader_without_refund_or_rent_is_not_a_win(self):
        with store.connect(self.path) as db:
            db.execute('DELETE FROM name_bids')
        with self.assertRaisesRegex(ValueError, 'ledger audit failed: outstanding bids'):
            server.inspect_guild(self.path, bid_ids=[self.first])


class BackupPublication(ContractCase):
    def setUp(self):
        super().setUp()
        self.previous = self.path.parent / 'previous'
        self.target = self.path.parent / 'snapshot'
        self.first = self.call(self.a, 'post', POST, 'first')
        store.backup(self.path, self.previous)
        self.second = self.call(self.a, 'post', POST, 'second')

    def check_retry(self, *leftovers):
        self.assertCountEqual(self.path.parent.iterdir(), [self.path, self.previous, *leftovers])
        self.assert_funded_posts(self.first, self.second)
        self.assert_ledger(2000)
        with self.assertRaises(FileExistsError):
            store.backup(self.path, self.previous)
        store.backup(self.path, self.target)
        with (store.connect(self.path, readonly=True) as live,
              store.connect(self.previous, readonly=True) as old,
              store.connect(self.target, readonly=True) as snapshot):
            backup.check_prefix(live, old, 1)
            backup.check_prefix(live, snapshot, 0)
        with patch.object(self, 'path', self.target):
            self.assertEqual(self.call(self.a, 'post', POST, 'second'), self.second)
            self.assert_funded_posts(self.first, self.second)
            self.call(self.a, 'cancel', dict(task_id=self.second['task_id'], version=1))
            self.assertEqual(self.call(self.a, 'wallet')['available_g'], 500)
            self.assert_ledger(2000)
        self.assert_funded_posts(self.first, self.second)
        with patch.object(self, 'path', self.previous):
            self.assert_funded_posts(self.first)

    def test_interrupt_during_copy_is_not_cli_success(self):
        def interrupt(status, remaining, total):
            self.assertTrue(0 < remaining < total)
            self.assertFalse(self.target.exists())
            raise KeyboardInterrupt

        class InterruptedCopy(sqlite3.Connection):
            def backup(db, snapshot):
                super().backup(snapshot, pages=1, progress=interrupt)

        argv = ['yonder.server', 'backup', str(self.path), str(self.target)]
        with (patch.object(sqlite3, 'connect', partial(sqlite3.connect, factory=InterruptedCopy)),
              patch.object(sys, 'argv', argv), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as failure):
            server.main()
        self.assertEqual(failure.exception.code, 130)
        self.check_retry()

    def test_sqlite_full_during_copy(self):
        class LimitedCopy(sqlite3.Connection):
            def backup(db, snapshot):
                snapshot.execute('PRAGMA max_page_count=1')
                super().backup(snapshot)

        with (patch.object(sqlite3, 'connect', partial(sqlite3.connect, factory=LimitedCopy)),
              self.assertRaises(sqlite3.OperationalError) as failure):
            store.backup(self.path, self.target)
        self.assertEqual(failure.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        self.check_retry()

    def test_interrupt_during_audit_blocks_all_three_commands(self):
        def interrupt(db):
            self.assertTrue(db.in_transaction)
            self.assertIs(db.row_factory, sqlite3.Row)
            with self.assertRaisesRegex(sqlite3.OperationalError, 'readonly'):
                db.execute('DELETE FROM invites WHERE 0')
            raise KeyboardInterrupt

        for action, options in [('inspect', []), ('backup', [str(self.target)]), ('serve', ['--resume-timers'])]:
            argv = ['yonder.server', action, str(self.path), *options]
            with self.subTest(action=action):
                with (patch.object(sys, 'argv', argv), patch.object(audit, 'verify', interrupt),
                      patch.object(server.asyncio, 'start_server') as bind, redirect_stderr(StringIO()) as errors,
                      self.assertRaises(SystemExit) as failure):
                    server.main()
                self.assertEqual(failure.exception.code, 130)
                self.assertEqual(errors.getvalue(), f'{action} interrupted\n')
                bind.assert_not_called()
        self.assertEqual(server.inspect_guild(self.path)['issued_g'], 2000)
        self.check_retry()

    def test_unexpected_projection_error_is_not_a_diagnostic(self):
        with (patch.object(store, 'wallet', side_effect=RuntimeError('private-marker')),
              self.assertRaisesRegex(ValueError, '^ledger audit could not complete$')):
            store.backup(self.path, self.target)
        self.check_retry()

    def reject_copy(self, sql, reason):
        class DamagedCopy(sqlite3.Connection):
            def backup(db, snapshot):
                super().backup(snapshot)
                # Damage only the pending file, before it reopens read-only.
                self.assertFalse(self.target.exists())
                snapshot.executescript(sql)

        with (patch.object(sqlite3, 'connect', partial(sqlite3.connect, factory=DamagedCopy)),
              self.assertRaisesRegex(ValueError, reason)):
            store.backup(self.path, self.target)
        self.check_retry()

    def test_invalid_copy_fails_real_foreign_key_check(self):
        self.reject_copy("PRAGMA foreign_keys=OFF; INSERT INTO invites VALUES ('bad','bad','missing','bad');",
                         'database check')

    def test_balanced_copy_with_wrong_owner_is_never_published(self):
        self.reject_copy('''DROP TRIGGER immutable_accounts_UPDATE;
            UPDATE accounts SET owner=(SELECT id FROM members WHERE id!=accounts.owner)
            WHERE kind='reward';''', 'ledger audit failed: account kind or owner')

    def test_exit_before_validation_leaves_no_loadable_snapshot(self):
        child = subprocess.run(
            [sys.executable, '-c',
             'import os, sys; from pathlib import Path; from yonder import store; '
             'store.check_database = lambda snapshot: os._exit(70); '
             'store.backup(Path(sys.argv[1]), Path(sys.argv[2]))', self.path, self.target],
            capture_output=True, timeout=10)
        self.assertEqual(child.returncode, 70, child.stderr)
        staging, = self.path.parent.glob('.yonder-backup-*')
        with self.assertRaises(sqlite3.OperationalError):
            server.inspect_guild(staging)
        self.check_retry(staging)
        self.assertTrue(staging.is_dir())

    def test_existing_empty_directory_wins_race(self):
        check = store.check_database

        def reserve(snapshot):
            check(snapshot)
            self.target.mkdir()

        with patch.object(store, 'check_database', reserve), self.assertRaises(FileExistsError):
            store.backup(self.path, self.target)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_publish_failure_releases_empty_directory(self):
        with (patch.object(Path, 'rename', side_effect=OSError('rename failed')),
              self.assertRaisesRegex(OSError, 'rename failed')):
            store.backup(self.path, self.target)
        self.check_retry()
