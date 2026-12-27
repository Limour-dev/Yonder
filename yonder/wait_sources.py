"""Validate subscriptions and check all sources within one authenticated snapshot."""

from . import correspondence, inbox, references, rooms, social, spaces
from .parameters import QUERY_PAGE_SIZE
from .store import PUBLIC_ROOM, Problem
from .transaction import Source


LOST = ('cursor_lost', 'reload the original sources before waiting again', 409)


def interests(data, member):
    """Map validated wire subscriptions to the same integer IDs as the writer."""
    # Before authentication a bare source covers every member. Thereafter
    # subscribe only to this reader's deliveries, filters and credential.
    def personal(kind):
        return kind if member is None else (kind, member)

    keys = {personal(Source.CREDENTIAL)}
    for source in data['sources']:
        kind = source['kind']
        if kind in ('dms', 'dm_state', 'unread'):
            keys.add(personal(Source.UNREAD))
        if kind == 'public':
            keys.add((Source.ROOM, PUBLIC_ROOM))
            keys.add(personal(Source.BLOCKS))
        elif kind == 'discussion':
            keys.add(personal(Source.DISCUSSION))
            keys.add((Source.DISCUSSION, None))  # Post withdrawal across inboxes.
        elif kind in ('room', 'unread', 'resolution'):
            keys.add((Source.ROOM, int(source['room_id'], 16)))
            keys.add(personal(Source.BLOCKS))
        elif kind == 'space':
            keys.add((Source.SPACE, int(source['space_id'], 16)))
    return keys


def room_watermark(db, room, kind, after):
    """Validate a subscription position; never use a room sequence as its cursor."""
    if after == 'start':
        return 0
    if kind == 'dm':
        # Temporary envelopes disappear. Their IDs still postdate both members.
        if after <= db.execute('SELECT dm_high_id FROM rooms WHERE id=?', (room,)).fetchone()[0]:
            raise Problem(*LOST)
    elif not db.execute('SELECT 1 FROM messages WHERE room_id=? AND message_id=?', (room, after)).fetchone():
        raise Problem(*LOST)
    return after


def next_message(db, actor, room, after, latest, kind='public'):
    sql = 'SELECT message_id FROM letters WHERE room_id=? AND message_id>?'
    params = (room, room_watermark(db, room, kind, after))
    if kind != 'dm':
        sql += ' AND sender NOT IN (SELECT sender FROM chat_blocks WHERE member_id=?)'
        params += (actor,)
    if latest:
        sql += ' AND sender<>? ORDER BY seq DESC'
        params += (actor,)
    else:
        sql += ' ORDER BY seq'
    row = db.execute(sql + ' LIMIT 1', params).fetchone()
    return row[0] if row else None


def next_space_message(db, actor, source):
    ref = source['space_id']
    space = spaces.current(db, actor, ref)
    # Even an empty history ('start') must not follow a member across an exit.
    if space['joined_version'] != source['joined_version']:
        raise Problem('source_changed', 'space membership changed; review the current history before subscribing again', 409)
    position = (space['joined_version'], 0)
    if source['after'] != 'start':
        try:
            position = spaces.locate(db, space, source['after'])
        except Problem:
            raise Problem(*LOST) from None
    if source.get('latest_incoming'):
        row = db.execute('''SELECT message_id FROM space_messages
                            WHERE space_id=? AND (version,seq)>(?,?) AND sender<>?
                            ORDER BY version DESC,seq DESC LIMIT 1''', (ref, *position, actor)).fetchone()
        return row[0] if row else None
    row = db.execute('''SELECT message_id FROM space_messages
                        WHERE space_id=? AND (version,seq)>(?,?) ORDER BY version,seq LIMIT 1''',
                     (ref, *position)).fetchone()
    return row[0] if row else None




def discussion_notice(db, actor, after):
    # Read confirmation deletes deliveries, not posts. Even a withdrawn placeholder
    # remains a valid anchor, but never a reason to start a new session.
    post = 0 if after == 'start' else after
    if post and not db.execute('SELECT 1 FROM discussion_posts WHERE post_id=?', (post,)).fetchone():
        raise Problem(*LOST)
    return db.execute('''SELECT max(n.post_id) FROM discussion_notices n
                         JOIN discussion_posts p USING(post_id)
                         WHERE n.member_id=? AND n.post_id>? AND p.withdrawn_id IS NULL''',
                      (actor, post)).fetchone()[0]


