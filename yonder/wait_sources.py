"""Validate subscriptions and check all sources within one authenticated snapshot."""

import json

from . import inbox, rooms, social, spaces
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
    if 'dm_after' in data:
        keys.add(personal(Source.UNREAD))
        keys.add(personal(Source.BLOCKS))
    if 'public_after' in data:
        keys.add((Source.ROOM, PUBLIC_ROOM))
        keys.add(personal(Source.BLOCKS))
    if 'discussion_after' in data:
        keys.add(personal(Source.DISCUSSION))
        keys.add((Source.DISCUSSION, None))  # Post withdrawal across inboxes.
    for source in data.get('sources', ()):
        if 'room_id' in source:
            keys.add((Source.ROOM, int(source['room_id'], 16)))
            if 'progress_after' in data:
                keys.add(('progress', int(source['room_id'], 16)))
            keys.add(personal(Source.BLOCKS))
            if source.get('incoming'):
                keys.add(personal(Source.UNREAD))
        elif 'space_id' in source:
            keys.add((Source.SPACE, int(source['space_id'], 16)))
        else:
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
    sql = f'''SELECT message_id FROM letters WHERE room_id=? AND {column}>?
              AND sender NOT IN (SELECT sender FROM chat_blocks WHERE member_id=?)'''
    params = (room, position, actor)
    if latest:
        sql += ' AND sender<>? ORDER BY seq DESC'
        params += (actor,)
    else:
        sql += ' ORDER BY seq'
    row = db.execute(sql + ' LIMIT 1', params).fetchone()
    return row[0] if row else None


def next_space_message(db, actor, source, incoming_for):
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
    if incoming_for is not None:
        row = db.execute('''SELECT message_id FROM space_messages
                            WHERE space_id=? AND (version,seq)>(?,?) AND sender<>?
                            ORDER BY version DESC,seq DESC LIMIT 1''', (ref, *position, incoming_for)).fetchone()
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
        return dict(post_id=discussion_notice(db, actor, 'start'))
    if source == 'public' or 'room_id' in source:
        room = PUBLIC_ROOM if source == 'public' else source['room_id']
        if source != 'public':
            rooms.membership(db, actor, room)
        row = db.execute('SELECT message_id FROM messages WHERE room_id=? ORDER BY seq DESC LIMIT 1',
                         (room,)).fetchone()
        return dict(message_id=row[0] if row else None)
    if 'space_id' in source:
        space = spaces.current(db, actor, source['space_id'])
        joined = space['joined_version']
        row = db.execute('''SELECT message_id FROM space_messages WHERE space_id=? AND version>=?
                            ORDER BY version DESC,seq DESC LIMIT 1''', (space['space_id'], joined)).fetchone()
        return dict(joined_version=joined, message_id=row[0] if row else None)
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
    last = last_letter(call.db, room, actor)
    note = notes.replace((room, actor), call.data['progress'], call.now, last[0] if last else None)
    return dict(member_id=actor, status='updated', **note)


def desk(call, notes, room, result):
    db, actor, data, now = call.db, call.actor, call.data, call.now
    if rooms.membership(db, actor, room)['kind'] != 'dm':
        return
    peer, = db.execute('SELECT member_id FROM participants WHERE room_id=? AND member_id<>?', (room, actor)).fetchone()
    last = last_letter(db, room, peer)
    anchor = last[0] if last else None
    if db.execute('SELECT 1 FROM chat_blocks WHERE (member_id=? AND sender=?) OR (member_id=? AND sender=?)',
                  (actor, peer, peer, actor)).fetchone():
        return
    state = social.round_state(db, room, peer)
    resolution = state.pop('resolution_id', None)
    result.update(state)
    if resolution and data.get('watch_resolution'):
        result['resolution_id'] = resolution
        if not result['events']:
            result['status'] = 'resolved'
        return
    if last and last[1] > now - 300_000 and db.execute(
            'SELECT 1 FROM letters WHERE room_id=? AND message_id=?', (room, anchor)).fetchone():
        result['recent_letter'] = True
    note = notes and notes.get((room, peer), now, anchor)
    if note and note['revision'] != data['progress_after']:
        result['progress'] = note
        if not result['events']:
            result['status'] = 'progress'


def transient(call, notes):
    db, actor, data, now = call.db, call.actor, call.data, call.now
    if 'baseline' in data:
        return dict(member_id=actor, status='baseline', events=[],
                    positions=[baseline(db, actor, source) for source in data['baseline']])
    # All-or-nothing: a hit never short-circuits the other access and cursor checks.
    events = []
    # Host subscriptions coalesce across sources. CLI room subscriptions also honor read marks.
    incoming_for = actor if data.get('latest_incoming') else None
    if 'dm_after' in data:
        # Explicit room subscriptions take precedence. Exclude them before LIMIT so
        # neither a reply filter nor a busy room can consume the wildcard's page.
        explicit = [s['room_id'] for s in data.get('sources', ()) if 'room_id' in s]
        after = data['dm_after']
        rows = db.execute('''SELECT m.room_id,max(m.message_id) AS latest FROM unread_mail m
                             JOIN rooms r ON r.id=m.room_id
                             WHERE m.member_id=? AND r.kind=1 AND m.message_id>?
                             AND m.room_id NOT IN (SELECT value FROM json_each(?))
                             GROUP BY m.room_id ORDER BY latest LIMIT ?''',
                          (actor, 0 if after == 'start' else after, json.dumps(explicit), QUERY_PAGE_SIZE))
        for room, after in rows:
            events.append(dict(kind='dm', room_id=room, message_id=after))
    if 'public_after' in data:
        if message := next_message(db, actor, PUBLIC_ROOM, data['public_after'], incoming_for):
            events.append(dict(kind='public', message_id=message))
    if 'discussion_after' in data:
        if post := discussion_notice(db, actor, data['discussion_after']):
            events.append(dict(kind='discussion', post_id=post))
    for source in data.get('sources', ()):
        if 'room_id' in source:
            room = source['room_id']
            member = rooms.membership(db, actor, room)
            kind = member['kind']
            if source.get('incoming'):
                if event := incoming_notice(db, actor, member, source):
                    events.append(event)
            elif message := next_message(db, actor, room, source['after'], incoming_for, kind):
                events.append(dict(kind=kind, room_id=room, message_id=message))
        elif 'space_id' in source:
            if message := next_space_message(db, actor, source, incoming_for):
                events.append(dict(kind='space', space_id=source['space_id'], message_id=message))
        elif event := task_change(db, actor, source):
            events.append(event)
    result = {'member_id': actor, 'events': events, 'status': 'changed' if events else 'timeout'}
    if 'dm_after' in data:
        result['next_dm_after'] = after
    if data.get('watch_resolution') and 'progress_after' not in data:
        raise Problem('invalid_fields', 'watch resolution with one room and progress_after')
    if 'progress_after' in data:
        sources = data.get('sources', [])
        if len(sources) != 1 or 'room_id' not in sources[0]:
            raise Problem('invalid_fields', 'choose one room for progress')
        desk(call, notes, sources[0]['room_id'], result)
    if events and data.get('delivery'):
        result['chat'] = inbox.preview(db, actor, now, 0)
        if 'context_room_id' in data:
            result['context'] = inbox.dm_context(db, actor, data['context_room_id'], now, prefetch=True)
    return result
