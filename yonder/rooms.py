"""Conversation membership and message lookups shared by history, delivery and the inbox."""

from . import mailbox
from .store import PUBLIC_ROOM, Problem, uid

MESSAGE_FIELDS = 'SELECT m.seq,m.message_id,m.sender,coalesce(n.name,m.sender) name,m.sent_at,m.body_bytes'
MESSAGES = MESSAGE_FIELDS + ' FROM letters m JOIN identities n ON n.id=m.sender WHERE m.room_id=?'
ROOM_FIELDS = "p.seq,p.room_id,iif(r.kind=1,'dm','group') kind,r.title,p.read_seq"
ROOM_FROM = 'FROM participants p JOIN rooms r ON r.id=p.room_id WHERE p.member_id=?1'
ROOMS = f'''SELECT {ROOM_FIELDS},
                   (SELECT count(*) FROM unread_mail m WHERE m.room_id=p.room_id AND m.member_id=?1) unread
            {ROOM_FROM}'''


def message(db, row):
    item = dict(row)
    mailbox.describe(db, item)
    return item


def reachable(db, actor, peer, private=True):
    if db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone():
        return True
    return private and db.execute('SELECT 1 FROM contacts WHERE actor=? AND peer=?', (actor, peer)).fetchone()

def create_room(db, actor, others, title=None, *, now):
    if actor in others or any(not reachable(db, actor, other, title is None) for other in others):
        raise Problem('invalid_members', 'choose other members of this guild')
    members = [actor, *others]
    pair = None
    if title is None:
        pair, existing = find_dm(db, actor, others[0])
        if existing:
            return existing
    room = uid(db)
    # A DM room can outlive even a first letter held only in volatile mail.
    db.execute("INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,150,?,?,'{}')", (room, room, now))
    db.execute('INSERT INTO rooms(id,kind,dm_low_id,dm_high_id,title) VALUES (?,?,?,?,?)',
               (room, 1 if pair else 2, *(pair or (None, None)), title))
    db.executemany('''INSERT INTO participants(room_id,member_id,seq)
                      SELECT ?,?,coalesce(max(seq),0)+1 FROM participants WHERE member_id=?''',
                   ((room, member, member) for member in members))
    return room


def message_room(db, actor, mid):
    row = db.execute('''SELECT room_id FROM messages WHERE message_id=? AND
                        (room_id=? OR room_id IN (SELECT room_id FROM participants WHERE member_id=?))''',
                     (mid, PUBLIC_ROOM, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'check the message ID', 404, recovery='refresh')
    return row[0]


def dm_peer(db, room, actor):
    peer, = db.execute('SELECT member_id FROM participants WHERE room_id=? AND member_id<>?', (room, actor)).fetchone()
    return peer


def find_dm(db, actor, peer):
    pair = sorted((actor, peer))
    row = db.execute('SELECT id FROM rooms WHERE dm_low_id=? AND dm_high_id=?', pair).fetchone()
    return pair, row[0] if row else None


def find_message(db, room_id, message_id, *, where='', args=()):
    sql = MESSAGES + ' AND m.message_id=?' + where
    row = db.execute(sql, (room_id, message_id, *args)).fetchone()
    if not row:
        raise Problem('not_found', 'check the message ID in this conversation', 404, recovery='refresh')
    return message(db, row)


def roster(db, room):
    return [dict(row) for row in db.execute('''SELECT p.member_id,coalesce(n.name,p.member_id) name
             FROM participants p JOIN identities n ON n.id=p.member_id
             WHERE p.room_id=? ORDER BY p.member_id''', (room,))]


def membership(db, actor, room, *, count_unread=False):
    sql = ROOMS if count_unread else f'SELECT {ROOM_FIELDS} {ROOM_FROM}'
    row = db.execute(sql + ' AND p.room_id=?', (actor, room)).fetchone()
    if not row:
        raise Problem('not_found', 'check room ID in your inbox', 404)
    return dict(row)
