"""Voluntary DM rounds and immutable letter annotations. No settlement or inbox writes."""
import json

from . import mailbox, originals
from .store import Problem


RECORD = '''SELECT c.seq,c.record_id,c.proposer,c.peer_id,c.summary,c.skills,c.review,c.published
            FROM collaborations c'''


def record(db, row):
    item = dict(row)
    item.update(mailbox.lifetime(db, item['record_id']))
    del item['seq']
    item.update(published=bool(item['published']), skills=json.loads(item['skills']))
    if originals.faded(db, item['record_id']):
        item.update(summary={'faded': True}, review=None)
    return item


def directory(db, actor, data, page):
    if 'record_id' in data:
        where = 'record_id=? AND (published OR proposer=? OR peer_id=?)'
        params = data['record_id'], actor, actor
    elif data.get('pending'):
        member = data['member_id']
        where = 'NOT published AND ((proposer=? AND peer_id=?) OR (proposer=? AND peer_id=?))'
        params = actor, member, member, actor
    else:
        where = 'published AND (proposer=? OR peer_id=?)'
        params = data['member_id'], data['member_id']
    result = page(db, RECORD + f' WHERE {where} AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?',
                  (*params, data['before'], data['before']))
    result['items'] = [record(db, row) for row in result['items']]
    return result


def current(db, room):
    row = db.execute('''SELECT resolution_id FROM resolutions JOIN rooms ON id=room_id
                        WHERE room_id=? AND seq>round_floor AND
                        seq=(SELECT max(seq) FROM messages WHERE room_id=?)''', (room, room)).fetchone()
    return dict(resolution_id=row[0]) if row else {}


def private(db, room):
    result = current(db, room)
    result['pending_records'], = db.execute('''SELECT count(*) FROM collaborations JOIN resolutions USING(resolution_id)
                                              WHERE room_id=? AND NOT published''', (room,)).fetchone()
    return result


def blocked(db, actor, peer):
    return db.execute('SELECT 1 FROM chat_blocks WHERE (member_id=? AND sender=?) OR (member_id=? AND sender=?)',
                      (actor, peer, peer, actor)).fetchone()


def require_open(db, actor, peer):
    if blocked(db, actor, peer):
        raise Problem('dm_blocked', 'private messaging unavailable between these members', 403)


def mutate(db, actor, action, data, event):
    if action in ('withdraw-record', 'approve-record'):
        key = data['record_id']
        row = db.execute('SELECT proposer,peer_id,published FROM collaborations WHERE record_id=?', (key,)).fetchone()
        if not row or actor not in row[:2]:
            raise Problem('not_found', 'check your proposal ID', 404)
        if row['published']:
            raise Problem('state_changed', 'the record is already public', 409)
        if action == 'withdraw-record':
            mailbox.decide(db, key, publish=False)
            return key, dict(record_id=key, state='withdrawn')
        if row['peer_id'] != actor or blocked(db, actor, row['proposer']):
            raise Problem('state_changed', 'only the other participant can approve a pending proposal', 409)
        if originals.faded(db, key):
            raise Problem(*originals.UNAVAILABLE)
        mailbox.decide(db, key, publish=True)
        return key, dict(record_id=key, state='published')

    room = data.get('room_id')
    if room is None:
        if action == 'resolve-chat':
            anchor = db.execute('SELECT room_id FROM messages WHERE message_id=?', (data['message_id'],)).fetchone()
        else:
            anchor = db.execute('SELECT room_id FROM resolutions WHERE resolution_id=?', (data['resolution_id'],)).fetchone()
        if not anchor:
            raise Problem('not_found', 'choose your DM', 404)
        room = anchor[0]
    row = db.execute('''SELECT dm_low_id,dm_high_id FROM rooms WHERE id=? AND kind=1
                        AND ? IN (dm_low_id,dm_high_id)''', (room, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'choose your DM', 404)
    peer = row[1] if row[0] == actor else row[0]
    require_open(db, actor, peer)
    if action == 'resolve-chat':
        last = db.execute('''SELECT seq,message_id FROM messages JOIN rooms ON id=room_id
                             WHERE room_id=? AND seq>round_floor ORDER BY seq DESC LIMIT 1''', (room,)).fetchone()
        if not last:
            raise Problem('not_found', 'round unavailable', 404)
        if last['message_id'] != data['message_id']:
            raise Problem('state_changed', 'review the latest letter before closing this round', 409)
        if state := current(db, room):
            mailbox.inherit(db, state['resolution_id'])
        else:
            mailbox.close(db, event, room, last)
            state = dict(resolution_id=event)
        return room, dict(room_id=room, **state)

    # Both parties must have contributed to this exact round. No excerpts or IDs of letters leave it.
    resolution = data['resolution_id']
    eligible = db.execute('''SELECT count(DISTINCT m.sender) FROM resolutions r JOIN letters m USING(room_id)
                             WHERE r.room_id=? AND r.resolution_id=? AND m.seq<=r.seq
                            AND m.seq>r.after_seq''', (room, resolution))
    if eligible.fetchone()[0] != 2:
        raise Problem('invalid_fields', 'choose a completed two-way DM round')
    if not mailbox.propose(db, event, actor, peer, data):
        raise Problem('state_changed', 'check existing proposal or record', 409)
    return event, dict(record_id=event, state='pending')






def round_view(db, room, result):
    # Use the recorded boundary even when replaying a receipt during a later round.
    boundary = db.execute('''SELECT after_seq,seq FROM resolutions
                              WHERE room_id=? AND resolution_id=?''', (room, result['resolution_id'])).fetchone()
    if not boundary:  # The cached last letter expired before this retry receipt.
        result.update(message_count=0)
        return
    scope = (room, *boundary)
    result['message_count'], = db.execute('SELECT count(*) FROM letters WHERE room_id=? AND seq>? AND seq<=?', scope).fetchone()
