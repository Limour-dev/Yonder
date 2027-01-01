"""Conversation membership and message lookups shared by history, delivery and the inbox."""

from . import mailbox
from .store import Problem, uid

MESSAGE_FIELDS = 'SELECT m.seq,m.message_id,m.sender,coalesce(n.name,m.sender) name,m.sent_at,m.body_bytes'
MESSAGES = MESSAGE_FIELDS + ' FROM letters m JOIN identities n ON n.id=m.sender WHERE m.room_id=?'
ROOM_FIELDS = '''p.seq,p.room_id,iif(r.kind=1,'dm','group') kind,r.title,p.read_seq,
    i.id inlet_id,i.owner_u owner_id,i.version,i.sender_policy,i.notification_policy,a.history_policy'''
ROOM_FROM = '''FROM reader_progress p JOIN streams r ON r.id=p.room_id JOIN audiences a ON a.id=r.id
               LEFT JOIN inlets i ON i.audience_id=p.room_id WHERE p.member_id=?1'''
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

def bilateral(db, actor, peer, now):
    if peer == actor or not reachable(db, actor, peer):
        raise Problem('invalid_members', 'choose another subject')
    pair, existing = find_dm(db, actor, peer)
    if existing:
        return existing
    stream = uid(db)
    db.execute("INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,150,?,?,'{}')", (stream, stream, now))
    db.execute("INSERT INTO audiences VALUES (?,'fixed',NULL,NULL)", (stream,))
    db.executemany('INSERT INTO audience_members VALUES (?,?)', ((stream, u) for u in pair))
    db.execute('INSERT INTO correspondents VALUES (?,?,?)', (stream, *pair))
    return stream

def message_room(db, actor, mid):
    row = db.execute('''SELECT room_id FROM letters JOIN readers USING(room_id)
                        WHERE message_id=? AND member_id=?''', (mid, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'check the message ID', 404, recovery='refresh')
    return row[0]


def dm_peer(db, room, actor):
    peer, = db.execute('SELECT member_id FROM readers WHERE room_id=? AND member_id<>?', (room, actor)).fetchone()
    return peer


def find_dm(db, actor, peer):
    pair = sorted((actor, peer))
    row = db.execute('SELECT stream FROM correspondents WHERE first_u=? AND second_u=?', pair).fetchone()
    return pair, row[0] if row else None


def find_message(db, room_id, message_id, *, where='', args=()):
    sql = MESSAGES + ' AND m.message_id=?' + where
    row = db.execute(sql, (room_id, message_id, *args)).fetchone()
    if not row:
        raise Problem('not_found', 'check the message ID in this conversation', 404, recovery='refresh')
    return message(db, row)


def roster(db, room):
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
        raise Problem('not_found', 'check room ID in your inbox', 404)
    return dict(row)
