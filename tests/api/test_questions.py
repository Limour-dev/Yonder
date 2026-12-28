"""An address survives changes in answers. A question never conveys the writer's access."""
from contextlib import closing
from pathlib import Path
import sqlite3
from unittest.mock import patch

from tools.upgrade_questions import upgrade
from yonder import questions, store
from yonder.common import encode, hex_id
from .guild import GuildTest
from .test_mentions import address
from .test_relations import pairs


def search(action, **fields):
    return encode([action, fields]).decode()


class Questions(GuildTest):
    def test_correlated_roles_and_live_provenance(self):
        first = self.call(self.a, 'publish-article', dict(body='ice', share_with_guild=True))
        second = self.call(self.b, 'publish-article', dict(body='ice', share_with_guild=True))
        a, b = (address('U', self.read(actor, 'me'), 'member_id') for actor in (self.a, self.b))
        doc = address('D', first, 'article_id')
        other = address('D', second, 'article_id')
        relation = self.call(self.a, 'define-relation', dict(title='获奖', roles=[
            dict(name='获奖者', kind='U'), dict(name='获奖作品', kind='D')]))['relation_id']
        for key, author, work in [('one', a, doc), ('two', b, other), ('cross', a, other)]:
            self.call(self.b, 'relate', dict(relation_id=relation, bindings=pairs(获奖者=author, 获奖作品=work)), key)
        text = search('search', keyword='ice')
        q = self.call(self.a, 'register-question', dict(definitions=[text]))
        self.assertEqual(q['question_id'], self.call(self.b, 'register-question', dict(definitions=[text]))['question_id'])
        authors = address('Q', q, 'question_id', ':作者')
        books = address('Q', q, 'question_id', ':文献')
        query = dict(relation_id=relation, bindings=pairs(获奖作品=books, 获奖者=authors))
        rows = self.read(self.b, 'find', **query)['items']
        self.assertEqual([(v['bindings'][0]['value'], v['bindings'][1]['value']) for v in rows], [(b, other), (a, doc)])
        arg = dict(question_id=q['question_id'], role='作者', page_size=1)
        page = self.read(self.b, 'answers', **arg)
        self.assertEqual(page['items'][0]['source'], other)
        self.assertEqual(self.read(self.b, 'answers', **arg, before=page['next_before'])['items'][0]['source'], doc)
        body = '问问' + authors
        note = self.call(self.b, 'publish-article', dict(body=body, share_with_guild=True), 'note')
        self.assertEqual(self.read(self.a, 'article', article_id=note['article_id'])['body'], body)
        self.assertFalse(self.read(self.a, 'mentions', targets=[books])['items'])
        self.assertNotIn(address('D', note, 'article_id'), [r['source'] for r in self.read(self.a, 'mentions', targets=[a])['items']])
        self.call(self.a, 'withdraw-article', dict(article_id=first['article_id']))
        self.assertEqual(len(self.read(self.a, 'find', **query)['items']), 1)
        self.reject('invalid_reference', self.b, 'send', dict(public=True, body=authors.replace('作者', '读者')))

    def test_one_witness_per_target_even_across_excerpt_pages(self):
        targets = sorted(address('U', self.read(who, 'me'), 'member_id') for who in (self.a, self.b))
        book = self.call(self.a, 'publish-article', dict(body=targets[0] * 23 + '\n\n' + targets[1], share_with_guild=True))
        text = search('mentions', scope='guild', targets=targets)
        q = self.call(self.a, 'register-question', dict(definitions=[text]))
        places = [address('D', book, 'article_id', ':' + n) for n in '12']
        original = address('D', book, 'article_id')
        page = self.read(self.b, 'answers', question_id=q['question_id'], role='原件')
        self.assertEqual(page['definition'], text)
        self.assertEqual(page['items'], [dict(bindings=pairs(原件=original), source=original, witnesses=places)])
        follow = search('find', relation_id=hex_id(1), bindings=pairs(文献=address('Q', q, 'question_id', ':原件')))
        row, = self.read(self.b, 'answers', questions=[follow], question_id=hex_id(questions.identity(follow)), role='作者')['items']
        self.assertEqual(row['witnesses'], places)

    def test_private_dependencies_are_not_registered(self):
        member = self.read(self.b, 'me')['member_id']
        letter = self.call(self.a, 'send', dict(member_id=member, body='quiet'))
        private = search('mentions', targets=[address('M', letter, 'message_id')], scope={'room_id': letter['room_id']})
        public = search('people', skill='browser')
        self.reject('private_question', self.a, 'register-question', dict(definitions=[public, private]))
        self.reject('not_found', self.a, 'question', dict(question_id=hex_id(questions.identity(public))))
        for text in (search('send', body='test'), search('search', page_size=3), search('search', read_session=True)):
            self.reject('invalid_question', self.a, 'register-question', dict(definitions=[text]))
        self.call(self.c, 'join', self.invitation())
        data = dict(question_id=hex_id(questions.identity(private)), questions=[private])
        self.reject('not_found', self.c, 'answers', data)
        self.assertFalse(self.read(self.b, 'answers', **data)['items'])


class Upgrade(GuildTest):
    def setUp(self):
        read = Path.read_text

        def old(path, *args, **kwargs):
            sql = read(path, *args, **kwargs)
            if path.name == 'schema.sql':
                sql = sql[:sql.index('CREATE TABLE questions')] + sql[sql.index('CREATE TABLE assertions'):]
                sql = sql.replace('BETWEEN 0 AND 120', 'BETWEEN 0 AND 119')
            return sql

        with patch.object(Path, 'read_text', old), patch.object(store, 'SCHEMA_VERSION', 122):
            super().setUp()
            self.note = self.call(self.a, 'publish-article', dict(body='before', share_with_guild=True))
            self.letter = self.call(self.a, 'send', dict(member_id=self.read(self.b, 'me')['member_id'], body='private'))
            self.call(self.c, 'join', self.invitation())
            notice = self.call(self.a, 'post-issue', dict(title='index', body='help'))
            self.promise = self.call(self.b, 'make-promise', dict(issue_id=notice['issue_id'], statement='review'))
            self.wallet = self.read(self.a, 'wallet')

    def test_offline_upgrade_rolls_back_and_keeps_originals(self):
        def fail(db):
            raise RuntimeError('interrupted')

        with self.assertRaises(RuntimeError):
            upgrade(self.path, before_commit=fail)
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 122)
            self.assertIsNone(db.execute("SELECT sql FROM sqlite_schema WHERE name='questions'").fetchone())
        upgrade(self.path)
        self.assertEqual(self.read(self.a, 'wallet'), self.wallet)
        self.assertEqual(self.read(self.a, 'promise', promise_id=self.promise['promise_id'])['statement'], 'review')
        self.assertEqual(self.read(self.a, 'me')['guild_id'], self.note['guild_id'])
        self.assertEqual(self.read(self.b, 'article', article_id=self.note['article_id'])['body'], 'before')
        self.reject('not_found', self.c, 'message', dict(message_id=self.letter['message_id']))
        self.assertEqual(self.read(self.b, 'message', message_id=self.letter['message_id'])['body'], 'private')
        self.call(self.a, 'register-question', dict(definitions=[search('search')]))
