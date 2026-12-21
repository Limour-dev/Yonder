"""Separate opt-in, revocation, anonymous projections and the published storage baseline."""

from contextlib import closing
import sqlite3
from unittest.mock import patch

from tests.guild import GuildTest, POST
from yonder import guest_library as guest, ownership, snapshots, store, upgrade
from yonder.common import hex_id
from yonder.inspection import inspect_guild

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

    def test_paging_cursors_only_from_live_grants(self):
        self.call(*self.grant)
        ids = []
        for n in range(5):
            ref = self.call(self.a, 'publish-article', ARTICLE, str(n))['article_id']
            if n % 2 == 0:
                self.call(self.a, 'article-access', dict(article_id=ref) | OPEN, str(n))
                ids.append(ref)
        with patch.object(guest, 'PAGE_SIZE', 2), patch.object(guest, 'SEARCH_WINDOW', 3):
            page = guest.catalogue(self.path, '文字')
            self.assertEqual([item['article_id'] for item in page['items']], ids[:0:-1])
            self.assertEqual(page['next_before'], ids[1])
            sparse = guest.catalogue(self.path, 'missing')
            self.assertEqual(sparse, dict(items=[], next_before=ids[0]))
            self.call(self.a, 'article-access', dict(article_id=ids[0]) | CLOSE, 'close')
            last = guest.catalogue(self.path, '文字', page['next_before'])
            self.assertEqual([item['article_id'] for item in last['items']], [self.article])
            self.assertIsNone(last['next_before'])
        for args in [('x' * 65,), ('\x00',), ('', '1'), ('', 'ffffffffffffffff')]:
            with self.assertRaises(ValueError):
                guest.catalogue(self.path, *args)


class PublishedUpgrade(GuildTest):
    def setUp(self):
        # Reproduce the published schema before creating any records. No history is reset.
        baseline = store.schema_sql().split('\n-- v90:')[0].replace('0 AND 126', '0 AND 125')
        with patch.object(store, 'SCHEMA_VERSION', 89), patch.object(store, 'schema_sql', return_value=baseline):
            super().setUp()
            self.post = self.call(self.a, 'post', POST)
            self.receipt = self.call(self.a, 'publish-article', ARTICLE)
            self.ref = dict(article_id=self.receipt['article_id'])
            self.topic = self.call(self.b, 'discuss', self.ref | dict(share_with_guild=True, body='old'))
            self.original = self.path
            self.path = self.original.parent / 'copy'
            snapshots.backup(self.original, self.path)
            with store.connect(self.path, readonly=True) as db:
                self.events = list(db.execute('SELECT rowid,* FROM events ORDER BY rowid'))

    def test_offline_upgrade_retry_backup_and_writer_handover(self):
        with self.assertRaisesRegex(ValueError, 'unsupported schema'):
            inspect_guild(self.path)
        with ownership.exclusive(self.path), self.assertRaisesRegex(ValueError, 'writer already running'):
            upgrade.upgrade(self.path)
        with patch.object(upgrade, 'upgrade_events', wraps=upgrade.upgrade_events) as rebuild:
            with patch.object(snapshots, 'check_snapshot', side_effect=[2000, 0]), self.assertRaisesRegex(ValueError, 'verification'):
                upgrade.upgrade(self.path)
            rebuild.assert_called_once()
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 89)
        upgrade.upgrade(self.path)
        self.assertIsNone(ownership.read_state(self.path))
        self.assertEqual(inspect_guild(self.path)['schema_version'], 90)
        with store.connect(self.path) as db:
            self.assertEqual(list(db.execute('SELECT rowid,* FROM events ORDER BY rowid')), self.events)
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                db.execute('DELETE FROM events')
        self.assertEqual(self.call(self.a, 'post', POST), self.post)
        self.assertEqual(self.call(self.a, 'publish-article', ARTICLE), self.receipt)
        self.assertEqual(self.read(self.b, 'discussion', discussion_id=self.topic['discussion_id'], before=0)['opening']['body'], 'old')
        self.assertFalse(self.read(self.a, 'article', **self.ref)['guest_readable'])
        self.assertFalse(guest.catalogue(self.path)['items'])
        # The original is also isolated. Only its existing writer may transfer authority.
        upgrade.upgrade(self.original)
        ownership.handover(self.original, self.path)
        ownership.require_active(self.path, inspect_guild(self.path))
        grant = self.a, 'article-access', self.ref | OPEN
        receipt = self.call(*grant)
        upgrade.upgrade(self.path)
        restored = self.path.parent / 'restored'
        snapshots.backup(self.path, restored)
        ownership.handover(self.path, restored)
        self.path = restored
        self.assertEqual(guest.article(self.path, **self.ref)['body'], ARTICLE['body'])
        self.call(self.a, 'article-access', self.ref | CLOSE, 'close')
        self.assertEqual(self.call(*grant), receipt)
        self.assertIsNone(guest.article(self.path, **self.ref))
        self.assert_ledger(2000)
