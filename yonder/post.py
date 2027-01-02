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


def pending(db, actor):
    rows = db.execute(f'''SELECT message_id,sent_at,count(*) OVER () total
                          FROM ({ARCHIVE}) WHERE unread ORDER BY message_id LIMIT 5''', (actor,)).fetchall()
    return (rows[0]['total'] if rows else 0,
            [dict(message_id=r['message_id'], sender=actor, sent_at=r['sent_at']) for r in rows])


def page(call):
    db, data = call.db, call.data
    if 'space_id' in data:
        return dict(room=None, items=[], next_before=None)
    sql = f'''SELECT * FROM (
        SELECT message_id,sender,sent_at,memory_id,unread,size_bytes body_bytes,NULL room_id,sender peer_id
        FROM ({ARCHIVE})
        UNION ALL
        SELECT m.message_id,m.sender,m.sent_at,NULL,EXISTS(SELECT 1 FROM unread_mail u
            WHERE u.member_id=?1 AND u.message_id=m.message_id),m.body_bytes,m.room_id,
            CASE WHEN r.kind=1 THEN iif(r.dm_low_id=?1,r.dm_high_id,r.dm_low_id) END
        FROM reader_progress p JOIN streams r ON p.room_id=r.id JOIN letters m ON m.room_id=r.id
        WHERE p.member_id=?1 AND (r.kind=1 OR m.room_id IN (SELECT audience_id FROM circles) OR EXISTS (SELECT 1 FROM inlets i WHERE i.audience_id=m.room_id
            AND (i.owner_u=?1 OR i.notification_policy='readers')))) mail WHERE 1'''
    where, args = mailbox.filters(call, 'mail')
    sql += where
    params = [call.actor, *args]
    if 'room_id' in data:
        sql += ' AND room_id=?'
        params.append(data['room_id'])
    for key, clause in [('before', 'message_id<?'), ('member_id', 'peer_id=?'), ('sender_id', 'sender=?')]:
        if data.get(key):
            sql += ' AND ' + clause
            params.append(data[key])
    if data.get('unread_only'):
        sql += ' AND unread'
    if keyword := data.get('keyword'):
        from .parameters import page_size
        def match(row):
            if not row['memory_id'] and originals.find(db, row['message_id'], keyword) >= 0:
                return dict(row)
        result = originals.matching_page(db.execute(sql + ' ORDER BY message_id DESC', params), match,
                                         'message_id', limit=page_size(data))
    else:
        result = call.page(db, sql + ' ORDER BY message_id DESC LIMIT ?', params, cursor='message_id')
    for item in result['items']:
        prepare(db, item, data.get('headers_only'), data.get('preview'))
    return result | dict(room=None, mailbox=True, member_id=call.actor)


def prepare(db, item, headers=False, preview=False):
    item['unread'] = bool(item['unread'])
    for field in ('room_id', 'peer_id', 'memory_id'):
        if item.get(field) is None:
            item.pop(field, None)
    if headers:
        del item['body_bytes']
    else:
        if 'memory_id' in item:
            item['body_bytes'] = memory.envelope_bytes(item['body_bytes'])
        originals.fill(db, [item], preview=preview and not item.get('memory_id'))
    return item


def lookup(db, actor, mid):
    row = db.execute(f'SELECT * FROM ({ARCHIVE}) WHERE message_id=?2', (actor, mid)).fetchone()
    if row:
        item = dict(row)
        item['body_bytes'] = item.pop('size_bytes')
        return prepare(db, item)


def mark(call, mid):
    db, actor = call.db, call.actor
    if not db.execute(f'SELECT 1 FROM ({ARCHIVE}) WHERE message_id=?2', (actor, mid)).fetchone():
        return None
    db.changed(Source.UNREAD, actor)
    return mid, dict(message_id=mid)


def frame(body):
    try:
        return memory.framing(BytesIO(body.encode()) if isinstance(body, str) else body)
    except ValueError:
        raise Problem('invalid_ciphertext', 'seal self-addressed mail locally') from None


def deliver(call, event, notify):
    db, actor, data = call.db, call.actor, call.data
    mid = data['memory_id']
    iv, size = frame(data['body'])
    if db.execute(f'SELECT 1 FROM ({ARCHIVE}) WHERE memory_id=?2', (actor, mid)).fetchone():
        raise Problem('state_changed', 'duplicate envelope', 409)
    db.execute('INSERT INTO memories(owner,memory_id,created_at,event_id,iv,size_bytes) VALUES (?,?,?,?,?,?)',
               (actor, mid, call.now // 1000, event, iv, size))
    originals.save(db, event, data['body'])
    if notify:
        db.changed(Source.UNREAD, actor)
    return event if notify else actor, dict(message_id=event, sealed=True)
