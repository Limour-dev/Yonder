import sqlite3

from tests.contracts import ContractCase, DUE, DURATION
from tests.guild import NOW, POST
from yonder.store import connect


class Timed(ContractCase):
    def start(self):
        self.start_contract(DURATION)
        self.assertEqual(self.claim['deadline_at'], DUE)
        return self.ref | {'body': 'done'}

    def test_optional_terms_require_explicit_consent(self):
        flags = ('allow_abandon', 'allow_dispute', 'allow_subcontract')
        for flag in flags:
            self.reject('invalid_fields', self.a, 'post', POST | {flag: True})
            for value in (1, False, 'true'):
                self.reject('invalid_fields', self.a, 'post', POST | DURATION | {flag: value})

        for key, options in [('manual', {}), ('timed', DURATION)]:
            with self.subTest(contract=key):
                task = self.call(self.a, 'post', POST | options, key)
                take = {'task_id': task['task_id'], 'version': 1} | options
                for flag in flags:
                    self.reject('state_changed', self.b, 'take', take | DURATION | {flag: True}, key)
                claim = self.call(self.b, 'take', take, key)
                ref = {'attempt_id': claim['attempt_id']}
                body = ref | {'body': 'text'}
                self.reject('state_changed', self.b, 'abandon', body, key)
                self.reject('state_changed', self.b, 'extend', ref | {'add_deposit_g': 100}, key)
                child = POST | {'parent_attempt_id': claim['attempt_id']}
                self.reject('state_changed', self.b, 'post', child, key)
                self.call(self.b, 'submit', body, key)
                self.reject('state_changed', self.a, 'dispute', body, key)
        self.assert_ledger(2000)

    def test_explicit_consent_and_clock(self):
        for value in (True, 0, -1, 1.5, None, 10**15):
            self.reject('invalid_integer', self.a, 'post', POST | {'duration_seconds': value})
        post = self.call(self.a, 'post', POST | DURATION)
        task = {'task_id': post['task_id']}
        take = task | {'version': 1}
        self.assertEqual(self.call(self.b, 'show', task)['terms']['duration_seconds'], 60)
        self.reject('state_changed', self.b, 'take', take)
        self.reject('state_changed', self.b, 'take', take | {'duration_seconds': 61})
        self.reject('invalid_fields', self.b, 'take', take | DURATION | {'deadline_at': DUE})
        self.now = DUE
        claim = self.call(self.b, 'take', take | DURATION)
        self.assertEqual(claim['deadline_at'], '2030-01-02T03:06:05.000000+00:00')
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 900)

    def test_submission_stops_timer_even_while_waiting(self):
        deliver = self.start()
        self.now = '2030-01-02T03:05:04.999999+00:00'
        receipt, count = self.race((self.b, 'submit', deliver), (None, 'scan'))
        self.assertEqual(count, 0)
        self.assertEqual(receipt['state'], 'submitted')
        self.now = '2031' + NOW[4:]
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.call(self.b, 'submit', deliver), receipt)
        self.call(self.a, 'accept', self.ref)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assert_ledger(2000)

    def test_deadline_race_reclaim_and_old_attempt_isolation(self):
        deliver = self.start()
        self.now = DUE
        results = self.race((self.b, 'submit', deliver), (None, 'scan'), (None, 'scan'))
        self.assertEqual(results[0], 'expired')
        self.assertLessEqual(sum(results[1:]), 1)
        row = self.show()
        self.assertEqual((row['state'], row['version'], row['reward_g']), ('open', 2, 600))
        self.assertIsNone(row['attempt_id'])
        self.assertEqual(self.call(self.b, 'take', self.take), self.claim)
        self.reject('state_changed', self.b, 'take', self.take, 'stale')
        claim = self.call(self.b, 'take', self.take | {'version': 2}, 'second')
        self.assertNotEqual(claim['attempt_id'], self.ref['attempt_id'])
        self.reject('expired', self.b, 'submit', deliver, 'late')
        self.reject('expired', self.a, 'accept', self.ref)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 800)
        new = {'attempt_id': claim['attempt_id']}
        self.call(self.b, 'submit', new | {'body': 'ok'})
        self.call(self.a, 'accept', new)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 0)
        with connect(self.path) as db:
            event, = db.execute("SELECT * FROM events WHERE action='timeout'").fetchall()
            self.assertIsNone(event['actor'])
            self.assertEqual(event['object_id'], self.ref['attempt_id'])
            self.assertEqual(db.execute('SELECT count(*) FROM submissions').fetchone()[0], 1)
        self.assert_ledger(2000)

    def test_two_timeouts_then_original_worker_wins_pool(self):
        self.start()
        self.call(self.c, 'join', self.invitation())
        self.now = DUE
        self.assertEqual(self.call(None, 'scan'), 1)
        self.call(self.c, 'take', self.take | {'version': 2})
        self.reject('forbidden', self.c, 'submit', self.ref | {'body': 'wrong attempt'})
        self.now = self.show()['deadline_at']
        self.assertEqual(self.call(None, 'scan'), 1)
        third = self.call(self.b, 'take', self.take | {'version': 3}, 'third')
        self.assertEqual(third['reward_g'], 700)
        ref = {'attempt_id': third['attempt_id']}
        self.call(self.b, 'submit', ref | {'body': 'ok'})
        self.call(self.a, 'accept', ref)
        wallets = [self.call(member, 'wallet') for member in (self.a, self.b, self.c)]
        self.assertEqual([w['available_g'] for w in wallets], [500, 1600, 900])
        self.assertEqual(sum(w['escrow_g'] for w in wallets), 0)
        self.assert_ledger(3000)

    def test_late_write_without_scan_is_atomic(self):
        deliver = self.start()
        self.now = DUE
        self.reject('forbidden', self.a, 'submit', deliver)
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='timeout'
                          BEGIN SELECT RAISE(ABORT,'fail after forfeit'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(self.b, 'submit', deliver)
            db.execute('DROP TRIGGER interrupt')
        self.assertEqual(self.show()['state'], 'working')
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        self.reject('expired', self.b, 'submit', deliver)
        self.assertEqual(self.show()['reward_g'], 600)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 0)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assert_ledger(2000)
