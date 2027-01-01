"""Shared places. The guild has its own address, not a second roster or a shadow ID."""

from dataclasses import dataclass

from . import interiors, originals, rooms
from .store import Problem
from .transaction import Source

MISSING = ('not_found', 'refresh spaces or passages from the first page', 404)
MISSING_MESSAGE = ('not_found', 'choose a visible message in this space', 404)
LETTER = 'message_id,sender,sent_at,body_bytes'
HISTORY = f'SELECT {LETTER} FROM space_letters WHERE space_id=?'


def history(call, ref, data):
    from .parameters import page_size
    db = call.db
    from .mailbox import filters
    if 'object_id' in data:
        interiors.require_held(db, call.actor, ref)
        target, view = 'object_id', 'object_letters'
    else:
        current(db, call.actor, ref)
        target, view = 'space_id', 'space_letters'
    where, args = filters(call, view)
    sql, params = f'SELECT {LETTER} FROM {view} WHERE {target}=?' + where, (ref, *args)
    if before := data.get('before'):
        if not db.execute(f'SELECT 1 FROM {view} WHERE {target}=? AND message_id=?', (ref, before)).fetchone():
            raise Problem(*MISSING_MESSAGE)
        sql += ' AND message_id<?'
        params += (before,)
    if sender := data.get('sender_id'):
        sql += ' AND sender=?'
        params += (sender,)
    sql += ' ORDER BY message_id DESC'
    if keyword := data.get('keyword'):
        def match(row):
            if originals.find(db, row['message_id'], keyword) >= 0:
                return dict(row)
        result = originals.matching_page(db.execute(sql, params), match, 'message_id', limit=page_size(data))
    else:
        result = call.page(db, sql + ' LIMIT ?', params, cursor='message_id')
    if data.get('headers_only'):
        for item in result['items']:
            del item['body_bytes']
    else:
        originals.fill(db, result['items'], preview=data.get('preview'), space=True)
    return {target: ref} | result


