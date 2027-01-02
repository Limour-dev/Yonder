"""Shared places. The guild has its own address, not a second roster or a shadow ID."""

from dataclasses import dataclass

from . import interiors, originals, rights, rooms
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
    fields = LETTER
    if 'to_right' in data:
        target, view, room = 'to_right', 'readable_right_letters', None
        fields += ',space_id,to_right'
    elif 'object_id' in data:
        target, view, room = 'object_id', 'object_letters', None
    else:
        place = current(db, call.actor, ref)
        target, view = 'space_id', 'readable_space_letters'
        room = dict(place, room_id=ref, kind='public' if ref == interiors.destination(db, {}) else 'space')
        if data.get('unread_only'):
            return dict(space_id=ref, room=room, items=[], next_before=None)
    where, args = filters(call, view)
    gate, scope = f'{target}=?', (data.get('to_right', ref),)
    if target != 'object_id':
        gate += ' AND reader=?'
        scope += (call.actor,)
    if target == 'to_right':
        gate += ' AND sender<>reader AND text_available(message_id)'
        if ref:
            gate += ' AND space_id=?'
            scope += (ref,)
    sql, params = f'SELECT {fields} FROM {view} WHERE {gate}' + where, (*scope, *args)
    if before := data.get('before'):
        if not db.execute(f'SELECT 1 FROM {view} WHERE {gate} AND message_id=?', (*scope, before)).fetchone():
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
        originals.fill(db, result['items'], preview=data.get('preview'), space=target == 'space_id')
    return {target: scope[0], 'room': room} | result


def personal_grant(db, actor, ref):
    grant = db.execute("SELECT granted_event FROM live_grants WHERE resource=? AND subject=? AND NOT via AND permission='enter'", (ref, actor)).fetchone()
    return grant[0] if grant else None

def current(db, actor, ref):
    row = db.execute('''SELECT s.space_id,s.title
                        FROM spaces s JOIN accessible m USING(space_id)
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


@dataclass(frozen=True, slots=True)
class Access:
    member_id: int
    space_id: int
    grant_id: int | None


type Participation = GuildMember | Correspondent | Access


def enter(call, kind, ref) -> Participation:
    db, actor = call.db, call.actor
    if kind == 'R':
        if db.execute('SELECT 1 FROM spaces WHERE space_id=?', (ref,)).fetchone():
            return enter(call, 'S', ref)
        room = rooms.membership(db, actor, ref)
        return Correspondent(actor, ref, room['kind'])
    if kind == 'S':
        current(db, actor, ref)
        return Access(actor, ref, personal_grant(db, actor, ref))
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
    return [row[0] for row in db.execute('SELECT member_id FROM accessible WHERE space_id=? ORDER BY member_id',
                                         (ref,))]




def freeze(db, event, ref):
    db.execute('''INSERT INTO opening_readers SELECT ?,member_id FROM accessible JOIN members ON id=member_id
                  WHERE space_id=?''', (event, ref))

def send(call, event):
    from . import references
    ref = interiors.destination(call.db, call.data)
    space = enter(call, 'S', ref)
    db, body = call.db, call.data['body']
    references.check(call, body, space=space)
    size = originals.save(db, event, body)
    from . import mailbox
    mailbox.store(db, ref, event, event, call.actor, size, call.now, call.actor)
    if 'invite_responses_seconds' in call.data:
        freeze(db, event, ref)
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
    if ref == actor or not db.execute('''UPDATE grants SET redeemed_event=? WHERE resource=? AND subject=?
            AND NOT via AND permission='enter' AND redeemed_event IS NULL AND granted_event=?''',
            (event, ref, actor, call.data['grant_id'])).rowcount:
        raise Problem(*MISSING)
    db.changed(Source.SPACE, ref)
    # A departure can also remove access to any space-backed inlet.
    db.changed(Source.UNREAD, actor)
    db.changed(Source.ACCESS, None)  # Every downstream space may lose this reader too.
    return ref, call.data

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

    return dict(space_id=space_id, room_id=space_id) | originals.message_window(db, anchor, direction, adjacent)


def message(db, actor, data):
    row = message_row(db, actor, data['message_id'])
    if not row or row['space_id'] != data.get('space_id', row['space_id']):
        return None
    from .store import public_stream
    item = originals.message_detail(db, dict(row), data, space='space_id' in data)
    item['room_id'] = row['space_id']
    if row['space_id'] == public_stream(db):
        item['public'] = True
    return item

def query(call):
    db, actor, action, data, page = call.db, call.actor, call.action, call.data, call.page
    if action == 'space':
        ref = data['space_id']
        space = current(db, actor, ref)
        rights.identify_residents(db, actor, [space])
        if ref != actor and (grant := personal_grant(db, actor, ref)):
            space['grant_id'] = grant
        return space | dict(room_id=ref, member_ids=roster(db, ref), **interiors.describe(call, ref))

    result = page(db, f'''SELECT DISTINCT space_id,title FROM ({rights.ROUTES})
        WHERE NOT acquire {rights.directory(data)} AND (?2=0 OR space_id<?2) ORDER BY space_id DESC LIMIT ?''',
        (actor, data['before']), cursor='space_id')
    rights.identify_residents(db, actor, result['items'])
    world = interiors.destination(db, {})
    for item in result['items']:
        item['room_id'] = item['space_id']
        if item['space_id'] == world:
            item['world'] = True
    return result
