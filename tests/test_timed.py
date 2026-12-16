import sqlite3

from tests.contracts import ContractCase, DUE, DURATION
from tests.guild import NOW, POST
from yonder.store import connect


class Timed(ContractCase):
    def start(self):
        self.start_contract(DURATION)
        self.assertEqual(self.claim['deadline_at'], DUE)
        return self.ref | {'body': 'done'}

    def test_default_periods_and_subcontract_consent(self):
        for value in (1, False, 'true'):
            self.reject('invalid_fields', self.a, 'post', POST | {'allow_subcontract': value})
        task = self.call(self.a, 'post', POST)
        take = {'task_id': task['task_id'], 'version': 1}
        self.reject('state_changed', self.b, 'take', take | {'allow_subcontract': True})
        claim = self.call(self.b, 'take', take)
        terms = self.call(self.b, 'show', {'task_id': task['task_id']})['terms']
        self.assertEqual(terms['duration_seconds'], 86400)
        self.assertEqual(terms['extension_seconds'], 86400)
        self.assertEqual(terms['review_seconds'], 259200)
        self.assertEqual(terms['dispute']['fallback_seconds'], 259200)
        self.reject('state_changed', self.b, 'post', POST | {'parent_attempt_id': claim['attempt_id']})
        self.assert_ledger(2000)

    def test_all_periods_require_positive_seconds_and_exact_consent(self):
        periods = dict(duration_seconds=60, extension_seconds=30, review_seconds=300, fallback_seconds=120)
        for field in periods:
            for value in (True, 0, -1, 1.5, None, 2**31):
                with self.subTest(field=field, value=value):
                    self.reject('invalid_integer', self.a, 'post', POST | periods | {field: value})
        for field in ('fallback_refund_g', 'fallback_treasury_g'):
            self.reject('invalid_fields', self.a, 'post', POST | periods | {field: 0})
        self.assert_funded_posts()
        post = self.call(self.a, 'post', POST | periods)
        terms = self.call(self.b, 'show', {'task_id': post['task_id']})['terms']
        for field, seconds in periods.items():
            source = terms['dispute'] if field == 'fallback_seconds' else terms
            self.assertEqual(source[field], seconds, field)
        take = {'task_id': post['task_id'], 'version': 1} | periods
        for field, seconds in periods.items():
            with self.subTest(field=field):
                omitted = take.copy()
                del omitted[field]
                self.reject('state_changed', self.b, 'take', omitted)
                self.reject('state_changed', self.b, 'take', take | {field: seconds + 1})
        self.reject('invalid_fields', self.b, 'take', take | {'deadline_at': DUE})
        self.assert_funded_posts(post)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 0)
        self.now = DUE
        claim = self.call(self.b, 'take', take)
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
