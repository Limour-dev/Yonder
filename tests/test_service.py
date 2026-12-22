from base64 import b64encode
import sqlite3
from unittest.mock import patch

from tests.guild import GuildTest, NOW, POST, key_hash
from yonder import store
from yonder.common import DAY_MS, digest
from yonder.secret_files import invite_code
from yonder.genesis import initialize
from yonder.inspection import check_snapshot
from yonder.store import MAX_G, connect


class Issuance(GuildTest):
    policy = dict(public_fund_g=100000)

    def test_claim_once_and_keep_fractional_income(self):
        self.now = '2030-01-03T09:04:05.000+00:00'  # 30 hours after joining
        claim = (self.a, 'claim-ubi', dict(amount_g=10))
        receipt = self.call(*claim)
        self.assertEqual(self.call(*claim), receipt)
        self.assert_assets(self.a, 1010, pending=2, remainder=DAY_MS // 2)
        self.now = '2030-02-02T03:04:05.000+00:00'
        self.assert_assets(self.b, 1000, pending=300)
        self.assert_ledger(102010)


class Operations(GuildTest):
    def test_refuse_unrecognized_database(self):
        for field, error in (('SCHEMA_VERSION', 'unsupported schema'),
                             ('CONTRACT_RULES', 'unsupported guild rules'),
                             ('INCOME_POLICY', 'unsupported guild rules')):
            with self.subTest(field=field), patch.object(store, field, -1):
                with self.assertRaisesRegex(ValueError, error):
                    self.call(self.a, 'me')

    def test_evidence_continuation_stops_when_juror_votes(self):
        juror = next(iter(self.add_jury().values()))
        task = self.call(self.a, 'post', POST)['task_id']
        attempt = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        delivery = self.call(self.b, 'submit', dict(attempt_id=attempt, body='原文' * 100000))
        case = self.call(self.a, 'dispute', dict(attempt_id=attempt, body='reason'))['case_id']
        query = dict(task_id=task, evidence_id=delivery['event_id'], evidence_offset=0)
        part = self.call(juror, 'show', query)
        query['evidence_offset'] = len(part['body_part'].encode())
        self.call(juror, 'vote', dict(attempt_id=attempt, case_id=case, publisher_refund_g=0,
                                     performance='full', liability='none', body='checked'))
        self.reject('not_found', juror, 'show', query)
        self.assertTrue(self.call(self.a, 'show', query)['body_part'])
        self.assert_ledger(5000)

    def test_terms_and_entry_continuations_recheck_authority(self):
        self.call(self.c, 'join', self.invitation())
        task = self.call(self.a, 'post', POST)['task_id']
        part = dict(task_id=task, version=1, body_offset=0, body_field='criteria')
        self.assertEqual(self.call(self.c, 'show', part)['body_part'], POST['criteria'])
        attempt = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        self.reject('not_found', self.c, 'show', part)
        self.call(self.b, 'abandon', dict(attempt_id=attempt, body='stop'))
        self.reject('state_changed', self.c, 'show', part)
        bounty = self.call(self.a, 'post-bounty', dict(title='map', criteria='a', reward_g=20))['bounty_id']
        first, second = [self.call(who, 'enter-bounty', dict(bounty_id=bounty, body='map'))['entry_id']
                         for who in (self.b, self.c)]
        read = dict(bounty_id=bounty, entry_id=first, body_field='body', body_offset=0)
        self.reject('not_found', self.c, 'bounty', read)
        self.reject('not_found', self.a, 'bounty', read | dict(entry_id=second))
        self.call(self.a, 'reject-entry', dict(bounty_id=bounty, entry_id=first, body='missing scale'))
        self.reject('not_found', self.a, 'bounty', read)
        self.assertEqual(self.call(self.b, 'bounty', read | dict(body_field='rejection_reason'))['body_part'], 'missing scale')
        self.assert_ledger(3000)

    def test_publication_incomplete_retry_and_original_audit(self):
        notes = {'offline_plan': '🌊', 'contact_method': '私聊'}
        content = '私聊🌊text'
        raw = content.encode()
        lengths = {k: len(v.encode()) for k, v in notes.items()}

        def packet(start, end):
            manifest = dict(bytes=len(raw), sha256=digest(content), offset=start, part=b64encode(raw[start:end]).decode())
            return POST | dict(criteria=manifest, communication=lengths)

        self.assertEqual(self.call(self.a, 'post', packet(0, 8)), dict(body_offset=8))
        self.assert_assets(self.a, 1000)
        self.assertFalse(self.read(self.b, 'list', before=0)['items'])
        receipt = self.call(self.a, 'post', packet(8, None))
        self.assertEqual(receipt, self.call(self.a, 'post', POST | dict(communication=notes)))
        self.assert_assets(self.a, 500, frozen=500, escrow=500)
        self.assert_ledger(2000)
        with connect(self.path) as db:
            db.execute('BEGIN')
            db.execute('UPDATE originals SET content=? WHERE event_id=?', (raw[:-1] + b'X', int(receipt['event_id'], 16)))
            with self.assertRaisesRegex(ValueError, 'ledger audit failed'):
                check_snapshot(db)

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

    def test_attempt_receipt_and_immutable_records(self):
        task = {'task_id': self.call(self.a, 'post', POST)['task_id']}
        take = task | {'version': 1}
        claimed = self.call(self.b, 'take', take)
        with connect(self.path) as db:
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

    def test_disclosure_boundary_and_source_are_part_of_the_offer(self):
        third = self.call(self.c, 'join', self.invitation())['member_id']
        task = self.call(self.a, 'post', POST)['task_id']
        attempt = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        offer = dict(member_id=third, duration_seconds=60, attempt_id=attempt, body='🌏draft')
        self.reject('invalid_offset', self.b, 'offer-handoff', offer | dict(cover_bytes=2))
        ref = dict(handoff_id=self.call(self.b, 'offer-handoff', offer)['handoff_id'])
        self.reject('idempotency_conflict', self.b, 'offer-handoff', offer | dict(cover_bytes=4))
        pending = self.read(self.c, 'handoff', **ref)
        self.assertFalse({'body', 'cover', 'attempt_id'} & pending.keys())
        self.call(self.c, 'decide-handoff', ref | dict(response='accept'))
        received = self.read(self.c, 'handoff', **ref)
        self.assertEqual((received['attempt_id'], received['body']), (attempt, offer['body']))
        # Being given the round's ID does not make a reader an original party.
        self.reject('not_found', self.c, 'offer-handoff', offer | dict(member_id=self.read(self.a, 'me')['member_id']))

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
