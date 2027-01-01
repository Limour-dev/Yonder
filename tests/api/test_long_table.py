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
        self.reject('insufficient_funds', self.a, 'invite', request)
        self.assert_assets(self.a, 3 * store.MAX_G)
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

    def test_a_letter_is_neither_the_hall_nor_a_second_copy(self):
        self.call(self.c, 'join', self.invitation())
        peer = self.read(self.b, 'me')['member_id']
        star = self.mint()
        body = '星星 \0{' + star['mark'] + '}'
        data = dict(member_id=peer, body=body, object_ids=[star['object_id'], self.seed])
        other = self.read(self.b, 'objects')['items'][0]['object_id']
        self.reject('forbidden', self.a, 'send', data | dict(object_ids=[self.seed, other]))
        self.reject('invalid_fields', self.a, 'send', data | dict(object_ids=[self.seed, self.seed]))
        self.assertFalse(self.read(self.b, 'messages', mailbox=True)['items'])
        sent = self.call(self.a, 'send', data)
        mid = dict(message_id=sent['message_id'])
        cargo = dict(object_id=self.seed)
        self.assertEqual(sent['object_ids'], data['object_ids'])
        self.assertTrue(set(sent['object_ids']).isdisjoint(o['object_id'] for o in self.read(self.a, 'objects', hall=True)['items']))
        self.reject('forbidden', self.b, 'take-object', cargo)
        self.reject('forbidden', self.a, 'take-object', cargo | mid)
        self.reject('forbidden', self.c, 'take-object', cargo | mid)
        self.reject('forbidden', self.a, 'deposit-g', dict(object_id=self.seed, amount_g=1), 'late')
        self.reject('unknown_action', self.a, 'withdraw-message', mid)
        self.call(self.b, 'read-chat', dict(message_ids=[mid['message_id']]))
        for reader in self.a, self.b:
            original = self.read(reader, 'message', **mid)
            self.assertEqual(original['body'], body)
            item, stamp = original['attachments']
            self.assertEqual(item, dict(object_id=star['object_id'], mark=star['mark'], taken=False))
            self.assertNotIn('available_g', stamp)
            self.assertFalse(stamp['taken'])
        self.assert_ledger(80001)
        self.call(self.b, 'send', dict(room_id=sent['room_id'], body=body))
        self.assertNotIn('attachments', self.read(self.a, 'messages', mailbox=True)['items'][0])
        taken = self.call(self.b, 'take-object', cargo | mid, 'cargo')
        parcel = self.read(self.a, 'receipt', event_id=sent['event_id'])
        self.assertEqual((parcel['view'], parcel['object_ids']), ('parcel', data['object_ids']))
        self.assertNotIn('body', parcel)
        self.reject('not_found', self.b, 'receipt', dict(event_id=sent['event_id']), '')
        collected = self.read(self.b, 'receipt', event_id=taken['event_id'])
        self.assertEqual(collected['message_id'], sent['message_id'])
        self.assertNotIn('space_id', collected)
        self.reject('not_found', self.a, 'receipt', dict(event_id=taken['event_id']), '')
        self.assertGreater(self.read(self.b, 'object', **cargo)['held']['available_g'], 0)
        take = dict(object_id=star['object_id'], **mid)
        results = self.race(*[(self.b, 'take-object', take, key) for key in ('once', 'twice')])
        self.assertEqual(results.count('forbidden'), 1)
        self.call(self.b, 'place-object', dict(object_id=star['object_id']))
        self.assertEqual(self.call(self.a, 'send', data), sent)
        self.assertEqual(self.read(self.a, 'objects', hall=True)['items'][0]['object_id'], star['object_id'])
        for reader in self.a, self.b:
            after = self.read(reader, 'message', **mid)
            self.assertEqual(after['body'], body)
            self.assertEqual(after['attachments'], [a | dict(taken=True) for a in (item, stamp)])
        self.assert_ledger(80001)
        with store.connect(self.path) as db:
            db.execute("""UPDATE deliveries SET header=json_set(header,'$.parcel.member_id',1)
                          WHERE message_id=?""", (int(mid['message_id'], 16),))
        with self.assertRaisesRegex(audit.AuditError, 'mail request'):
            self.assert_ledger(80001)

    def test_old_letters_do_not_disclose_current_balances(self):
        peer = self.read(self.b, 'me')['member_id']
        star = self.mint()['object_id']
        sent = self.call(self.a, 'send', dict(member_id=peer, body='a star', object_ids=[star]))
        mid = dict(message_id=sent['message_id'])
        self.call(self.b, 'take-object', dict(object_id=star, **mid))
        self.now = '2030-01-03T03:04:05.000+00:00'
        self.call(self.b, 'claim-ubi', dict(amount_g=1))
        self.call(self.b, 'deposit-g', dict(object_id=star, amount_g=1))
        self.assertNotIn('available_g', self.read(self.a, 'message', **mid)['attachments'][0])
        reply = self.call(self.b, 'send', dict(room_id=sent['room_id'], body='return', object_ids=[star]))
        self.assertNotIn('available_g', self.read(self.a, 'message', message_id=reply['message_id'])['attachments'][0])
        self.assert_ledger(80002)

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
        self.call(self.a, 'place-object', obj)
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

    def test_personal_creation_and_return_after_decline(self):
        for day in (3, 4, 5, 6):
            self.now = f'2030-01-{day:02}T03:04:05.000+00:00'
            self.call(self.b, 'claim-ubi', dict(amount_g=4000 if day < 6 else 3), str(day))
        obj = self.call(self.b, 'create-object')['object_id']
        self.reject('insufficient_funds', self.b, 'deposit-g', dict(object_id=obj, amount_g=12003))
        self.assert_assets(self.b, 12002, pending=3997)
        self.call(self.b, 'deposit-g', dict(object_id=obj, amount_g=12001))
        self.assert_assets(self.b, 1, pending=3997)
        code = invite_code()
        args = dict(invite_hash=digest(code), description_hash=digest('letter'), source_id=obj)
        issued = self.call(self.b, 'invite', args)
        self.assertEqual(issued['cost_g'], 12001)
        self.call(self.c, 'decline-invite', dict(invite=code, description_hash=args['description_hash'],
                  invite_id=issued['invite_id'], issuer=self.read(self.b, 'me')['member_id']))
        self.assertEqual(self.read(self.b, 'objects')['items'][0]['object_id'], issued['object_id'])
        self.reject('invalid_invite', self.c, 'join', dict(invite=code))
        self.assertEqual(self.read(self.b, 'object', object_id=obj)['held']['available_g'], 1)
        self.assert_ledger(92003)

    def test_handoff_keeps_guarantees_and_refunds_with_the_object(self):
        bob = self.read(self.b, 'me')['member_id']
        work = self.call(self.b, 'make-promise', dict(statement='make a map'))['promise_id']
        child = self.mint()['object_id']
        self.call(self.a, 'deposit-g', dict(amount_g=20, object_id=child, source_id=self.seed))
        terms = dict(work_id=work, statement='for the map', recipient_id=bob, reviewer_ids=[bob],
                     duration_seconds=60, amount_g=10, source_id=child)
        paid = self.call(self.a, 'back-promise', terms)['promise_id']
        self.call(self.a, 'back-promise', terms, 'second')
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
        history = self.read(self.a, 'history')['items'][:5]
        self.assertEqual([t['kind'] for t in history], ['release', 'honour', 'reserve', 'reserve', 'deposit'])
        self.assertNotIn('held', self.read(self.a, 'object', object_id=child))
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 10)
        self.assert_ledger(80001)
        with store.connect(self.path) as db:
            db.execute('UPDATE custody SET holder=NULL,space_id=(SELECT entry_s FROM setting) WHERE id=?', (int(child, 16),))
        with self.assertRaisesRegex(audit.AuditError, 'custody'):
            self.assert_ledger(80001)
