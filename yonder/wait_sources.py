"""Validate subscriptions and check all sources within one authenticated snapshot."""

from . import correspondence, inbox, rooms, social, spaces
from .parameters import QUERY_PAGE_SIZE
from .store import PUBLIC_ROOM, Problem
from .task_state import TASK_STATES, visible_task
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
        elif kind in ('room', 'unread'):
            keys.add((Source.ROOM, int(source['room_id'], 16)))
            if 'progress_after' in data:
                keys.add(('progress', int(source['room_id'], 16)))
            keys.add(personal(Source.BLOCKS))
        elif kind == 'space':
            keys.add((Source.SPACE, int(source['space_id'], 16)))
        elif kind == 'task':
            keys.add((Source.TASK, int(source['task_id'], 16)))
    return keys


def incoming_notice(db, actor, member, source):
    room = member['room_id']
    column, position = room_position(db, room, member['kind'], source['after'])
    where = f' FROM unread_mail WHERE room_id=? AND {column}>? AND member_id=?'
    params = (room, position, actor)
    if 'reply_to_id' in source:
        target = source['reply_to_id']
        if not db.execute('SELECT 1 FROM messages WHERE room_id=? AND message_id=? AND sender=?',
                          (room, target, actor)).fetchone():
            raise Problem('not_found', 'choose one of your messages in this room', 404)
        where += ' AND reply_to_id=?'
        params += (target,)
    row = db.execute('SELECT message_id,seq,sent_at' + where + ' ORDER BY seq DESC LIMIT 1', params).fetchone()
    if row:
        count = db.execute('SELECT count(*)' + where, params).fetchone()[0]
        return dict(kind=member['kind'], room_id=room, incoming_count=count, **row)


def room_position(db, room, kind, after):
    if kind == 'dm':
        # A temporary envelope can disappear and its seq can be reused. The
        # event watermark survives both. It must postdate both participants.
        if after != 'start' and after <= db.execute('SELECT dm_high_id FROM rooms WHERE id=?', (room,)).fetchone()[0]:
            raise Problem(*LOST)
        return 'message_id', 0 if after == 'start' else after
    if after == 'start':
        return 'seq', 0
    anchor = db.execute('SELECT seq FROM messages WHERE room_id=? AND message_id=?', (room, after)).fetchone()
    if not anchor:
        raise Problem(*LOST)
    return 'seq', anchor[0]


def next_message(db, actor, room, after, latest, kind='public'):
    column, position = room_position(db, room, kind, after)
    sql = f'SELECT message_id FROM letters WHERE room_id=? AND {column}>?'
    params = (room, position)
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


def task_change(db, actor, source):
    task = source['task_id']
    row = visible_task(db, actor, task)
    version, state = row['version'], row['state']
    # Reopening always increments version. Within a version state only advances.
    if version == source['version']:
        if state == source['state']:
            return None
        if TASK_STATES.index(state) < TASK_STATES.index(source['state']):
            raise Problem(*LOST)
    elif version < source['version']:
        raise Problem(*LOST)
    return dict(kind='task', task_id=task, version=version, state=state)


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
    task = visible_task(db, actor, source['task_id'])
    return dict(version=task['version'], state=task['state'])


def last_letter(db, room, sender):
    return db.execute('SELECT message_id,sent_at FROM messages WHERE room_id=? AND sender=? ORDER BY seq DESC LIMIT 1',
                      (room, sender)).fetchone()


def progress(call, notes):
    room, actor = call.data['room_id'], call.actor
    if rooms.membership(call.db, actor, room)['kind'] != 'dm':
        raise Problem('invalid_fields', 'choose a DM')
    if notes is None:
        raise Problem('unavailable', 'progress requires a running node', 503)
    if call.data['progress'] is not None:
        peer = rooms.dm_peer(call.db, room, actor)
        correspondence.require_open(call.db, actor, peer)
    last = last_letter(call.db, room, actor)
    note = notes.replace((room, actor), call.data['progress'], call.now, last[0] if last else None)
    return dict(member_id=actor, status='updated', **note)


def desk(call, notes, room, result):
    db, actor, data, now = call.db, call.actor, call.data, call.now
    if rooms.membership(db, actor, room)['kind'] != 'dm':
        return
    peer = rooms.dm_peer(db, room, actor)
    if correspondence.blocked(db, actor, peer):
        return
    state = social.round_state(db, room, peer)
    resolution = state.pop('resolution_id', None)
    result.update(state)
    if resolution and data.get('watch_resolution'):
        result['resolution_id'] = resolution
        return
    if 'progress_after' not in data:
        return
    last = last_letter(db, room, peer)
    anchor = last[0] if last else None
    if last and last[1] > now - 300_000 and db.execute(
            'SELECT 1 FROM letters WHERE room_id=? AND message_id=?', (room, anchor)).fetchone():
        result['recent_letter'] = True
    note = notes and notes.get((room, peer), now, anchor)
    if note and note['revision'] != data['progress_after']:
        result['progress'] = note


def notice(call, source):
    """One matching event per source, even for a page of DM deliveries."""
    db, actor = call.db, call.actor
    kind = source['kind']
    if kind == 'task':
        return task_change(db, actor, source)
    if kind == 'dm_state':
        state = inbox.dm_summary(db, actor).state
        if state != source['state']:
            return dict(kind=kind, state=state)
        return None

    after = source['after']
    if kind == 'dms':
        # Exclude explicit rooms before LIMIT, independent of subscription order.
        explicit = [s['room_id'] for s in call.data['sources'] if 'room_id' in s]
        items, cursor = inbox.deliveries(db, actor, 0 if after == 'start' else after, explicit, QUERY_PAGE_SIZE)
        if items:
            return dict(kind=kind, items=items, after=cursor)
    elif kind == 'discussion':
        if post := discussion_notice(db, actor, after):
            return dict(kind=kind, post_id=post)
    elif kind == 'space':
        if message := next_space_message(db, actor, source):
            return dict(kind=kind, space_id=source['space_id'], message_id=message)
    elif kind == 'public':
        if message := next_message(db, actor, PUBLIC_ROOM, after, source.get('latest_incoming')):
            return dict(kind=kind, message_id=message)
    else:
        room = source['room_id']
        member = rooms.membership(db, actor, room)
        if kind == 'unread':
            return incoming_notice(db, actor, member, source)
        if message := next_message(db, actor, room, after, source.get('latest_incoming'), member['kind']):
            return dict(kind=member['kind'], room_id=room, message_id=message)


def changes(call):
    # A hit must never short-circuit the other access and cursor checks.
    events = [event for source in call.data['sources'] if (event := notice(call, source))]
    return dict(member_id=call.actor, events=events, status='changed' if events else 'timeout')


def query(call):
    if call.action == 'positions':
        return dict(member_id=call.actor, positions=[baseline(call.db, call.actor, source)
                                                     for source in call.data['baseline']])
    result = changes(call)
    if result['status'] == 'changed':
        result.update(inbox.snapshot(call.db, call.actor, call.now, call.data))
    return result


def transient(call, notes):
    result = changes(call)
    if 'progress_after' in call.data or call.data.get('watch_resolution'):
        desk(call, notes, call.data['sources'][0]['room_id'], result)
        if result['status'] == 'timeout':
            if 'resolution_id' in result:
                result['status'] = 'resolved'
            elif 'progress' in result:
                result['status'] = 'progress'
    return result
