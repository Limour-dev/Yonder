"""Letter delivery, custody and reading positions."""
import json

from .store import Problem, object_mark
from .transaction import Source


def arrived(db, recipient, sender, now):
    db.changed(Source.UNREAD, recipient)
    # Zero claims the condition. An already due timer wins the race.
    db.execute('''UPDATE outbox SET due=0,sender=NULL,article=NULL
                  WHERE actor=? AND sender=? AND (due IS NULL OR due>?)''', (recipient, sender, now))


def revised(db, event):
    db.execute('''UPDATE outbox SET due=0,sender=NULL,article=NULL
                  WHERE article IN (SELECT target FROM expression_links WHERE predicate='修订' AND expression=?)''', (event,))


def store(db, room, seq, event, actor, size, now, recipient, version=None):
    db.execute('INSERT INTO deliveries VALUES (?,?,?,?,?,?,?,?,NULL,NULL)',
               (event, room, seq, recipient, version, actor, size, now))
    db.changed(Source.ROOM, room)


def enclose(db, event, actor, data):
    # Preserve the signed envelope for custody replay, not the body or derived command state.
    envelope = {k: data[k] for k in ('member_id', 'room_id', 'object_ids', 'original_id') if k in data}
    header = json.dumps({'parcel': envelope})
    moved = db.execute('''UPDATE custody SET holder=NULL,message_id=?1,changed_event=?1
                          WHERE holder=? AND id IN (SELECT value FROM json_each(?, '$.parcel.object_ids'))''',
                       (event, actor, header))
    if moved.rowcount != len(data['object_ids']):
        raise Problem('forbidden', 'only attach objects you hold', 403)
    db.execute('UPDATE deliveries SET header=? WHERE message_id=?', (header, event))


def describe(db, item):
    """The signed envelope fixes what was sent; only current custody determines what remains."""
    mid = item['message_id']
    rows = db.execute('''SELECT o.id,
            o.message_id IS NOT d.message_id, g.node_id, g.guild_id
        FROM deliveries d JOIN json_each(d.header,'$.parcel.object_ids') j JOIN custody o ON o.id=j.value
        CROSS JOIN world g WHERE d.message_id=? ORDER BY j.key''', (mid,))
    attachments = [dict(object_id=obj, taken=bool(taken),
                        mark=object_mark(node, guild, obj))
                   for obj, taken, node, guild in rows]
    if attachments:
        item['attachments'] = attachments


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
