"""Offline conversion keeps residents' original records, even across an interrupted attempt."""
from contextlib import closing
import sqlite3
from unittest.mock import patch

from yonder import inspection, store, upgrade_relations
from .guild import GuildTest


class Upgrade(GuildTest):
    def test_failure_then_retry(self):
        a = self.read(self.a, 'me')
        original = self.call(self.a, 'publish-article', dict(body='old', share_with_guild=True))
        private = self.call(self.b, 'send', dict(member_id=a['member_id'], body='closed'))
        signed = self.call(self.a, 'make-promise', dict(statement='promise'))
        self.call(self.c, 'join', self.invitation())
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            for name in ('claims', 'assertions', 'relations'):
                db.execute('DROP TABLE ' + name)
            db.execute('DROP INDEX articles_by_author')
            db.execute('PRAGMA user_version=121')
            records = db.execute('SELECT rowid,* FROM events ORDER BY rowid').fetchall()
        check = inspection.check_snapshot
        with patch.object(inspection, 'check_snapshot', side_effect=[3000, RuntimeError('interrupted')]):
            with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                upgrade_relations.upgrade(self.path)
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 121)
            self.assertEqual(records, db.execute('SELECT rowid,* FROM events ORDER BY rowid').fetchall())
        upgrade_relations.upgrade(self.path)
        with store.connect(self.path) as db:
            db.execute('BEGIN')
            self.assertEqual(records, list(map(tuple, db.execute('SELECT rowid,* FROM events ORDER BY rowid'))))
            self.assertEqual(check(db), 3000)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('DELETE FROM events')
        self.assertEqual(self.read(self.a, 'me')['member_id'], a['member_id'])
        self.assertEqual(self.read(self.b, 'article', article_id=original['article_id'])['body'], 'old')
        self.assertEqual(self.read(self.b, 'promise', promise_id=signed['promise_id'])['statement'], 'promise')
        msg = dict(message_id=private['message_id'])
        self.assertEqual(self.read(self.a, 'message', **msg)['body'], 'closed')
        self.reject('not_found', self.c, 'message', msg, '')
        self.call(self.a, 'define-relation', dict(title='关注', roles=[dict(name='文本', kind='D')]))
