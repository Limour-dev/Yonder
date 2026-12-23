"""Client cache and API page interoperability."""

import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from skills.yonder.scripts.client import memory_client as journal
from tests.api.guild import GuildTest


class MemoryCache(GuildTest):
    def test_private_delta_cache_with_missing_pins_and_revision(self):
        me = self.read(self.b, 'me')
        cipher, index = AESGCM(secrets.token_bytes(32)), secrets.token_bytes(32)
        calls = []

        def send(member, action, data, key):
            page = self.call(member, action, data, key)
            if action == 'memory':
                self.assertFalse(set(data) - {'before', 'sealed', 'after', 'page_size'})
                calls.append(len(page['items']))
            return 200, page

        def select(query=None):
            calls.clear()
            status, page = journal.selection(query, self.b, send, me, cipher, index, self.path.parent, b'local')
            self.assertEqual(status, 200)
            return page if query else page['private_memory']

        def add(route, body, previous=None):
            note = journal.seal(journal.header(route) + body, cipher, me, index, route)
            if previous:
                note['previous_memory_id'] = previous
            return self.call(self.b, 'save-memory', note, note['memory_id'])['memory_id']

        pin = add('tags:pin', b'["private-tag"]\nsecret-phrase')
        for _ in range(42):
            add('story', b'ordinary')
        self.assertEqual(select()['pins'][0]['body'], 'secret-phrase')
        self.assertEqual(calls, [20, 20, 3])
        self.assertEqual(select()['count'], 43)
        self.assertEqual(calls, [0])
        query = dict(tag=['private-tag'], find='secret-phrase', before=None)
        self.assertEqual(select(query)['items'][0]['memory_id'], pin)
        self.assertEqual(select(query)['items'][0]['tags'], query['tag'])
        self.assertEqual(calls, [0])
        raw = (self.path.parent / 'memory-cache.sqlite3').read_bytes()
        for marker in (b'private-tag', b'secret-phrase', pin.encode()):
            self.assertNotIn(marker, raw)
        large = add('pin', b'x' * 1025)
        self.assertTrue(select()['pins'][0]['deferred'])
        self.assertEqual(calls, [1])
        add('wake', b'new', pin)
        now = select()
        self.assertEqual(now['letter']['body'], 'new')
        self.assertEqual([p['memory_id'] for p in now['pins']], [large])
        self.assertFalse(select(query)['items'])
        self.call(self.b, 'forget-memory', {'memory_id': large}, large)
        self.assertNotIn('pins', select())

        # A filtered page can end between two full directory pages. Only the
        # node can supply the boundary, including after a cached search.
        ids = [add('story', b'match') for _ in range(24)]
        add('story', b'unrelated')
        query = dict(tag=[], find='match', before=None)
        first = select(query)
        self.assertEqual(len(first['items']), 20)
        self.assertIsInstance(first['next_before'], str)
        self.assertEqual(select(query)['next_before'], first['next_before'])
        second = select(query | dict(before=first['next_before']))
        self.assertIsNone(second['next_before'])
        self.assertEqual([item['memory_id'] for item in first['items'] + second['items']], ids[::-1])
