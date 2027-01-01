"""One round, many directions. Only the spender authorizes a debit."""
import asyncio
import sqlite3

from cryptography.hazmat.primitives.asymmetric import mldsa

from yonder import audit, economy, identity, server, store
from yonder.common import DAY_MS, epoch_ms
from . import test_transport
from .guild import GuildTest, key_hash


def authorize(quote):
    return dict(revision_id=quote['revision_id'], amount_g=quote['cost_g'])


class CollectiveWill(GuildTest):
    def setUp(self):
        super().setUp()
        self.target = self.read(self.b, 'me')['member_id']
        self.ref = dict(member_id=self.target)

    def fund(self, *others):
        for actor in others:
            self.call(actor, 'join', self.invitation())
        self.now = epoch_ms(self.now) + 5 * DAY_MS
        for actor in (self.a, self.b, *others):
            self.call(actor, 'claim-ubi', dict(amount_g=50))

    def check(self, net, people, cost):
        state = self.read(self.b, 'accusations', with_account=True)
        self.assertEqual((state['net_g'], state['net_people'], state['cost_g']), (net, people, cost))
        self.assertEqual(state['restricted'], bool(cost))
        if not cost:
            self.assertEqual((state['accusers'], state['supporters'], state['revision_id'], state['round_id']),
                             (0, 0, None, None))
        with store.connect(self.path, readonly=True) as db:
            self.assertEqual(economy.restricted_by_accusations(db, int(self.target, 16)), bool(cost))
        return state

    def test_four_voices_of_support(self):
        # 木棉 is B. 青豆、橙皮、小麦 spend ten each; 十七、枇杷 and two more spend two each.
        third, *supporters = [key_hash() for _ in range(5)]
        self.fund(self.c, third, *supporters)
        accusation = dict(self.ref, amount_g=10)
        support = dict(self.ref, amount_g=2)
        self.reject('no_accusations', supporters[0], 'support', support)
        for who, expected in zip((self.a, self.c, third), [(10, 1, 5), (20, 2, 20), (30, 3, 60)]):
            receipt = self.call(who, 'accuse', accusation)
            self.check(*expected)
        self.reject('restricted', self.b, 'send', dict(public=True, body='大厅'))
        msg = self.call(self.a, 'send', dict(self.ref, body='还好吗？'))['message_id']
        self.assertEqual(self.read(self.b, 'message', message_id=msg)['body'], '还好吗？')
        self.call(self.b, 'make-eternal', dict(use_id=msg, cost_g=1))
        self.call(self.b, 'accuse', dict(member_id=self.read(self.a, 'me')['member_id'], amount_g=2))
        for who, expected in zip(supporters, [(28, 2, 28), (26, 1, 13), (24, 0, 12), (0, 0, 0)]):
            last = self.call(who, 'support', support)
            self.check(*expected)
            self.assertEqual(self.read(who, 'wallet')['available_g'], 48)
        self.assertEqual(last['ended_by'], 'people')
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 47)
        self.call(self.b, 'send', dict(public=True, body='大厅'))
        self.assertEqual(self.read(supporters[0], 'my-stance', **self.ref)['my_net_g'], 0)
        self.reject('no_accusations', supporters[0], 'support', support, 'future')
        fresh = self.call(self.a, 'accuse', accusation, 'new')
        self.assertEqual(fresh['round_id'], fresh['event_id'])
        self.assertNotEqual(fresh['round_id'], last['round_id'])
        self.assertEqual(self.call(third, 'accuse', accusation), receipt)
        self.assertEqual(self.call(who, 'support', support), last)
        self.assertEqual(self.read(who, 'receipt', event_id=last['event_id']),
                         dict(last, view='accusation', action='support'))
        self.check(10, 1, 5)
        self.assert_ledger(1400)

    def test_signed_stance_and_private_evidence(self):
        self.fund(self.c)
        self.call(self.c, 'accuse', dict(self.ref, amount_g=9))
        for i, (delta, net, people, cost) in enumerate(((5, 5, 2, 14), (5, 10, 2, 19), (-4, 6, 2, 15),
                                                      (-6, 0, 1, 5), (-2, -2, 0, 4), (3, 1, 2, 10))):
            action = 'accuse' if delta > 0 else 'support'
            r = self.call(self.a, action, dict(self.ref, amount_g=abs(delta)), str(i))
            self.assertEqual(self.read(self.a, 'my-stance', **self.ref)['my_net_g'], net)
            self.check(9 + net, people, cost)
        self.assertEqual(self.read(self.a, 'wallet')['available_g'], 25)
        self.assertEqual(self.read(self.c, 'my-stance', **self.ref)['my_net_g'], 9)
        ref = dict(event_id=r['event_id'])
        for outsider in (self.b, self.c):
            self.reject('not_found', outsider, 'receipt', ref, '')
            self.assertFalse(self.read(outsider, 'history', **ref)['items'])
        self.reject('invalid_fields', self.a, 'accusations', self.ref, '')
        self.assertEqual(self.call(self.a, 'support', dict(self.ref, amount_g=10))['ended_by'], 'net_g')
        self.check(0, 0, 0)
        self.assert_ledger(1150)

    def test_only_personal_available_balance(self):
        data = dict(self.ref, amount_g=2)
        self.reject('insufficient_funds', self.a, 'accuse', data)  # Holds the funded object.
        self.reject('not_found', self.a, 'accuse', dict(data, member_id=self.seed))
        for action in ('accuse', 'support'):
            self.reject('self_target', self.b, action, data)
            self.reject('invalid_amount', self.a, action, dict(data, amount_g=11))
            for value in (1, True, 2.5):
                self.reject('invalid_fields', self.a, action, dict(data, amount_g=value))
            self.reject('invalid_fields', self.a, action, dict(data, source_id=self.seed))
        self.fund()
        work = self.call(self.a, 'make-promise', dict(statement='等风来'))
        who = self.read(self.a, 'me')['member_id']
        self.call(self.b, 'back-promise', dict(eternity_g=2, work_id=work['promise_id'], recipient_id=who, reviewer_ids=[self.target],
                                              amount_g=47, duration_seconds=60, statement='同行'))
        self.call(self.a, 'accuse', dict(data, amount_g=3))
        state = self.check(3, 1, 2)
        self.assertEqual(state['wallet'], dict(available_g=1, escrow_g=47))
        self.reject('insufficient_funds', self.b, 'clear-accusations', authorize(state))
        self.assertEqual(self.check(3, 1, 2), state)
        self.assert_ledger(1100)

    def test_exact_authorization_and_races(self):
        self.fund(self.c)
        data = dict(self.ref, amount_g=5)
        op = (self.a, 'accuse', data)
        first, retry = self.race(op, op)
        self.assertEqual(first, retry)
        self.reject('idempotency_conflict', self.a, 'accuse', dict(data, amount_g=6))
        old = authorize(self.check(5, 1, 3))
        self.call(self.c, 'accuse', data)
        self.reject('state_changed', self.b, 'clear-accusations', old)
        self.call(self.c, 'support', data)
        same_price = authorize(self.check(5, 1, 3))
        self.reject('state_changed', self.b, 'clear-accusations', old)
        self.reject('state_changed', self.b, 'clear-accusations', dict(same_price, amount_g=4))
        self.reject('state_changed', self.a, 'clear-accusations', same_price)
        self.reject('invalid_fields', self.a, 'clear-accusations', dict(same_price, **self.ref))
        clear = self.b, 'clear-accusations', same_price
        results = self.race((*clear, 'left'), (*clear, 'right'))
        self.assertEqual(results.count('state_changed'), 1)
        key = 'right' if results[0] == 'state_changed' else 'left'
        paid = self.call(*clear, key)
        self.assertIn(paid, results)
        self.assertEqual(paid['ended_by'], 'paid')
        self.check(0, 0, 0)
        self.call(*op, 'new')
        self.reject('state_changed', *clear, 'stale')
        self.assertEqual(self.call(*clear, key), paid)
        self.check(5, 1, 3)
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 47)
        self.assertEqual(self.read(self.a, 'wallet')['available_g'], 40)
        self.assert_ledger(1150)

    def test_concurrent_support_ends_on_g_before_people(self):
        first, second = key_hash(), key_hash()
        self.fund(self.c, first, second)
        for who in (self.a, self.c):
            self.call(who, 'accuse', dict(self.ref, amount_g=3))
        # A single supporter can exhaust G with two accusers still present.
        self.assertEqual(self.call(first, 'support', dict(self.ref, amount_g=7))['ended_by'], 'net_g')
        self.check(0, 0, 0)
        for who in (self.a, self.c):
            self.call(who, 'accuse', dict(self.ref, amount_g=5), 'again')
        replies = self.race(*((who, 'support', dict(self.ref, amount_g=2), 'again') for who in (first, second)))
        self.assertEqual(sorted(r['after']['net_g'] for r in replies), [6, 8])
        self.check(6, 0, 3)
        self.assert_ledger(1250)

    def test_support_and_clear_compete_for_one_round(self):
        peer = key_hash()
        self.fund(self.c, peer)
        self.call(self.a, 'accuse', dict(self.ref, amount_g=3))
        payment = authorize(self.check(3, 1, 2))
        results = self.race((self.b, 'clear-accusations', payment),
                            *((who, 'support', dict(self.ref, amount_g=4)) for who in (peer, self.c)))
        winner, = [r for r in results if isinstance(r, dict)]
        paid = winner['ended_by'] == 'paid'
        self.assertEqual(results.count('no_accusations'), 1 + paid)
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 48 if paid else 50)
        self.assertEqual(sum(self.read(w, 'wallet')['available_g'] for w in (peer, self.c)), 100 if paid else 96)
        self.check(0, 0, 0)
        self.assert_ledger(1200)

    def test_audit_rejects_forged_state_authority_and_destination(self):
        self.fund()
        self.call(self.a, 'accuse', dict(self.ref, amount_g=2))
        self.call(self.b, 'clear-accusations', authorize(self.check(2, 1, 1)))
        self.assert_ledger(1100)
        with store.connect(self.path) as db:
            for table, change in [('events', "result=json_set(result,'$.after.cost_g',0) WHERE action=141"),
                                  ('receipts', 'request_hash=zeroblob(32) WHERE action=143'),
                                  ('transfers', 'destination=2 WHERE kind=22')]:
                db.execute('BEGIN')
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(f'UPDATE {table} SET {change}')
                db.execute(f'DROP TRIGGER immutable_{table}_UPDATE')
                db.execute('PRAGMA ignore_check_constraints=ON')
                db.execute(f'UPDATE {table} SET {change}')
                with self.assertRaises(audit.AuditError):
                    audit.verify(db)
                db.rollback()


