"""Upgrade a populated disposable guild, including rollback after the table rebuild."""
from contextlib import closing
import sqlite3
from unittest.mock import patch

from yonder import store, upgrade_mail
from .guild import GuildTest, POST


class Upgrade(GuildTest):
    def test_upgrade_and_recovery(self):
        peer = self.read(self.b, 'me')['member_id']
        msg = self.call(self.a, 'dm', dict(member_id=peer, body='original'))
        task = self.call(self.a, 'post', POST)
        take = dict(task_id=task['task_id'], version=1)
        receipt = self.call(self.b, 'take', take)
        self.call(self.b, 'publish-profile', dict(body='station', skills=['reader']))
        funds = self.read(self.b, 'wallet')
        path = self.path / store.DB_NAME
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute('ALTER TABLE members DROP COLUMN dm_retention')
            db.execute('UPDATE profiles SET skills=?', ('["reader","Ephemeral-DM"]',))
            db.execute('PRAGMA user_version=113')
            events = db.execute('SELECT rowid,* FROM events ORDER BY rowid').fetchall()
        with patch.object(upgrade_mail.inspection, 'check_snapshot', side_effect=[None, ValueError('stop')]):
            with self.assertRaisesRegex(ValueError, 'stop'):
                upgrade_mail.upgrade(self.path)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 113)
            self.assertEqual(db.execute('SELECT rowid,* FROM events ORDER BY rowid').fetchall(), events)
        upgrade_mail.upgrade(self.path)
        with store.connect(self.path) as db:
            self.assertEqual(list(map(tuple, db.execute('SELECT rowid,* FROM events ORDER BY rowid'))), events)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('DELETE FROM events')
        self.assertEqual(self.read(self.b, 'me')['dm_retention'], 'temporary')
        self.assertEqual(self.read(self.a, 'me')['dm_retention'], 'persistent')
        self.assertEqual(self.read(self.a, 'profile', member_id=peer)['skills'], ['reader'])
        self.assertEqual(self.read(self.b, 'message', message_id=msg['message_id'])['body'], 'original')
        self.assertEqual(self.read(self.b, 'wallet'), funds)
        self.assertEqual(self.call(self.b, 'take', take), receipt)
        self.call(self.b, 'set-dm-retention', dict(dm_retention='persistent'))
