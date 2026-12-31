"""A definition opens all of its roles, but never grants access to a statement."""
from unittest.mock import patch

from .guild import GuildTest
from .test_mentions import address
from .queries import ask


def pairs(**values):
    return [dict(name=name, value=value) for name, value in values.items()]


class Relations(GuildTest):
    def setUp(self):
        super().setUp()
        me = self.read(self.a, 'me')
        self.user = address('U', me, 'member_id')
        self.book = self.call(self.a, 'publish-article', dict(body='ice', share_with_guild=True))
        self.doc = address('D', self.book, 'article_id')
        self.key = self.call(self.b, 'publish-article', dict(body='译介', share_with_guild=True, roles=[
            dict(name='原作', kind='D'), dict(name='译者', kind='U'), dict(name='译本', kind='*')]), 'translation')
        self.table = address('D', self.key, 'article_id')
        self.sql = f'SELECT * FROM {self.table}'
        self.form = self.table + f'（原作：{self.doc}，译者：{self.user}，译本：{self.doc}）'

    def test_mark_outlives_its_last_claim_and_has_no_location(self):
        label = self.call(self.a, 'publish-article', dict(body='称作', share_with_guild=True, roles=[
            dict(name='所指', kind='Z'), dict(name='名字', kind='text')]), 'label')
        table = address('D', label, 'article_id')
        mark = address('Z', self.book, 'article_id')
        other = address('Z', self.book | {'node_id': '7fffffffffffffff'}, 'article_id')
        self.reject('invalid_reference', self.b, 'publish-article',
                    dict(body=mark[:-1] + ':1}', share_with_guild=True))
        claim = dict(public=True, body=f"{table}（所指：{mark}，名字：'雾'）")
        self.reject('invalid_relation', self.b, 'send', dict(claim, body=claim['body'].replace(mark, self.doc)))
        self.call(self.a, 'send', claim)
        self.assertFalse(self.read(self.b, 'answers', **ask(f'SELECT * FROM {table} WHERE 所指={other}'))['items'])
        self.assertTrue(self.read(self.b, 'mentions', targets=[mark])['items'])
        self.call(self.b, 'send', claim)
        uses = self.read(self.a, 'answers', **ask(f'SELECT * FROM {table} WHERE 所指={mark}'), evidence=True)['items']
        self.assertEqual(len({row['claims'][0]['author_id'] for row in uses}), 2)

    def test_reusing_a_claim_projects_only_the_new_visible_witness(self):
        peer = self.read(self.b, 'me')['member_id']
        letter = self.call(self.a, 'send', dict(member_id=peer, body=self.form))
        space = self.call(self.a, 'create-space', dict(title='studio'))['space_id']
        signed = self.call(self.a, 'make-promise', dict(original_id=letter['message_id'], space_id=space))
        self.assertFalse(self.read(self.b, 'answers', **ask(self.sql))['items'])
        doc = self.call(self.a, 'publish-article', dict(original_id=signed['promise_id'], share_with_guild=True), 'reuse')
        hit, = self.read(self.b, 'answers', **ask(self.sql))['items']
        self.assertEqual(hit['source'], address('D', doc, 'article_id', ':1'))
        claim, = hit['claims']
        self.assertEqual(claim['at'], address('D', doc, 'article_id', f":@{doc['article_id']}.0000000000000000"))
        self.assertEqual(claim['record'], f"'{int(self.key['article_id'], 16)}:{int(doc['article_id'], 16)}:0'")
        self.call(self.b, 'publish-article', dict(body=claim['at'], share_with_guild=True))
        places = self.read(self.b, 'mentions', targets=[self.table], scope=dict(article_id=doc['article_id']))
        self.assertEqual(places['items'][0]['places'][0]['claim'], claim['at'])
        self.reject('not_found', self.b, 'promise', dict(promise_id=signed['promise_id']), '')
        self.assertEqual(self.read(self.a, 'promise', promise_id=signed['promise_id'])['statement'], self.form)

    def test_claims_follow_visibility_and_are_not_cross_joined(self):
        letter = self.call(self.a, 'send', dict(member_id=self.read(self.b, 'me')['member_id'], body=self.form))
        self.assertFalse(self.read(self.b, 'answers', **ask(self.sql))['items'])
        room = dict(room_id=letter['room_id'])
        private, = self.read(self.b, 'answers', **ask(self.sql, scope=room))['items']
        self.assertEqual(private['source'], address('M', letter, 'message_id', ':1'))
        quoted = private['claims'][0]['at']
        self.reject('invalid_reference', self.b, 'publish-article', dict(body=quoted, share_with_guild=True), 'private')
        self.call(self.b, 'send', dict(**room, body=quoted))
        self.assertEqual(len(self.read(self.a, 'mentions', targets=[quoted])['items']), 1)
        self.call(self.c, 'join', self.invitation())
        self.reject('not_found', self.c, 'answers', ask(self.sql, scope=room), '')
        self.assertFalse(self.read(self.c, 'answers', **ask(f'SELECT * FROM bindings WHERE 出处={quoted}'))['items'])
        other = self.form.replace('译本：' + self.doc, '译本：' + self.table)
        with patch('yonder.originals.BLOCK', 7):
            text = 'test\n\n' + self.form + '\n\n' + other
            doc = self.call(self.b, 'publish-article', dict(body=text, share_with_guild=True))
            first = self.read(self.b, 'answers', **ask(self.sql), page_size=1)
            self.assertEqual(first['items'][0]['source'], address('D', doc, 'article_id', ':2'))
            second = self.read(self.b, 'answers', **ask(self.sql), before=first['next_before'])
            self.assertEqual(second['items'][0]['source'], address('D', doc, 'article_id', ':3'))
            self.assertIsNone(second['next_before'])
            bound = ask(self.sql, bindings=pairs(译本=self.table))
            self.assertEqual(len(self.read(self.b, 'answers', **bound)['items']), 1)

    def test_reserved_roles_and_complete_claims(self):
        roles = [dict(name='原作', kind='D')] * 2
        self.reject('invalid_fields', self.a, 'publish-article', dict(body='重复', share_with_guild=True, roles=roles))
        for text in [self.form[:-1], self.form.replace('译本', '原作'), self.form.replace(self.user, self.doc),
                     self.form.replace('原作', '不存在的角色')]:
            self.reject('invalid_relation', self.b, 'publish-article', dict(body=text, share_with_guild=True))
        self.reject('invalid_question', self.b, 'answers', ask(self.sql, bindings=pairs(原作=self.user)), '')
        aside = self.table + '（译介）和' + self.table + '（这段话只是在解释它的名字）'
        with patch('yonder.originals.BLOCK', 5):
            self.call(self.b, 'publish-article', dict(body=aside, share_with_guild=True))
            self.assertEqual(len(self.read(self.a, 'mentions', targets=[self.table])['items'][0]['places']), 2)
            self.assertFalse(self.read(self.a, 'answers', **ask(self.sql))['items'])

    def test_ballot_reason_is_disclosed_to_every_reader_at_the_same_instant(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.call(self.a, 'group', dict(member_ids=[peer], title='study'))['room_id']
        scope = dict(room_id=room)
        poll = self.call(self.a, 'open-poll', dict(scope, title='vote', body='why?', rule='survey', duration_seconds=30))
        key = dict(poll_id=poll['poll_id'])
        self.call(self.b, 'poll-vote', dict(key, choice='yes', share_with_group=True, body=self.form))

        def check(reader, disclosed):
            votes = self.read(reader, 'poll', **key)['votes']
            self.assertEqual([v['body'] for v in votes], [self.form] if disclosed else [])
            for hits in (self.read(reader, 'mentions', targets=[self.table], scope=scope)['items'],
                         self.read(reader, 'answers', **ask(self.sql, scope=scope))['items']):
                self.assertEqual([hit['source'] for hit in hits], [address('L', poll, 'poll_id')] if disclosed else [])

        check(self.b, True)
        self.now = '2030-01-02T03:04:34.999+00:00'
        check(self.a, False)
        self.now = '2030-01-02T03:04:35.000+00:00'
        check(self.a, True)

    def test_departure_ends_access_but_not_the_vote_or_its_disclosure_at_close(self):
        scope = dict(space_id=self.call(self.a, 'create-space', dict(title='Studio'))['space_id'])
        peer = self.read(self.b, 'me')['member_id']
        self.call(self.a, 'grant-entry', dict(scope, member_id=peer))
        self.call(self.b, 'enter-space', scope)
        poll = self.call(self.a, 'open-space-poll', dict(scope, version=2, title='vote', body='why?',
                                                         rule='survey', duration_seconds=30))
        key = dict(poll_id=poll['poll_id'])
        self.call(self.b, 'poll-vote', dict(key, choice='yes', share_with_space=True, body=self.form))
        self.assertTrue(self.read(self.b, 'answers', **ask(self.sql, scope=scope))['items'])
        self.call(self.b, 'leave-space', dict(scope, version=2))
        self.reject('not_found', self.b, 'poll', key, '')
        self.assertFalse(self.read(self.a, 'poll', **key)['closed'])
        self.assertFalse(self.read(self.a, 'answers', **ask(self.sql, scope=scope))['items'])
        self.call(self.a, 'poll-vote', dict(key, choice='no', share_with_space=True))
        self.now = '2030-01-02T03:05:05.000+00:00'
        detail = self.read(self.a, 'poll', **key)
        self.assertEqual(detail['eligible_count'], 2)
        self.assertEqual({v['choice'] for v in detail['votes']}, {'yes', 'no'})
        self.assertTrue(self.read(self.a, 'mentions', scope=scope, targets=[self.table])['items'])
        self.assertTrue(self.read(self.a, 'answers', **ask(self.sql, scope=scope))['items'])

    def test_read_mentions_from_a_private_source_without_widening_its_audience(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.call(self.a, 'group', dict(member_ids=[peer], title='study'))['room_id']
        poll = self.call(self.a, 'open-poll', dict(room_id=room, title='vote', body=self.doc,
                                                rule='survey', duration_seconds=30))
        space = self.call(self.a, 'create-space', dict(title='Studio'))['space_id']
        draft = self.call(self.a, 'write-draft', dict(space_id=space, body='ice\n\n' + self.doc,
                                                   share_with_future=True, space_access='none'))
        self.call(self.c, 'join', self.invitation())
        for source, scope in [(address('L', poll, 'poll_id'), dict(room_id=room)),
                              (address('F', draft, 'draft_id', ':2'), dict(draft_id=draft['draft_id']))]:
            query = ask('SELECT * FROM 提及', scope=scope, bindings=pairs(出处=source, 目标=self.doc))
            hit, = self.read(self.a, 'answers', **query)['items']
            self.assertEqual(hit['source'], source)
            self.reject('not_found', self.c, 'answers', query, '')
            self.reject('invalid_reference', self.a, 'mentions', dict(targets=[source]), '')

    def test_granted_draft_is_readable_by_address_but_not_listed_in_the_guild(self):
        space = self.call(self.a, 'create-space', dict(title='Studio'))['space_id']
        draft = self.call(self.a, 'write-draft', dict(space_id=space, body=self.form, share_with_future=True))
        source = address('F', draft, 'draft_id')
        peer = self.read(self.b, 'me')['member_id']
        key = dict(draft_id=draft['draft_id'])
        self.call(self.a, 'draft-access', dict(key, read_member_id=peer))
        bindings = pairs(出处=source, 目标=self.doc)
        query = ask('SELECT * FROM 提及', scope=key, bindings=bindings)
        hit, = self.read(self.b, 'answers', **query)['items']
        self.assertEqual(hit['source'], address('F', draft, 'draft_id', ':1'))
        self.assertFalse(self.read(self.b, 'answers', **ask('SELECT * FROM 提及', bindings=bindings))['items'])
        self.assertFalse(self.read(self.b, 'mentions', targets=[self.doc], scope='guild')['items'])
        direct = ask(self.sql, scope=key)
        claim, = self.read(self.b, 'answers', **direct)['items'][0]['claims']
        self.assertTrue(claim['at'].startswith(source[:-1] + ':@'))
        self.reject('invalid_reference', self.b, 'publish-article', dict(body=claim['at'], share_with_guild=True))
        self.call(self.a, 'draft-access', dict(key, revoke_member_id=peer), 'revoke')
        self.reject('not_found', self.b, 'draft', key, '')
        self.reject('not_found', self.b, 'answers', query, '')
        self.reject('not_found', self.b, 'answers', direct, '')

    def test_draft_claims_follow_each_listing_not_just_read_access(self):
        space = dict(space_id=self.call(self.a, 'create-space', dict(title='Studio'))['space_id'])
        peer = self.read(self.b, 'me')['member_id']
        self.call(self.a, 'grant-entry', dict(space, member_id=peer))
        self.call(self.b, 'enter-space', space)
        draft = self.call(self.a, 'write-draft', dict(space, body=self.form, space_access='none', share_with_future=True))
        key = dict(draft_id=draft['draft_id'])

        def listed(scope, expected):
            for hits, suffix in [(self.read(self.b, 'mentions', targets=[self.table], scope=scope)['items'], ''),
                                 (self.read(self.b, 'answers', **ask(self.sql, scope=scope))['items'], ':1')]:
                sources = [address('F', draft, 'draft_id', suffix)] if expected else []
                self.assertEqual([hit['source'] for hit in hits], sources)

        self.call(self.a, 'draft-access', dict(key, read_member_id=peer))
        listed(space, True)
        listed('guild', False)
        self.call(self.a, 'draft-access', dict(key, share_with_guild=True), 'publish')
        listed(space, True)
        listed('guild', True)
        self.call(self.a, 'draft-access', dict(key, space_only=True), 'withdraw')
        listed(space, False)
        listed('guild', False)

    def test_native_relations(self):
        new = self.call(self.a, 'publish-article', dict(body=self.doc, share_with_guild=True,
                        relations=[dict(source_article_id=self.book['article_id'], relation='revision')]), 'new')
        later = address('D', new, 'article_id')
        for title, values in [('发表', dict(作者=self.user, 文献=self.doc)), ('修订', dict(新文献=later, 原文献=self.doc)),
                              ('提及', dict(出处=later, 目标=self.doc))]:
            for role, value in values.items():
                query = ask(f'SELECT * FROM {title}', bindings=pairs(**{role: value}))
                result = self.read(self.a, 'answers', **query)
                self.assertTrue(result['items'])
                self.assertNotIn('claims', result['items'][0])
