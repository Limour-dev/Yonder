import base64
import json
import secrets

from yonder.store import connect
from .guild import GuildTest


def save(actor, size=128):
    mid = f'{secrets.randbits(63):016x}'
    body = 'ym2:' + base64.b64encode(secrets.token_bytes(size)).decode()
    return actor, 'save-memory', dict(memory_id=mid, ciphertext=body), mid


class Memory(GuildTest):
    def listing(self, actor, before=0):
        return self.call(actor, 'memory', dict(before=before))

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
        for _ in range(31):
            self.call(*save(self.b, size=32768))
        self.call(*save(self.b, size=32768 - 128))
        self.reject('memory_full', *replace(self.b, 129))
        self.assertEqual(self.read(self.b, 'read-memory', memory_id=mid)['ciphertext'], original[2]['ciphertext'])
        edits = replace(self.b), replace(self.b)
        results = self.race(*edits)
        self.assertEqual(results.count('memory_missing'), 1)
        winner, = [result for result in results if isinstance(result, dict)]
        self.assertEqual(self.call(*next(op for op in edits if op[-1] == winner['memory_id'])), winner)
        self.reject('memory_missing', self.b, 'read-memory', {'memory_id': mid})
        self.assertEqual(self.listing(self.b)['usage']['used_bytes'], 1 << 20)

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
