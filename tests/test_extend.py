from datetime import datetime, timedelta
import sqlite3

from tests.test_abandon import NOTE, OPT_IN
from tests.test_service import GuildTest, NOW, POST
from tests.test_timed import DUE, DURATION
from yonder import service
from yonder.server import inspect_guild
from yonder.store import connect


OPTIONS = OPT_IN | {'extension_seconds': 30}


def at(seconds, micros=0):
    stamp = datetime.fromisoformat(NOW) + timedelta(seconds=seconds, microseconds=micros)
    return stamp.isoformat(timespec='microseconds')


class Extend(GuildTest):
    def call(self, actor, op, *args, **kwargs):
        if op == 'scan':
            return service.expire_due(self.path, clock=lambda: self.now)
        return super().call(actor, op, *args, **kwargs)

    def start(self, deposit=100):
        post = self.call(self.a, 'post', POST | OPTIONS | {'deposit_g': deposit})
        self.task = {'task_id': post['task_id']}
        self.take = self.task | OPTIONS | {'version': 1}
        self.ref = {'attempt_id': self.call(self.b, 'take', self.take)['attempt_id']}
        self.add = self.ref | {'add_deposit_g': deposit}

    def show(self):
        return self.call(self.a, 'show', self.task)

    def test_inspect_uses_effective_deadlines_without_settling(self):
        self.start()
        self.call(self.b, 'extend', self.add)
        task = self.call(self.a, 'post', POST | DURATION, 'other')['task_id']
        self.call(self.b, 'take', {'task_id': task, 'version': 1} | DURATION, 'other')
        expected = dict(active_count=2, active_deposit_g=300, earliest_deadline_at=DUE,
                        due_count=1, due_deposit_g=100)
        report = inspect_guild(self.path, clock=lambda: DUE)
        self.assertEqual(report['as_of'], DUE)
        self.assertEqual(report['timers'], expected)
        self.assertEqual(inspect_guild(self.path, clock=lambda: at(90))['timers'],
                         expected | {'due_count': 2, 'due_deposit_g': 300})
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 300)
        self.now = DUE
        self.assertEqual(self.call(None, 'scan'), 1)
        self.call(self.b, 'submit', self.ref | {'body': 'private delivery'})
        self.assertEqual(inspect_guild(self.path, clock=lambda: at(90))['timers'],
                         dict(active_count=0, active_deposit_g=0, earliest_deadline_at=None,
                              due_count=0, due_deposit_g=0))

    def test_template_consent_and_validation(self):
        for value in (True, 1.5, 0, -1, 2**31):
            self.reject('invalid_integer', self.a, 'post', POST | OPT_IN | {'extension_seconds': value})
        for options in ({}, DURATION):
            self.reject('invalid_fields', self.a, 'post', POST | options | {'extension_seconds': 30})
        task = {'task_id': self.call(self.a, 'post', POST | OPTIONS)['task_id']}
        terms = self.call(self.b, 'show', task)['terms']
        self.assertEqual(terms['template'], 'm2-extend-test-v1')
        self.assertEqual(terms['extension_seconds'], 30)
        take = task | OPT_IN | {'version': 1}
        self.reject('state_changed', self.b, 'take', take)
        self.reject('state_changed', self.b, 'take', take | {'extension_seconds': 60})
        claim = self.call(self.b, 'take', take | OPTIONS)
        add = {'attempt_id': claim['attempt_id'], 'add_deposit_g': 100}
        self.call(self.c, 'join', self.invitation())
        for actor in (self.a, self.c):
            self.reject('forbidden', actor, 'extend', add)
        self.reject('invalid_key', self.b, 'extend', add, '')
        self.reject('invalid_integer', self.b, 'extend', add | {'add_deposit_g': True})
        self.reject('invalid_fields', self.b, 'extend', add | {'deadline_at': at(90)})
        self.reject('state_changed', self.b, 'extend', add | {'add_deposit_g': 99})
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        self.assert_ledger(3000)

    def test_legacy_templates_cannot_extend(self):
        for i, options in enumerate(({}, DURATION, OPT_IN)):
            key = str(i)
            task = self.call(self.a, 'post', POST | options | {'reward_g': 10}, key)
            take = {'task_id': task['task_id'], 'version': 1} | options
            self.reject('state_changed', self.b, 'take', take | OPTIONS, key)
            claim = self.call(self.b, 'take', take, key)
            add = {'attempt_id': claim['attempt_id'], 'add_deposit_g': 100}
            self.reject('state_changed', self.b, 'extend', add, key)
        self.assert_ledger(2000)

    def test_multiple_extensions_replay_stale_scan_and_accept(self):
        self.start()
        self.now = at(59, 999999)
        op = (self.b, 'extend', self.add)
        first, retry = self.race(op, op)
        self.assertEqual(first, retry)
        self.assertEqual((first['deadline_at'], first['total_deposit_g']), (at(90), 200))
        self.reject('state_changed', *op, 'stale')
        more = self.add | {'add_deposit_g': 200}
        self.reject('idempotency_conflict', self.b, 'extend', more)
        self.now = DUE
        self.assertEqual(self.call(None, 'scan'), 0)
        results = self.race((self.b, 'extend', more, 'a'), (self.b, 'extend', more, 'b'))
        self.assertEqual(results.count('state_changed'), 1)
        self.assertEqual(self.call(*op), first)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 600)
        row = self.show()
        self.assertEqual((row['deposit_g'], row['total_deposit_g'], row['deadline_at']), (100, 400, at(120)))
        self.assertEqual(self.call(self.b, 'list', {'before': 0})['items'][0]['deadline_at'], at(120))
        self.now = at(90)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.call(self.b, 'submit', self.ref | {'body': 'done'})
        self.reject('state_changed', self.b, 'extend', self.ref | {'add_deposit_g': 400}, 'late')
        self.now = at(121)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.call(self.a, 'accept', self.ref)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        history = self.call(self.b, 'history', {'before': 0})['items']
        self.assertEqual([t['amount_g'] for t in history if t['kind'] == 'lock'], [200, 100, 100])
        self.assertEqual(history[0]['amount_g'], 400)
        self.assert_ledger(2000)

    def test_abandon_before_initial_deadline_does_not_reset_risk(self):
        self.start()
        self.now = at(45)
        self.call(self.b, 'extend', self.add)
        self.call(self.b, 'extend', self.ref | {'add_deposit_g': 200}, 'again')
        note = self.ref | {'body': NOTE}
        self.now = at(44)
        self.reject('clock_error', self.b, 'abandon', note)
        self.now = at(45)
        receipt = self.call(self.b, 'abandon', note)
        self.assertEqual((receipt['refund_g'], receipt['forfeit_g']), (325, 75))
        self.assertEqual(self.call(self.b, 'abandon', note), receipt)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 925)
        self.assertEqual(self.show()['reward_g'], 575)
        self.assert_ledger(2000)

    def test_abandon_during_second_extension_rounds_down(self):
        self.start()
        self.call(self.b, 'extend', self.add)
        self.call(self.b, 'extend', self.ref | {'add_deposit_g': 200}, 'again')
        self.now = at(105, 1)
        receipt = self.call(self.b, 'abandon', self.ref | {'body': NOTE})
        self.assertEqual((receipt['refund_g'], receipt['forfeit_g']), (99, 301))
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 0)
        self.assertEqual(self.show()['reward_g'], 801)
        self.assert_ledger(2000)

    def test_deadline_race_and_new_attempt_isolation(self):
        self.start()
        first = self.call(self.b, 'extend', self.add)
        self.now = at(90)
        late = (self.b, 'extend', self.ref | {'add_deposit_g': 200}, 'late')
        results = self.race(late, (None, 'scan'), (self.b, 'abandon', self.ref | {'body': NOTE}))
        self.assertEqual(results[::2], ['expired', 'expired'])
        row = self.show()
        self.assertEqual((row['version'], row['reward_g'], row['deposit_g']), (2, 700, 100))
        claim = self.call(self.b, 'take', self.take | {'version': 2}, 'again')
        self.assertEqual(claim['deadline_at'], at(150))
        self.assertEqual(self.call(self.b, 'extend', self.add), first)
        self.reject('expired', *late)
        self.assertEqual(self.show()['total_deposit_g'], 100)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 700)
        self.assert_ledger(2000)

    def test_unfunded_and_interrupted_extension_roll_back(self):
        self.start(300)
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='extend'
                          BEGIN SELECT RAISE(ABORT,'after lock'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(self.b, 'extend', self.add)
            db.execute('DROP TRIGGER interrupt')
            self.assertEqual(self.show()['deadline_at'], DUE)
            self.assertEqual(self.call(self.b, 'wallet')['available_g'], 700)
            self.call(self.b, 'extend', self.add)
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                db.execute('DELETE FROM extensions')
        before = self.show()
        self.reject('insufficient_funds', self.b, 'extend', self.ref | {'add_deposit_g': 600}, 'more')
        self.assertEqual(self.show(), before)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 400)
        self.now = at(90)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assertEqual(self.show()['reward_g'], 1100)
        self.assert_ledger(2000)
