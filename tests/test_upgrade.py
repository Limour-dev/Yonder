"""Exercise the shipped offline conversion on an isolated guild, including a killed writer."""
import subprocess
import sys
from unittest.mock import patch

from tests.contracts import ContractCase, OPTIONS, at
from tests.guild import key_hash
from yonder import ownership, snapshots, store
from yonder.inspection import inspect_guild
from yonder.upgrade import V90_PROFILES, upgrade


def v90_copy(source, target):
    """Put the fixture's short letters inline in the published layout, without changing its events."""
    with store.connect(source) as db:
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('PRAGMA legacy_alter_table=ON')
        db.execute('BEGIN IMMEDIATE')
        for table in ('messages', 'space_messages'):
            schema, index = [r[0] for r in db.execute('''SELECT sql FROM sqlite_schema
                WHERE tbl_name=? AND sql IS NOT NULL ORDER BY rowid''', (table,))]
            fields = [r[1] for r in db.execute(f'PRAGMA table_info({table})')]
            fields[fields.index('body_bytes')] = 'CAST(content AS TEXT)'
            db.execute(f'ALTER TABLE {table} RENAME TO old')
            db.execute(schema.replace('body_bytes INTEGER NOT NULL CHECK (body_bytes>0)', 'body TEXT NOT NULL'))
            db.execute(f"INSERT INTO {table} SELECT {','.join(fields)} FROM old JOIN originals ON event_id=message_id")
            db.execute('DROP TABLE old')
            db.execute(index)
        db.execute('ALTER TABLE profiles RENAME TO old')
        db.execute(V90_PROFILES)
        db.execute('''INSERT INTO profiles SELECT seq,member_id,CAST(content AS TEXT),share_record,share_credit
                      FROM old JOIN originals ON event_id=bio_id''')
        db.execute('DROP TABLE old')
        db.execute('DROP TABLE originals')
        db.execute('PRAGMA user_version=90')
        db.commit()
    with patch.object(store, 'SCHEMA_VERSION', 90):
        snapshots.backup(source, target)


class Upgrade(ContractCase):
    policy = dict(public_fund_g=100000)

    def test_resume_history_and_finish_contract(self):
        self.start_contract(OPTIONS)
        peer = self.call(self.b, 'me')
        self.call(self.b, 'publish-profile', dict(body='skills: 校订 C++\n夜航 🌏\r\n', share_credit=True))
        dm = dict(member_id=peer['member_id'], body='\ufeff[1/2] 夜航 🌏\r\n')
        letter = self.call(self.a, 'dm', dm)
        group = self.call(self.a, 'group', dict(title='table', member_ids=[peer['member_id']]))
        space = self.call(self.a, 'create-space', dict(room_id=group['room_id'], title='log'))
        ref = dict(space_id=space['space_id'])
        first = self.call(self.a, 'send-space', ref | dict(version=1, body='first'))
        self.call(self.a, 'send-space', ref | dict(version=1, body='second', reply_to_id=first['message_id']), 'reply')
        discussion = self.read(self.a, 'space-messages', before=0, **ref)
        worker = key_hash()
        self.call(self.b, 'rotate', dict(credential_id=peer['credential_id'], new_key_hash=worker))
        contract = self.show()
        original, self.path = self.path, self.path.parent / 'copy'
        v90_copy(original, self.path)
        with ownership.exclusive(self.path), self.assertRaisesRegex(ValueError, 'writer already running'):
            upgrade(self.path)
        script = '''import os, sys
from pathlib import Path
from yonder import originals, upgrade
originals.save = lambda *args: os._exit(27)
upgrade.upgrade(Path(sys.argv[1]))'''
        self.assertEqual(subprocess.run([sys.executable, '-c', script, self.path], timeout=20).returncode, 27)
        upgrade(self.path)
        self.assertIsNone(ownership.read_state(self.path))
        upgrade(self.path)
        upgrade(original)
        ownership.handover(original, self.path)
        self.assertEqual(self.read(self.a, 'space-messages', before=0, **ref), discussion)
        self.assertEqual(self.call(self.a, 'dm', dm), letter)
        self.reject('unauthorized', self.b, 'me')
        profile = self.read(self.a, 'profile', member_id=peer['member_id'])
        self.assertEqual((profile['skills'], profile['bio']), (['校订', 'C++'], '夜航 🌏\r\n'))
        self.assertIn('credit', profile)
        self.assertNotIn('closed_counts', profile)
        item, = self.read(worker, 'unread', room_id=letter['room_id'])['items']
        self.assertEqual((item['message_id'], item['body']), (letter['message_id'], dm['body']))
        self.assertEqual(self.show(), contract)
        self.assertEqual(self.call(worker, 'take', self.take), self.claim)
        self.call(worker, 'submit', self.ref | dict(body='finished'))
        self.call(self.a, 'accept', self.ref)
        self.assert_assets(worker, 1500)
        self.assert_ledger(102000)

    def test_issuance_and_rules(self):
        self.assertEqual(inspect_guild(self.path, clock=lambda: self.now)['economy']['public_fund_g'], 100000)
        self.now = at(31 * 86400)
        self.assert_assets(self.b, 1000, pending=300)
        for name in ('CONTRACT_RULES', 'INCOME_POLICY'):
            with self.subTest(name=name), patch.object(store, name, 2):
                with self.assertRaisesRegex(ValueError, 'unsupported guild rules'):
                    self.call(self.a, 'me')
