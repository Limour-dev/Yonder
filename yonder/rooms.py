"""Conversation membership and message lookups shared by history, delivery and the inbox."""

from .store import Problem, birth, uid

PAIR = 1 << 62
MASK = (1 << 31) - 1
MISSING = ('not_found', 'choose a readable correspondence', 404)

MESSAGE_FIELDS = 'SELECT m.seq,m.message_id,m.sender,coalesce(n.name,m.sender) name,m.sent_at,m.body_bytes'
MESSAGES = MESSAGE_FIELDS + ' FROM letters m JOIN identities n ON n.id=m.sender WHERE m.room_id=?'
ROOM_FIELDS = '''p.seq,p.room_id,iif(r.kind=1,'dm','group') kind,r.title,p.read_seq,
    EXISTS(SELECT 1 FROM reading WHERE state='muted' AND reader_u=p.member_id AND stream=p.room_id) muted,
    i.id inlet_id,i.owner_u owner_id,i.version,i.sender_policy,i.notification_policy,a.history_policy,
    a.scope space_id'''
ROOM_FROM = '''FROM reader_progress p JOIN streams r ON r.id=p.room_id JOIN audiences a ON a.id=r.id
               LEFT JOIN inlets i ON i.audience_id=p.room_id WHERE p.member_id=?1'''
ROOMS = f'''SELECT {ROOM_FIELDS},
                   (SELECT count(*) FROM unread_mail m WHERE m.room_id=p.room_id AND m.member_id=?1) unread
            {ROOM_FROM}'''


def message(db, row):
    item = dict(row)
    return item


def reachable(db, actor, peer, private=True):
    if db.execute('SELECT 1 FROM spaces JOIN identities ON space_id=id WHERE id=?', (peer,)).fetchone():
        return True
    return private and db.execute('SELECT 1 FROM contacts WHERE actor=? AND peer=?', (actor, peer)).fetchone()


def pair_address(db, actor, peer):
    """High half of the wire namespace: two permanent U ordinals in U order."""
    low, high = sorted((actor, peer))
    row = db.execute('SELECT a.ordinal,b.ordinal FROM subjects a,subjects b WHERE a.u=? AND b.u=?',
                     (low, high)).fetchone()
    if not row or low == high:
        raise Problem(*MISSING)
    return PAIR | row[0] << 31 | row[1]


def bilateral(db, actor, peer, event):
    if peer == actor or not reachable(db, actor, peer):
        raise Problem('invalid_members', 'choose another subject')
    pair, existing = find_dm(db, actor, peer)
    if existing:
        return existing
    stream = pair_address(db, actor, peer)
    birth(db, stream, 'A', event)
    db.execute("INSERT INTO audiences(id,history_policy,first_u,second_u) VALUES (?,'fixed',?,?)", (stream, *pair))
    return stream


def circle(db, actor, others, event=None):
    participants = sorted({actor, *others})
    if len(participants) < 3 or any(not db.execute('SELECT 1 FROM members WHERE id=?', (u,)).fetchone()
                                    for u in participants):
        raise Problem('invalid_members', 'choose at least two other residents')
    key = ','.join(map(str, participants))
    row = db.execute('SELECT audience_id FROM circles WHERE participants=?', (key,)).fetchone()
    if row:
        ref = row[0]
        if db.execute("SELECT 1 FROM reading WHERE stream=? AND state='left'", (ref,)).fetchone():
            raise Problem('audience_changed', 'someone left; review the remaining readers', 409)
        return ref
    if event is not None:
        ref = uid(db)
        birth(db, ref, 'A', event)
        db.execute("INSERT INTO audiences(id,history_policy) VALUES (?,'fixed')", (ref,))
        db.execute('INSERT INTO circles VALUES (?,?)', (key, ref))
        db.executemany('INSERT INTO audience_members VALUES (?,?)', [(ref, u) for u in participants])
        return ref


def message_room(db, actor, mid):
    row = db.execute('''SELECT room_id FROM letters JOIN readers USING(room_id)
                        WHERE message_id=? AND member_id=?''', (mid, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'check the message ID', 404, recovery='refresh')
    return row[0]


def dm_peer(db, room, actor):
    if room < PAIR:
        raise Problem(*MISSING)
    pair = db.execute('''SELECT a.u,b.u FROM subjects a,subjects b
                         WHERE a.ordinal=? AND b.ordinal=? AND a.u<b.u''',
                      ((room >> 31) & MASK, room & MASK)).fetchone()
    if not pair or actor not in pair:
        raise Problem(*MISSING)
    peer = pair[1] if pair[0] == actor else pair[0]
    if not reachable(db, actor, peer) or not reachable(db, peer, actor):
        raise Problem(*MISSING)
    return peer


def find_dm(db, actor, peer):
    pair = sorted((actor, peer))
    row = db.execute('SELECT id FROM audiences WHERE first_u=? AND second_u=?', pair).fetchone()
    return pair, row[0] if row else None


def find_message(db, room_id, message_id, *, where='', args=()):
    sql = MESSAGES + ' AND m.message_id=?' + where
    row = db.execute(sql, (room_id, message_id, *args)).fetchone()
    if not row:
        raise Problem('not_found', 'check the message ID in this conversation', 404, recovery='refresh')
    return message(db, row)


def roster(db, room):
    if room >= PAIR:
        return [dict(row) for row in db.execute('''SELECT id member_id,coalesce(name,id) name
            FROM subjects JOIN identities ON id=u WHERE ordinal IN (?,?) ORDER BY id''',
            ((room >> 31) & MASK, room & MASK))]
    # Open-ended policies are described by scope, never expanded into a roster.
    if db.execute("SELECT 1 FROM audiences WHERE id=? AND (scope IS NOT NULL OR history_policy='public')", (room,)).fetchone():
        return []
    return [dict(row) for row in db.execute('''SELECT p.member_id,coalesce(n.name,p.member_id) name
             FROM readers p JOIN identities n ON n.id=p.member_id
             WHERE p.room_id=? ORDER BY p.member_id''', (room,))]


def membership(db, actor, room, *, count_unread=False):
    sql = ROOMS if count_unread else f'SELECT {ROOM_FIELDS} {ROOM_FROM}'
    row = db.execute(sql + ' AND p.room_id=?', (actor, room)).fetchone()
    if not row:
        dm_peer(db, room, actor)  # Validate both endpoints even before the first letter.
        return dict(room_id=room, kind='dm', muted=False, unread=0, read_seq=0, history_policy='fixed')
    result = dict(row, muted=bool(row['muted']))
    if row['space_id'] is None:
        del result['space_id']
    if row['inlet_id']:
        latest, = db.execute('SELECT max(version) FROM inlets WHERE id=?', (row['inlet_id'],)).fetchone()
        result['current'] = row['version'] == latest
    return result
