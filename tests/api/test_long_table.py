"""Time, possession and promises survive a change of hands."""
import sqlite3

from .guild import GuildTest
from yonder import audit, codes, store
from yonder.common import DAY_MS, digest, epoch_ms
from yonder.secret_files import invite_code


class Accumulation(GuildTest):
    history_days = 10
    policy = dict(daily_g=store.MAX_G, unclaimed_cap_g=store.MAX_G)

    def save_three_days(self):
        for _ in range(3):
            self.now = epoch_ms(self.now) + DAY_MS
            self.call(self.a, 'claim-ubi', dict(amount_g=store.MAX_G), str(self.now))

    def invitation(self):
        self.save_three_days()
        code = invite_code()
        obj, = (item['object_id'] for item in self.read(self.a, 'objects')['items'] if item['object_id'] != self.seed)
        self.call(self.a, 'invite', dict(invite_hash=digest(code), object_id=obj), 'first')
        return dict(invite=code)

    def test_projection_remains_exact_past_sqlite_sum_range(self):
        with store.connect(self.path) as db:
            # Uncommitted synthetic postings isolate projection arithmetic from claim policy.
            db.execute('BEGIN')
            actor = int(self.alice, 16)
            count = (1 << 63) // store.MAX_G + 1
            start = store.uid(db)
            db.executemany("INSERT INTO transfers VALUES (NULL,?,?,7,?,'TIME',NULL,'U',?,?)",
                           ((n, actor, n, actor, store.MAX_G) for n in range(start, start + count)))
            # A hundred balance reads must not rescan even one history.
            db.set_progress_handler(lambda: 1, 5000)
            for _ in range(100):
                self.assertEqual(store.balance(db, actor), count * store.MAX_G)
            db.set_progress_handler(None, 0)
            db.rollback()

    def test_the_past_cannot_spend_tomorrow(self):
        self.save_three_days()
        self.assert_assets(self.a, 3 * store.MAX_G)
        # A derived charge may exceed the maximum for a user-entered amount.
        request = dict(invite_hash=digest(invite_code()))
        letter = self.call(self.a, 'invite', request | dict(object_id=self.seed))
        self.assertEqual((letter['invite_days'], letter['cost_g']), (3, 3 * store.MAX_G))
        self.reject('invalid_fields', self.a, 'create-object', dict(source_id=self.seed))
        self.assert_assets(self.a, 0)
        self.call(self.b, 'claim-ubi', dict(amount_g=store.MAX_G))
        self.assert_assets(self.b, store.MAX_G)
        self.assert_ledger(17 * store.MAX_G)


