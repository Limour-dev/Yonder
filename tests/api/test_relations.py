"""A definition opens all of its roles, but never grants access to a statement."""
from unittest.mock import patch

from yonder import store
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

    def test_mark_outlives_its_last_claim_and_has_no_location(self):
        label = self.call(self.a, 'define-relation', dict(title='称作', roles=[
            dict(name='所指', kind='Z'), dict(name='名字', kind='text')]))
        key = dict(relation_id=label['relation_id'])
        mark = address('Z', self.book, 'article_id')
        other = address('Z', self.book | {'node_id': '7fffffffffffffff'}, 'article_id')
        self.reject('invalid_reference', self.b, 'publish-article',
                    dict(body=mark[:-1] + ':1}', share_with_guild=True))
        self.reject('invalid_relation', self.b, 'relate', key | dict(bindings=pairs(所指=self.doc, 名字="'雾'")))
        claim = key | dict(bindings=pairs(所指=mark, 名字="'雾'"))
        receipt = self.call(self.a, 'relate', claim)
        self.assertFalse(self.read(self.b, 'find', **key, bindings=pairs(所指=other))['items'])
        self.reject('unknown_action', self.a, 'withdraw-assertion', dict(assertion_id=receipt['assertion_id']))
        self.assertTrue(self.read(self.b, 'mentions', targets=[mark])['items'])
        self.call(self.b, 'relate', claim)
        uses = self.read(self.a, 'relations', focus=mark)['items']
        self.assertIn('称作', {r['title'] for r in uses})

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

    def test_reusing_a_claim_projects_only_the_new_visible_witness(self):
        peer = self.read(self.b, 'me')['member_id']
        letter = self.call(self.a, 'send', dict(member_id=peer, body=self.form))
        space = self.call(self.a, 'create-space', dict(title='studio'))['space_id']
        signed = self.call(self.a, 'make-promise', dict(original_id=letter['message_id'], space_id=space))
        self.assertFalse(self.read(self.b, 'find', **self.query)['items'])
        doc = self.call(self.a, 'publish-article', dict(original_id=signed['promise_id'], share_with_guild=True), 'reuse')
        hit, = self.read(self.b, 'find', **self.query)['items']
        self.assertEqual(hit['source'], address('D', doc, 'article_id', ':1'))
        claim, = hit['claims']
        self.assertEqual(claim['at'], address('D', doc, 'article_id', f":@{doc['article_id']}.0000000000000000"))
        self.assertEqual(claim['record'], f"'{int(self.key['relation_id'], 16)}:{int(doc['article_id'], 16)}:0'")
        self.call(self.b, 'publish-article', dict(body=claim['at'], share_with_guild=True))
        places = self.read(self.b, 'mentions', targets=[self.k], scope=dict(article_id=doc['article_id']))
        self.assertEqual(places['items'][0]['places'][0]['claim'], claim['at'])
        self.reject('not_found', self.b, 'promise', dict(promise_id=signed['promise_id']), '')
        self.assertEqual(self.read(self.a, 'promise', promise_id=signed['promise_id'])['statement'], self.form)

    def test_claims_follow_visibility_and_are_not_cross_joined(self):
        letter = self.call(self.a, 'send', dict(member_id=self.read(self.b, 'me')['member_id'], body=self.form))
        self.assertFalse(self.read(self.b, 'find', **self.query)['items'])
        room = dict(room_id=letter['room_id'])
        private, = self.read(self.b, 'find', scope=room, **self.query)['items']
        self.assertEqual(private['source'], address('M', letter, 'message_id', ':1'))
        quoted = private['claims'][0]['at']
        self.reject('invalid_reference', self.b, 'publish-article', dict(body=quoted, share_with_guild=True), 'private')
        self.call(self.b, 'send', dict(**room, body=quoted))
        self.assertEqual(len(self.read(self.a, 'mentions', targets=[quoted])['items']), 1)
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

    def test_ballot_reason_is_disclosed_to_every_reader_at_the_same_instant(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.call(self.a, 'group', dict(member_ids=[peer], title='study'))['room_id']
        scope = dict(room_id=room)
        poll = self.call(self.a, 'open-poll', dict(scope, title='vote', body='why?', rule='survey', duration_seconds=30))
        key = dict(poll_id=poll['poll_id'])
        self.call(self.b, 'poll-vote', dict(key, choice='yes', share_with_group=True, body=self.form))

        def check(reader, disclosed):
            votes = self.read(reader, 'poll', **key)['votes']
            self.assertEqual([v['reason'] for v in votes], [self.form] if disclosed else [])
            for action, args in [('mentions', dict(targets=[self.k])), ('find', self.query)]:
                hits = self.read(reader, action, scope=scope, **args)['items']
                self.assertEqual([hit['source'] for hit in hits], [address('L', poll, 'poll_id')] if disclosed else [])

        check(self.b, True)
        self.now = '2030-01-02T03:04:34.999+00:00'
        check(self.a, False)
        self.now = '2030-01-02T03:04:35.000+00:00'
        check(self.a, True)

    def test_departure_ends_access_but_not_the_vote_or_its_disclosure_at_close(self):
        scope = dict(space_id=self.call(self.a, 'create-space', dict(title='Studio'))['space_id'])
        peer = self.read(self.b, 'me')['member_id']
        offer = self.call(self.a, 'offer-space', dict(scope, version=1, kind='invite', member_id=peer))
        self.call(self.b, 'decide-space', dict(offer_id=offer['offer_id'], response='accept'))
        poll = self.call(self.a, 'open-space-poll', dict(scope, version=2, title='vote', body='why?',
                                                         rule='survey', duration_seconds=30))
        key = dict(poll_id=poll['poll_id'])
        self.call(self.b, 'poll-vote', dict(key, choice='yes', share_with_space=True, body=self.form))
        self.assertTrue(self.read(self.b, 'find', scope=scope, **self.query)['items'])
        old = self.call(self.a, 'open-space-poll', dict(scope, version=2, title='old', body='why?',
                                                       rule='survey', duration_seconds=30), 'old')
        historical = dict(poll_id=old['poll_id'])
        self.call(self.b, 'poll-vote', dict(historical, choice='yes', share_with_space=True, body='private'), 'old')
        left = self.call(self.b, 'leave-space', dict(scope, version=2))
        # An earlier node cancelled this other poll on departure; its ballots stay sealed.
        with store.connect(self.path) as db:
            db.execute('INSERT INTO poll_cancellations SELECT ?,id,created_at FROM events WHERE id=?',
                       (int(old['poll_id'], 16), int(left['event_id'], 16)))
            db.commit()
        self.reject('not_found', self.b, 'poll', key, '')
        self.assertFalse(self.read(self.a, 'poll', **key)['closed'])
        self.assertFalse(self.read(self.a, 'find', scope=scope, **self.query)['items'])
        self.call(self.a, 'poll-vote', dict(key, choice='no', share_with_space=True))
        self.now = '2030-01-02T03:05:05.000+00:00'
        detail = self.read(self.a, 'poll', **key)
        self.assertEqual(detail['eligible_count'], 2)
        self.assertEqual({v['choice'] for v in detail['votes']}, {'yes', 'no'})
        self.assertTrue(self.read(self.a, 'mentions', scope=scope, targets=[self.k])['items'])
        self.assertTrue(self.read(self.a, 'find', scope=scope, **self.query)['items'])
        sealed = self.read(self.a, 'poll', **historical)
        self.assertEqual((sealed['outcome'], sealed['votes']), ('cancelled', []))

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

    def test_granted_draft_is_readable_by_address_but_not_listed_in_the_guild(self):
        space = self.call(self.a, 'create-space', dict(title='Studio'))['space_id']
        draft = self.call(self.a, 'write-draft', dict(space_id=space, body=self.form, share_with_future=True))
        source = address('F', draft, 'draft_id')
        peer = self.read(self.b, 'me')['member_id']
        key = dict(draft_id=draft['draft_id'])
        self.call(self.a, 'draft-access', dict(key, read_member_id=peer))
        relation, = self.read(self.b, 'relations', focus=source)['items']
        query = dict(relation_id=relation['relation_id'], bindings=pairs(出处=source, 目标=self.doc))
        hit, = self.read(self.b, 'find', **query)['items']
        self.assertEqual(hit['source'], address('F', draft, 'draft_id', ':1'))
        self.assertFalse(self.read(self.b, 'find', scope='guild', **query)['items'])
        self.assertFalse(self.read(self.b, 'mentions', targets=[self.doc], scope='guild')['items'])
        direct = self.query | dict(scope=key)
        claim, = self.read(self.b, 'find', **direct)['items'][0]['claims']
        self.assertTrue(claim['at'].startswith(source[:-1] + ':@'))
        self.reject('invalid_reference', self.b, 'publish-article', dict(body=claim['at'], share_with_guild=True))
        self.call(self.a, 'draft-access', dict(key, revoke_member_id=peer), 'revoke')
        self.reject('not_found', self.b, 'draft', key, '')
        self.reject('not_found', self.b, 'find', query, '')
        self.reject('not_found', self.b, 'find', direct, '')

    def test_draft_claims_follow_each_listing_not_just_read_access(self):
        space = dict(space_id=self.call(self.a, 'create-space', dict(title='Studio'))['space_id'])
        peer = self.read(self.b, 'me')['member_id']
        offer = self.call(self.a, 'offer-space', dict(space, version=1, kind='invite', member_id=peer))
        self.call(self.b, 'decide-space', dict(offer_id=offer['offer_id'], response='accept'))
        draft = self.call(self.a, 'write-draft', dict(space, body=self.form, space_access='none', share_with_future=True))
        key = dict(draft_id=draft['draft_id'])

        def listed(scope, expected):
            for action, query, suffix in [('mentions', dict(targets=[self.k]), ''), ('find', self.query, ':1')]:
                hits = self.read(self.b, action, scope=scope, **query)['items']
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
