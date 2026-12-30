"""Time, possession and promises survive a change of hands."""
from .guild import GuildTest
from yonder import audit, store
from yonder.common import digest
from yonder.secret_files import invite_code


class LongTable(GuildTest):
    policy = dict(public_fund_g=30, daily_g=4000, unclaimed_cap_g=4000)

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
        self.assert_ledger(6030)

    def test_table_competition_and_deposit_are_exclusive(self):
        seal = dict(seal_id=self.seed)
        obj = dict(object_id=self.seed)
        self.call(self.a, 'place-object', obj)
        results = self.race((self.a, 'take-object', obj), (self.b, 'take-object', obj))
        self.assertEqual(results.count('forbidden'), 1)
        winner, other = (self.b, self.a) if results[0] == 'forbidden' else (self.a, self.b)
        self.reject('forbidden', other, 'create-object', seal)
        code = invite_code()
        request = dict(invite_hash=digest(code), **obj, **seal)
        letter = self.call(winner, 'invite', request)
        self.assertEqual(letter['cost_g'], 2)
        self.reject('forbidden', winner, 'create-object', seal)
        self.reject('forbidden', other, 'take-object', obj, 'again')
        joined = self.call(self.c, 'join', dict(invite=code))
        self.assertEqual(joined['object_id'], self.seed)
        self.assert_assets(self.c, 0)
        self.call(self.c, 'create-object', seal)
        self.assertEqual(self.call(winner, 'invite', request), letter)
        self.assertEqual(self.read(other, 'fund', **seal)['items'][0]['available_g'], 24)
        self.assert_ledger(30)

    def test_personal_creation_and_return_after_decline(self):
        self.now = '2030-01-03T03:04:05.000+00:00'
        self.call(self.b, 'claim-ubi', dict(amount_g=5))
        self.reject('insufficient_funds', self.b, 'create-fund', dict(amount_g=5))
        self.assert_assets(self.b, 5, pending=3995)
        obj = self.call(self.b, 'create-fund', dict(amount_g=4))['object_id']
        self.assert_assets(self.b, 0, pending=3995)
        code = invite_code()
        args = dict(invite_hash=digest(code), description_hash=digest('letter'), seal_id=obj)
        issued = self.call(self.b, 'invite', args)
        self.assertEqual(issued['cost_g'], 3)
        self.call(self.c, 'decline-invite', dict(invite=code, description_hash=args['description_hash'],
                  invite_id=issued['invite_id'], issuer=self.read(self.b, 'me')['member_id']))
        self.assertEqual(self.read(self.b, 'objects')['items'][0]['object_id'], issued['object_id'])
        self.reject('invalid_invite', self.c, 'join', dict(invite=code))
        self.assertEqual(self.read(self.a, 'fund', seal_id=obj)['items'][0]['available_g'], 1)
        self.assert_ledger(35)

    def test_seal_handoff_keeps_guarantees_and_refunds_with_the_fund(self):
        bob = self.read(self.b, 'me')['member_id']
        work = self.call(self.b, 'make-promise', dict(statement='make a map'))['promise_id']
        child = self.call(self.a, 'create-fund', dict(amount_g=20, seal_id=self.seed))['object_id']
        terms = dict(work_id=work, statement='for the map', recipient_id=bob, reviewer_ids=[bob],
                     duration_seconds=60, amount_g=10, seal_id=child)
        paid = self.call(self.a, 'back-promise', terms)['promise_id']
        self.call(self.a, 'back-promise', terms, 'second')
        self.assertEqual(self.read(self.b, 'fund', seal_id=child)['items'][0]['escrow_g'], 20)
        self.assert_assets(self.a, 0)
        self.call(self.a, 'give-object', dict(object_id=child, member_id=bob))
        self.reject('forbidden', self.a, 'back-promise', terms, 'late')
        delivery = self.call(self.b, 'fulfil-promise', dict(promise_id=work, body='map'))
        self.call(self.b, 'confirm-delivery', dict(delivery_id=delivery['event_id'], promise_ids=[paid]))
        self.assert_assets(self.b, 10)
        self.now = '2030-01-02T03:05:05.000+00:00'
        self.assertEqual(self.call(self.a, 'scan'), 1)
        self.assertEqual(self.read(self.b, 'fund', seal_id=child)['items'][0]['available_g'], 10)
        history = self.read(self.a, 'fund-history', seal_id=child)['items']
        self.assertEqual([t['kind'] for t in history], ['release', 'honour', 'reserve', 'reserve', 'allocate'])
        self.reject('not_found', self.a, 'fund-history', dict(seal_id=bob))
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 10)
        self.assert_ledger(30)
        with store.connect(self.path) as db:
            db.execute('UPDATE objects SET holder=NULL WHERE id=?', (int(child, 16),))
        with self.assertRaisesRegex(audit.AuditError, 'custody'):
            self.assert_ledger(30)
