"""Reproduce the published v84 layout without Git, a binary fixture or real guild data."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from tests.guild import GuildTest
from yonder import migration, ownership, store
from yonder.server import inspect_guild


def baseline_sql():
    sql = Path(store.__file__).with_name('schema.sql').read_text(encoding='utf8')
    sql = sql.partition('\n-- v85: article discussions')[0]
    sql = sql.replace('CREATE TABLE "events"', 'CREATE TABLE events').replace('action BETWEEN 0 AND 125', 'action BETWEEN 0 AND 116')
    if sha256(sql.encode()).hexdigest() != '2f15c06b1ca09cfe3bf5288408d8a4f4b00188ef58efa84a71bb44ad33718506':
        raise AssertionError('fixture no longer reproduces the published v84 schema.sql')
    return sql


def history(directory):
    with closing(sqlite3.connect((directory / store.DB_NAME).as_uri() + '?mode=ro', uri=True)) as db:
        tables = ('genesis', 'members', 'credentials', 'invites', 'id_sequence', 'accounts', 'transfers',
                  'events', 'articles', 'questions', 'answers')
        return {t: list(db.execute(f'SELECT rowid,* FROM {t} ORDER BY rowid')) for t in tables}


def receipt(db, action, actor):
    # Synthetic receipts let storage probes exercise constraints independently of RPC validation.
    event = store.uid(db)
    db.execute('''INSERT INTO events SELECT ?,member_id,id,?,?,zeroblob(32),?,0,'{}'
                  FROM credentials WHERE member_id=?''', (event, action, str(event), event, actor))
    return event


def exercise_posts(case, source):
    author = int(case.read(case.b, 'me')['member_id'], 16)
    article = int(source, 16)
    with store.connect(case.path) as db:
        db.execute('BEGIN IMMEDIATE')
        first, second = (receipt(db, 117, author) for _ in range(2))
        for topic in (first, second):
            db.execute('INSERT INTO article_discussions VALUES (?,?,3,?)', (topic, article, topic))
            db.execute('''INSERT INTO discussion_posts(post_id,discussion_id,author,posted_at,body,cite_article_id)
                          VALUES (?,?,?,0,'opening',?)''', (topic, topic, author, article))
        reply = receipt(db, 118, author)
        sql = '''INSERT INTO discussion_posts(post_id,discussion_id,reply_to_id,author,posted_at,body,cite_post_id)
                 VALUES (?,?,?,?,0,'independent reply',?)'''
        with case.assertRaisesRegex(sqlite3.IntegrityError, 'FOREIGN KEY'):
            db.execute(sql, (reply, first, second, author, second))
        db.execute(sql, (reply, first, first, author, second))
        db.execute('UPDATE article_discussions SET last_post_id=? WHERE discussion_id=?', (reply, first))
        db.commit()
    case.call(case.a, 'withdraw-article', dict(article_id=source))
    case.reject('not_found', case.b, 'article', dict(article_id=source))
    with store.connect(case.path) as db:
        db.execute('BEGIN IMMEDIATE')
        case.assertEqual(db.execute('SELECT count(*) FROM article_discussions WHERE article_id=?', (article,)).fetchone()[0], 2)
        case.assertEqual(db.execute('SELECT count(*) FROM discussion_posts').fetchone()[0], 3)
        withdrawal = receipt(db, 119, author)
        with case.assertRaises(sqlite3.IntegrityError):
            db.execute('UPDATE discussion_posts SET withdrawn_id=? WHERE post_id=?', (withdrawal, first))
        db.execute('UPDATE discussion_posts SET withdrawn_id=?,body=NULL,cite_article_id=NULL WHERE post_id=?',
                   (withdrawal, first))
        db.commit()
        db.execute('BEGIN')
        row = db.execute('SELECT reply_to_id,body,cite_post_id FROM discussion_posts WHERE post_id=?', (reply,)).fetchone()
        case.assertEqual(tuple(row), (first, 'independent reply', second))
        store.check_snapshot(db)


class FreshDiscussions(GuildTest):
    def test_new_guild(self):
        source = self.call(self.a, 'publish-article', dict(title='source', body='original', share_with_guild=True))
        exercise_posts(self, source['article_id'])
        self.assert_ledger(2000)


class DiscussionUpgrade(GuildTest):
    policy = dict(public_fund_g=100)

    def setUp(self):
        with patch.object(store, 'SCHEMA_VERSION', 84), patch.object(store, 'schema_sql', baseline_sql):
            super().setUp()
            original = dict(title='原文', body='only in original', share_with_guild=True)
            self.source = self.call(self.a, 'publish-article', original)['article_id']
            follow = dict(title='follow', body='independent', share_with_guild=True, cite_id=self.source)
            self.publish = self.b, 'publish-article', follow
            self.receipt = self.call(*self.publish)
            self.question = self.call(self.b, 'ask', original)['question_id']
            answer = self.call(self.a, 'answer', dict(question_id=self.question, body='see source',
                                                      share_with_guild=True, cite_id=self.source))
            self.call(self.b, 'choose-answer', dict(question_id=self.question, answer_id=answer['answer_id']))
            self.original = self.path
            self.path = self.path.parent / 'offline'
            store.backup(self.original, self.path)

    def test_upgrade_replay_and_retry_after_new_writes(self):
        before = history(self.path)
        with self.assertRaisesRegex(ValueError, 'unsupported schema v84'):
            inspect_guild(self.path)
        subprocess.run([sys.executable, '-m', 'yonder.server', 'upgrade', self.path], check=True, timeout=20)
        self.assertEqual(inspect_guild(self.path)['schema_version'], 89)
        self.assertIsNone(ownership.read_state(self.path))
        self.assertEqual(history(self.path), before)
        self.assertEqual(self.call(*self.publish), self.receipt)
        self.assert_ledger(2100)
        with store.connect(self.path) as db:
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                db.execute('DELETE FROM events')
        exercise_posts(self, self.source)
        after = history(self.path)
        with patch.object(migration, 'migrate_v84', side_effect=AssertionError):
            migration.upgrade_guild(self.path)
        self.assertEqual(history(self.path), after)
        self.assertEqual(history(self.original), before)
        self.assertEqual(self.call(*self.publish), self.receipt)
        article = self.read(self.a, 'article', article_id=self.receipt['article_id'])
        answer = self.read(self.a, 'question', question_id=self.question, before=0)['chosen']
        for row in (article, answer):
            self.assertEqual((row['cite_id'], row['cite_status']), (self.source, 'withdrawn'))
        self.assert_ledger(2100)

    def test_upgraded_member_follows_and_acknowledges_without_rewriting_old_receipts(self):
        before = history(self.path)['events']
        migration.upgrade_guild(self.path)
        source = dict(article_id=self.source)
        self.call(self.b, 'watch-article', source)
        topic = self.call(self.a, 'discuss', source | dict(body='new topic', paragraph=1, share_with_guild=True))['discussion_id']
        self.call(self.b, 'mark-discussion', dict(discussion_id=topic, post_id=topic))
        draft = self.read(self.b, 'article-draft', post_id=topic)
        data = dict(title='new', body='notes', share_with_guild=True, cite_id=draft['cite_id'], cite_post_id=topic)
        new = self.call(self.b, 'publish-article', data, 'notes')
        migration.upgrade_guild(self.path)
        self.assertEqual(self.read(self.b, 'discussion-post', post_id=topic)['post']['paragraph'], 1)
        self.assertEqual(self.read(self.b, 'article', paragraph=1, **source)['body'], 'only in original')
        self.assertEqual(self.read(self.b, 'discussion-unread', discussion_id=topic)['read_post_id'], topic)
        self.assertEqual(self.read(self.a, 'article', article_id=new['article_id'])['cite_post_id'], topic)
        self.assertEqual(self.read(self.b, 'discussion-watches', before=0)['items'][0]['article_id'], self.source)
        self.assertEqual(history(self.path)['events'][:len(before)], before)
        self.assert_ledger(2100)

    def test_upgrade_preserves_untyped_backlinks_and_new_revision_notices(self):
        before = history(self.path)
        migration.upgrade_guild(self.path)
        page = dict(article_id=self.source, before=0)
        old, = self.read(self.b, 'article-relations', **page)['items']
        self.assertEqual((old['relation'], old['article_id']), ('citation', self.receipt['article_id']))
        self.call(self.b, 'watch-article', dict(article_id=self.source))
        data = dict(title='新版', body='修订', share_with_guild=True, cite_id=self.source, relation='revision')
        revision = self.call(self.a, 'publish-article', data, 'new')['article_id']
        migration.upgrade_guild(self.path)
        new, previous = self.read(self.b, 'article-relations', **page)['items']
        self.assertEqual(previous, old)
        self.assertEqual((new['relation'], new['article_id']), ('revision', revision))
        notice, = self.read(self.b, 'revision-updates', before=0)['items']
        self.assertEqual(notice['revision_id'], revision)
        self.call(self.b, 'mark-revision', dict(revision_id=revision))
        self.assertEqual(self.call(*self.publish), self.receipt)
        self.assertEqual(history(self.path)['events'][:len(before['events'])], before['events'])
        self.assertEqual(history(self.original), before)
        self.assert_ledger(2100)

    def test_post_rebuild_failure_rolls_back_version_schema_and_history(self):
        before = history(self.path)
        rebuild = migration.migrate_v84

        def break_reference(db, target):
            rebuild(db, target)
            db.execute('UPDATE articles SET cite_id=-1')

        with patch.object(migration, 'migrate_v84', break_reference), self.assertRaisesRegex(ValueError, 'database check'):
            migration.upgrade_guild(self.path)
        self.assertEqual(history(self.path), before)
        with patch.object(store, 'SCHEMA_VERSION', 84):
            self.assertEqual(self.call(*self.publish), self.receipt)
            self.assert_ledger(2100)
        migration.upgrade_guild(self.path)
        self.assertEqual(history(self.path), before)

    def test_crash_during_rebuild_and_retry(self):
        before = history(self.path)
        script = '''import os, sys
from pathlib import Path
from yonder import migration
rebuild = migration.migrate_v84
def crash(db, target):
    rebuild(db, target)
    os._exit(27)
migration.migrate_v84 = crash
migration.upgrade_guild(Path(sys.argv[1]))'''
        child = subprocess.run([sys.executable, '-c', script, self.path], timeout=20)
        self.assertEqual(child.returncode, 27)
        self.assertEqual(history(self.path), before)
        with patch.object(store, 'SCHEMA_VERSION', 84):
            self.assert_ledger(2100)
        migration.upgrade_guild(self.path)
        self.assertEqual(history(self.path), before)
        self.assertEqual(self.call(*self.publish), self.receipt)

    def test_directory_fencing_and_version_gate(self):
        state = ownership.read_state(self.original)
        with ownership.exclusive(self.original), self.assertRaisesRegex(ValueError, 'writer already running'):
            migration.upgrade_guild(self.original)
        migration.upgrade_guild(self.original)
        self.assertEqual(ownership.read_state(self.original), state)
        ownership.require_active(self.original, inspect_guild(self.original))
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            db.execute('PRAGMA user_version=83')
        with self.assertRaisesRegex(ValueError, 'unsupported schema v83'):
            migration.upgrade_guild(self.path)
