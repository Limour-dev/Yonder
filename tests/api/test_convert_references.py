"""An interrupted offline conversion must leave the old guild usable."""
from contextlib import closing
import sqlite3
from unittest.mock import patch

from .guild import GuildTest
from yonder import convert_references, store


class Conversion(GuildTest):
    def test_detached_notes_are_not_body_offsets(self):
        book = dict(title='Log', body='one\n\ntwo', share_with_guild=True)
        old = self.call(self.a, 'publish-article', book)['article_id']
        other = self.call(self.b, 'publish-article', book)['article_id']
        post = self.call(self.b, 'discuss', dict(article_id=other, body='why', share_with_guild=True))['post_id']
        self.call(self.b, 'watch-article', dict(article_id=old))
        body = '³\n\n\0{D:0000000000000001:0000000000000002:0000000000000003}'
        work = self.call(self.a, 'publish-article', dict(book, body=body, relations=[
            dict(source_article_id=old, relation='revision'), dict(source_article_id=other, relation='response')]), 'later')
        self.call(self.a, 'withdraw-article', dict(article_id=old))
        ref = dict(article_id=work['article_id'])
        source, peer, event, speech = [int(v, 16) for v in (old, other, work['article_id'], post)]
        path = self.path / store.DB_NAME
        # Reproduce the input columns of v119 around real events, originals and grants.
        with closing(sqlite3.connect(path)) as db:
            db.executescript('''DROP TABLE article_relations;
                CREATE TABLE article_citations(article_id,position,source_id,paragraph,relation,cite_post_id);
                ALTER TABLE discussion_posts ADD COLUMN cite_post_id INTEGER;
                ALTER TABLE discussion_posts ADD COLUMN cite_article_id INTEGER;
                PRAGMA user_version=119;''')
            db.executemany('INSERT INTO article_citations VALUES(?,?,?,?,?,?)', [
                (event, 0, peer, 2, 'citation', speech), (event, 1, source, 1, 'revision', None),
                (event, 2, peer, None, 'response', None)])
            db.execute('UPDATE discussion_posts SET cite_article_id=?', (source,))
            db.commit()
            before = list(db.execute('SELECT * FROM events ORDER BY id'))
        with patch.object(store, 'check_database', side_effect=[None, ValueError('interrupted')]):
            with self.assertRaisesRegex(ValueError, 'interrupted'):
                convert_references.convert(self.path)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (119,))
            self.assertEqual(db.execute('SELECT count(*) FROM article_citations').fetchone(), (3,))
        convert_references.convert(self.path)
        with store.connect(self.path) as db:
            self.assertEqual(list(map(tuple, db.execute('SELECT * FROM events ORDER BY id'))), before)
            self.assertEqual(list(map(tuple, db.execute('''SELECT offset,note_number,paragraph FROM mentions
                WHERE event_id=? AND object_id=?''', (event, source)))), [(None, 2, 1)])
        read = self.read(self.b, 'article', **ref)
        self.assertEqual(read['body'], body)
        first, second, third = read['historical_notes']
        self.assertEqual([first['number'], second['number'], third['number']], [1, 2, 3])
        self.assertEqual((first['post_id'], first['paragraph']), (post, 2))
        self.assertEqual(second['article_status'], 'withdrawn')
        self.assertNotIn('paragraph', second)
        self.assertEqual([row['relation'] for row in read['relations']], ['revision', 'response'])
        self.assertEqual(self.read(self.b, 'revision-updates')['items'][0]['revision_id'], work['article_id'])
        keyword = '\0{D:%s:%s:%s:2}' % (work['node_id'], work['guild_id'], other)
        hit, = self.read(self.b, 'search', keyword=keyword)['items']
        self.assertEqual(hit['article_id'], work['article_id'])
        self.assertIsNone(hit.get('matched_paragraph'))
        note, = self.read(self.a, 'discussion-post', post_id=post)['post']['historical_notes']
        self.assertEqual(note, dict(article_id=old, article_status='withdrawn'))
        self.call(self.b, 'withdraw-discussion-post', dict(post_id=post))
        self.assertEqual(self.read(self.b, 'article', **ref)['historical_notes'][0]['post_status'], 'withdrawn')
        self.assert_ledger(2000)
