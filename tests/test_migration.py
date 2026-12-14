"""Upgrade populated legacy databases, never the live source directory."""
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys

from tests.test_service import GuildTest, POST
from yonder import store
from yonder.common import encode
from yonder.service import expire_due


REMOVE_V6 = '''DROP VIEW invite_status;
               DROP INDEX revoke_invite_once;
               PRAGMA user_version=5;'''
REMOVE_V5 = REMOVE_V6 + '''DROP VIEW effective_tasks;
               DROP TABLE offers;
               DROP TABLE disputes;
               DROP INDEX release_once;
               PRAGMA user_version=4;'''


class Upgrade(GuildTest):
    def test_upgrade_v5_preserves_invites_and_receipts(self):
        pending = self.invitation()
        joined = self.call(self.a, 'join', dict(invite=self.root, name='same'))
        before = self.call(self.a, 'invites', {'before': 0})
        source = self.path
        with store.connect(source) as db:
            db.executescript(REMOVE_V6)
        with self.assertRaisesRegex(ValueError, 'unsupported schema'):
            self.call(self.c, 'join', pending)
        self.path = source.parent / 'upgraded'
        store.backup(source, self.path, migrate=True)
        with store.connect(source, version=5) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM invites').fetchone()[0], 3)
        with self.assertRaisesRegex(ValueError, 'unsupported schema'):
            with store.connect(self.path, version=5):
                pass
        self.assertEqual(self.call(self.a, 'invites', {'before': 0}), before)
        self.assertEqual(self.call(self.a, 'join', dict(invite=self.root, name='same')), joined)
        unused, used = before['items']
        self.reject('invite_unavailable', self.a, 'revoke-invite', {'invite_id': used['invite_id']})
        self.call(self.a, 'revoke-invite', {'invite_id': unused['invite_id']})
        self.reject('invalid_invite', self.c, 'join', pending)
        self.assert_ledger(2000)

    def test_upgrade_v4_preserves_extended_submission_and_receipts(self):
        options = {'duration_seconds': 60, 'allow_abandon': True, 'extension_seconds': 30}
        task = {'task_id': self.call(self.a, 'post', POST | options)['task_id']}
        claim = self.call(self.b, 'take', task | options | {'version': 1})
        ref = {'attempt_id': claim['attempt_id']}
        extend = ref | {'add_deposit_g': 100}
        receipt = self.call(self.b, 'extend', extend)
        self.call(self.b, 'submit', ref | {'body': 'done'})
        original = self.call(self.a, 'show', task)
        source = self.path
        with store.connect(source) as db:
            db.executescript(REMOVE_V5)
        with self.assertRaisesRegex(ValueError, 'unsupported schema'):
            expire_due(source)
        self.path = source.parent / 'upgraded'
        store.backup(source, self.path, migrate=True)
        with store.connect(source, version=4) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM extensions').fetchone()[0], 1)
        self.assertEqual(self.call(self.a, 'show', task), original)
        self.assertEqual(self.call(self.b, 'extend', extend), receipt)
        self.reject('state_changed', self.a, 'dispute', ref | {'body': 'not allowed'})
        self.call(self.a, 'accept', ref)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assert_ledger(2000)

    def test_upgrade_v3_preserves_abandonment_and_active_attempt(self):
        options = {'duration_seconds': 60, 'allow_abandon': True}
        task = {'task_id': self.call(self.a, 'post', POST | options)['task_id']}
        take = task | options | {'version': 1}
        first = self.call(self.b, 'take', take)
        note = {'attempt_id': first['attempt_id'], 'body': 'missing context'}
        receipt = self.call(self.b, 'abandon', note)
        claim = self.call(self.b, 'take', take | {'version': 2}, 'again')
        original = self.call(self.a, 'show', task)
        source = self.path
        with store.connect(source) as db:
            db.executescript(REMOVE_V5)
            db.executescript('DROP VIEW effective_attempts; DROP TABLE extensions; PRAGMA user_version=3;')
        with self.assertRaisesRegex(ValueError, 'unsupported schema'):
            expire_due(source)
        self.path = source.parent / 'upgraded'
        store.backup(source, self.path, migrate=True)
        with store.connect(source, version=3) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM failure_notes').fetchone()[0], 1)
        self.assertEqual(self.call(self.a, 'show', task), original)
        self.assertEqual(self.call(self.b, 'abandon', note), receipt)
        failures = self.call(self.a, 'failures', task | {'before': 0})
        self.assertEqual(failures['items'][0]['body'], note['body'])
        ref = {'attempt_id': claim['attempt_id']}
        self.reject('state_changed', self.b, 'extend', ref | {'add_deposit_g': 100})
        self.assertEqual(self.call(self.b, 'abandon', ref | {'body': 'stop'}, 'stop')['refund_g'], 100)
        self.assert_ledger(2000)

    def test_upgrade_v2_preserves_timer_and_terms(self):
        options = {'duration_seconds': 60}
        task = {'task_id': self.call(self.a, 'post', POST | options)['task_id']}
        take = task | options | {'version': 1}
        claim = self.call(self.b, 'take', take)
        original = self.call(self.a, 'show', task)
        source = self.path
        with store.connect(source) as db:
            db.executescript(REMOVE_V5)
            db.executescript('''DROP VIEW effective_attempts;
                                DROP TABLE extensions;
                                DROP TABLE failure_notes;
                                DROP INDEX failure_once;
                                CREATE UNIQUE INDEX timeout_once ON events(object_id) WHERE action='timeout';
                                PRAGMA user_version=2;''')
        self.path = source.parent / 'upgraded'
        store.backup(source, self.path, migrate=True)
        with store.connect(source, version=2) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM attempts').fetchone()[0], 1)
        self.assertEqual(self.call(self.a, 'show', task), original)
        self.assertEqual(self.call(self.b, 'take', take), claim)
        note = {'attempt_id': claim['attempt_id'], 'body': 'not allowed'}
        self.reject('state_changed', self.b, 'abandon', note)
        self.assertEqual(expire_due(self.path, clock=lambda: claim['deadline_at']), 1)
        self.assertEqual(self.call(self.a, 'show', task)['reward_g'], 600)
        self.assert_ledger(2000)

    def test_upgrade_in_flight_and_no_retroactive_timeout(self):
        task = {'task_id': self.call(self.a, 'post', POST)['task_id']}
        take = task | {'version': 1}
        receipt = self.call(self.b, 'take', take)
        receipt.pop('deadline_at')  # v1 receipts lacked this field
        history = self.call(self.b, 'history', {'before': 0})
        identity = self.call(self.a, 'me')
        source = self.path.parent / 'legacy'
        source.mkdir()
        # Populate the original schema with only M1 data, including circular FKs.
        with closing(sqlite3.connect(source / store.DB_NAME)) as db:
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(Path(store.__file__).with_name('schema.sql').read_text(encoding='utf8'))
            db.execute('ATTACH ? AS fixture', (str(self.path / store.DB_NAME),))
            for table in ('genesis', 'invites', 'members', 'credentials', 'tasks', 'contracts',
                          'submissions', 'accounts', 'events', 'transfers'):
                db.execute(f'INSERT INTO {table} SELECT * FROM fixture.{table}')
            db.execute('INSERT INTO attempts SELECT id,task_id,version,worker,taken_at FROM fixture.attempts')
            db.execute("UPDATE events SET result=? WHERE action='take'", (encode(receipt).decode(),))
            db.commit()

        with self.assertRaisesRegex(ValueError, 'unsupported schema'):
            expire_due(source)
        self.path = source.parent / 'upgraded'
        subprocess.run([sys.executable, '-m', 'yonder.server', 'migrate', source, self.path],
                       check=True, timeout=10)
        with store.connect(source, version=1) as db:
            self.assertEqual(len(db.execute('SELECT * FROM attempts').fetchone()), 5)
        with self.assertRaises(FileExistsError):
            store.backup(source, self.path, migrate=True)
        with store.connect(self.path) as db:
            for table in ('attempts', 'transfers', 'events'):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    db.execute(f'DELETE FROM {table}')

        self.now = '2100-01-01T00:00:00.000000+00:00'
        self.assertEqual(expire_due(self.path, clock=lambda: self.now), 0)
        self.assertEqual(self.call(self.a, 'me'), identity)
        self.assertEqual(self.call(self.b, 'history', {'before': 0}), history)
        self.assertEqual(self.call(self.b, 'take', take), receipt)
        original = self.call(self.a, 'show', task)
        self.assertEqual(original['terms']['template'], 'm1-test-v1')
        self.assertIsNone(original['deadline_at'])
        ref = {'attempt_id': receipt['attempt_id']}
        self.call(self.b, 'submit', ref | {'body': 'done'})
        self.call(self.a, 'accept', ref)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assert_ledger(2000)
