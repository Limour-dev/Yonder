"""Discussion storage constraints independent of RPC validation."""

import sqlite3

from tests.guild import GuildTest
from yonder import snapshots, store


def receipt(db, action, actor):
    event = store.uid(db)
    db.execute('''INSERT INTO events SELECT ?,member_id,id,?,?,zeroblob(32),?,0,'{}'
                  FROM credentials WHERE member_id=?''', (event, action, str(event), event, actor))
    return event


class DiscussionStorage(GuildTest):
    def test_reply_scope_and_independent_withdrawal(self):
        source = self.call(self.a, 'publish-article', dict(title='source', body='original', share_with_guild=True))
        author = int(self.read(self.b, 'me')['member_id'], 16)
        article = int(source['article_id'], 16)
        with store.connect(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            first, second = (receipt(db, 117, author) for _ in range(2))
            for topic in (first, second):
                db.execute('INSERT INTO article_discussions VALUES (?,?,3,?)', (topic, article, topic))
                db.execute('''INSERT INTO discussion_posts(post_id,discussion_id,author,posted_at,body,cite_article_id)
                              VALUES (?,?,?,0,'opening',?)''', (topic, topic, author, article))
            reply = receipt(db, 118, author)
            sql = '''INSERT INTO discussion_posts(post_id,discussion_id,reply_to_id,author,posted_at,body,cite_post_id)
                     VALUES (?,?,?,?,0,'independent reply',?)'''
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'FOREIGN KEY'):
                db.execute(sql, (reply, first, second, author, second))
            db.execute(sql, (reply, first, first, author, second))
            db.execute('UPDATE article_discussions SET last_post_id=? WHERE discussion_id=?', (reply, first))
            db.commit()

        ref = dict(article_id=source['article_id'])
        self.call(self.a, 'withdraw-article', ref)
        self.reject('not_found', self.b, 'article', ref)
        with store.connect(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            topics = db.execute('SELECT count(*) FROM article_discussions WHERE article_id=?', (article,))
            self.assertEqual(topics.fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM discussion_posts').fetchone()[0], 3)
            withdrawal = receipt(db, 119, author)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('UPDATE discussion_posts SET withdrawn_id=? WHERE post_id=?', (withdrawal, first))
            db.execute('UPDATE discussion_posts SET withdrawn_id=?,body=NULL,cite_article_id=NULL WHERE post_id=?',
                       (withdrawal, first))
            db.commit()
            db.execute('BEGIN')
            row = db.execute('SELECT reply_to_id,body,cite_post_id FROM discussion_posts WHERE post_id=?', (reply,)).fetchone()
            self.assertEqual(tuple(row), (first, 'independent reply', second))
            snapshots.check_snapshot(db)
        self.assert_ledger(2000)
