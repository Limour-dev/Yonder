"""Self-service credential replacement, including recovery of a lost receipt."""

from datetime import datetime, timedelta
import os
import sqlite3

from tests.client import ClientCase
from tests.guild import GuildTest, NOW, POST, key_hash
from yonder.common import epoch_ms
from yonder.identity import Member
from yonder.store import connect


class Rotation(GuildTest):
    def test_only_current_holder_can_rotate_and_digests_stay_reserved(self):
        me = self.call(self.b, 'me')
        data = dict(credential_id=me['credential_id'], new_key_hash=self.c)
        self.reject('forbidden', self.a, 'rotate', data)  # not even the bootstrap member
        self.reject('unauthorized', self.c, 'rotate', data)
        self.reject('invalid_fields', self.b, 'rotate', data | {'member_id': me['member_id']})
        self.reject('invalid_text', self.b, 'rotate', data | {'new_key_hash': self.c[:-1]})
        for used in (self.a, self.b):
            self.reject('credential_used', self.b, 'rotate', data | {'new_key_hash': used})
        self.assertEqual(self.call(self.b, 'me'), me)

        receipt = self.call(self.b, 'rotate', data)
        self.assertEqual(receipt['revoked_credential_id'], me['credential_id'])
        self.assertNotEqual(receipt['credential_id'], me['credential_id'])
        self.assertEqual(self.call(self.c, 'me'), me | {'credential_id': receipt['credential_id']})
        self.reject('unauthorized', self.b, 'rotate', data)
        self.assertEqual(self.call(self.c, 'rotate', data), receipt)
        self.reject('idempotency_conflict', self.c, 'rotate', data | {'new_key_hash': key_hash()})
        self.reject('forbidden', self.c, 'rotate', data, 'other')
        reuse = dict(credential_id=receipt['credential_id'], new_key_hash=self.b)
        self.reject('credential_used', self.c, 'rotate', reuse, 'other')
        invite = self.invitation()
        self.reject('unauthorized', self.b, 'join', invite)
        self.call(key_hash(), 'join', invite)
        with connect(self.path) as db:
            row = db.execute('''SELECT e.credential_id,e.object_id,c.revoked_at FROM events e
                                JOIN credentials c ON c.id=e.credential_id WHERE e.action=101 ''').fetchone()
            self.assertEqual(tuple(row), (int(me['credential_id'], 16), int(receipt['credential_id'], 16), epoch_ms(NOW)))
            for handle in (self.b, self.c):
                self.assertNotIn(handle, str(receipt))
        self.assert_ledger(3000)

    def test_rollback_and_two_competing_replacements(self):
        old = self.call(self.a, 'me')['credential_id']
        candidates = [key_hash(), key_hash()]
        requests = [dict(credential_id=old, new_key_hash=handle) for handle in candidates]
        with connect(self.path) as db:
            db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action=101
                          BEGIN SELECT RAISE(ABORT,'fail before receipt'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(self.a, 'rotate', requests[0])
            db.execute('DROP TRIGGER interrupt')
            self.assertEqual(db.execute('SELECT count(*) FROM credentials').fetchone()[0], 2)
        self.assertEqual(self.call(self.a, 'me')['credential_id'], old)
        self.reject('unauthorized', candidates[0], 'me')
        results = self.race(*[(self.a, 'rotate', req, str(i)) for i, req in enumerate(requests)])
        self.assertEqual(results.count('unauthorized'), 1)
        loser = results.index('unauthorized')
        self.reject('unauthorized', self.a, 'me')
        self.reject('unauthorized', candidates[loser], 'me')
        winner = 1 - loser
        self.assertEqual(self.call(candidates[winner], 'rotate', requests[winner], str(winner)), results[winner])
        self.assert_ledger(2000)

    def test_timers_and_private_records_follow_member_not_key(self):
        opts = dict(duration_seconds=600)
        task = dict(task_id=self.call(self.a, 'post', POST | opts)['task_id'])
        first = self.call(self.b, 'take', task | opts | {'version': 1})
        self.call(self.b, 'abandon', dict(attempt_id=first['attempt_id'], body='private note'))
        claim = self.call(self.b, 'take', task | opts | {'version': 2}, 'again')
        before = self.call(self.b, 'show', task)
        old = self.call(self.b, 'me')['credential_id']
        self.call(self.b, 'rotate', dict(credential_id=old, new_key_hash=self.c))
        self.assertEqual(self.call(self.c, 'show', task), before)
        ref = dict(attempt_id=claim['attempt_id'])
        self.reject('unauthorized', self.b, 'submit', ref | {'body': 'old'})
        self.call(self.c, 'submit', ref | {'body': 'private submission'})
        self.call(self.a, 'dispute', ref | {'body': 'private reason'})
        self.reject('unauthorized', self.b, 'show', task)
        self.reject('unauthorized', self.b, 'failures', task | {'before': 0})
        self.assertEqual(self.call(self.c, 'show', task)['dispute']['body'], 'private reason')
        notes = self.call(self.c, 'failures', task | {'before': 0})
        self.assertEqual(notes['items'][0]['body'], 'private note')
        self.assertEqual(self.call(self.c, 'wallet')['escrow_g'], 100)
        self.assert_ledger(2000)


class RotateCLI(ClientCase):
    def test_snapshot_rejects_old_key_and_preserves_pending_payment(self):
        join = ('join', 'A', self.guild / 'root.invite')
        registration = self.cli('A', *join)
        invite = self.root / 'b.invite'
        self.cli('A', 'invite', invite)
        self.cli('B', 'join', 'B', invite)
        post = ('post', 'job', '--criteria', 'text', '--reward', '500', '--deposit', '100', '--key', 'p')
        receipt = self.cli('A', *post)
        task = receipt['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1', '--key', 't')['attempt_id']
        self.cli('B', 'submit', attempt, '--key', 's', body=b'private')
        me = self.cli('A', 'me')
        self.assertEqual(me['review_counts'], {'submitted': 1, 'disputed': 0})
        show = self.cli('A', 'show', task)
        home = self.root / 'A'
        old = self.root / 'old'
        old.mkdir(mode=0o700)
        (old / 'member.key').write_bytes((home / 'member.key').read_bytes())
        (old / 'member.key').chmod(0o600)
        rotate = ('rotate', '--credential-id', me['credential_id'])
        rotation = self.cli('A', *rotate)
        self.assertNotEqual((old / 'member.key').read_bytes(), (home / 'member.key').read_bytes())
        self.assertFalse(list(home.glob('*.next')))
        snapshot = self.root / 'snapshot'
        self.server_command('backup', self.guild, snapshot)
        self.stop()
        self.server_command('handover', self.guild, snapshot)
        self.start(snapshot, '--resume-timers')
        accept = ('accept', attempt, '--key', 'a')
        for args in [('me',), ('reviews',), ('show', task), join, post, rotate, accept]:
            self.cli('old', *args, error='unauthorized')
        self.assertEqual(self.cli('A', 'me'), me | {'credential_id': rotation['credential_id']})
        self.assertEqual(self.cli('A', *rotate), rotation)
        self.assertEqual(self.cli('A', *join), registration)
        self.assertEqual(self.cli('A', *post), receipt)
        pause = self.inspect(snapshot)['outages']['compensated_ms']
        self.assertGreater(pause, 0)
        end = datetime.fromisoformat(show['review_until']) + timedelta(milliseconds=pause)
        show['review_until'] = end.isoformat(timespec='milliseconds')
        self.assert_same_review(show, self.cli('A', 'show', task))
        self.check_funds(500, 900, 600)
        self.assertEqual(self.cli('A', *accept), self.cli('A', *accept))
        self.assertEqual(self.cli('A', 'me')['review_counts'], {'submitted': 0, 'disputed': 0})
        self.check_funds(500, 1500, 0)

    def test_wrong_confirmation_and_unusable_pending_file_fail_closed(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        me = self.cli('A', 'me')
        old = me['credential_id']
        self.cli('A', 'rotate', '--credential-id', '../invalid', error='invalid_text')
        self.cli('A', 'rotate', '--credential-id', '7' * 16, error='forbidden')
        pending = self.root / 'A' / f'member.{old}.next'
        pending.touch(mode=0o600)
        self.cli('A', 'rotate', '--credential-id', old, error='client_error')
        if os.name == 'posix':
            pending.unlink()
            Member.load(pending.parent / 'member.key').rotated().save(pending)
            pending.chmod(0o644)
            self.cli('A', 'rotate', '--credential-id', old, error='client_error')
        self.assertEqual(self.cli('A', 'me'), me)