def current(db, actor, ref):
    row = db.execute('''SELECT m.membership_id,s.space_id,s.title
                        FROM spaces s JOIN space_members m USING(space_id)
                        WHERE s.space_id=? AND m.member_id=?''', (ref, actor)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return dict(row)


PLACES = {'guild_id': 'G', 'room_id': 'R', 'space_id': 'S'}


@dataclass(frozen=True, slots=True)
class GuildMember:
    member_id: int
    guild_id: int


@dataclass(frozen=True, slots=True)
class Correspondent:
    member_id: int
    room_id: int
    kind: str
    membership_id: int | None = None


@dataclass(frozen=True, slots=True)
class Stay:
    member_id: int
    space_id: int
    membership_id: int


type Participation = GuildMember | Correspondent | Stay


def enter(call, kind, ref) -> Participation:
    """Identify this person's uninterrupted participation in the current snapshot.

    Guild admission and fixed correspondence do not lapse. Only a stay can
    start afresh. A change of neighbours does not end it.
    This identity can be compared across snapshots, never used as a grant.
    """
    db, actor = call.db, call.actor
    if kind == 'R':
        room = rooms.membership(db, actor, ref)
        stay = None
        if room['history_policy'] == 'dynamic':
            stay, = db.execute('''SELECT membership_id FROM audiences JOIN space_members ON scope=space_id
                                  WHERE id=? AND member_id=?''', (ref, actor)).fetchone()
        return Correspondent(actor, ref, room['kind'], stay)
    if kind == 'S':
        return Stay(actor, ref, current(db, actor, ref)['membership_id'])
    if kind == 'G' and ref == call.guild['guild_id']:
        if not db.execute('SELECT 1 FROM members WHERE id=?', (actor,)).fetchone():
            raise Problem('forbidden', 'members only', 403)
        return GuildMember(actor, ref)
    raise Problem(*MISSING)


def board(call, ref):
    """A NULL space addresses the guild itself."""
    if ref is None:
        enter(call, 'G', call.guild['guild_id'])
    else:
        enter(call, 'S', ref)
    return ref


def roster(db, ref):
    return [row[0] for row in db.execute('SELECT member_id FROM space_members WHERE space_id=? ORDER BY member_id',
                                         (ref,))]


def send_object(call, event):
    from . import references
    db, data = call.db, call.data
    obj = data['object_id']
    if not db.execute('SELECT 1 FROM custody WHERE id=?', (obj,)).fetchone():
        raise Problem(*MISSING)
    references.check(call, data['body'])
    size = originals.save(db, event, data['body'])
    db.execute('INSERT INTO deliveries VALUES (?,?,?,?,?,?,?,1)',
               (event, obj, event, call.actor, call.actor, size, call.now))
    return obj, dict(object_id=obj, message_id=event)

def send(call, event):
    from . import references
    space = enter(call, 'S', call.data['space_id'])
    db, ref, body = call.db, call.data['space_id'], call.data['body']
    references.check(call, body, space=space)
    size = originals.save(db, event, body)
    from . import mailbox
    mailbox.store(db, ref, event, event, call.actor, size, call.now, call.actor)
    db.changed(Source.SPACE, ref)
    return ref, dict(space_id=ref, message_id=event)


def respond(call, event):
    from . import references
    db, actor, data = call.db, call.actor, call.data
    message = data['message_id']
    row = db.execute('''SELECT p.room_id,p.space_id,p.respond_until,b.event_id FROM response_readers p
                        LEFT JOIN answers_given b ON b.message_id=p.message_id AND b.member_id=p.reader
                        WHERE p.message_id=? AND p.reader=?''', (message, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'check the invitation and your current membership', 404)
    room, space, until, previous = row
    if bool(space) != ('share_with_space' in data):
        raise Problem('invalid_fields', 'confirm named disclosure to the opening audience')
    if call.now >= until:
        raise Problem('response_closed', 'the response deadline has passed', 409)
    if previous is not None:
        raise Problem('already_responded', 'open your original with receipt', 409)
    references.check(call, data['body'], room, space=enter(call, 'S', space) if space else None)
    originals.save(db, event, data['body'])
    return message, dict(message_id=message, respond_until=until)


def mutate(call, event):
    if call.action == 'respond':
        return respond(call, event)
    db, actor = call.db, call.actor

    ref = call.data['space_id']
    if current(db, actor, ref)['membership_id'] != call.data['membership_id']:
        raise Problem('stay_changed', 'review your current stay', 409)
    db.execute('UPDATE stays SET left_event=? WHERE space_id=? AND member_id=? AND left_event IS NULL',
               (event, ref, actor))
    db.changed(Source.SPACE, ref)
    # A departure can also remove access to any space-backed inlet.
    db.changed(Source.UNREAD, actor)
    return ref, dict(space_id=ref)


def locate(db, ref, message_id, *, missing=MISSING_MESSAGE):
    if not db.execute('SELECT 1 FROM space_letters WHERE space_id=? AND message_id=?', (ref, message_id)).fetchone():
        raise Problem(*missing)


def message_row(db, actor, message_id):
    return db.execute(f'SELECT space_id,{LETTER} FROM readable_space_letters WHERE message_id=? AND reader=?',
                      (message_id, actor)).fetchone()


def message_context(db, actor, mid, direction):
    row = message_row(db, actor, mid)
    if not row:
        return None
    anchor = dict(row)
    space_id = anchor.pop('space_id')

    def adjacent(earlier, limit):
        seek = ' AND message_id<? ORDER BY message_id DESC' if earlier else ' AND message_id>? ORDER BY message_id'
        return [dict(r) for r in db.execute(HISTORY + seek + ' LIMIT ?', (space_id, mid, limit))]

    return dict(space_id=space_id) | originals.message_window(db, anchor, direction, adjacent)


def message(db, actor, data):
    row = message_row(db, actor, data['message_id'])
    if not row or row['space_id'] != data.get('space_id', row['space_id']):
        return None
    return originals.message_detail(db, dict(row), data, space='space_id' in data)


def query(call):
    db, actor, action, data, page = call.db, call.actor, call.action, call.data, call.page
    if action == 'space-message':
        if item := message(db, actor, data):
            return item
        raise Problem(*MISSING_MESSAGE)
    if action == 'space-messages':
        return history(call, data['space_id'], data)
    if action == 'space':
        ref = data['space_id']
        space = current(db, actor, ref)
        return space | dict(member_ids=roster(db, ref), **interiors.describe(call, ref))

    sql = '''SELECT space_id,title,membership_id,joined_at FROM space_members
             JOIN spaces USING(space_id) WHERE member_id=?'''
    params = (actor,)
    if before := data['before']:
        anchor = db.execute('SELECT joined_at FROM space_members WHERE member_id=? AND membership_id=?',
                            (actor, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += ' AND (joined_at,membership_id)<(?,?)'
        params += (anchor[0], before)
    return page(db, sql + ' ORDER BY joined_at DESC,membership_id DESC LIMIT ?', params, cursor='membership_id')
