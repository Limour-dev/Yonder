"""A new use is neither a copy nor a grant on the source."""
import sqlite3
from unittest.mock import patch

from yonder import originals, service, store
from .guild import GuildTest
from .test_mentions import REMOTE, address


class Originals(GuildTest):
    def test_one_text_distinct_audiences_and_stable_editions(self):
        peer = self.read(self.b, 'me')['member_id']
        self.call(self.c, 'join', self.invitation())
        text = '岸' * (originals.BLOCK // 3) + REMOTE + '\r\n\r\n守约。\n'
        letter = self.call(self.a, 'send', dict(member_id=peer, body=text))
        mid = letter['message_id']
        scope = dict(space_id=self.call(self.a, 'create-space', dict(title='room'))['space_id'])
        draft = self.call(self.a, 'write-draft', dict(scope, original_id=mid, share_with_future=True))
        signature = dict(scope, original_id=draft['draft_id'])
        signed = self.call(self.a, 'make-promise', signature)
        promise = dict(promise_id=signed['promise_id'])
        self.assertFalse(self.read(self.c, 'search', keyword='守约')['items'])
        self.assertEqual(self.call(self.a, 'make-promise', signature), signed)
        self.reject('idempotency_conflict', self.a, 'make-promise', dict(scope, original_id=mid))
        book = self.call(self.a, 'publish-article', dict(original_id=mid, share_with_guild=True))
        article = dict(article_id=book['article_id'])
        page = self.read(self.c, 'article', **article, paragraph=2)
        self.assertEqual(page['body'], '守约。')
        self.assertEqual(page['draft_sources'], [])
        self.assertNotIn(mid, str(page))
        self.assertEqual(self.read(self.c, 'search', keyword='守约')['items'][0]['matched_paragraph'], 2)
        self.reject('not_found', self.c, 'message', dict(message_id=mid), '')
        self.reject('not_found', self.b, 'promise', promise, '')
        self.call(self.a, 'publish-article', dict(body='new words', share_with_guild=True,
                  relations=[dict(source_article_id=book['article_id'], relation='revision')]), 'edit')
        with patch.object(originals, 'INLINE_BYTES', 1):
            for actor, action, query, field in [(self.a, 'promise', promise, 'statement'),
                                                 (self.c, 'article', article, 'body'),
                                                 (self.b, 'message', dict(message_id=mid), 'body')]:
                handle = self.read(actor, action, **query)[field]['source']
                source = service.invoke(self.path, actor, action, query, source=handle, clock=lambda: self.now)
                self.assertEqual(b''.join(source.chunks(self.path)), text.encode())
                if action == 'message':
                    with self.assertRaises(store.Problem):
                        service.invoke(self.path, self.c, 'article', article, source=handle, clock=lambda: self.now)
        with store.connect(self.path) as db:
            root = int(mid, 16)
            self.assertEqual(db.execute('SELECT count(*) FROM original_uses WHERE root_id=?', (root,)).fetchone()[0], 3)
            self.assertFalse(db.execute('SELECT 1 FROM original_uses JOIN originals USING(event_id)').fetchone())
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('DELETE FROM originals WHERE event_id=?', (root,))
        self.assert_ledger(1000)

    def test_other_writers_and_private_references(self):
        dest = dict(member_id=self.read(self.b, 'me')['member_id'])
        first = self.call(self.a, 'send', dict(dest, body='private'))
        private = address('M', first, 'message_id')
        second = self.call(self.a, 'send', dict(dest, body=private), 'reply')
        source = dict(original_id=second['message_id'])
        for action, fields in [('make-promise', {}), ('publish-article', dict(share_with_guild=True)),
                               ('send', dict(public=True))]:
            self.reject('not_found', self.b, action, source | fields, 'other')
            self.reject('invalid_reference', self.a, action, source | fields, 'wider')
        again = self.call(self.a, 'send', source | dest, 'same')
        self.assertEqual(self.read(self.b, 'message', message_id=again['message_id'])['body'], private)
        self.reject('invalid_fields', self.a, 'make-promise', dict(source, statement='another'))
        self.reject('invalid_fields', self.a, 'publish-article', dict(source, share_with_guild=True, body='another'))
        self.reject('invalid_fields', self.a, 'send', dict(source, **dest, after_seconds=1), 'later')
