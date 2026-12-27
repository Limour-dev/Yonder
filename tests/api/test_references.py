"""One body, explicit objects, across reads, storage and signed editions."""
import sqlite3

from .guild import GuildTest
from yonder import originals, store


FOREIGN = '\0{D:0000000000000001:0000000000000002:0000000000000003}'


class References(GuildTest):
    def test_text_and_objects_are_distinct(self):
        body = '见' + FOREIGN + '\ufffc' + FOREIGN[1:] + FOREIGN
        sent = self.call(self.a, 'send', dict(public=True, body=body))
        mid = sent['message_id']
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], body)
        self.reject('idempotency_conflict', self.a, 'send', dict(public=True, body=body.replace(FOREIGN, '\ufffc')))
        with store.connect(self.path) as db:
            self.assertEqual(list(map(tuple, db.execute('SELECT offset,kind,node_id,guild_id,object_id FROM mentions ORDER BY offset'))),
                             [(3, 'D', 1, 2, 3), (63, 'D', 1, 2, 3)])
            self.assertEqual(db.execute('SELECT count(*) FROM object_addresses').fetchone()[0], 1)
            raw = db.execute('SELECT content FROM originals WHERE event_id=?', (int(mid, 16),)).fetchone()[0]
            self.assertEqual(raw.decode(), body.replace(FOREIGN, '\ufffc'))
        self.call(self.a, 'withdraw-message', dict(message_id=mid))
        with store.connect(self.path) as db:
            self.assertFalse(db.execute('SELECT 1 FROM object_addresses').fetchone())
        for invalid in (FOREIGN[:-1], FOREIGN.replace('D:', 'M:'), FOREIGN.replace('3}', '0}'), '\0'):
            self.reject('invalid_reference', self.a, 'send', dict(public=True, body=invalid), 'bad')

    def test_search_compares_world_addresses_in_windows(self):
        other = FOREIGN.replace('2:', '4:')
        body = '前' + other * 400 + '\ufffc' + FOREIGN + other
        mid = self.call(self.a, 'send', dict(public=True, body=body))['message_id']
        with store.connect(self.path, readonly=True) as db:
            queries = []
            db.set_trace_callback(queries.append)
            self.assertEqual(originals.find(db, int(mid, 16), FOREIGN), 402)
            self.assertLessEqual(sum('FROM mentions' in sql for sql in queries), 1)
            self.assertEqual(originals.find(db, int(mid, 16), '\ufffc'), 401)
            self.assertEqual(originals.find(db, int(mid, 16), other + '\ufffc' + FOREIGN), 400)
            self.assertEqual(originals.find(db, int(mid, 16), other + FOREIGN), -1)
            self.assertEqual(originals.find(db, int(mid, 16), FOREIGN[1:]), -1)

    def test_paragraph_is_part_of_the_reference_not_the_address(self):
        third, eighth = [FOREIGN[:-1] + f':{n}}}' for n in (3, 8)]
        text = '🏮' + third + eighth + FOREIGN + third
        article = dict(title='Harbor', body='Notes\n\n' + text, share_with_guild=True)
        ref = self.call(self.a, 'publish-article', article)['article_id']
        self.assertEqual(self.read(self.b, 'article', article_id=ref, paragraph=2)['body'], text)
        with store.connect(self.path) as db:
            self.assertEqual(list(map(tuple, db.execute('SELECT offset,paragraph FROM mentions ORDER BY offset'))),
                             [(11, 3), (14, 8), (17, None), (20, 3)])
            self.assertEqual(db.execute('SELECT count(*) FROM object_addresses').fetchone()[0], 1)
        for keyword in (third, FOREIGN + eighth, '🏮' + FOREIGN, third + FOREIGN + FOREIGN + third):
            hit, = self.read(self.b, 'search', keyword=keyword)['items']
            self.assertEqual(hit['matched_paragraph'], 2)
        for keyword in (third + third, '🏮' + eighth, eighth + third, third.replace(':3}', ':30}')):
            self.assertFalse(self.read(self.b, 'search', keyword=keyword)['items'])

    def test_validate_expression_not_destination(self):
        for invalid in ('0', '03', '-1', '1-3', '9' * 5000, '1000000000000001', '４', ''):
            body = FOREIGN[:-1] + ':' + invalid + '}'
            self.reject('invalid_reference', self.a, 'send', dict(public=True, body=body))
        for kind in ('I', 'F', 'U', 'P', 'C', 'M'):
            body = FOREIGN.replace('D:', kind + ':')[:-1] + ':2}'
            self.reject('invalid_reference', self.a, 'search', dict(keyword=body))
        article = dict(title='old', body='first', share_with_guild=True)
        old = self.call(self.a, 'publish-article', article)
        ref = dict(article_id=old['article_id'])
        self.call(self.b, 'watch-article', ref)
        place = '\0{D:%s:%s:%s:7}' % (old['node_id'], old['guild_id'], old['article_id'])
        self.call(self.a, 'publish-article', dict(article, body=place), 'mention')
        self.assertFalse(self.read(self.b, 'revision-updates')['items'])
        self.reject('invalid_paragraph', self.b, 'article', dict(ref, paragraph=7))
        self.call(self.a, 'withdraw-article', ref)
        self.call(self.b, 'publish-article', dict(article, body=place), 'late')
        self.reject('not_found', self.b, 'article', dict(ref, paragraph=7))
        page = self.read(self.a, 'search', keyword=place, page_size=1)
        self.assertTrue(page['next_before'])
        self.assertEqual(self.read(self.a, 'search', keyword=place, before=page['next_before'])['items'][0]['excerpt'], place)

    def test_edition_and_signed_statement(self):
        c = self.call(self.a, 'create-clause', dict(title='Read', template=FOREIGN + '{work}'))
        edition = dict(clause_id=c['clause_id'], revision_id=c['event_id'])
        fields = [dict(name='work', value='见' + FOREIGN)]
        statement = self.read(self.a, 'fill-clause', **edition, fields=fields)['statement']
        self.assertEqual(statement, FOREIGN + '见' + FOREIGN)
        data = dict(clause=edition, fields=fields, statement=statement)
        self.reject('invalid_fields', self.a, 'make-promise', data | dict(statement=statement.replace(FOREIGN, '\ufffc')))
        receipt = self.call(self.a, 'make-promise', data)
        self.assertEqual(self.read(self.b, 'promise', promise_id=receipt['promise_id'])['statement'], statement)
        with store.connect(self.path) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute('DELETE FROM original_references WHERE event_id=?', (int(receipt['promise_id'], 16),))
