"""Ledger and identity invariants independent of how residents collaborate."""
import sqlite3
from unittest.mock import patch

from .guild import GuildTest, NOW, key_hash
from yonder import audit, income, service, store
from yonder.common import DAY_MS, digest
from yonder.secret_files import invite_code
from yonder.genesis import initialize
from yonder.store import connect


class Issuance(GuildTest):
    policy = dict(public_fund_g=100000)

    def test_claim_once_and_keep_fractional_income(self):
        self.now = '2030-01-03T09:04:05.000+00:00'  # 30 hours after joining
        claim = (self.a, 'claim-ubi', dict(amount_g=10))
        receipt = self.call(*claim)
        self.assertEqual(self.call(*claim), receipt)
        self.assert_assets(self.a, 10, pending=2, remainder=DAY_MS // 2)
        self.now = '2030-02-02T03:04:05.000+00:00'
        self.assert_assets(self.b, 0, pending=300)
        self.assert_ledger(100010)

    def test_balanced_transfers_cannot_hide_an_early_claim(self):
        # Simulate a faulty projection authorizing issuance one millisecond early.
        self.now = '2030-01-02T05:28:04.999+00:00'
        with patch.object(income, 'status', return_value=dict(pending_g=1)):
            self.call(self.b, 'claim-ubi', dict(amount_g=1))
        self.now = '2030-01-04T03:04:05.000+00:00'
        self.call(self.a, 'claim-ubi', dict(amount_g=1))
        with self.assertRaisesRegex(audit.AuditError, 'unearned basic income'):
            self.assert_ledger(100002)

    def test_audit_detects_missing_fractional_accrual(self):
        self.now = '2030-01-02T04:16:05.000+00:00'
        self.call(self.a, 'make-promise', dict(statement='research'))
        original = income.status

        def rounded(*args):
            return dict(original(*args), pending_remainder=0)

        with patch.object(income, 'status', rounded):
            with self.assertRaisesRegex(audit.AuditError, 'basic income projection'):
                self.assert_ledger(100000)


class Operations(GuildTest):
    def test_repeated_query_keeps_options_but_refreshes_the_snapshot(self):
        intent = service.Intent(self.a, 'ubi', dict(with_account=True))

        def snapshot():
            return service.execute(self.path, intent, clock=lambda: self.now)

        self.assertEqual(snapshot()['wallet']['available_g'], 0)
        self.now = '2030-01-03T03:04:05.000+00:00'
        self.assertEqual(snapshot()['pending_g'], 10)
        self.call(self.a, 'claim-ubi', dict(amount_g=10))
        self.assertEqual(snapshot()['wallet']['available_g'], 10)
        self.assertEqual(intent.data, dict(with_account=True))

    def test_three_days_pay_for_admission_but_not_a_new_letter(self):
        self.now = '2030-01-05T03:04:05.000+00:00'
        info = self.read(self.b, 'ubi')
        self.assertEqual((info['pending_g'], info['invite_g'], info['create_g']), (30, 30, 1))
        self.call(self.b, 'claim-ubi', dict(amount_g=30))
        obj, = self.read(self.b, 'objects')['items']
        request = dict(invite_hash=digest(invite_code()))
        self.reject('insufficient_funds', self.b, 'invite', request)
        self.assert_assets(self.b, 30)
        issued = self.call(self.b, 'invite', request | dict(object_id=obj['object_id']))
        self.assertEqual(issued['cost_g'], 30)
        self.call(self.b, 'revoke-invite', dict(invite_id=issued['invite_id']))
        self.assert_assets(self.b, 0)
        self.assertEqual(self.read(self.b, 'objects')['items'], [obj])
        self.assert_ledger(1030)

    def test_contact_without_membership(self):
        offer = invite_code()
        officer, host = (self.read(who, 'me')['member_id'] for who in (self.a, self.b))
        hashes = dict(invite_hash=digest(offer), description_hash=digest('map'))
        self.reject('insufficient_funds', self.b, 'invite', hashes)
        ref = self.call(self.b, 'introduce', hashes)['invite_id']
        receipt = self.read(self.c, 'invitation', **hashes)
        self.assertFalse(receipt['admission'])
        self.reject('unauthorized', self.c, 'me')
        meet = dict(invite=offer, invite_id=ref, issuer=host, description_hash=hashes['description_hash'])
        self.reject('invalid_invite', self.c, 'meet', dict(meet, issuer=officer))
        self.reject('forbidden', self.c, 'join', dict(invite=offer))
        visitor = self.call(self.c, 'meet', meet)['member_id']
        self.assertEqual(self.call(self.c, 'meet', meet)['member_id'], visitor)
        self.assertTrue(self.read(self.c, 'me')['visitor'])
        self.reject('invalid_invite', key_hash(), 'meet', meet)
        self.reject('forbidden', self.c, 'claim-ubi', dict(amount_g=1))
        for action in ('wallet', 'people', 'lobby', 'messages'):
            self.reject('forbidden', self.c, action)
        self.reject('forbidden', self.c, 'send', dict(member_id=officer, body='no'))
        self.reject('forbidden', self.c, 'send', dict(public=True, body='no'))
        self.reject('forbidden', self.c, 'send', dict(describe='self', body='no'))
        self.reject('forbidden', self.c, 'send', dict(describe=self.seed, body='no'))
        self.reject('forbidden', self.c, 'send', dict(space_id=self.seed, version=1, body='no'))
        self.reject('invalid_members', self.a, 'send', dict(member_id=visitor, body='no'))
        first = self.call(self.c, 'send', dict(member_id=host, body='hello'))
        card = self.read(self.b, 'profile', member_id=visitor)
        self.assertTrue(card['private_contact'])
        self.assertEqual(card['dm_room_id'], first['room_id'])
        self.assertEqual(self.read(self.c, 'profile', member_id=host)['dm_room_id'], first['room_id'])
        self.call(self.c, 'block', dict(member_id=host))
        with self.assertRaises(store.Problem):
            self.call(self.b, 'send', dict(room_id=first['room_id'], body='no'))
        self.call(self.c, 'unblock', dict(member_id=host))
        frame = f"\0{{M:{first['node_id']}:{first['guild_id']}:{first['message_id']}}}"
        second = self.call(self.b, 'send', dict(room_id=first['room_id'], body='Re: ' + frame), 'reply')
        matching = self.read(self.c, 'messages', replies_to=first['message_id'], headers_only=True)['items']
        self.assertEqual([item['message_id'] for item in matching], [second['message_id']])
        self.assertNotIn('body', matching[0])
        window = self.read(self.c, 'message-context', message_id=first['message_id'])
        self.assertEqual([m['message_id'] for m in window['items']], [first['message_id'], second['message_id']])
        public = self.call(self.a, 'send', dict(public=True, body='members only'))
        self.reject('forbidden', self.c, 'message-context', dict(message_id=public['message_id']), '')
        self.assertEqual(self.call(self.c, 'join', self.invitation())['member_id'], visitor)
        self.assertEqual(self.call(self.b, 'send', dict(member_id=visitor, body='yes'))['room_id'], first['room_id'])
        self.assertEqual(self.read(self.c, 'message', message_id=first['message_id'])['body'], 'hello')

        self.assert_ledger(1000)

    def test_issuer_only_invite_status_and_revocation(self):
        code = invite_code()
        data = dict(invite_hash=digest(code), seal_id=self.seed)
        issued = self.call(self.a, 'invite', data)
        ref = {'invite_id': issued['invite_id']}
        self.assertEqual(self.read(self.b, 'invites')['items'], [])
        self.reject('not_found', self.b, 'revoke-invite', ref)
        self.reject('unauthorized', self.c, 'revoke-invite', ref)
        self.reject('invalid_key', self.a, 'revoke-invite', ref, '')
        self.reject('invalid_fields', self.a, 'revoke-invite', {'invite_id': code})
        with connect(self.path) as db:
            bootstrap = db.execute('SELECT id FROM invites WHERE issuer IS NULL').fetchone()[0]
        self.reject('not_found', self.a, 'revoke-invite', {'invite_id': f'{bootstrap:016x}'})
        unused, used = self.call(self.a, 'invites', {})['items']
        self.assertEqual(unused, ref | {'state': 'unused', 'created_at': NOW, 'seq': unused['seq']})
        self.assertEqual(used['state'], 'used')
        self.reject('invite_unavailable', self.a, 'revoke-invite', {'invite_id': used['invite_id']})
        receipts = self.race(*[(self.a, 'revoke-invite', ref)] * 3)
        self.assertEqual(len({r['event_id'] for r in receipts}), 1)
        self.assertEqual(receipts[0]['invite_id'], ref['invite_id'])
        self.reject('idempotency_conflict', self.a, 'revoke-invite', {'invite_id': used['invite_id']})
        self.reject('invite_unavailable', self.a, 'revoke-invite', ref, 'again')
        self.assertEqual(self.call(self.a, 'invite', data), issued)
        self.reject('duplicate_invite', self.a, 'invite', data, 'again')
        self.reject('invalid_invite', self.c, 'join', {'invite': code, 'name': 'C'})
        self.reject('unauthorized', self.c, 'me')
        self.assert_assets(self.b, 0)
        self.assert_ledger(1000)

    def test_join_and_revoke_have_one_winner(self):
        pending = self.invitation()
        item = self.call(self.a, 'invites', {})['items'][0]
        ref = {'invite_id': item['invite_id']}
        joined, revoked = self.race((self.c, 'join', pending), (self.a, 'revoke-invite', ref))
        state = self.call(self.a, 'invites', {})['items'][0]['state']
        if state == 'used':
            self.assertEqual(revoked, 'invite_unavailable')
            self.assertEqual(joined, self.call(self.c, 'join', pending))
            self.assert_ledger(1000)
        else:
            self.assertEqual(state, 'revoked')
            self.assertEqual(joined, 'invalid_invite')
            self.assertEqual(revoked, self.call(self.a, 'revoke-invite', ref))
            self.assert_ledger(1000)

    def test_refuse_unrecognized_database(self):
        for field, error in (('SCHEMA_VERSION', 'unsupported schema'),
                             ('CONTRACT_RULES', 'unsupported guild rules'),
                             ('INCOME_POLICY', 'unsupported guild rules')):
            with self.subTest(field=field), patch.object(store, field, -1):
                with self.assertRaisesRegex(ValueError, error):
                    self.call(self.a, 'me')

    def test_genesis_racing_join_and_immutable_records(self):
        with self.assertRaises(FileExistsError):
            initialize(self.path)
        self.reject('invalid_invite', self.c, 'join', dict(invite=self.root, name='C'))
        self.reject('insufficient_funds', self.b, 'invite', {'invite_hash': digest('code')})
        invite = self.invitation()
        results = self.race(*[(key_hash(), 'join', invite) for _ in range(5)])
        self.assertEqual(results.count('invalid_invite'), 4)
        self.assertEqual(self.call(self.b, 'me')['joined_at'], NOW)
        with connect(self.path) as db:
            for sql in ('DELETE FROM events', 'UPDATE transfers SET amount_g=999'):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
            self.assertEqual(db.execute('SELECT count(*) FROM members').fetchone()[0], 3)
            dump = '\n'.join(db.iterdump())
            for secret in (invite['invite'], self.root):
                self.assertNotIn(secret, dump)
        self.assert_ledger(1000)

    def test_concurrent_identical_retries_and_no_overdraft(self):
        self.now = '2030-01-03T03:04:05.000+00:00'
        claim = (self.a, 'claim-ubi', dict(amount_g=5))
        results = self.race(*[claim] * 4)
        self.assertEqual(len({r['event_id'] for r in results}), 1)
        results = self.race(*[(*claim, str(i)) for i in range(4)])
        self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
        self.assert_assets(self.a, 10)
        self.assert_ledger(1010)
