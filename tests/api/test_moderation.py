"""A record of what someone said confers no power over the person they named."""
import sqlite3

from yonder import audit, originals, store
from yonder.service import invoke
from yonder.transaction import Transaction
from .guild import GuildTest, key_hash


class PrivateStatements(GuildTest):
    def setUp(self):
        super().setUp()
        self.call(self.c, 'join', self.invitation())
        self.bob = self.read(self.b, 'me')['member_id']
        self.statement = dict(member_id=self.bob, body='I believe the book was taken.')
        self.report = self.call(self.c, 'report', self.statement)

    def test_first_arrival_and_next_seal_holder_have_only_their_own_authority(self):
        first = self.read(self.a, 'me', with_queues=True)
        self.assertIsNone(first['invited_by'])
        self.assertNotIn('duties', first)
        self.assertEqual(self.call(self.c, 'report', self.statement), self.report)
        self.reject('idempotency_conflict', self.c, 'report', dict(self.statement, body='revised'))
        self.reject('invalid_recipient', self.b, 'report', self.statement)
        record, = self.read(self.c, 'reports')['items']
        self.assertEqual(record['body'], self.statement['body'])
        self.assertIsNone(record['decided_at'])
        self.assertIsNone(record['scope'])
        self.assertFalse(record['active'])
        self.assertEqual(self.read(self.b, 'restrictions')['items'], [])
        self.call(self.a, 'give-object', dict(member_id=self.bob, object_id=self.seed))
        for actor in self.a, self.b:
            reports = self.read(actor, 'reports', with_account=True)
            self.assertNotIn('duties', reports['account'])
            self.assertNotIn('reviewer', reports)
            self.assertEqual(reports['items'], [])
            self.reject('unknown_action', actor, 'set-duty', dict(member_id=self.bob, duty='admin'))
            ref = dict(report_id=record['report_id'], body='because I said so')
            self.reject('unknown_action', actor, 'restrict', dict(ref, scope='trade', duration_seconds=60))
            self.reject('unknown_action', actor, 'dismiss-report', ref)
        self.call(self.b, 'create-object', dict(seal_id=self.seed))
        self.call(self.b, 'send', dict(member_id=first['member_id'], body='Come and read.'))
        self.assert_ledger(1000)

    def test_a_spurious_appointment_cannot_disclose_an_original_or_pass_audit(self):
        self.call(self.c, 'report', dict(self.statement, body='私' * 24000), 'long')
        source = self.read(self.c, 'reports')['items'][0]['body']['source']
        with store.connect(self.path) as db:
            tx = Transaction(db, None)
            request = dict(duty='moderate', member_id=int(self.read(self.a, 'me')['member_id'], 16))
            self.history_event(tx, store.uid(tx), self.a, 'unused-21', 4, request, dict(request, previous_member_id=None))
            tx.commit()
        for actor in self.a, self.b:
            self.assertEqual(self.read(actor, 'reports', preview=True)['items'], [])
            with self.assertRaisesRegex(store.Problem, 'not_found'):
                invoke(self.path, actor, 'reports', {}, source=source, clock=lambda: self.now)
        with self.assertRaisesRegex(audit.AuditError, 'unsupported appointment'):
            self.assert_ledger(1000)

    def test_appeal_and_lift_remain_private_without_erasing_the_record(self):
        reviewer = key_hash()
        self.call(reviewer, 'join', self.invitation())
        ruling = self.historical_ruling(self.report, 'social')
        appeal = dict(ruling_id=ruling, body='My private reply')
        for actor in self.a, self.c:
            self.reject('not_found', actor, 'appeal-restriction', appeal)
            self.reject('unknown_action', actor, 'lift-restriction', appeal)
        receipt = self.call(self.b, 'appeal-restriction', appeal)
        self.reject('state_changed', self.b, 'appeal-restriction', appeal, 'another')
        message = dict(member_id=self.read(self.a, 'me')['member_id'], body='hello')
        self.reject('restricted', self.b, 'send', message)
        self.call(self.a, 'give-object', dict(member_id=self.bob, object_id=self.seed))
        self.call(self.b, 'create-object', dict(seal_id=self.seed))
        with store.connect(self.path) as db:
            tx = Transaction(db, None)
            lift, ref = store.uid(tx), int(ruling, 16)
            size = originals.save(tx, lift, 'ended')
            self.history_event(tx, lift, reviewer, 'lift-restriction', ref, dict(ruling_id=ref, body='ended'),
                               dict(ruling_id=ref, body_bytes=size))
            tx.commit()
            for event in (self.report['report_id'], ruling, receipt['event_id'], f'{lift:016x}'):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute('DELETE FROM originals WHERE event_id=?', (int(event, 16),))
        self.call(self.b, 'send', message)
        self.assertEqual(self.call(self.b, 'appeal-restriction', appeal), receipt)
        for preview in ({}, dict(preview=True)):
            subject, = self.read(self.b, 'restrictions', **preview)['items']
            self.assertFalse(subject['active'])
            self.assertEqual((subject['reason'], subject['appeal'], subject['lift_reason']), ('reason', appeal['body'], 'ended'))
            self.assertFalse(subject.keys() & {'reporter_id', 'report_id', 'body'})
            author, = self.read(self.c, 'reports', **preview)['items']
            self.assertEqual(author['lifted_at'], subject['lifted_at'])
            self.assertFalse(author.keys() & {'reason', 'ruling_id', 'appeal', 'appealed_at', 'lift_reason'})
        # A well-formed history proves the sequence, not authority to impose it.
        with self.assertRaisesRegex(audit.AuditError, 'unproven ruling authority'):
            self.assert_ledger(1000)

    def test_dismissal_and_expiry_leave_no_barrier_to_a_new_trade(self):
        self.call(self.a, 'give-object', dict(member_id=self.bob, object_id=self.seed))
        self.historical_ruling(self.report, 'dismissed')
        self.assertEqual(self.read(self.b, 'restrictions')['items'], [])
        self.assertEqual(self.read(self.c, 'reports')['items'][0]['scope'], 'dismissed')
        trade = dict(seal_id=self.seed)
        self.call(self.b, 'create-object', trade, 'before')
        for seconds in (30, 60):
            report = self.call(self.c, 'report', self.statement, str(seconds))
            ruling = self.historical_ruling(report, 'trade', seconds=seconds)
        self.now = '2030-01-02T03:05:04.999+00:00'
        self.reject('restricted', self.b, 'create-object', trade)
        self.assertEqual([r['active'] for r in self.read(self.b, 'restrictions')['items']], [True, False])
        self.now = '2030-01-02T03:05:05.000+00:00'
        self.call(self.b, 'create-object', trade)
        self.reject('state_changed', self.b, 'appeal-restriction', dict(ruling_id=ruling, body='late'))
        self.assertFalse(self.read(self.b, 'restrictions', ruling_id=ruling)['items'][0]['active'])
        with self.assertRaisesRegex(audit.AuditError, 'unproven ruling authority'):
            self.assert_ledger(1000)
