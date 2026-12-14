import concurrent.futures
from pathlib import Path
import secrets
import sqlite3
import tempfile
import threading
import unittest

from yonder.common import digest, invite_code, secret_file
from yonder.service import execute
from yonder.store import MAX_G, Problem, backup, connect, initialize

NOW = '2030-01-02T03:04:05.000000+00:00'
POST = dict(title='test', criteria='text', reward_g=500, deposit_g=100)


def token():
    return 'member_' + secrets.token_hex(32)


class GuildTest(unittest.TestCase):
    now = NOW
    rare_names = ()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'guild'
        initialize(self.path, 1000, clock=lambda: NOW, rare_names=self.rare_names)
        self.a, self.b, self.c = token(), token(), token()
        self.root = secret_file(self.path / 'root.invite', 'invite')
        self.call(self.a, 'join', dict(invite=self.root, name='same'))
        self.call(self.b, 'join', self.invitation())

    def call(self, actor, op, data=None, key='test'):
        return execute(self.path, actor, op, data or {}, key, clock=lambda: self.now)

    def invitation(self):
        code = invite_code()
        self.call(self.a, 'invite', {'invite_hash': digest(code)}, key=secrets.token_hex(8))
        return dict(invite=code)

    def reject(self, code, *args):
        with self.assertRaises(Problem) as failure:
            self.call(*args)
        self.assertEqual(failure.exception.code, code)

    def race(self, *operations):
        barrier = threading.Barrier(len(operations), timeout=5)

        def compete(args):
            barrier.wait()
            try:
                return self.call(*args)
            except Problem as error:
                return error.code

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(operations)) as pool:
            return list(pool.map(compete, operations))

    def assert_ledger(self, supply):
        with connect(self.path) as db:
            self.assertIsNone(db.execute('PRAGMA foreign_key_check').fetchone())
            balances = dict(db.execute('SELECT account,sum(delta_g) FROM entries GROUP BY account'))
            self.assertEqual(balances.pop('issuance'), -supply)
            self.assertTrue(all(value >= 0 for value in balances.values()))
            self.assertEqual(sum(balances.values()), supply)
            self.assertFalse(db.execute('''SELECT seq FROM entries GROUP BY seq
                                           HAVING sum(delta_g)!=0 OR count(*)!=2''').fetchall())


