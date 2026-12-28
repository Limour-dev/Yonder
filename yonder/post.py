"""A mailbox is a view over originals, not another copy of them."""
from io import BytesIO

from . import mailbox, memory, originals
from .codes import ACTION
from .store import Problem
from .transaction import Source


# Immediate notes are quiet. Only a conditional delivery points at its own
# event. Acknowledgements name that event, never an owner-chosen ciphertext ID.
ARCHIVE = f'''SELECT event_id message_id,owner sender, memory_id, e.created_at sent_at,
    size_bytes, e.action={ACTION['send']} AND e.object_id=e.id AND m.event_id NOT IN (
        SELECT object_id FROM events WHERE actor=?1 AND action={ACTION['read-chat']}) unread
    FROM memories m JOIN events e ON m.event_id=e.id WHERE owner=?1'''
LIVE = ''' UNION ALL SELECT event_id,owner,memory_id,created_at,size_bytes,unread
          FROM live.sealed_mail WHERE owner=?1'''


def sealed(db):
    return ARCHIVE + (LIVE if db.mailbox else '')


def pending(db, actor, summary):
    where = f' FROM ({sealed(db)}) WHERE unread'
    count, first, last = db.execute('SELECT count(*),min(message_id),max(message_id)' + where, (actor,)).fetchone()
    if count:
        summary.add(actor, count, first, last)
        return [dict(row) for row in db.execute('SELECT message_id,sender,sent_at' + where +
                                                ' ORDER BY message_id LIMIT 5', (actor,))]
    return []


def page(call):
    db, data = call.db, call.data
    if data.keys() & {'room_id', 'after_message_id', 'keyword', 'preview'}:
        raise Problem('invalid_fields', 'search mailbox bodies locally')
    sql = f'''SELECT * FROM (
        SELECT message_id,sender,sent_at,memory_id,unread,size_bytes body_bytes,NULL room_id,sender peer_id
        FROM ({sealed(db)})
        UNION ALL
        SELECT m.message_id,m.sender,m.sent_at,NULL,EXISTS(SELECT 1 FROM unread_mail u
            WHERE u.member_id=?1 AND u.message_id=m.message_id),m.body_bytes,m.room_id,
            CASE WHEN r.kind=1 THEN iif(r.dm_low_id=?1,r.dm_high_id,r.dm_low_id) END
        FROM participants p JOIN rooms r ON p.room_id=r.id JOIN letters m ON m.room_id=r.id
        WHERE p.member_id=?1) WHERE 1'''
    params = [call.actor]
    for key, clause in [('before', 'message_id<?'), ('member_id', 'peer_id=?'), ('sender_id', 'sender=?')]:
        if data.get(key):
            sql += ' AND ' + clause
            params.append(data[key])
    if data.get('unread_only'):
        sql += ' AND unread'
    result = call.page(db, sql + ' ORDER BY message_id DESC LIMIT ?', params, cursor='message_id')
    for item in result['items']:
        prepare(db, item, data.get('headers_only'))
    return result | dict(room=None, mailbox=True, member_id=call.actor)


def prepare(db, item, headers=False):
    item.update(mailbox.lifetime(db, item['message_id']), unread=bool(item['unread']))
    for field in ('room_id', 'peer_id', 'memory_id'):
        if item.get(field) is None:
            item.pop(field, None)
    if headers:
        del item['body_bytes']
    else:
        if 'memory_id' in item:
            item['body_bytes'] = memory.envelope_bytes(item['body_bytes'])
        originals.fill(db, [item])
    return item


def lookup(db, actor, mid):
    row = db.execute(f'SELECT * FROM ({sealed(db)}) WHERE message_id=?2', (actor, mid)).fetchone()
    if row:
        item = dict(row)
        item['body_bytes'] = item.pop('size_bytes')
        return prepare(db, item)


def mark(call, mid, *, remove=False):
    db, actor = call.db, call.actor
    if not db.execute(f'SELECT 1 FROM ({sealed(db)}) WHERE message_id=?2', (actor, mid)).fetchone():
        raise Problem('not_found', 'check your letter', 404)
    mailbox.inherit(db, mid)
    if remove:
        table = 'live.sealed_mail' if db.schema == 'live' else 'main.memories'
        db.execute(f'DELETE FROM {table} WHERE event_id=?', (mid,))
        db.execute(f'DELETE FROM {db.schema}.originals WHERE event_id=?', (mid,))
    elif db.schema == 'live':
        db.execute('UPDATE live.sealed_mail SET unread=0 WHERE event_id=?', (mid,))
    db.changed(Source.UNREAD, actor)
    return mid, dict(message_id=mid, withdrawn=True) if remove else dict(message_id=mid)


def frame(body):
    try:
        return memory.framing(BytesIO(body.encode()) if isinstance(body, str) else body)
    except ValueError:
        raise Problem('invalid_ciphertext', 'seal self-addressed mail locally') from None


def deliver(call, event, notify):
    db, actor, data = call.db, call.actor, call.data
    mid = data['memory_id']
    iv, size = frame(data['body'])
    if db.execute(f'SELECT 1 FROM ({sealed(db)}) WHERE memory_id=?2', (actor, mid)).fetchone():
        raise Problem('state_changed', 'duplicate envelope', 409)
    if data.get('temporary'):
        if not db.mailbox:
            raise Problem('unavailable', 'temporary mail requires a running node', 503)
        db.bind_mail('live')
        db.execute('INSERT INTO live.sealed_mail VALUES (?,?,?,?,?,?)', (event, actor, mid, call.now, size, notify))
    else:
        db.execute('INSERT INTO memories(owner,memory_id,created_at,event_id,iv,size_bytes) VALUES (?,?,?,?,?,?)',
                   (actor, mid, call.now // 1000, event, iv, size))
    originals.save(db, event, data['body'])
    if notify:
        db.changed(Source.UNREAD, actor)
    return event if notify else actor, dict(message_id=event, sealed=True, **mailbox.delivery(db, call.now))
