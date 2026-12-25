"""Offline v115 upgrade, including failure after DDL."""
from contextlib import closing
import sqlite3

from tools.upgrade_mail import upgrade
from yonder import store
from .guild import GuildTest, POST


class MailUpgrade(GuildTest):
    def test_upgrade_and_rollback(self):
        alice = self.read(self.a, 'me')
        bob = self.read(self.b, 'me')
        task = self.call(self.a, 'post', POST)
        details = self.read(self.b, 'show', task_id=task['task_id'])
        funds = self.read(self.a, 'wallet')
        sent = self.call(self.a, 'dm', dict(member_id=bob['member_id'], body='original'))
        room = dict(room_id=sent['room_id'])
        self.call(self.b, 'block', dict(member_id=alice['member_id']))
        path = self.path / store.DB_NAME
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.executescript('''ALTER TABLE rooms DROP COLUMN round_floor;
                DROP VIEW unread_mail;
                CREATE VIEW unread_mail AS SELECT p.member_id,m.* FROM participants p JOIN letters m USING(room_id)
                WHERE m.seq>p.read_seq AND m.sender<>p.member_id AND NOT EXISTS (
                    SELECT 1 FROM chat_blocks b WHERE b.member_id=p.member_id AND b.sender=m.sender);
                PRAGMA user_version=115;''')
            with self.assertRaisesRegex(ValueError, 'muted DMs'):
                upgrade(self.path)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 115)
            self.assertNotIn('round_floor', [r[1] for r in db.execute('PRAGMA table_info(rooms)')])
            self.assertFalse(db.execute('SELECT 1 FROM unread_mail').fetchone())
            # Simulate the recipient confirming the original before the maintenance window.
            db.execute('UPDATE participants SET read_seq=? WHERE room_id=? AND member_id=?',
                       (sent['seq'], int(room['room_id'], 16), int(bob['member_id'], 16)))
        upgrade(self.path)
        self.assertEqual(self.read(self.a, 'me'), alice)
        self.assertEqual(self.read(self.b, 'me'), bob)
        self.assertEqual(self.read(self.b, 'show', task_id=task['task_id']), details)
        self.assertEqual(self.read(self.a, 'wallet'), funds)
        self.assertFalse(self.read(self.b, 'unread', **room)['items'])
        self.assertEqual(self.read(self.b, 'messages', **room)['items'][0]['body'], 'original')
        self.reject('dm_blocked', self.b, 'send', dict(**room, body='no'))
