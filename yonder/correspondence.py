"""Voluntary DM rounds. No settlement or inbox writes."""
from . import mailbox
from .store import Problem


def current(db, room):
    row = db.execute('''SELECT resolution_id FROM closures WHERE room_id=? AND
                        seq=(SELECT max(seq) FROM letters WHERE room_id=?)''', (room, room)).fetchone()
    return dict(resolution_id=row[0]) if row else {}


def blocked(db, actor, peer):
    return db.execute('SELECT 1 FROM blocked WHERE (member_id=? AND sender=?) OR (member_id=? AND sender=?)',
                      (actor, peer, peer, actor)).fetchone()


def require_open(db, actor, peer):
    if blocked(db, actor, peer):
        raise Problem('dm_blocked', 'private messaging unavailable between these members', 403)


def resolve(db, actor, message_id, event, room_id=None):
    room = db.execute('''SELECT r.id,dm_low_id,dm_high_id FROM letters m JOIN streams r ON r.id=m.room_id
                         WHERE m.message_id=? AND r.kind=1 AND ? IN (dm_low_id,dm_high_id)''',
                      (message_id, actor)).fetchone()
    if not room or (room_id is not None and room_id != room['id']):
        raise Problem('not_found', 'choose your DM', 404)
    room_id, low, high = room
    require_open(db, actor, high if low == actor else low)
    last = db.execute('''SELECT seq,message_id FROM letters WHERE room_id=?
                         ORDER BY seq DESC LIMIT 1''', (room_id,)).fetchone()
    if last['message_id'] != message_id:
        raise Problem('state_changed', 'review the latest letter before closing this round', 409)
    state = current(db, room_id)
    if not state:
        mailbox.close(db, event, room_id, last)
        state = dict(resolution_id=event)
    return room_id, dict(room_id=room_id, **state)


def round_view(db, room, result):
    # Use the recorded boundary even when replaying a receipt during a later round.
    boundary = db.execute('''SELECT after_seq,seq FROM closures
                              WHERE room_id=? AND resolution_id=?''', (room, result['resolution_id'])).fetchone()
    scope = (room, *boundary)
    result['message_count'], = db.execute('SELECT count(*) FROM letters WHERE room_id=? AND seq>? AND seq<=?', scope).fetchone()
