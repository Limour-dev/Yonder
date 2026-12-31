"""Shared places. The guild has its own address, not a second roster or a shadow ID."""

from dataclasses import dataclass

from . import interiors, originals, rooms
from .store import Problem
from .transaction import Source

MISSING = ('not_found', 'refresh spaces or passages from the first page', 404)
CHANGED = ('space_changed', 'refresh the roster', 409)
MISSING_MESSAGE = ('not_found', 'choose a visible message in this space', 404)
NEWEST = ' ORDER BY version DESC,seq DESC'
LETTER = 'message_id,sender,sent_at*1000 sent_at,body_bytes'
DISCUSSION = f'SELECT {LETTER} FROM discussion WHERE membership_id=?'


@dataclass(frozen=True, slots=True)
class Membership:
    """One stay in a space. Roster changes advance version without changing membership_id."""
    membership_id: int
    space_id: int
    title: str
    version: int
    joined_version: int

    def discussion(self, db, data, page):
        sql = DISCUSSION
        params = (self.membership_id,)
        if before := data['before']:
            sql += ' AND (version,seq)<(?,?)'
            params += locate(db, self, before)
        result = page(db, sql + NEWEST + ' LIMIT ?', params, cursor='message_id')
        originals.fill(db, result['items'], preview=data.get('preview'), space=True)
        return {'space_id': self.space_id} | result

    def latest(self, db):
        sql = 'SELECT message_id FROM discussion WHERE membership_id=?' + NEWEST + ' LIMIT 1'
        row = db.execute(sql, (self.membership_id,)).fetchone()
        return row[0] if row else 'start'

    def following(self, db, position, *, incoming_for=None):
        sql = 'SELECT message_id FROM discussion WHERE membership_id=?'
        params = (self.membership_id,)
        if position is not None:
            sql += ' AND (version,seq)>(?,?)'
            params += position
        if incoming_for is None:
            sql += ' ORDER BY version,seq'
        else:
            sql += ' AND sender<>?' + NEWEST
            params += (incoming_for,)
        row = db.execute(sql + ' LIMIT 1', params).fetchone()
        return row[0] if row else None


def current(db, actor, ref):
    row = db.execute('''SELECT m.membership_id,s.space_id,s.title,s.version,m.joined_version
                        FROM spaces s JOIN space_members m USING(space_id)
                        WHERE s.space_id=? AND m.member_id=?''', (ref, actor)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return Membership(**row)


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
        return Correspondent(actor, ref, room['kind'])
    if kind == 'S':
        return Stay(actor, ref, current(db, actor, ref).membership_id)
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


def reviewed_roster(call):
    space = current(call.db, call.actor, call.data['space_id'])
    if call.data['version'] != space.version:
        raise Problem(*CHANGED)
    return space


def send(call, event):
    from . import references
    space = reviewed_roster(call)
    db, ref, body = call.db, call.data['space_id'], call.data['body']
    references.check(call, body, space=space)
    size = originals.save(db, event, body)
    db.execute('''INSERT INTO space_messages(message_id,space_id,version,sender,sent_at,body_bytes)
                  VALUES (?,?,?,?,?,?)''', (event, ref, space.version, call.actor, call.now // 1000, size))
    db.changed(Source.SPACE, ref)
    return ref, dict(space_id=ref, message_id=event, version=space.version)


def respond(call, event):
    from . import references
    db, actor, data = call.db, call.actor, call.data
    message = data['message_id']
    row = db.execute('''SELECT p.room_id,p.space_id,p.respond_until,b.event_id FROM response_readers p
                        LEFT JOIN responses b ON b.message_id=p.message_id AND b.member_id=p.reader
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
    references.check(call, data['body'], room, space=current(db, actor, space) if space else None)
    size = originals.save(db, event, data['body'])
    db.execute('INSERT INTO responses VALUES (?,?,?,?)', (message, actor, event, size))
    return message, dict(message_id=message, respond_until=until)


def mutate(call, event):
    if call.action == 'respond':
        return respond(call, event)
    db, actor = call.db, call.actor

    ref = reviewed_roster(call).space_id
    db.execute('UPDATE stays SET left_event=? WHERE space_id=? AND member_id=? AND left_event IS NULL',
               (event, ref, actor))
    db.execute('UPDATE spaces SET version=version+1 WHERE space_id=?', (ref,))
    db.changed(Source.SPACE, ref)
    return ref, dict(space_id=ref)


def locate(db, membership, message_id, *, missing=MISSING_MESSAGE):
    row = db.execute('SELECT version,seq FROM discussion WHERE membership_id=? AND message_id=?',
                     (membership.membership_id, message_id)).fetchone()
    if not row:
        raise Problem(*missing)
    return tuple(row)


def message_row(db, actor, message_id):
    return db.execute(f'SELECT space_id,{LETTER} FROM discussion WHERE message_id=? AND reader=?',
                      (message_id, actor)).fetchone()


def message_context(db, actor, mid, direction):
    row = db.execute(f'''SELECT space_id,membership_id,version,seq,{LETTER}
                         FROM discussion WHERE message_id=? AND reader=?''', (mid, actor)).fetchone()
    if not row:
        return None
    anchor = dict(row)
    space_id = anchor.pop('space_id')
    position = anchor.pop('membership_id'), anchor.pop('version'), anchor.pop('seq')

    def adjacent(earlier, limit):
        seek = ' AND (version,seq)<(?,?)' + NEWEST if earlier else ' AND (version,seq)>(?,?) ORDER BY version,seq'
        return [dict(r) for r in db.execute(DISCUSSION + seek + ' LIMIT ?', (*position, limit))]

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
        return current(db, actor, data['space_id']).discussion(db, data, page)
    if action == 'space':
        ref = data['space_id']
        space = current(db, actor, ref)
        return dict(space_id=ref, title=space.title, version=space.version, joined_version=space.joined_version,
                    member_ids=roster(db, ref), **interiors.describe(call, ref))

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
