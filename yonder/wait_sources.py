"""Validate subscriptions and check all sources within one authenticated snapshot."""

from . import correspondence, inbox, names, presence, references, rooms, social, spaces
from .parameters import QUERY_PAGE_SIZE
from .store import public_stream, Problem
from .transaction import Source


LOST = ('cursor_lost', 'reload the original sources before waiting again', 409)


def interests(data, member, stream=None):
    """Map validated wire subscriptions to the same integer IDs as the writer."""
    # Before authentication a bare source covers every member. Thereafter
    # subscribe only to this reader's deliveries, filters and credential.
    def personal(kind):
        return kind if member is None else (kind, member)

    keys = {personal(Source.CREDENTIAL)}
    for source in data.get('sources', ()):
        if source['kind'] in ('space', 'room', 'unread', 'resolution'):
            keys.add(Source.ACCESS)
        kind = source['kind']
        if kind in ('self', 'dms', 'dm_state', 'unread', 'room'):
            keys.add(personal(Source.UNREAD))
        if kind == 'public':
            keys.add((Source.SPACE, stream) if stream else Source.SPACE)
            keys.add(personal(Source.BLOCKS))
        elif kind in ('room', 'unread', 'resolution'):
            keys.add((Source.ROOM, int(source['room_id'], 16)))
            if kind == 'room':
                keys.add((Source.SPACE, int(source['room_id'], 16)))
            keys.add(personal(Source.BLOCKS))
        elif kind == 'space':
            keys.add((Source.SPACE, int(source['space_id'], 16)))
    return keys


def room_watermark(db, room, after):
    """Validate a subscription position; never use a room sequence as its cursor."""
    if after == 'start':
        return 0
    if not db.execute('SELECT 1 FROM letters WHERE room_id=? AND message_id=?', (room, after)).fetchone():
        raise Problem(*LOST)
    return after


def next_message(db, actor, room, after, latest, kind='public'):
    sql = 'SELECT message_id FROM letters WHERE room_id=? AND message_id>?'
    params = (room, room_watermark(db, room, after))
    if kind != 'dm':
        sql += ' AND sender NOT IN (SELECT sender FROM blocked WHERE member_id=?)'
        params += (actor,)
    if latest:
        sql += ' AND sender<>? ORDER BY seq DESC'
        params += (actor,)
    else:
        sql += ' ORDER BY seq'
    row = db.execute(sql + ' LIMIT 1', params).fetchone()
    return row[0] if row else None


def next_space_message(db, actor, source):
    ref, after = source['space_id'], source['after']
    spaces.current(db, actor, ref)
    if after != 'start':
        spaces.locate(db, ref, after, missing=LOST)
    sql = 'SELECT message_id FROM space_letters WHERE space_id=? AND message_id>?'
    params = (ref, 0 if after == 'start' else after)
    if source.get('latest_incoming'):
        sql += ' AND sender<>? ORDER BY message_id DESC'
        params += (actor,)
    else:
        sql += ' ORDER BY message_id'
    row = db.execute(sql + ' LIMIT 1', params).fetchone()
    return row[0] if row else None


def baseline(db, actor, source):
    """Anchor a new subscription without fetching messages, contracts or deliveries."""
    if source == 'self':
        return dict(after=inbox.last_self(db, actor) or 'start')
    if source == 'public':
        source = dict(space_id=public_stream(db))
    if 'room_id' in source:
        room = source['room_id']
        if social.spatial(db, room):
            return baseline(db, actor, dict(space_id=room))
        rooms.membership(db, actor, room)
        row = db.execute('SELECT message_id FROM letters WHERE room_id=? ORDER BY seq DESC LIMIT 1',
                         (room,)).fetchone()
        return dict(after=row[0] if row else 'start')
    if 'space_id' in source:
        spaces.current(db, actor, source['space_id'])
        last, = db.execute('SELECT max(message_id) FROM space_letters WHERE space_id=?', (source['space_id'],)).fetchone()
        return dict(after=last or 'start')


