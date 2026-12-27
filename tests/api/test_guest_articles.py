"""Separate opt-in, revocation and anonymous projections."""

from .guild import GuildTest
from yonder import guest_library as guest, store
from yonder.common import hex_id

ARTICLE = dict(title='UTC', body='文字 %_clock', share_with_guild=True)
OPEN = dict(share_with_guests=True)
CLOSE = dict(guild_only=True)


class GuestAccess(GuildTest):
    def setUp(self):
        super().setUp()
        self.source = self.call(self.a, 'publish-article', ARTICLE | dict(title='internal'))['article_id']
        self.article = self.call(self.b, 'publish-article', ARTICLE | dict(relations=[dict(source_article_id=self.source, relation='response')]))['article_id']
        self.ref = dict(article_id=self.article)
        self.grant = self.b, 'article-access', self.ref | OPEN, 'grant'

    def test_only_author_explicit_scope_and_social_restrictions(self):
        self.reject('invalid_fields', self.a, 'publish-article', ARTICLE | OPEN)
        self.reject('unauthorized', self.c, 'article-access', self.ref | OPEN)
        self.reject('unknown_action', self.b, 'guest-article', self.ref)
        for invalid in ({}, OPEN | CLOSE, dict(share_with_guests=1), dict(guild_only=False), dict(share_with_guild=True)):
            self.reject('invalid_fields', self.b, 'article-access', self.ref | invalid)
        for scope in (OPEN, CLOSE):
            self.reject('forbidden', self.a, 'article-access', self.ref | scope)
        self.assertIsNone(guest.article(self.path, self.article))
        self.call(*self.grant)
        self.call(self.c, 'join', self.invitation())
        self.appoint_appeals()
        report = self.call(self.c, 'report', dict(member_id=self.read(self.b, 'me')['member_id'], body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=60, body='reason'))
        self.call(self.b, 'article-access', self.ref | CLOSE)
        self.reject('restricted', self.b, 'article-access', self.ref | OPEN, 'again')
        self.assertIsNone(guest.article(self.path, self.article))

    def test_minimal_fields_revision_retry_and_withdrawal(self):
        self.call(self.a, 'discuss', self.ref | dict(body='private discussion', share_with_guild=True))
        self.assertEqual(guest.catalogue(self.path), dict(items=[], next_before=None))
        receipt, replay = self.race(self.grant, self.grant)
        self.assertEqual(receipt, replay)
        self.assertTrue(receipt['guest_readable'])
        self.reject('idempotency_conflict', self.b, 'article-access', self.ref | CLOSE, 'grant')
        links = [dict(source_article_id=self.article, relation='revision')]
        revision = self.call(self.b, 'publish-article', ARTICLE | dict(relations=links), 'rev')
        self.assertFalse(self.read(self.a, 'article', article_id=revision['article_id'])['guest_readable'])
        self.assertEqual([row['guest_readable'] for row in self.read(self.a, 'search')['items']], [False, True, False])
        item = self.ref | dict(title=ARTICLE['title'], published_at=self.now)
        self.assertEqual(guest.article(self.path, self.article).read(self.path, 0), ARTICLE['body'].encode())
        for query in ('', 'utc', '%_CLOCK'):
            self.assertEqual(guest.catalogue(self.path, query), dict(items=[item], next_before=None))
        for query in ('internal', 'discussion', '%clock'):
            self.assertEqual(guest.catalogue(self.path, query), dict(items=[], next_before=None))
        for ref in (self.source, revision['article_id'], hex_id(1), 'invalid'):
            self.assertIsNone(guest.article(self.path, ref))
        self.call(self.b, 'article-access', self.ref | CLOSE)
        self.assertEqual(self.call(*self.grant), receipt)
        self.assertFalse(self.read(self.b, 'article', **self.ref)['guest_readable'])
        self.assertIsNone(guest.article(self.path, self.article))
        self.assertFalse(guest.catalogue(self.path)['items'])
        self.call(self.b, 'article-access', self.ref | OPEN, 'reopen')
        self.assertIsNotNone(guest.article(self.path, self.article))
        self.call(self.b, 'withdraw-article', self.ref)
        self.reject('not_found', self.b, 'article-access', self.ref | OPEN, 'late')
        self.assertIsNone(guest.article(self.path, self.article))
        self.assertFalse(guest.catalogue(self.path)['items'])
        with store.connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute('SELECT * FROM guest_articles').fetchall())
        self.assert_ledger(2000)


