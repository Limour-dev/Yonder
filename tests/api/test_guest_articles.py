"""Separate opt-in, revocation and anonymous projections."""

from .guild import GuildTest
from .queries import ask
from .test_mentions import address
from yonder import guest_library as guest, store
from yonder.common import hex_id

ARTICLE = dict(title='UTC', body='文字 %_clock', share_with_guild=True)
OPEN = dict(share_with_guests=True)
CLOSE = dict(guild_only=True)


class GuestAccess(GuildTest):
    def setUp(self):
        super().setUp()
        self.source = self.call(self.a, 'publish-article', ARTICLE | dict(title='internal'))['article_id']
        self.article = self.call(self.b, 'publish-article', ARTICLE)['article_id']
        self.ref = dict(article_id=self.article)
        self.grant = self.b, 'article-access', self.ref | OPEN, 'grant'

    def test_download_handle_does_not_survive_revocation(self):
        self.call(*self.grant)
        stream = guest.article(self.path, self.article)
        self.call(self.b, 'article-access', self.ref | CLOSE, 'remove')
        with self.assertRaises(store.Problem):
            next(stream.chunks(self.path))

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
        self.limit_activity(self.b)
        self.call(self.b, 'article-access', self.ref | CLOSE)
        self.reject('restricted', self.b, 'article-access', self.ref | OPEN, 'again')
        self.assertIsNone(guest.article(self.path, self.article))

    def test_minimal_fields_revision_retry_and_guest_access(self):
        self.call(self.a, 'send', dict(public=True, body='private discussion'))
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
        self.assertEqual(b''.join(guest.article(self.path, self.article).chunks(self.path)), ARTICLE['body'].encode())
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
        self.call(self.b, 'article-access', self.ref | CLOSE, 'again')
        self.assertTrue(self.read(self.a, 'article', **self.ref)['body'])
        self.assertIsNone(guest.article(self.path, self.article))
        self.assertFalse(guest.catalogue(self.path)['items'])
        with store.connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute('SELECT * FROM guest_shelf').fetchall())
        self.assert_ledger(1000)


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
                 dict(source_article_id=right, relation='revision')]
        for code, bad in [('invalid_fields', dict(links[0], paragraph=2)),
                          ('forbidden', dict(source_article_id=other, relation='revision')),
                          ('invalid_fields', dict(links[1], relation='response'))]:
            self.reject(code, self.a, 'publish-article', ARTICLE | dict(relations=links + [bad]))
        self.assertFalse(self.read(self.b, 'revision-updates')['items'])
        essay = self.publish(self.a, 'essay', links)
        chat = self.read(self.b, 'desk')['chat']
        self.assertGreater(chat['revision_unread'], 0)
        self.assertEqual(chat['revision_unread'], self.read(self.b, 'inbox')['revision_unread'])
        self.assertEqual(chat['unread'], dict(dm=0, group=0))
        self.call(self.a, 'article-access', dict(article_id=essay, **OPEN))
        self.assertEqual(b''.join(guest.article(self.path, essay).chunks(self.path)), b'one\n\ntwo')
        self.assertIsNone(guest.article(self.path, left))
        self.call(self.b, 'unwatch-article', dict(article_id=left))
        first, third = self.read(self.b, 'article', article_id=essay)['relations']
        self.assertEqual(first['source_article_id'], left)
        self.assertEqual(first['source_title'], 'left')
        self.assertEqual(third['relation'], 'revision')
        notice, = self.read(self.b, 'revision-updates')['items']
        self.assertEqual([link['source_article_id'] for link in notice['relations']], [left, right])
        self.assertEqual(third['source_title'], 'right')
        self.call(self.b, 'mark-revision', dict(revision_id=essay))
        self.assertFalse(self.read(self.b, 'revision-updates')['items'])
        unrelated = address('D', self.read(self.b, 'me') | dict(article_id=other), 'article_id')
        self.assertFalse(self.read(self.b, 'answers', **ask(f'SELECT * FROM 修订 WHERE 原文献={unrelated}'))['items'])
        self.assert_ledger(1000)

    def test_filter_later_works_before_paging(self):
        old = self.publish(self.a, 'old')
        revision = self.publish(self.a, 'revision', [dict(source_article_id=old, relation='revision')])
        indirect = self.publish(self.a, 'indirect', [dict(source_article_id=revision, relation='revision')])
        doc = address('D', self.read(self.b, 'me') | dict(article_id=old), 'article_id')
        page = self.read(self.b, 'answers', **ask(f'SELECT * FROM 修订 WHERE 原文献={doc}'), page_size=1)
        item, = page['items']
        self.assertTrue(item['source'].endswith(':' + revision + '}'))
        self.assertIsNone(page['next_before'])
        note, = self.read(self.b, 'article', article_id=indirect)['relations']
        self.assertEqual(note['source_article_id'], revision)
        self.assertEqual(note['source_title'], 'revision')
        self.assertIsNotNone(note['source_author_id'])
