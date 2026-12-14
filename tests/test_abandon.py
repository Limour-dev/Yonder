import sqlite3

from tests.test_service import GuildTest, NOW, POST
from tests.test_timed import DUE, DURATION
from yonder import service
from yonder.store import connect

OPT_IN = DURATION | {'allow_abandon': True}
NOTE = '已尝试离线转换，缺少原始字典。'


class Abandon(GuildTest):
    def call(self, actor, op, *args, **kwargs):
        if op == 'scan':
            return service.expire_due(self.path, clock=lambda: self.now)
        return super().call(actor, op, *args, **kwargs)

    def start(self, deposit=100):
        task = self.call(self.a, 'post', POST | OPT_IN | {'deposit_g': deposit})
        self.task = {'task_id': task['task_id']}
        self.take = self.task | OPT_IN | {'version': 1}
        claim = self.call(self.b, 'take', self.take)
        self.ref = {'attempt_id': claim['attempt_id']}
        self.note = self.ref | {'body': NOTE}

    def notes(self, actor, before=0):
        return self.call(actor, 'failures', self.task | {'before': before})

    def test_opt_in_and_legacy_contracts(self):
        for options in ({'allow_abandon': True}, DURATION | {'allow_abandon': 1},
                        DURATION | {'allow_abandon': 'true'}):
            self.reject('invalid_fields', self.a, 'post', POST | options)
        for key, options in [('manual', {}), ('timed', DURATION)]:
            task = self.call(self.a, 'post', POST | options, key)
            take = {'task_id': task['task_id'], 'version': 1} | options
            self.reject('state_changed', self.b, 'take', take | OPT_IN, key)
            claim = self.call(self.b, 'take', take, key)
            body = {'attempt_id': claim['attempt_id'], 'body': NOTE}
            self.reject('state_changed', self.b, 'abandon', body, key)
            self.call(self.b, 'submit', body, key)
        self.assert_ledger(2000)

    def test_permissions_validation_and_consent(self):
        self.call(self.c, 'join', self.invitation())
        task = {'task_id': self.call(self.a, 'post', POST | OPT_IN)['task_id']}
        terms = self.call(self.b, 'show', task)['terms']
        self.assertEqual(terms['template'], 'm2-abandon-test-v1')
        self.assertEqual(terms['abandon']['visibility'], 'publisher_and_attempt_worker')
        take = task | DURATION | {'version': 1}
        self.reject('state_changed', self.b, 'take', take)
        claim = self.call(self.b, 'take', take | OPT_IN)
        note = {'attempt_id': claim['attempt_id'], 'body': NOTE}
        for other in (self.a, self.c):
            self.reject('forbidden', other, 'abandon', note)
        for text in ('', '  \n', 'x\x00', 'x' * 8193):
            self.reject('invalid_text', self.b, 'abandon', note | {'body': text})
        self.reject('invalid_fields', self.b, 'abandon', note | {'refund_g': 100})
        self.reject('invalid_key', self.b, 'abandon', note, '')
        self.call(self.b, 'submit', note)
        self.reject('state_changed', self.b, 'abandon', note)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        self.assert_ledger(3000)

    def test_split_replay_and_visibility_across_workers(self):
        self.start()
        self.call(self.c, 'join', self.invitation())
        self.now = '2030-01-02T03:04:23.000000+00:00'
        op = (self.b, 'abandon', self.note)
        receipt, retry = self.race(op, op)
        self.assertEqual(receipt, retry)
        self.assertEqual((receipt['refund_g'], receipt['forfeit_g'], receipt['reward_g']), (70, 30, 530))
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 970)
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 530)
        history = self.call(self.b, 'history', {'before': 0})
        self.assertEqual({(r['kind'], r['amount_g']) for r in history['items']
                          if r['event_id'] == receipt['event_id']}, {('return', 70), ('forfeit', 30)})
        for public in (receipt, history, self.call(self.a, 'show', self.task),
                       self.call(self.c, 'list', {'before': 0})):
            self.assertNotIn(NOTE, str(public))
        second = self.call(self.c, 'take', self.take | {'version': 2})
        self.assertEqual(self.notes(self.c)['items'], [])
        self.reject('state_changed', *op, 'different')
        self.reject('idempotency_conflict', self.b, 'abandon', self.note | {'body': 'changed'})
        self.reject('state_changed', self.b, 'submit', self.note)
        self.reject('state_changed', self.a, 'accept', self.ref)
        self.call(self.c, 'abandon', {'attempt_id': second['attempt_id'], 'body': 'second'})
        self.assertEqual([r['body'] for r in self.notes(self.a)['items']], ['second', NOTE])
        self.assertEqual([r['body'] for r in self.notes(self.b)['items']], [NOTE])
        self.assertEqual([r['body'] for r in self.notes(self.c)['items']], ['second'])
        third = self.call(self.b, 'take', self.take | {'version': 3}, 'again')
        self.assertEqual(self.call(*op), receipt)
        ref = {'attempt_id': third['attempt_id']}
        self.call(self.b, 'submit', ref | {'body': 'done'})
        self.call(self.a, 'accept', ref)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assert_ledger(3000)

    def test_before_deadline_submit_and_abandon_are_exclusive(self):
        self.start()
        self.now = '2030-01-02T03:04:05.000001+00:00'
        submit, abandon = self.race((self.b, 'submit', self.note), (self.b, 'abandon', self.note))
        self.assertEqual([submit, abandon].count('state_changed'), 1)
        if isinstance(submit, dict):
            self.assertEqual(submit['state'], 'submitted')
            self.assertEqual(self.notes(self.b)['items'], [])
            self.call(self.a, 'accept', self.ref)
        else:
            self.assertEqual((abandon['refund_g'], abandon['forfeit_g']), (99, 1))
            self.assertEqual(self.notes(self.b)['items'][0]['body'], NOTE)
            self.assertNotIn('submission', self.call(self.a, 'show', self.task))
        self.assert_ledger(2000)

    def test_deadline_race_only_timeout_wins(self):
        self.start()
        self.now = DUE
        results = self.race((self.b, 'abandon', self.note), (None, 'scan'), (self.b, 'submit', self.note))
        self.assertEqual(results[::2], ['expired', 'expired'])
        self.assertEqual(self.notes(self.a)['items'], [])
        row = self.call(self.a, 'show', self.task)
        self.assertEqual((row['version'], row['reward_g']), (2, 600))
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 900)
        self.assert_ledger(2000)

    def test_round_down_and_atomic_rollback(self):
        self.start()
        self.now = '2029' + NOW[4:]
        self.reject('clock_error', self.b, 'abandon', self.note)
        self.now = '2030-01-02T03:04:35.000001+00:00'
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='abandon'
                          BEGIN SELECT RAISE(ABORT,'after split'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(self.b, 'abandon', self.note)
            db.execute('DROP TRIGGER interrupt')
            self.assertIsNone(db.execute('SELECT * FROM failure_notes').fetchone())
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        row = self.call(self.a, 'show', self.task)
        self.assertEqual((row['state'], row['version']), ('working', 1))
        receipt = self.call(self.b, 'abandon', self.note)
        self.assertEqual((receipt['refund_g'], receipt['forfeit_g']), (49, 51))
        with connect(self.path) as db:
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                db.execute('DELETE FROM failure_notes')
        self.assert_ledger(2000)

    def test_full_and_zero_refund_and_paginated_notes(self):
        self.start()
        for version in range(1, 22):
            if version > 1:
                claim = self.call(self.b, 'take', self.take | {'version': version}, str(version))
                self.note['attempt_id'] = claim['attempt_id']
            if version == 21:
                self.now = '2030-01-02T03:05:04.999999+00:00'
            receipt = self.call(self.b, 'abandon', self.note, str(version))
            self.assertEqual(receipt['refund_g'], 100 if self.now == NOW else 0)
            self.assertEqual(receipt['refund_g'] + receipt['forfeit_g'], 100)
        page = self.notes(self.a)
        self.assertEqual(len(page['items']), 20)
        last = self.notes(self.a, page['next_before'])
        self.assertEqual([r['version'] for r in last['items']], [1])
        self.assertIsNone(last['next_before'])
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 900)
        self.assert_ledger(2000)