class ArticleRelations(GuildTest):
    def publish(self, actor, title, links=None):
        data = dict(title=title, body='one\n\ntwo', share_with_guild=True)
        if links:
            data['relations'] = links
        return self.call(actor, 'publish-article', data, title)['article_id']

    def test_merge_revision_and_response_are_independent(self):
        left, right = [self.publish(self.a, title) for title in ('left', 'right')]
        other = self.publish(self.b, 'other')
        for ref in (left, right):
            self.call(self.b, 'watch-article', dict(article_id=ref), ref)
        links = [dict(source_article_id=left, relation='revision'),
                 dict(source_article_id=other, relation='response'),
                 dict(source_article_id=right, relation='revision')]
        for code, bad in [('invalid_fields', dict(links[0], paragraph=2)),
                          ('forbidden', dict(links[1], relation='revision')),
                          ('forbidden', dict(links[2], relation='response'))]:
            self.reject(code, self.a, 'publish-article', ARTICLE | dict(relations=links + [bad]))
        self.assertFalse(self.read(self.b, 'revision-updates')['items'])
        essay = self.publish(self.a, 'essay', links)
        chat = self.read(self.b, 'desk')['chat']
        self.assertGreater(chat['revision_unread'], 0)
        self.assertEqual(chat['revision_unread'], self.read(self.b, 'inbox')['revision_unread'])
        self.assertEqual(chat['unread'], dict(dm=0, group=0))
        self.call(self.a, 'article-access', dict(article_id=essay, **OPEN))
        self.assertEqual(guest.article(self.path, essay).read(self.path, 0), b'one\n\ntwo')
        self.assertIsNone(guest.article(self.path, left))
        self.call(self.a, 'withdraw-article', dict(article_id=left))
        self.reject('not_found', self.a, 'publish-article', ARTICLE | dict(relations=links))
        self.reject('not_found', self.b, 'article-relations', dict(article_id=left))
        first, answer, third = self.read(self.b, 'article-relations', article_id=essay)['relations']
        self.assertEqual(first['source_status'], 'withdrawn')
        self.assertIsNone(first['source_author_id'])
        self.assertIsNone(first['source_title'])
        self.assertEqual(answer['relation'], 'response')
        notice, = self.read(self.b, 'revision-updates')['items']
        self.assertEqual([link['source_article_id'] for link in notice['relations']], [left, right])
        self.assertEqual(third['source_title'], 'right')
        self.call(self.a, 'withdraw-article', dict(article_id=essay), 'remove')
        self.assertFalse(self.read(self.b, 'revision-updates')['items'])
        self.assertFalse(self.read(self.b, 'article-relations', article_id=other)['items'])
        self.assert_ledger(2000)

    def test_filter_later_works_before_paging(self):
        old = self.publish(self.a, 'old')
        revision = self.publish(self.a, 'revision', [dict(source_article_id=old, relation='revision')])
        indirect = self.publish(self.a, 'indirect', [dict(source_article_id=revision, relation='revision')])
        response = dict(source_article_id=old, relation='response')
        # Newer responses would fill the whole first unfiltered page.
        ids = [self.publish(self.b, str(i), [response]) for i in range(21)]
        query = dict(article_id=old)
        self.reject('invalid_fields', self.b, 'article-relations', dict(query, relation='other'))
        page = self.read(self.b, 'article-relations', **query, relation='revision')
        item, = page['items']
        self.assertEqual(item['article_id'], revision)
        self.assertEqual(item['relations'][0]['relation'], 'revision')
        self.assertIsNone(page['next_before'])
        page = self.read(self.b, 'article-relations', **query, relation='response')
        self.assertEqual([row['article_id'] for row in page['items']], ids[:0:-1])
        query['before'] = page['next_before']
        last, = self.read(self.b, 'article-relations', **query, relation='response')['items']
        self.assertEqual(last['article_id'], ids[0])
        self.call(self.a, 'withdraw-article', dict(article_id=revision))
        self.assertFalse(self.read(self.b, 'article-relations', article_id=old, relation='revision')['items'])
        note, = self.read(self.b, 'article', article_id=indirect)['relations']
        self.assertEqual(note['source_article_id'], revision)
        self.assertIsNone(note['source_title'])
        self.assertIsNone(note['source_author_id'])