def baseline(db, actor, source):
    """Anchor a new subscription without fetching messages, contracts or deliveries."""
    if source == 'discussion':
        return dict(after=discussion_notice(db, actor, 'start') or 'start')
    if source == 'public' or 'room_id' in source:
        room = PUBLIC_ROOM if source == 'public' else source['room_id']
        if source != 'public':
            rooms.membership(db, actor, room)
        row = db.execute('SELECT message_id FROM messages WHERE room_id=? ORDER BY seq DESC LIMIT 1',
                         (room,)).fetchone()
        return dict(after=row[0] if row else 'start')
    if 'space_id' in source:
        space = spaces.current(db, actor, source['space_id'])
        joined = space['joined_version']
        row = db.execute('''SELECT message_id FROM space_messages WHERE space_id=? AND version>=?
                            ORDER BY version DESC,seq DESC LIMIT 1''', (space['space_id'], joined)).fetchone()
        return dict(joined_version=joined, after=row[0] if row else 'start')


def signal(call, _):
    db, actor, data = call.db, call.actor, call.data
    result = dict(member_id=actor)
    if call.action == 'hear':
        result['rooms'] = [room for room in data['rooms'] if open_dm(db, actor, room)]
    elif call.action == 'say':
        if 'peer_id' in data:
            peer = data['peer_id']
            if peer == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone():
                raise Problem('not_found', 'choose another member', 404)
            _, room = rooms.find_dm(db, actor, peer)
        else:
            room = data.get('room_id') or rooms.message_room(db, actor, data['message_id'])
            if rooms.membership(db, actor, room)['kind'] != 'dm':
                raise Problem('invalid_fields', 'choose a DM')
            if 'message_id' in data:
                rooms.find_message(db, room, data['message_id'], call.now)
            peer = rooms.dm_peer(db, room, actor)
        correspondence.require_open(db, actor, peer)
        # Count each typed mention as one object, not the expanded wire address.
        text = data['text']
        if not text.strip() or len(text) - text.count('\0') * (references.WIDTH - 1) > 280:
            raise Problem('invalid_fields', 'speak in 1–280 characters; use mail for longer texts')
        references.check(call, data['text'], room)
        row = db.execute('SELECT name FROM name_leases WHERE member_id=? AND expires_at>?', (actor, call.now)).fetchone()
        result.update(peer=peer, room_id=room, name=row[0] if row else actor)
    return result


def open_dm(db, actor, room):
    return (rooms.membership(db, actor, room)['kind'] == 'dm' and
            not correspondence.blocked(db, actor, rooms.dm_peer(db, room, actor)))


def resolution(call, source):
    room = source['room_id']
    if open_dm(call.db, call.actor, room):
        peer = rooms.dm_peer(call.db, room, call.actor)
        ref = social.round_state(call.db, room, peer).get('resolution_id')
        if ref and ref != source['after']:
            return dict(kind='resolution', room_id=room, resolution_id=ref, position=dict(after=ref))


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
    if kind == 'dms':
        # Exclude explicit rooms before LIMIT, independent of subscription order.
        explicit = [s['room_id'] for s in call.data['sources'] if s['kind'] in ('room', 'unread')]
        items, cursor = inbox.deliveries(db, actor, 0 if after == 'start' else after, explicit, QUERY_PAGE_SIZE)
        if items:
            return dict(kind=kind, items=items, position=dict(after=cursor))
    elif kind == 'discussion':
        if post := discussion_notice(db, actor, after):
            return dict(kind=kind, post_id=post, position=dict(after=post))
    elif kind == 'space':
        if message := next_space_message(db, actor, source):
            return dict(kind=kind, space_id=source['space_id'], message_id=message,
                        position=dict(after=message, joined_version=source['joined_version']))
    elif kind == 'public':
        if message := next_message(db, actor, PUBLIC_ROOM, after, source.get('latest_incoming')):
            return dict(kind=kind, message_id=message, position=dict(after=message))
    else:
        room = source['room_id']
        member = rooms.membership(db, actor, room)
        if kind == 'unread':
            position = room_watermark(db, room, member['kind'], after)
            return inbox.notice(db, actor, member, position, source.get('reply_to_id'))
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
        return dict(member_id=call.actor, positions=[baseline(call.db, call.actor, source)
                                                     for source in call.data['baseline']])
    result = changes(call)
    if result['status'] == 'changed':
        result.update(inbox.snapshot(call.db, call.actor, call.now, call.data))
    return result


def transient(call, _):
    return changes(call)
