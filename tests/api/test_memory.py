import base64
import json
import secrets

from yonder.store import connect
from skills.yonder.scripts.yonder import memory_client as journal
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from .guild import GuildTest


def save(actor, size=128):
    mid = f'{secrets.randbits(63):016x}'
    body = 'ym2:' + base64.b64encode(secrets.token_bytes(size)).decode()
    return actor, 'save-memory', dict(memory_id=mid, ciphertext=body), mid


class Memory(GuildTest):
    def listing(self, actor, before=0):
        return self.call(actor, 'memory', dict(before=before))

    def test_private_delta_cache_with_missing_pins_and_revision(self):
        me = self.read(self.b, 'me')
        cipher, index = AESGCM(secrets.token_bytes(32)), secrets.token_bytes(32)
        calls = []

        def send(member, action, data, key):
            page = self.call(member, action, data, key)
            if action == 'memory':
                self.assertFalse(set(data) - {'before', 'sealed', 'after'})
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

    def test_owner_only_no_public_index_or_payload_receipt(self):
        op = save(self.b)
        mid = op[-1]
        data = dict(memory_id=mid)
        receipt = self.call(*op)
        self.assertEqual(self.call(*op), receipt)
        self.assertNotIn('ciphertext', receipt)
        self.assertNotIn('ciphertext', self.listing(self.b)['items'][0])
        self.assertEqual(self.call(self.b, 'read-memory', data)['ciphertext'], op[2]['ciphertext'])
        self.assertEqual(self.listing(self.a)['items'], [])
        self.reject('memory_missing', self.a, 'read-memory', data)
        self.reject('memory_missing', self.a, 'forget-memory', data, mid)
        self.reject('invalid_fields', self.a, 'memory', dict(before=0, owner=self.b))
        self.reject('invalid_key', self.b, 'save-memory', op[2])
        self.reject('idempotency_conflict', self.b, 'save-memory', save(self.b)[2] | data, mid)
        self.assertNotIn(mid, json.dumps(self.call(self.b, 'lobby')))
        self.assertEqual(self.call(self.b, 'search', dict(keyword=mid, before=0))['items'], [])
        forget = self.b, 'forget-memory', data, mid
        self.assertEqual(self.call(*forget), self.call(*forget))
        self.assertEqual(self.call(*op), receipt)  # old receipt cannot recreate deleted data
        self.reject('memory_missing', self.b, 'read-memory', data)
        self.assertEqual(self.listing(self.b)['usage']['used_bytes'], 0)
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memories').fetchone()[0], 0)
            self.assertNotIn(op[2]['ciphertext'], str([tuple(r) for r in db.execute('SELECT * FROM events')]))

    def test_replace_is_owner_scoped_atomic_and_consumes_one_version(self):
        original = save(self.b)
        mid = self.call(*original)['memory_id']
        self.assertFalse(self.read(self.a, 'memory', before=0, sealed=True)['items'])
        self.assertEqual(self.read(self.b, 'memory', before=0, sealed=True)['items'][0]['ciphertext'],
                         original[2]['ciphertext'])

        def replace(actor, size=128):
            who, action, data, key = save(actor, size)
            return who, action, data | dict(previous_memory_id=mid), key

        self.reject('memory_missing', *replace(self.a))
        self.call(*save(self.b, size=(1 << 20) + 1))
        invalid = replace(self.b, 28)
        self.reject('invalid_ciphertext', *invalid)
        self.assertEqual(self.read(self.b, 'read-memory', memory_id=mid)['ciphertext'], original[2]['ciphertext'])
        edits = replace(self.b), replace(self.b)
        results = self.race(*edits)
        self.assertEqual(results.count('memory_missing'), 1)
        winner, = [result for result in results if isinstance(result, dict)]
        self.assertEqual(self.call(*next(op for op in edits if op[-1] == winner['memory_id'])), winner)
        self.reject('memory_missing', self.b, 'read-memory', {'memory_id': mid})
        self.assertEqual(self.listing(self.b)['usage']['used_bytes'], (1 << 20) + 129)

    def test_rotation_blocks_old_reads_and_replays_but_keeps_owner(self):
        op = save(self.b)
        receipt = self.call(*op)
        mid = op[-1]
        self.reject('invalid_key', self.b, 'forget-memory', dict(memory_id=mid), 'other')
        old = self.read(self.b, 'me')['credential_id']
        self.call(self.b, 'rotate', dict(credential_id=old, new_key_hash=self.c))
        self.reject('unauthorized', *op)
        self.reject('unauthorized', self.b, 'read-memory', dict(memory_id=mid))
        self.assertEqual(self.call(self.c, *op[1:]), receipt)
        self.assertEqual(self.read(self.c, 'read-memory', memory_id=mid)['ciphertext'], op[2]['ciphertext'])
        self.assertEqual(self.listing(self.c)['usage']['items'], 1)
