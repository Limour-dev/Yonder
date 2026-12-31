"""Owner-only ciphertext. The node checks framing but never decrypts."""
import base64
from io import BytesIO

from . import originals
from .codes import ACTION
from .common import MEMORY_PREFIX
from .parameters import STREAM_CHUNK_BYTES
from .store import Problem

MISSING = ('memory_missing', 'check your memory list', 404)


def validate(action, data, key):
    if action in ('save-memory', 'forget-memory'):
        prefix = 'forget:' if action == 'forget-memory' else ''
        if key != prefix + data['memory_id']:
            raise Problem('invalid_key', f'use {prefix}memory_id as Idempotency-Key')


def envelope_bytes(size):
    return len(MEMORY_PREFIX) + 4 * ((size + 2) // 3)


def query(call):
    db, actor, action, data, page = call.db, call.actor, call.action, call.data, call.page
    if action == 'read-memory':
        row = db.execute('SELECT event_id,size_bytes FROM memories WHERE owner=? AND memory_id=?',
                         (actor, data['memory_id'])).fetchone()
        if not row:
            raise Problem(*MISSING)
        event, size = row[0], envelope_bytes(row[1])
        mid = data['memory_id']
        item = dict(member_id=actor, memory_id=mid, body_bytes=size, event_id=event)
        originals.fill(db, [item], ref='event_id', field='ciphertext')
        del item['event_id']
        return item
    before = data['before']
    after = data.get('after', 0)
    upper = 'AND seq<?' if before else ''
    args = (actor, after, before) if before else (actor, after)
    listing = page(db, f'''SELECT seq,memory_id,created_at*1000 created_at,event_id,lower(hex(iv)) iv,size_bytes
                            FROM memories WHERE owner=? AND seq>? {upper} ORDER BY seq DESC LIMIT ?''', args)
    if after:
        row = db.execute('SELECT memory_id FROM memories WHERE owner=? AND seq=?', (actor, after)).fetchone()
        listing['anchor_id'] = row[0] if row else None
        listing['retained'] = db.execute('SELECT count(*) FROM memories WHERE owner=? AND seq<=?',
                                         (actor, after)).fetchone()[0]
    if data.get('sealed'):
        for item in listing['items']:
            item['body_bytes'] = envelope_bytes(item['size_bytes'])
            del item['iv']
        originals.fill(db, listing['items'], ref='event_id', field='ciphertext', cursor='seq')
    for item in listing['items']:
        del item['event_id']
        item.pop('body_bytes', None)
    count, size = db.execute('SELECT count(*),coalesce(sum(size_bytes),0) FROM memories WHERE owner=?', (actor,)).fetchone()
    return listing | dict(member_id=actor, usage=dict(items=count, used_bytes=size))


def framing(source):
    if source.read(len(MEMORY_PREFIX)) != MEMORY_PREFIX.encode():
        raise ValueError
    size, iv = 0, None
    # Decode complete base64 groups, with the whole 12-byte IV in the first read.
    chunk = max(16, STREAM_CHUNK_BYTES // 4 * 4)
    while block := source.read(chunk):
        raw = base64.b64decode(block, validate=True)
        if base64.b64encode(raw) != block or (block.endswith(b'=') and source.read(1)):
            raise ValueError
        iv = iv or raw[:12]
        size += len(raw)
    if size < 29:
        raise ValueError
    source.seek(0)
    return iv, size


def mutate(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    mid = data['memory_id']
    previous = data.get('previous_memory_id')
    if action == 'forget-memory' or previous is not None:
        removed = db.execute('''DELETE FROM memories WHERE owner=? AND memory_id=? AND EXISTS
            (SELECT id FROM events WHERE id=memories.event_id AND action=?) RETURNING event_id''',
            (actor, previous or mid, ACTION['save-memory'])).fetchone()
        if not removed:
            raise Problem(*MISSING)
        db.execute('DELETE FROM main.originals WHERE event_id=?', (removed[0],))
        if action == 'forget-memory':
            return mid, dict(memory_id=mid, forgotten=True)
    source = data['ciphertext']
    if isinstance(source, str):
        source = BytesIO(source.encode())
    try:
        iv, size = framing(source)
    except ValueError:
        raise Problem('invalid_ciphertext', 'expected a framed memory ciphertext') from None
    originals.save(db, event, source)
    db.execute('INSERT INTO memories(owner,memory_id,created_at,event_id,iv,size_bytes) VALUES (?,?,?,?,?,?)',
               (actor, mid, now // 1000, event, iv, size))
    return mid, dict(memory_id=mid, size_bytes=size)
