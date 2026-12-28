"""A definition opens all of its roles, but never grants access to a statement."""
from unittest.mock import patch

from .guild import GuildTest
from .test_mentions import address


def pairs(**values):
    return [dict(name=name, value=value) for name, value in values.items()]


class Relations(GuildTest):
    def setUp(self):
        super().setUp()
        me = self.read(self.a, 'me')
        self.user = address('U', me, 'member_id')
        self.book = self.call(self.a, 'publish-article', dict(body='ice', share_with_guild=True))
        self.doc = address('D', self.book, 'article_id')
        self.key = self.call(self.b, 'define-relation', dict(title='译介', roles=[
            dict(name='原作', kind='D'), dict(name='译者', kind='U'), dict(name='译本', kind='*')]))
        self.k = address('K', self.key, 'relation_id')
        self.query = dict(relation_id=self.key['relation_id'])
        self.form = self.k + f'（原作：{self.doc}，译者：{self.user}，译本：{self.doc}）'

    def test_definition_and_authorship_are_independent(self):
        data = self.query | dict(bindings=pairs(译本=self.doc, 原作=self.doc, 译者=self.user), evidence=self.doc)
        receipt = self.call(self.a, 'relate', data)
        self.assertEqual(receipt, self.call(self.a, 'relate', data))
        detail = self.read(self.b, 'assertion', assertion_id=receipt['assertion_id'])
        self.assertTrue(detail['statement'].endswith('\n' + self.doc))
        found = self.read(self.b, 'find', **self.query, bindings=pairs(译者=self.user, 译本=self.doc))
        hit, = found['items']
        self.assertEqual(hit['source'], address('A', receipt, 'assertion_id'))
        self.assertNotEqual(hit['author_id'], found['relation']['creator_id'])
        self.assertEqual(self.read(self.b, 'relations', focus=self.doc)['items'][0]['occupied'], ['原作', '译本'])
        arg = dict(assertion_id=receipt['assertion_id'])
        self.reject('forbidden', self.b, 'withdraw-assertion', arg)
        self.call(self.a, 'withdraw-assertion', arg)
        self.assertFalse(self.read(self.b, 'find', **self.query)['items'])
        self.assertFalse(self.read(self.b, 'mentions', targets=[self.k])['items'])
        self.reject('not_found', self.a, 'assertion', arg, '')

    def test_claims_follow_visibility_and_are_not_cross_joined(self):
        letter = self.call(self.a, 'send', dict(member_id=self.read(self.b, 'me')['member_id'], body=self.form))
        self.assertFalse(self.read(self.b, 'find', **self.query)['items'])
        room = dict(room_id=letter['room_id'])
        private, = self.read(self.b, 'find', scope=room, **self.query)['items']
        self.assertEqual(private['source'], address('M', letter, 'message_id', ':1'))
        self.call(self.c, 'join', self.invitation())
        self.reject('not_found', self.c, 'find', self.query | dict(scope=room), '')
        self.assertNotIn('译介', str(self.read(self.c, 'relations', focus=self.doc)))
        other = self.form.replace('译本：' + self.doc, '译本：' + self.k)
        with patch('yonder.originals.BLOCK', 7):
            text = 'test\n\n' + self.form + '\n\n' + other
            doc = self.call(self.b, 'publish-article', dict(body=text, share_with_guild=True))
            first = self.read(self.b, 'find', **self.query, page_size=1)
            self.assertEqual(first['items'][0]['source'], address('D', doc, 'article_id', ':2'))
            second = self.read(self.b, 'find', **self.query, before=first['next_before'])
            self.assertEqual(second['items'][0]['source'], address('D', doc, 'article_id', ':3'))
            self.assertIsNone(second['next_before'])
            self.assertEqual(len(self.read(self.b, 'find', **self.query, bindings=pairs(译本=self.k))['items']), 1)
        self.call(self.b, 'withdraw-article', dict(article_id=doc['article_id']))
        self.assertFalse(self.read(self.b, 'find', **self.query)['items'])

    def test_reserved_roles_and_complete_claims(self):
        roles = [dict(name='原作', kind='D')] * 2
        self.reject('invalid_fields', self.a, 'define-relation', dict(title='重复', roles=roles))
        for text in [self.form[:-1], self.form.replace('译本', '原作'), self.form.replace(self.user, self.doc),
                     self.form.replace('原作', '不存在的角色')]:
            self.reject('invalid_relation', self.b, 'publish-article', dict(body=text, share_with_guild=True))
        self.reject('invalid_relation', self.b, 'relate', self.query | dict(bindings=pairs(原作=self.doc)))
        self.reject('invalid_relation', self.b, 'find', self.query | dict(bindings=pairs(原作=self.user)), '')
        aside = self.k + '（译介）和' + self.k + '（这段话只是在解释它的名字）'
        with patch('yonder.originals.BLOCK', 5):
            self.call(self.b, 'publish-article', dict(body=aside, share_with_guild=True))
            self.assertEqual(len(self.read(self.a, 'mentions', targets=[self.k])['items'][0]['places']), 2)
            self.assertFalse(self.read(self.a, 'find', **self.query)['items'])

    def test_read_mentions_from_a_private_source_without_widening_its_audience(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.call(self.a, 'group', dict(member_ids=[peer], title='study'))['room_id']
        poll = self.call(self.a, 'open-poll', dict(room_id=room, title='vote', body=self.doc,
                                                rule='survey', duration_seconds=30))
        space = self.call(self.a, 'create-space', dict(title='Studio'))['space_id']
        draft = self.call(self.a, 'write-draft', dict(space_id=space, body='ice\n\n' + self.doc,
                                                   share_with_future=True, space_access='none'))
        self.call(self.c, 'join', self.invitation())
        manuscript = address('F', draft, 'draft_id')
        for source, scope in [(address('L', poll, 'poll_id'), address('R', poll | dict(room_id=room), 'room_id')),
                              (address('F', draft, 'draft_id', ':2'), manuscript)]:
            page = self.read(self.a, 'relations', focus=source)
            self.assertEqual((page['focus'], page['scope']), (source, scope))
            info, = page['items']
            self.assertEqual(info['occupied'], ['出处'])
            query = dict(relation_id=info['relation_id'], bindings=pairs(出处=source, 目标=self.doc))
            hit, = self.read(self.a, 'find', **query)['items']
            self.assertEqual(hit['source'], source)
            self.reject('not_found', self.c, 'find', query, '')
            self.reject('invalid_reference', self.a, 'mentions', dict(targets=[source]), '')

    def test_native_relations(self):
        ids = {r['title']: r['relation_id'] for r in self.read(self.a, 'relations')['items']}
        new = self.call(self.a, 'publish-article', dict(body=self.doc, share_with_guild=True,
                        relations=[dict(source_article_id=self.book['article_id'], relation='revision')]), 'new')
        later = address('D', new, 'article_id')
        for title, values in [('发表', dict(作者=self.user, 文献=self.doc)), ('修订', dict(新文献=later, 原文献=self.doc)),
                              ('提及', dict(出处=later, 目标=self.doc))]:
            for role, value in values.items():
                result = self.read(self.a, 'find', relation_id=ids[title], bindings=pairs(**{role: value}))
                self.assertTrue(result['items'])
            self.reject('invalid_relation', self.a, 'relate', dict(relation_id=ids[title], bindings=pairs(**values)))
        self.assertEqual({r['title'] for r in self.read(self.a, 'relations', focus=self.doc)['items']}, {'发表','修订','提及'})
