import sqlite3
from unittest.mock import patch

from tests.guild import GuildTest, NOW, POST, key_hash
from yonder import codes, names
from yonder.common import WRITES, digest, epoch_ms, invite_code, invite_file
from yonder.store import MAX_G, backup, balance, connect, escrow_balance, initialize


class Operations(GuildTest):
    def test_compact_domains_and_timestamp_units(self):
        reserved = {'discuss', 'reply-discussion', 'withdraw-discussion-post'}  # D29 P0.1: no RPC yet
        self.assertTrue(reserved.isdisjoint(WRITES))
        self.assertEqual(set(codes.ACTIONS[7:]), (WRITES - {'live'}) | reserved)  # live is volatile.
        self.assertEqual(len(codes.ACTIONS), len(codes.ACTION))
        self.now = '2030-01-02T03:04:05.987+00:00'
        post = self.call(self.a, 'post', POST)
        self.call(self.a, 'cancel', dict(task_id=post['task_id'], version=1))
        article = self.call(self.a, 'publish-article', dict(title='clock', body='body', share_with_guild=True))
        with connect(self.path) as db:
            for table, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'"):
                for _, name, kind, *_ in db.execute('SELECT * FROM pragma_table_info(?)', (table,)):
                    if name.endswith(('_at', '_until')) or name in ('respond_by', 'renew_from', 'state', 'kind', 'action'):
                        self.assertEqual(kind, 'INTEGER', (table, name))
            now = epoch_ms(self.now)
            row = db.execute('SELECT state,cancelled_at FROM tasks').fetchone()
            self.assertEqual(tuple(row), (codes.TASK.index('cancelled'), now))
            row = db.execute('SELECT action,created_at,request_hash,json_extract(result,\'$.at\') FROM events WHERE id=?',
                             (int(article['event_id'], 16),)).fetchone()
            self.assertEqual((row[0], row[1], row[3]), (codes.ACTION['publish-article'], now, now))
            self.assertIsInstance(row[2], bytes)
            self.assertEqual(len(row[2]), 32)
            self.assertEqual(db.execute('SELECT published_at FROM articles').fetchone()[0], now // 1000)
            for invalid in ('completed', -1, 5):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute('UPDATE tasks SET state=?', (invalid,))
        self.assert_ledger(2000)

    def test_ids_are_integers_in_storage_and_lossless_hex_on_wire(self):
        with connect(self.path) as db:
            for table, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'"):
                for _, name, kind, *_ in db.execute('SELECT * FROM pragma_table_info(?)', (table,)):
                    if name == 'id' or name.endswith('_id'):
                        self.assertEqual(kind, 'INTEGER', (table, name))
            db.execute('UPDATE id_sequence SET last_id=?', (2**63 - 3,))
        post = self.call(self.a, 'post', POST)
        self.assertEqual(post['event_id'], '7ffffffffffffffe')
        self.assertEqual(post['task_id'], '7fffffffffffffff')
        self.assertEqual(self.call(self.a, 'post', POST), post)
        ref = dict(task_id=post['task_id'])
        self.assertEqual(self.call(self.b, 'show', ref)['task_id'], ref['task_id'])
        for bad in ('8000000000000000', '0000000000000000', '7FFFFFFFFFFFFFFF', '1', 1, True):
            self.reject('invalid_text', self.b, 'show', dict(task_id=bad))
        self.assert_ledger(2000)

    def test_genesis_racing_join_and_immutable_records(self):
        with self.assertRaises(FileExistsError):
            initialize(self.path, 999)
        self.reject('invalid_invite', self.c, 'join', dict(invite=self.root, name='C'))
        self.reject('forbidden', self.b, 'invite', {'invite_hash': digest('code')})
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
        self.assertEqual(self.call(self.a, 'show', task)['deadline_at'], claimed['deadline_at'])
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
        self.reject('not_found', self.a, 'revoke-invite', {'invite_id': f'{bootstrap:016x}'})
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
            self.assertIsNone(db.execute("SELECT id FROM accounts WHERE kind=2").fetchone())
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
        self.reject('not_found', self.a, 'show', {'task_id': task})
        self.assertEqual(len(self.call(self.a, 'history', {'before': 0})['items']), 1)
        credential = self.call(self.c, 'me')['credential_id']
        self.call(self.c, 'rotate', dict(credential_id=credential, new_key_hash=key_hash()))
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
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON transfers WHEN NEW.kind=1
                          BEGIN SELECT RAISE(ABORT,'simulate failure after pay'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(self.a, 'accept', ref)
            db.execute('DROP TRIGGER interrupt')
            self.assertIsNone(db.execute("SELECT seq FROM transfers WHERE kind=3").fetchone())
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

    def test_account_in_same_page_snapshot(self):
        task = self.call(self.a, 'post', POST)['task_id']
        arg = {'task_id': task, 'with_account': True}
        self.reject('invalid_fields', self.b, 'show', arg | {'with_account': 1})
        self.reject('invalid_fields', self.b, 'take', arg | {'version': 1})
        self.reject('forbidden', self.b, 'invites', {'before': 0, 'with_account': True})
        self.assertNotIn('account', self.call(self.a, 'show', {'task_id': task}))
        identity = names.identity

        def take_during_read(*args):
            self.call(self.b, 'take', {'task_id': task, 'version': 1})
            return identity(*args)

        with patch.object(names, 'identity', take_during_read):
            snapshot = self.call(self.b, 'show', arg)
        self.assertEqual(snapshot['state'], 'open')
        self.assertEqual(snapshot['wallet'], {'available_g': 1000, 'escrow_g': 0})
        self.assertNotIn('credential_id', snapshot['account'])
        fresh = self.call(self.b, 'history', {'before': 0, 'with_account': True})
        self.assertEqual(fresh['wallet'], {'available_g': 900, 'escrow_g': 100})
        self.assertEqual(fresh['account']['member_id'], self.call(self.b, 'me')['member_id'])

    def test_lobby_keeps_one_snapshot_across_acceptance(self):
        self.reject('unauthorized', self.c, 'lobby')
        self.reject('invalid_fields', self.b, 'lobby', {'actor': self.a})
        task = self.call(self.a, 'post', POST)['task_id']
        taken = self.call(self.b, 'take', dict(task_id=task, version=1))
        ref = {'attempt_id': taken['attempt_id']}
        self.call(self.b, 'submit', ref | {'body': 'private'})
        identity = names.identity

        def accept_during_read(*args):
            self.call(self.a, 'accept', ref)  # commit on another connection while the reader is open
            return identity(*args)

        with patch.object(names, 'identity', accept_during_read):
            snapshot = self.call(self.a, 'lobby')
        self.assertEqual(snapshot['review_counts']['submitted'], 1)
        self.assertIs(snapshot['has_accepted_task'], False)
        self.assertFalse(snapshot['tasks']['items'])
        self.assertEqual(snapshot['wallet'], {'available_g': 500, 'escrow_g': 500})
        for actor, available in [(self.a, 500), (self.b, 1500)]:
            fresh = self.call(actor, 'lobby')
            self.assertEqual(fresh['review_counts']['submitted'], 0)
            self.assertIs(fresh['has_accepted_task'], True)
            self.assertFalse(fresh['tasks']['items'])
            self.assertEqual(fresh['wallet'], {'available_g': available, 'escrow_g': 0})
            self.assertNotIn('credential_id', fresh)
            archived, = self.call(actor, 'archive', {'before': 0, 'with_account': True})['items']
            self.assertEqual(archived['state'], 'completed')
            self.assertNotIn('submission', archived)

    def test_pagination_and_replay_after_state_change(self):
        for i in range(21):
            self.call(self.a, 'post', POST | {'reward_g': 1}, str(i))
            self.invitation()
        for action, expected in [('list', 21), ('history', 22), ('invites', 22)]:
            actor = self.b if action == 'list' else self.a
            first = self.call(actor, action, {'before': 0})
            if action == 'list':
                lobby = self.call(actor, 'lobby')
                self.assertEqual(lobby['tasks']['items'], first['items'])
                self.assertEqual(lobby['tasks']['next_before'], first['next_before'])
            self.assertEqual(len(first['items']), 20)
            second = self.call(actor, action, {'before': first['next_before']})
            self.assertIsNone(second['next_before'])
            seq = [x['seq'] for x in first['items'] + second['items']]
            self.assertEqual(seq, sorted(set(seq), reverse=True))
            self.assertEqual(len(seq), expected)
            if action == 'history':
                rows = first['items'] + second['items']
                wallet = self.call(self.a, 'wallet')
                for bucket in ('available', 'escrow'):
                    self.assertEqual(sum(r[bucket + '_delta_g'] for r in rows), wallet[bucket + '_g'])
        post = self.call(self.a, 'post', POST | {'reward_g': 1}, '0')
        self.call(self.b, 'take', {'task_id': post['task_id'], 'version': 1})
        # An old event is directly addressable even when its transfer is no longer on the first page.
        query = dict(before=0, event_id=post['event_id'])
        event = self.call(self.a, 'history', query)
        self.assertEqual(event['event_task'], dict(action='post', task_id=post['task_id'], title=POST['title'],
                                                  version=1, current_version=1, attempt_id=None, parent_attempt_id=None))
        funded, = event['items']
        self.assertEqual((funded['kind'], funded['reference']), ('fund', post['task_id']))
        self.assertEqual((funded['available_delta_g'], funded['escrow_delta_g']), (-1, 1))
        self.assertEqual(event['event_totals'], dict(available_delta_g=-1, escrow_delta_g=1, net_delta_g=0))
        empty = self.call(self.a, 'history', query | {'before': funded['seq']})
        self.assertEqual(empty['items'], [])
        self.assertNotIn('event_task', empty)
        self.assertNotIn('event_totals', empty)
        self.assertIsNone(empty['next_before'])
        self.assertEqual(self.call(self.b, 'history', query), empty)
        self.assertEqual(self.call(self.a, 'history', query | {'event_id': '7' * 16}), empty)
        self.reject('invalid_text', self.a, 'history', query | {'event_id': 'not-an-event-id'})
        self.assertEqual(self.call(self.a, 'post', POST | {'reward_g': 1}, '0'), post)
        self.assert_ledger(2000)

    def test_escrow_totals_mixed_accounts_in_one_query(self):
        member = self.call(self.a, 'me')['member_id']
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 0)
        job = self.call(self.b, 'post', POST)
        take = self.call(self.a, 'take', dict(task_id=job['task_id'], version=1))
        other = self.call(self.a, 'post', POST)
        second = self.call(self.b, 'take', dict(task_id=other['task_id'], version=1))
        self.call(self.b, 'submit', {'attempt_id': second['attempt_id'], 'body': 'other'})
        # A owns a reward and a deposit; B's reward must not be included.
        with connect(self.path, readonly=True) as db:
            statements = []
            db.set_trace_callback(statements.append)
            self.assertEqual(escrow_balance(db, member), 600)
            self.assertEqual(len(statements), 1)
        ref = {'attempt_id': take['attempt_id']}
        self.call(self.a, 'submit', ref | {'body': 'done'})
        self.call(self.b, 'accept', ref)
        # One closed and one pending task per member, with publisher and worker roles reversed.
        for actor, available, escrow, pending in [(self.a, 1000, 500, 1), (self.b, 400, 100, 0)]:
            snapshot = self.call(actor, 'lobby')
            self.assertEqual(snapshot['wallet'], {'available_g': available, 'escrow_g': escrow})
            self.assertEqual(snapshot['review_counts'], {'submitted': pending, 'disputed': 0})
        self.assert_ledger(2000)

    def test_balance_survives_turnover_beyond_int64(self):
        self.path = self.path.parent / 'turnover'
        initialize(self.path, MAX_G)
        code = invite_file(self.path / 'root.invite')
        member = self.call(self.a, 'join', {'invite': code})['member_id']
        post = self.call(self.a, 'post', POST | {'reward_g': MAX_G - 1})
        wallet, pool = int(member, 16), int(post['task_id'], 16)
        # Synthetic round trips in a rolled-back transaction; each side's
        # lifetime turnover exceeds 2**63, but the wallet ends with exactly 1 G.
        with connect(self.path) as db:
            db.execute('BEGIN')
            db.executemany('''INSERT INTO transfers(event_id,kind,reference,source,destination,amount_g)
                              VALUES (?,?,?,?,?,?)''',
                           ((int(post['event_id'], 16), kind, i + 100, src, dst, MAX_G - 1)
                            for i in range(10_000)
                            for kind, src, dst in [(1, pool, wallet), (0, wallet, pool)]))
            self.assertEqual(balance(db, wallet), 1)
            self.assertEqual(balance(db, pool), MAX_G - 1)
            self.assertEqual(escrow_balance(db, wallet), MAX_G - 1)

    def test_issuance_limit_and_schema_guard(self):
        self.path = self.path.parent / 'limited'
        initialize(self.path, MAX_G)
        code = invite_file(self.path / 'root.invite')
        self.call(self.a, 'join', {'invite': code, 'name': 'A'})
        self.reject('issuance_limit', self.b, 'join', self.invitation())
        self.reject('unauthorized', self.b, 'me')
        self.assert_ledger(MAX_G)
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM members').fetchone()[0], 1)
            db.execute('PRAGMA user_version = 99')
        with self.assertRaisesRegex(ValueError, 'unsupported schema'):
            self.call(self.a, 'me')
