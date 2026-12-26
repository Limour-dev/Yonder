"""Conversation membership and message lookups shared by history, delivery and the inbox."""
import json

from . import mailbox
from .store import PUBLIC_ROOM, Problem, uid

# Select the page and its references before spending any reply space on originals.
MESSAGE_FIELDS = '''SELECT m.seq,m.message_id,m.sender,coalesce(n.name,m.sender) name,m.sent_at,m.attempt_id,m.reply_to_id,
                           EXISTS(SELECT 1 FROM profiles p WHERE p.member_id=m.sender) profile_published, m.body_bytes,
                           (SELECT header FROM letter_details WHERE message_id=m.message_id) header,
                           (SELECT thread_id FROM letter_details WHERE message_id=m.message_id) thread_id'''
MESSAGE_FROM = ''' FROM letters m LEFT JOIN name_leases n ON n.member_id=m.sender AND n.expires_at>?
                   WHERE m.room_id=?'''
MESSAGES = MESSAGE_FIELDS + MESSAGE_FROM
ROOM_FIELDS = "p.seq,p.room_id,iif(r.kind=1,'dm','group') kind,r.title,p.read_seq"
ROOM_FROM = 'FROM participants p JOIN rooms r ON r.id=p.room_id WHERE p.member_id=?1'
ROOMS = f'''SELECT {ROOM_FIELDS},
                   (SELECT count(*) FROM unread_mail m WHERE m.room_id=p.room_id AND m.member_id=?1) unread
            {ROOM_FROM}'''


def message(db, row, *, details=False):
    item = dict(row)
    item.update(mailbox.lifetime(db, item['message_id']))
    if 'profile_published' in item:
        item['profile_published'] = bool(item['profile_published'])
    if header := item.pop('header', None):
        fields = json.loads(header)
        item.update((k, fields[k]) for k in mailbox.LETTER_FIELDS if k in fields)
        if details and 'annotation' in fields:
            item['annotation'] = fields['annotation']
    if item.get('thread_id') is None:
        item.pop('thread_id', None)
    for field in ('attempt_id', 'reply_to_id'):
        if item[field] is None:
            del item[field]
    return item


def create_room(db, actor, others, title=None):
    if actor in others or any(
            not db.execute('SELECT 1 FROM members WHERE id=?', (other,)).fetchone() for other in others):
        raise Problem('invalid_members', 'choose other members of this guild')
    members = [actor, *others]
    pair = None
    if title is None:
        pair, existing = find_dm(db, actor, others[0])
        if existing:
            return existing
    room = uid(db)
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


def attempt_context(db, actor, attempt_id):
    # Use the original pair even after a retake; neither a delegate nor a juror is a party.
    row = db.execute('''SELECT t.publisher,a.worker,a.taken_at FROM attempts a JOIN tasks t ON t.id=a.task_id
                        WHERE a.id=? AND ? IN (t.publisher,a.worker)''', (attempt_id, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'check your commission attempt ID', 404)
    peer = row['worker'] if actor == row['publisher'] else row['publisher']
    return peer, row['taken_at']


def find_message(db, room_id, message_id, now, *, where='', args=(), details=False):
    sql = MESSAGES + ' AND m.message_id=?' + where
    row = db.execute(sql, (now, room_id, message_id, *args)).fetchone()
    if not row:
        raise Problem('not_found', 'check the message ID in this conversation', 404, recovery='refresh')
    return message(db, row, details=details)


def my_reply(db, actor, room, item):
    row = db.execute('''SELECT message_id FROM letters WHERE room_id=? AND sender=? AND reply_to_id=?
                        ORDER BY seq DESC LIMIT 1''', (room, actor, item['message_id'])).fetchone()
    if row:
        item['my_reply_id'] = row[0]


def quoted_messages(db, room_id, now, items):
    """Resolve one hop in the authorized room snapshot, once per missing original."""
    targets = {item['reply_to_id'] for item in items if 'reply_to_id' in item}
    targets.difference_update(item['message_id'] for item in items)
    if not targets:
        return []
    sql = MESSAGES + ' AND m.message_id IN (' + ','.join('?' * len(targets)) + ') ORDER BY m.seq'
    return [message(db, row) for row in db.execute(sql, (now, room_id, *targets))]


def roster(db, room, now):
    return [dict(row) for row in db.execute('''SELECT p.member_id,coalesce(n.name,p.member_id) name
             FROM participants p LEFT JOIN name_leases n ON n.member_id=p.member_id AND n.expires_at>?
             WHERE p.room_id=? ORDER BY p.member_id''', (now, room))]


def membership(db, actor, room, *, count_unread=False):
    sql = ROOMS if count_unread else f'SELECT {ROOM_FIELDS} {ROOM_FROM}'
    row = db.execute(sql + ' AND p.room_id=?', (actor, room)).fetchone()
    if not row:
        raise Problem('not_found', 'check room ID in your inbox', 404)
    return dict(row)