class Custody(GuildTest):
    history_days = 20
    policy = dict(daily_g=4000, unclaimed_cap_g=4000)

    def mint(self):
        self.now = epoch_ms(self.now) + DAY_MS
        self.call(self.a, 'claim-ubi', dict(amount_g=1), 'tools')
        return self.call(self.a, 'create-object')

    def test_invitation_requires_the_daily_rate_and_actual_creation_cost(self):
        for change, error in (("json_remove(result,'$.invite_days')", 'invite rate'),
                              ("json_set(result,'$.invite_days',1)", 'invite rate'),
                              ("json_set(result,'$.cost_g',12001)", 'invite cost')):
            with self.subTest(change=change), store.connect(self.path) as db:
                db.execute('BEGIN')
                db.execute('DROP TRIGGER immutable_events_update')
                db.execute(f'UPDATE events SET result={change} WHERE action=?', (codes.ACTION['invite'],))
                with self.assertRaisesRegex(audit.AuditError, error):
                    audit.verify(db)
                db.rollback()

    def test_an_unknown_act_cannot_borrow_a_signature_or_system_authority(self):
        for source, action in (('join', 21), ('create-subject', 1)):
            with self.subTest(source=source), store.connect(self.path) as db:
                db.execute('BEGIN')
                insert = '''INSERT INTO events SELECT NULL,?,actor,credential_id,?,receipt_id,step+1,object_id,
                            created_at,result FROM events WHERE action=? LIMIT 1'''
                args = store.uid(db), action, codes.ACTION[source]
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(insert, args)
                db.execute('PRAGMA ignore_check_constraints=ON')
                db.execute(insert, args)
                with self.assertRaisesRegex(audit.AuditError, 'unknown event action'):
                    audit.verify(db)
                db.rollback()


    def test_identifying_an_object_neither_moves_it_nor_reveals_custody(self):
        args = {}
        item = self.mint()
        obj = dict(object_id=item['object_id'])
        self.assertEqual(item, self.call(self.a, 'create-object', args))
        identity = self.read(self.b, 'object', **obj)
        self.assertEqual(identity, {k: item[k] for k in ('node_id', 'guild_id', 'currency', 'policy', 'object_id', 'mark')})
        self.reject('forbidden', self.b, 'take-object', obj)
        self.reject('invalid_fields', self.a, 'create-object', dict(mark='Z' + item['mark'][1:]), 'bind')
        code = invite_code()
        deposit = self.call(self.a, 'invite', dict(invite_hash=digest(code), **obj, source_id=self.seed))
        self.assertEqual(deposit['mark'], item['mark'])
        self.assertEqual(self.read(self.b, 'object', **obj), identity)
        self.assertNotIn(item['mark'], [o['mark'] for o in self.read(self.b, 'objects', hall=True)['items']])
        received = self.call(self.c, 'join', dict(invite=code))
        self.assertEqual(received['mark'], item['mark'])
        self.assertEqual(self.read(self.c, 'objects')['items'][0]['mark'], item['mark'])
        self.assertEqual(self.read(self.a, 'object', **obj), identity)
        self.assert_ledger(80001)

    def test_only_unclaimed_time_can_fill_up(self):
        self.assert_assets(self.b, 0)
        self.assertFalse(self.read(self.b, 'history')['items'])
        self.now = '2040-01-02T03:04:05.000+00:00'
        self.assertEqual(self.read(self.b, 'ubi')['stopped_by'], ['unclaimed_cap'])
        self.call(self.b, 'claim-ubi', dict(amount_g=3500))
        self.assert_assets(self.b, 3500, pending=500)
        self.now = '2040-01-02T15:04:05.000+00:00'
        self.assert_assets(self.b, 3500, pending=2500)
        self.call(self.b, 'claim-ubi', dict(amount_g=2500), 'again')
        self.assert_assets(self.b, 6000)
        self.assert_ledger(86000)

    def test_hall_competition_and_deposit_are_exclusive(self):
        source = dict(source_id=self.seed)
        obj = dict(object_id=self.seed)
        self.put(self.a, obj)
        results = self.race((self.a, 'take-object', obj), (self.b, 'take-object', obj))
        self.assertEqual(results.count('forbidden'), 1)
        winner, other = (self.b, self.a) if results[0] == 'forbidden' else (self.a, self.b)
        self.reject('forbidden', other, 'deposit-g', dict(**obj, amount_g=1))
        code = invite_code()
        request = dict(invite_hash=digest(code), **obj, **source)
        letter = self.call(winner, 'invite', request)
        self.assertEqual(letter['cost_g'], 12000)
        self.reject('forbidden', winner, 'deposit-g', dict(**obj, amount_g=1))
        self.reject('forbidden', other, 'take-object', obj, 'again')
        joined = self.call(self.c, 'join', dict(invite=code))
        self.assertEqual(joined['object_id'], self.seed)
        self.assert_assets(self.c, 0)
        self.reject('insufficient_funds', self.c, 'create-object')
        self.assertEqual(self.call(winner, 'invite', request), letter)
        self.assertEqual(self.read(self.c, 'object', **obj)['held']['available_g'], 33999 - 24000)
        self.assert_ledger(80000)


    def test_handoff_keeps_guarantees_and_refunds_with_the_object(self):
        bob = self.read(self.b, 'me')['member_id']
        work = self.call(self.b, 'make-promise', dict(statement='make a map'))['promise_id']
        child = self.mint()['object_id']
        self.call(self.a, 'deposit-g', dict(amount_g=23, object_id=child, source_id=self.seed))
        terms = dict(work_id=work, statement='for the map', recipient_id=bob, reviewer_ids=[bob],
                     duration_seconds=60, amount_g=10, source_id=child)
        paid = self.call(self.a, 'back-promise', dict(terms, eternity_g=2))['promise_id']
        self.call(self.a, 'back-promise', dict(terms, eternity_g=1), 'second')
        self.assertEqual(self.read(self.a, 'object', object_id=child)['held']['escrow_g'], 20)
        self.assert_assets(self.a, 0, pending=3999)
        self.call(self.a, 'give-object', dict(object_id=child, member_id=bob))
        self.reject('forbidden', self.a, 'back-promise', terms, 'late')
        delivery = self.call(self.b, 'fulfil-promise', dict(promise_id=work, body='map'))
        self.call(self.b, 'confirm-delivery', dict(delivery_id=delivery['event_id'], promise_ids=[paid]))
        self.assert_assets(self.b, 10, pending=4000)
        self.now += 60000
        self.assertEqual(self.call(self.a, 'scan'), 1)
        self.assertEqual(self.call(self.a, 'scan'), 0)
        self.assertEqual(self.read(self.b, 'object', object_id=child)['held']['available_g'], 10)
        history = self.read(self.b, 'history', object_id=child)['items']
        self.assertEqual([t['kind'] for t in history], ['release', 'honour', 'reserve', 'eternity', 'reserve', 'eternity', 'eternity', 'deposit'])
        self.assertNotIn('held', self.read(self.a, 'object', object_id=child))
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 10)
        self.assert_ledger(80001)
        with store.connect(self.path) as db:
            db.execute('UPDATE custody SET holder=NULL,space_id=(SELECT host_u FROM setting) WHERE id=?', (int(child, 16),))
        with self.assertRaisesRegex(audit.AuditError, 'custody'):
            self.assert_ledger(80001)