def signal(call, live):
    db, actor, data = call.db, call.actor, call.data
    result = dict(member_id=actor)
    if call.action == 'hear':
        if live is not None:
            result['permitted'] = presence.accepts(call, live)
        else:
            result['rooms'] = [room for room in data.get('rooms', ()) if open_dm(db, actor, room)]
    elif call.action == 'presence':
        if 'place' in data:
            if not data.get('cancel'):
                result['visit'] = presence.Location.of(data['place']).require(call)
        result['present'] = list(presence.find(call, live or {}))
    elif call.action == 'quiet' and 'place' in data and data['seconds']:
        presence.Location.of(data['place']).require(call)
    elif call.action == 'say':
        text = data['text']
        result['name'] = names.display(db, actor)
        place = data.get('place')
        if 'room_id' in data:
            place = dict(room_id=data['room_id'])
        visit = presence.Location.of(place).require(call) if place else None
        participant = visit.participant if visit else None
        room = participant.room_id if isinstance(participant, spaces.Correspondent) else None
        # Only a bare DM calls the peer away from elsewhere.
        if visit and not (room and participant.kind == 'dm' and visit.location.around is None):
            result['visit'] = visit
        else:
            if room:
                peer = rooms.dm_peer(db, room, actor)
            else:
                peer = data.get('peer_id')
                if turn := data.get('presence_id'):
                    peer = (live or {}).get(turn)
                    if not peer:
                        return dict(result, peer=None)
                    result['target'] = turn
                if peer == actor or not rooms.reachable(db, actor, peer) or not rooms.reachable(db, peer, actor):
                    raise Problem('not_found', 'choose another member', 404)
                _, room = rooms.find_dm(db, actor, peer)
            correspondence.require_open(db, actor, peer)
            result['peer'] = peer
            if room:
                result['room_id'] = room
        references.check(call, text, room, space=participant if isinstance(participant, spaces.Access) else None)
    return result


def open_dm(db, actor, room):
    return (rooms.membership(db, actor, room)['kind'] == 'dm' and
            not correspondence.blocked(db, actor, rooms.dm_peer(db, room, actor)))


def resolution(call, source):
    room = source['room_id']
    if open_dm(call.db, call.actor, room):
        return social.round_state(call.db, room, source['after'])


def notice(call, source):
    """One matching event per source, even for a page of DM deliveries."""
    db, actor = call.db, call.actor
    kind = source['kind']
    if kind == 'dm_state':
        state = inbox.dm_summary(db, actor).state
        if state != source['state']:
            return dict(kind=kind, position=dict(state=state))
        return None

    after = source['after']
    if kind == 'self':
        mid = inbox.last_self(db, actor)
        if mid and (after == 'start' or mid > after):
            return dict(kind=kind, message_id=mid, position=dict(after=mid))
        return None
    if kind == 'dms':
        # Exclude explicit rooms before LIMIT, independent of subscription order.
        explicit = [s['room_id'] for s in call.data['sources'] if s['kind'] in ('room', 'unread')]
        items, cursor = inbox.deliveries(db, actor, 0 if after == 'start' else after, explicit, QUERY_PAGE_SIZE)
        if items:
            return dict(kind=kind, items=items, position=dict(after=cursor))
    elif kind in ('space', 'public') or (kind == 'room' and social.spatial(db, source['room_id'])):
        ref = public_stream(db) if kind == 'public' else source.get('space_id') or source['room_id']
        if message := next_space_message(db, actor, source | dict(space_id=ref)):
            event = dict(kind=kind, room_id=ref, message_id=message, position=dict(after=message))
            if kind != 'public':
                event.update(kind='space', space_id=ref)
            return event
    else:
        room = source['room_id']
        member = rooms.membership(db, actor, room)
        if member['muted']:
            return None
        if kind == 'unread':
            position = room_watermark(db, room, after)
            return inbox.notice(db, actor, member, position)
        if message := next_message(db, actor, room, after, source.get('latest_incoming'), member['kind']):
            return dict(kind=member['kind'], room_id=room, message_id=message, position=dict(after=message))


def changes(call):
    events = []
    for source in call.data['sources']:
        event = resolution(call, source) if source['kind'] == 'resolution' else notice(call, source)
        if event:
            events.append(event)
    result = dict(member_id=call.actor, events=events, status='changed' if events else 'timeout')
    if call.data.get('hearing'):
        result['_listening'] = {s['room_id'] for s in call.data['sources'] if s['kind'] in ('room', 'unread')
                                and open_dm(call.db, call.actor, s['room_id'])}
    return result


def query(call):
    if call.action == 'positions':
        sources = call.data['baseline']
        positions = [baseline(call.db, call.actor, source) for source in sources]
        result = dict(member_id=call.actor, positions=positions)
        # Clients can follow the native timeline instead of inventing an unread queue.
        spaces = [s['room_id'] for s in sources if 'room_id' in s and social.spatial(call.db, s['room_id'])]
        if spaces:
            result['space_ids'] = spaces
        return result
    result = changes(call)
    if result['status'] == 'changed':
        result.update(inbox.snapshot(call.db, call.actor, call.now, call.data))
    return result


def transient(call, _):
    result = changes(call)
    if any(s['kind'] == 'public' for s in call.data['sources']):
        result['_public_stream'] = public_stream(call.db)
    return result