class DailyMinimum(GuildTest):
    policy = dict(daily_g=1)

    def test_no_legal_amount(self):
        for action in ('accuse', 'support'):
            self.reject('ubi_below_minimum', self.a, action,
                        dict(member_id=self.read(self.b, 'me')['member_id'], amount_g=2))
        self.assertEqual(self.read(self.a, 'ubi')['daily_g'], 1)


class LargeRound(GuildTest):
    history_days = 16
    policy = dict(daily_g=store.MAX_G // 4, unclaimed_cap_g=store.MAX_G)

    def test_one_authorization_across_posting_limit(self):
        unit = self.policy['daily_g']
        target = self.read(self.b, 'me')['member_id']
        for i in range(9):
            self.now = epoch_ms(self.now) + DAY_MS
            self.call(self.a, 'claim-ubi', dict(amount_g=unit), str(i))
            self.call(self.a, 'accuse', dict(member_id=target, amount_g=unit), f'accuse:{i}')
        quote = authorize(self.read(self.b, 'accusations'))
        self.assertEqual(quote['amount_g'], 9 * unit // 2)
        self.call(self.b, 'claim-ubi', dict(amount_g=store.MAX_G))
        clear = self.b, 'clear-accusations', quote
        self.reject('insufficient_funds', *clear)
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], store.MAX_G)
        self.now += DAY_MS
        self.call(self.b, 'claim-ubi', dict(amount_g=unit), 'more')
        result = self.call(*clear)
        self.assertEqual(self.call(*clear), result)
        rows = self.read(self.b, 'history', event_id=result['event_id'])
        self.assertEqual(rows['event_totals']['available_delta_g'], -quote['amount_g'])
        self.assertTrue(all(r['destination_kind'] == 'USED' and r['source'] == target for r in rows['items']))
        self.assert_ledger(30 * unit)


class Restart(GuildTest):
    now = '2020-01-01T00:00:00+00:00'

    def test_signed_http_retry_across_server_restart(self):
        signer = test_transport.Transport()
        signer.key = mldsa.MLDSA65PrivateKey.generate()
        actor = identity.fingerprint(signer.key.public_key())
        self.call(actor, 'join', self.invitation())
        self.now = epoch_ms(self.now) + DAY_MS
        self.call(actor, 'claim-ubi', dict(amount_g=10))
        target = self.read(self.b, 'me')['member_id']
        args = 'accuse', dict(member_id=target, amount_g=7), 'once'
        for i in range(2):
            signer.plain = server.GuildServer(self.path)
            try:
                status, receipt = asyncio.run(signer.post(*args))
                self.assertEqual(status, 200)
                if not i:
                    prior = receipt
                else:
                    self.assertEqual(prior, receipt)
            finally:
                signer.plain.worker.shutdown()
        state = self.read(self.b, 'accusations')
        self.assertEqual(state['revision_id'], prior['event_id'])
        self.assertEqual(state['cost_g'], 4)
        self.assertEqual(self.read(actor, 'wallet')['available_g'], 3)
        self.assert_ledger(1010)
