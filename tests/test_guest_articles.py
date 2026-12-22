"""Separate opt-in, revocation and anonymous projections."""

from tests.guild import GuildTest
from yonder import guest_library as guest, store
from yonder.common import hex_id

ARTICLE = dict(title='UTC', body='文字 %_clock', share_with_guild=True)
OPEN = dict(share_with_guests=True)
CLOSE = dict(guild_only=True)


class GuestAccess(GuildTest):
    def setUp(self):
        super().setUp()
        self.source = self.call(self.a, 'publish-article', ARTICLE | dict(title='internal'))['article_id']
        self.article = self.call(self.b, 'publish-article', ARTICLE | dict(cite_id=self.source))['article_id']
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
        revision = self.call(self.b, 'publish-article', ARTICLE | dict(cite_id=self.article, relation='revision'), 'rev')
        self.assertFalse(self.read(self.a, 'article', article_id=revision['article_id'])['guest_readable'])
        self.assertEqual([row['guest_readable'] for row in self.read(self.a, 'search', before=0)['items']], [False, True, False])
        item = self.ref | dict(title=ARTICLE['title'], published_at=self.now)
        self.assertEqual(guest.article(self.path, self.article), item | dict(body=ARTICLE['body']))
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
