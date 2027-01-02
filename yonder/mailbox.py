"""Letter delivery, custody and reading positions."""
import json

from .custody import At, Move
from .store import Problem, object_mark
from .transaction import Source


def arrived(db, recipient, sender, now):
    db.changed(Source.UNREAD, recipient)
    # A satisfied trigger wins even if the worker has not run. A veto wins a tie
    # with an incoming trigger in the same transaction, not with a due timer.
    db.execute('''UPDATE outbox SET due=NULL,sender=NULL,article=NULL,cancel=NULL,payload=NULL,body=NULL,
                      result=json_set(json_remove(result,'$.queued'),'$.undelivered','cancelled')
                  WHERE actor=? AND cancel=? AND (due IS NULL OR due>? OR
                      (payload->>'match'='all' AND (sender IS NOT NULL OR article IS NOT NULL)))''', (recipient, sender, now))
    db.execute('''UPDATE outbox SET sender=NULL,
                      due=iif(payload->>'match'='all',coalesce(due,0),0),
                      article=iif(payload->>'match'='all',article,NULL)
                  WHERE actor=? AND sender=?''', (recipient, sender))


def revised(db, event):
    db.execute('''UPDATE outbox SET article=NULL,
                      due=iif(payload->>'match'='all',coalesce(due,0),0),
                      sender=iif(payload->>'match'='all',sender,NULL)
                  WHERE article IN (SELECT target FROM expression_links WHERE predicate='修订' AND expression=?1)
                    AND article IN (SELECT article_id FROM readable_works WHERE reader=outbox.actor)
                    AND ?1 IN (SELECT article_id FROM readable_works WHERE reader=outbox.actor)''', (event,))


def store(db, room, seq, event, actor, size, now, recipient, *, to_right=None):
    db.execute('INSERT INTO deliveries VALUES (?,?,?,?,?,?,?,?)', (event, room, seq, recipient, actor, size, now, to_right))
    if db.execute('SELECT 1 FROM audiences WHERE id=?', (room,)).fetchone():
        db.changed(Source.ROOM, room)


def contents(db, original):
    return [obj for obj, in db.execute('''SELECT object_id FROM original_references r
        JOIN object_addresses a ON a.id=r.address_id WHERE event_id=? AND kind='O' ORDER BY offset''',
        (original,))]


def deliver(call, event, receipt):
    # A reused edition carries the same marks. Only a new physical decision moves them.
    from . import originals
    items = contents(call.db, originals.root(call.db, call.data.get('original_id', event)))
    if not items:
        if 'eternity_g' in call.data or 'source_id' in call.data:
            raise Problem('invalid_fields', 'no unique contents to deliver')
        return
    if len(set(items)) != len(items):
        raise Problem('invalid_fields', 'a unique object can occur only once; use z for mentions')
    if 'room_id' in receipt and not call.db.execute('SELECT 1 FROM streams WHERE id=? AND kind=1',
                                                  (receipt['room_id'],)).fetchone():
        raise Problem('invalid_fields', 'choose an object, space or resident')
    receipt.update(originals.sustain(call, event))
    for obj in items:
        Move(obj, At(holder=call.actor), At(letter=event)).apply(call.db, event)
    receipt['object_ids'] = items


def filters(call, alias):
    """Intersect visible results with visible anchors. A reply is an indexed address, not a substring."""
    from .rights import visible
    from .references import Reference
    data = call.data
    where, args = '', []
    for key, op in [('since_ms', '>='), ('until_ms', '<')]:
        if key in data:
            where += f' AND {alias}.sent_at{op}?'
            args.append(data[key])
    origin = call.guild['node_id'], call.guild['guild_id']
    for key in ('after_message_id', 'replies_to'):
        if target := data.get(key):
            if not visible(call.db, call.actor, Reference(('M', *origin, target), None), origin):
                raise Problem('not_found', 'choose a visible anchor', 404)
            if key == 'after_message_id':
                where += f' AND {alias}.message_id>?'
                args.append(target)
            else:
                where += f''' AND EXISTS(SELECT 1 FROM mentions WHERE event_id={alias}.message_id
                    AND kind='M' AND node_id=? AND guild_id=? AND object_id=?)'''
                args.extend((*origin, target))
    return where, args



def close(db, event, room, last):
    db.execute('''INSERT INTO reading SELECT dm_low_id,id,?,?,'closed',
                  coalesce((SELECT max(seq) FROM closures WHERE room_id=id),0)
                  FROM streams WHERE id=?''', (last['seq'], event, room))
    db.changed(Source.ROOM, room)


def acknowledge(db, actor, room, ids):
    room_id, previous = room['room_id'], room['read_seq']
    # Already read envelopes are harmless; missing and outgoing IDs are not.
    selected = json.dumps(ids)
    count, = db.execute('''SELECT count(*) FROM json_each(?) j JOIN letters m ON m.message_id=j.value
                           WHERE m.room_id=? AND m.sender<>?''', (selected, room_id, actor)).fetchone()
    if count != len(ids):
        raise Problem('unread_changed', 'refresh the conversation and confirm incoming IDs', 409)
    db.execute('''INSERT OR IGNORE INTO reading
                  SELECT ?,m.room_id,m.seq,m.message_id,'seen',0 FROM json_each(?) j JOIN letters m ON m.message_id=j.value
                  WHERE m.seq>?''', (actor, selected, previous))
    cursor = acknowledged_through(db, room_id, actor, previous)
    if cursor > previous:
        db.execute("INSERT OR REPLACE INTO reading(reader_u,stream,state,position) VALUES (?,?,'cursor',?)",
                   (actor, room_id, cursor))
        db.execute("DELETE FROM reading WHERE reader_u=? AND stream=? AND state='seen' AND position<=?",
                   (actor, room_id, cursor))
    db.changed(Source.UNREAD, actor)
    return cursor


def acknowledged_through(db, room_id, actor, previous):
    """Fold marks up to the first outstanding delivery, not the room tail."""
    # A mute suppresses notification, not an outstanding read. It must not let a
    # later acknowledgement jump over a hidden letter that can return on unmute.
    gap, = db.execute('''SELECT min(seq) FROM letters m WHERE room_id=? AND sender<>? AND seq>?
                         AND NOT EXISTS (SELECT 1 FROM seen s WHERE s.message_id=m.message_id AND s.member_id=?)''',
                      (room_id, actor, previous, actor)).fetchone()
    cursor, = db.execute('''SELECT coalesce(max(m.seq),?) FROM letters m JOIN seen a USING(message_id)
                            WHERE m.room_id=? AND a.member_id=? AND m.seq>? AND m.seq<?''',
                         (previous, room_id, actor, previous, gap or (1 << 63) - 1)).fetchone()
    return cursor
