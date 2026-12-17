"""Owner-only storage. The node checks framing and quotas, never decrypts."""
import base64

from .common import unpack_memory
from .store import Problem

FIELDS = {
    'memory': {'before': int}, 'read-memory': {'memory_id': 16},
    'save-memory': {'memory_id': 16, 'ciphertext': 43700},
    'forget-memory': {'memory_id': 16},
}
MAX_BYTES = 1 << 20
MAX_ITEMS = 1024  # bound metadata even for one-byte notes
MISSING = ('memory_missing', 'check your memory list', 404)


def usage(db, actor):
    count, size = db.execute('''SELECT count(*),coalesce(sum(length(payload)),0) FROM memories
                                WHERE owner=?''', (actor,)).fetchone()
    return dict(items=count, used_bytes=size, max_items=MAX_ITEMS, limit_bytes=MAX_BYTES)


def query(db, actor, action, data, page):
    if action == 'read-memory':
        row = db.execute('SELECT payload FROM memories WHERE owner=? AND memory_id=?',
                         (actor, data['memory_id'])).fetchone()
        if not row:
            raise Problem(*MISSING)
        return dict(member_id=actor, memory_id=data['memory_id'],
                    ciphertext='ym2:' + base64.b64encode(row['payload']).decode())
    before = data['before']
    listing = page(db, '''SELECT seq,memory_id,created_at*1000 created_at,lower(hex(substr(payload,1,12))) iv,length(payload) AS size_bytes
                          FROM memories WHERE owner=? AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?''',
                   (actor, before, before))
    return listing | dict(member_id=actor, usage=usage(db, actor))


def mutate(db, actor, action, data, now):
    mid = data['memory_id']
    if action == 'forget-memory':
        if not db.execute('DELETE FROM memories WHERE owner=? AND memory_id=?', (actor, mid)).rowcount:
            raise Problem(*MISSING)
        return mid, dict(memory_id=mid, forgotten=True)

    try:
        payload = unpack_memory(data['ciphertext'])
    except ValueError:
        raise Problem('invalid_ciphertext', 'expected a framed memory ciphertext') from None
    used = usage(db, actor)
    if used['items'] >= MAX_ITEMS or used['used_bytes'] + len(payload) > MAX_BYTES:
        raise Problem('memory_full', 'check item and byte limits; export before forgetting', 409)
    db.execute('INSERT INTO memories(owner,memory_id,created_at,payload) VALUES (?,?,?,?)',
               (actor, mid, now // 1000, payload))
    return mid, dict(memory_id=mid, size_bytes=len(payload))