class Operations(GuildTest):
    def test_genesis_racing_join_and_immutable_records(self):
        with self.assertRaises(FileExistsError):
            initialize(self.path, 999)
        self.reject('invalid_invite', self.c, 'join', dict(invite=self.root, name='C'))
        self.reject('forbidden', self.b, 'invite', {'invite_hash': digest('code')})
        invite = self.invitation()
        results = self.race(*[(token(), 'join', invite) for _ in range(5)])
        self.assertEqual(results.count('invalid_invite'), 4)
        self.assertEqual(self.call(self.b, 'me')['joined_at'], NOW)
        with connect(self.path) as db:
            for sql in ('DELETE FROM events', 'UPDATE transfers SET amount_g=999'):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
            self.assertEqual(db.execute('SELECT count(*) FROM members').fetchone()[0], 3)
            dump = '\n'.join(db.iterdump())
            for secret in (invite['invite'], self.root, self.a, self.b):
                self.assertNotIn(secret, dump)
        self.assert_ledger(3000)

    def test_snapshot_preserves_attempt_receipt_and_immutable_records(self):
        task = {'task_id': self.call(self.a, 'post', POST)['task_id']}
        take = task | {'version': 1}
        claimed = self.call(self.b, 'take', take)
        snapshot = self.path.parent / 'snapshot'
        backup(self.path, snapshot)
        with self.assertRaises(FileExistsError):
            backup(self.path, snapshot)
        self.path = snapshot
        with connect(snapshot) as db:
            for table in ('attempts', 'transfers', 'events'):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    db.execute(f'DELETE FROM {table}')
        self.assertEqual(self.call(self.b, 'take', take), claimed)
        self.assertIsNone(self.call(self.a, 'show', task)['deadline_at'])
        ref = {'attempt_id': claimed['attempt_id']}
        self.call(self.b, 'submit', ref | {'body': 'done'})
        self.call(self.a, 'accept', ref)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assert_ledger(2000)

    def test_issuer_only_invite_status_and_revocation(self):
        code = invite_code()
        data = {'invite_hash': digest(code)}
        issued = self.call(self.a, 'invite', data)
        ref = {'invite_id': issued['invite_id']}
        self.reject('forbidden', self.b, 'invites', {'before': 0})
        self.reject('forbidden', self.b, 'revoke-invite', ref)
        self.reject('unauthorized', self.c, 'revoke-invite', ref)
        self.reject('invalid_key', self.a, 'revoke-invite', ref, '')
        self.reject('invalid_text', self.a, 'revoke-invite', {'invite_id': code})
        with connect(self.path) as db:
            bootstrap = db.execute('SELECT id FROM invites WHERE issuer IS NULL').fetchone()[0]
        self.reject('not_found', self.a, 'revoke-invite', {'invite_id': bootstrap})
        unused, used = self.call(self.a, 'invites', {'before': 0})['items']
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
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(2000)

    def test_join_and_revoke_have_one_winner(self):
        pending = self.invitation()
        item = self.call(self.a, 'invites', {'before': 0})['items'][0]
        ref = {'invite_id': item['invite_id']}
        joined, revoked = self.race((self.c, 'join', pending), (self.a, 'revoke-invite', ref))
        state = self.call(self.a, 'invites', {'before': 0})['items'][0]['state']
        if state == 'used':
            self.assertEqual(revoked, 'invite_unavailable')
            self.assertEqual(joined, self.call(self.c, 'join', pending))
            self.assert_ledger(3000)
        else:
            self.assertEqual(state, 'revoked')
            self.assertEqual(joined, 'invalid_invite')
            self.assertEqual(revoked, self.call(self.a, 'revoke-invite', ref))
            self.assert_ledger(2000)

    def test_invalid_or_unfunded_mutations_are_atomic(self):
        for bad in (True, -1, 0, 1.5, '5', MAX_G + 1, 10**100):
            self.reject('invalid_integer', self.a, 'post', POST | {'reward_g': bad})
            self.reject('invalid_integer', self.a, 'post', POST | {'deposit_g': bad})
        self.reject('invalid_key', self.a, 'post', POST, '')
        self.reject('insufficient_funds', self.a, 'post', POST | {'reward_g': 1001})
        self.assertFalse(self.call(self.a, 'list', {'before': 0})['items'])
        task = self.call(self.a, 'post', POST | {'deposit_g': 1001})['task_id']
        self.reject('insufficient_funds', self.b, 'take', dict(task_id=task, version=1))
        self.assertEqual(self.call(self.b, 'show', dict(task_id=task))['state'], 'open')
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        with connect(self.path) as db:
            self.assertIsNone(db.execute('SELECT id FROM attempts').fetchone())
            self.assertIsNone(db.execute("SELECT id FROM accounts WHERE kind='deposit'").fetchone())
        self.assert_ledger(2000)

    def test_permissions_version_and_visibility(self):
        self.reject('unauthorized', self.c, 'list', {'before': 0})
        self.call(self.c, 'join', self.invitation())
        self.reject('invalid_fields', self.c, 'wallet', {'actor': self.a})
        self.reject('invalid_fields', self.b, 'post', POST | {'time': NOW})
        task = self.call(self.b, 'post', POST)['task_id']
        take = dict(task_id=task, version=1)
        self.reject('forbidden', self.b, 'take', take)
        self.reject('state_changed', self.c, 'take', take | {'version': 2})
        ref = dict(attempt_id=self.call(self.c, 'take', take)['attempt_id'])
        self.reject('state_changed', self.b, 'accept', ref)
        deliver = ref | {'body': 'private'}
        self.reject('forbidden', self.b, 'submit', deliver)
        self.call(self.c, 'submit', deliver)
        self.reject('state_changed', self.c, 'submit', deliver, 'again')
        self.reject('forbidden', self.c, 'accept', ref)
        self.reject('forbidden', self.a, 'accept', ref)
        self.assertNotIn('submission', self.call(self.a, 'show', {'task_id': task}))
        self.assertEqual(len(self.call(self.a, 'history', {'before': 0})['items']), 1)
        credential = self.call(self.c, 'me')['credential_id']
        self.call(self.c, 'rotate', dict(credential_id=credential, replacement_hash=digest(token())))
        self.reject('unauthorized', self.c, 'submit', deliver)  # even receipt replay
        self.assert_ledger(3000)

    def test_concurrent_claim_and_release_with_rollback(self):
        self.call(self.c, 'join', self.invitation())
        task = self.call(self.a, 'post', POST)['task_id']
        take = dict(task_id=task, version=1)
        players = (self.b, self.c)
        results = self.race(*[(p, 'take', take) for p in players])
        self.assertEqual(results.count('state_changed'), 1)
        loser = results.index('state_changed')
        self.assertEqual(self.call(players[loser], 'wallet')['available_g'], 1000)
        winner = players[1 - loser]
        ref = {'attempt_id': results[1 - loser]['attempt_id']}
        self.call(winner, 'submit', ref | {'body': 'done'})
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON transfers WHEN NEW.kind='return'
                          BEGIN SELECT RAISE(ABORT,'simulate failure after pay'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(self.a, 'accept', ref)
            db.execute('DROP TRIGGER interrupt')
            self.assertIsNone(db.execute("SELECT seq FROM transfers WHERE kind='pay'").fetchone())
        self.assertEqual(self.call(winner, 'wallet')['available_g'], 900)
        self.assertEqual(self.call(self.a, 'show', {'task_id': task})['state'], 'submitted')
        results = self.race(*[(self.a, 'accept', ref, str(i)) for i in range(4)])
        self.assertEqual(results.count('state_changed'), 3)
        index = next(i for i, result in enumerate(results) if isinstance(result, dict))
        self.assertEqual(self.call(self.a, 'accept', ref, str(index)), results[index])
        self.assertEqual(self.call(winner, 'wallet')['available_g'], 1500)
        self.assert_ledger(3000)

    def test_concurrent_identical_retries_and_no_overdraft(self):
        results = self.race(*[(self.a, 'post', POST) for _ in range(4)])
        self.assertEqual(len({r['event_id'] for r in results}), 1)
        results = self.race(*[(self.a, 'post', POST, str(i)) for i in range(4)])
        self.assertEqual(results.count('insufficient_funds'), 3)
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 0)
        self.assert_ledger(2000)

    def test_pagination_and_replay_after_state_change(self):
        for i in range(21):
            self.call(self.a, 'post', POST | {'reward_g': 1}, str(i))
            self.invitation()
        for action, expected in [('list', 21), ('history', 22), ('invites', 22)]:
            first = self.call(self.a, action, {'before': 0})
            self.assertEqual(len(first['items']), 20)
            second = self.call(self.a, action, {'before': first['next_before']})
            self.assertIsNone(second['next_before'])
            seq = [x['seq'] for x in first['items'] + second['items']]
            self.assertEqual(seq, sorted(set(seq), reverse=True))
            self.assertEqual(len(seq), expected)
        post = self.call(self.a, 'post', POST | {'reward_g': 1}, '0')
        self.call(self.b, 'take', {'task_id': post['task_id'], 'version': 1})
        self.assertEqual(self.call(self.a, 'post', POST | {'reward_g': 1}, '0'), post)
        self.assert_ledger(2000)

    def test_issuance_limit_and_schema_guard(self):
        self.path = self.path.parent / 'limited'
        initialize(self.path, MAX_G)
        code = secret_file(self.path / 'root.invite', 'invite')
        self.call(self.a, 'join', {'invite': code, 'name': 'A'})
        self.reject('issuance_limit', self.b, 'join', self.invitation())
        self.reject('unauthorized', self.b, 'me')
        self.assert_ledger(MAX_G)
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM members').fetchone()[0], 1)
            db.execute('PRAGMA user_version = 99')
        with self.assertRaisesRegex(ValueError, 'unsupported schema'):
            self.call(self.a, 'me')
