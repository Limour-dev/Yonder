import sqlite3

from tests.contracts import ContractCase, DUE, DURATION, at
from tests.guild import NOW, POST
from yonder.store import connect


class Timed(ContractCase):
    def start(self):
        self.start_contract(DURATION)
        self.assertEqual(self.claim['deadline_at'], DUE)
        return self.ref | {'body': 'done'}

    def test_communication_is_optional_bounded_and_post_only(self):
        for notes in (None, [], {}, {'pause': True}, {'contact_method': 'DM', 'penalty': True}):
            self.reject('invalid_fields', self.a, 'post', POST | dict(communication=notes))
        for field in ('contact_method', 'collaboration_window', 'expected_duration', 'response_expectation', 'offline_plan'):
            limit = 512 if field == 'offline_plan' else 120
            for value in ('', '  ', 'a\0b', 30, True, None, ['DM'], '约' * (limit + 1)):
                with self.subTest(field=field, value=value):
                    self.reject('invalid_text', self.a, 'post', POST | dict(communication={field: value}))
        self.assert_funded_posts()
        self.start()
        self.assertNotIn('communication', self.show()['terms'])
        self.assert_ledger(2000)

    def test_communication_silence_does_not_change_contract_or_credit(self):
        notes = dict(contact_method='公会私聊', collaboration_window='03:04 UTC', expected_duration='5 秒',
                     response_expectation='10 秒内', offline_plan='失联后希望停表、扣押并改期')
        request = POST | DURATION | dict(communication=notes)
        post = self.call(self.a, 'post', request)
        self.assertEqual(self.call(self.a, 'post', request), post)
        self.reject('idempotency_conflict', self.a, 'post', POST | DURATION)
        self.assert_funded_posts(post)
        task = dict(task_id=post['task_id'])
        before = self.read(self.b, 'show', **task)
        self.assertEqual(before['terms']['communication'], notes)
        take = task | DURATION | dict(version=1)
        self.reject('invalid_fields', self.b, 'take', take | dict(communication=notes))
        initial = self.read(self.b, 'credit')['credit']
        self.assertEqual(self.call(self.b, 'take', take)['deadline_at'], DUE)
        self.now = at(59)
        self.assertEqual(self.call(None, 'scan'), 0)
        row = self.read(self.b, 'show', **task)
        self.assertEqual((row['state'], row['version'], row['deadline_at']), ('working', 1, DUE))
        self.assertEqual(row['terms'], before['terms'])
        self.assertEqual(self.read(self.b, 'wallet')['escrow_g'], 100)
        self.assertEqual(self.read(self.b, 'credit')['credit'], initial)
        self.now = DUE
        self.assertEqual(self.call(None, 'scan'), 1)
        row = self.read(self.b, 'show', **task)
        self.assertEqual((row['state'], row['version'], row['reward_g']), ('open', 2, 500))
        self.assertEqual(row['terms']['communication'], notes)
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 1000)
        self.assertEqual(self.read(self.b, 'credit')['credit'], initial)
        self.assert_ledger(2000)

    def test_all_periods_require_positive_seconds_and_exact_consent(self):
        periods = dict(duration_seconds=60, extension_seconds=30, review_seconds=300, fallback_seconds=120)
        for field in periods:
            for value in (True, 0, -1, 1.5, None, 2**31):
                with self.subTest(field=field, value=value):
                    self.reject('invalid_integer', self.a, 'post', POST | periods | {field: value})
        self.reject('invalid_fields', self.a, 'post', POST | periods | dict(fallback_refund_g=0))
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
        self.assertEqual(claim['deadline_at'], '2030-01-02T03:06:05.000+00:00')
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 900)

    def test_submission_stops_timer_even_while_waiting(self):
        deliver = self.start()
        self.now = '2030-01-02T03:05:04.999+00:00'
        receipt, count = self.race((self.b, 'submit', deliver), (None, 'scan'))
        self.assertEqual(count, 0)
        self.assertEqual(receipt['state'], 'submitted')
        self.now = DUE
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
        self.assertEqual((row['state'], row['version'], row['reward_g']), ('open', 2, 500))
        self.assertIsNone(row['attempt_id'])
        self.assertEqual(self.call(self.b, 'take', self.take), self.claim)
        self.reject('state_changed', self.b, 'take', self.take, 'stale')
        claim = self.call(self.b, 'take', self.take | {'version': 2}, 'second')
        self.assertNotEqual(claim['attempt_id'], self.ref['attempt_id'])
        self.reject('expired', self.b, 'submit', deliver, 'late')
        self.reject('expired', self.a, 'accept', self.ref)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 900)
        new = {'attempt_id': claim['attempt_id']}
        self.call(self.b, 'submit', new | {'body': 'ok'})
        self.call(self.a, 'accept', new)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 0)
        with connect(self.path) as db:
            event, = db.execute("SELECT * FROM events WHERE action=1").fetchall()
            self.assertIsNone(event['actor'])
            self.assertEqual(event['object_id'], int(self.ref['attempt_id'], 16))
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
        self.assertEqual(third['reward_g'], 500)
        ref = {'attempt_id': third['attempt_id']}
        self.call(self.b, 'submit', ref | {'body': 'ok'})
        self.call(self.a, 'accept', ref)
        wallets = [self.call(member, 'wallet') for member in (self.a, self.b, self.c)]
        self.assertEqual([w['available_g'] for w in wallets], [500, 1500, 1000])
        self.assertEqual(sum(w['escrow_g'] for w in wallets), 0)
        self.assert_ledger(3000)

    def test_late_write_without_scan_is_atomic(self):
        deliver = self.start()
        self.now = DUE
        self.reject('forbidden', self.a, 'submit', deliver)
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action=1
                          BEGIN SELECT RAISE(ABORT,'fail after refund'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(self.b, 'submit', deliver)
            db.execute('DROP TRIGGER interrupt')
        self.assertEqual(self.show()['state'], 'working')
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        self.reject('expired', self.b, 'submit', deliver)
        self.assertEqual(self.show()['reward_g'], 500)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 0)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assert_ledger(2000)
