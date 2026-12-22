"""Validate subscriptions and check all sources within one authenticated snapshot."""

from . import social, spaces
from .common import valid_id
from .parameters import check_fields
from .store import MAX_G, PUBLIC_ROOM, Problem
from .task_state import TASK_STATES, visible_task

FIELDS = {'wait': {'timeout_seconds': int}}

LOST = ('cursor_lost', 'reload the original sources before waiting again', 409)


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if 'baseline' in data:
        if data.get('timeout_seconds') != 0:
            raise Problem('invalid_fields', 'baseline requires timeout_seconds=0')
        fields['baseline'] = wait_baseline
    else:
        if 'context' in data:
            fields['context'] = bool
        if 'latest_incoming' in data:
            fields['latest_incoming'] = bool
        if data.get('latest_incoming') and data.get('timeout_seconds') == 0 and 'delivery' in data:
            fields['delivery'] = bool
            if 'context_room_id' in data:
                fields.update(context_room_id=16, context_guild_id=16, context_member_id=16)
        reserved = 0
        for field in ('public_after', 'discussion_after'):
            if field not in data:
                continue
            if field == 'discussion_after' and data.get('latest_incoming') is not True:
                raise Problem('invalid_fields', 'discussion_after requires latest_incoming')
            if data[field] != 'start' and not valid_id(data[field]):
                raise Problem('invalid_fields', f'use start or a valid anchor ID for {field}')
            fields[field] = 16
            reserved += 1
        if not reserved or 'sources' in data:
            fields['sources'] = wait_sources
    check_fields(data, fields, bounds={'timeout_seconds': (0, 10)})
    if data.get('context'):
        sources = data.get('sources', ())
        if (len(sources) != 1 or 'signal' not in sources[0] or 'public_after' in data or 'latest_incoming' in data):
            raise Problem('invalid_fields', 'context requires a single live DM wait')


def wait_baseline(sources):
    if type(sources) is not list or not sources:
        raise Problem('invalid_fields', 'choose wait sources')
    seen = []
    for source in sources:
        if source in seen or not (source in ('public', 'discussion') or (
                type(source) is dict and len(source) == 1 and
                any(valid_id(source.get(k)) for k in ('task_id', 'room_id', 'space_id')))):
            raise Problem('invalid_fields', 'use distinct public, discussion, task_id, room_id or space_id sources')
        seen.append(source)


def wait_sources(sources):
    if type(sources) is not list or not sources:
        raise Problem('invalid_fields', 'choose wait sources')
    seen = set()
    for source in sources:
        if type(source) is not dict:
            raise Problem('invalid_fields', 'expected a wait source object')
        if 'task_id' in source:
            key = 'task_id'
            if (source.keys() != {key, 'version', 'state'} or source['state'] not in TASK_STATES or
                    type(source['version']) is not int or not 1 <= source['version'] <= MAX_G):
                raise Problem('invalid_fields', 'use task_id, version and state from show')
        else:
            key = 'space_id' if 'space_id' in source else 'room_id'
            fields = {key, 'after'}
            if key == 'room_id' and 'incoming' in source:
                fields.add('incoming')
                if source['incoming'] is not True:
                    raise Problem('invalid_fields', 'expected incoming=true')
                if 'signal' in source:
                    fields.add('signal')
                    if not isinstance(source['signal'], str) or len(source['signal']) > 64:
                        raise Problem('invalid_fields', 'invalid presence position')
                if 'reply_to_id' in source:
                    fields.add('reply_to_id')
                    if not valid_id(source['reply_to_id']):
                        raise Problem('invalid_fields', 'invalid reply target')
            if key == 'space_id':
                fields.add('joined_version')
                version = source.get('joined_version')
                if type(version) is not int or not 1 <= version <= MAX_G:
                    raise Problem('invalid_fields', 'use joined_version from space')
            if source.keys() != fields or (source['after'] != 'start' and not valid_id(source['after'])):
                raise Problem('invalid_fields', 'use start or a message ID in this conversation')
        if not valid_id(source[key]) or (key, source[key]) in seen:
            raise Problem('invalid_fields', 'use distinct source IDs')
        seen.add((key, source[key]))


def incoming_notice(db, actor, member, source):
    room = member['room_id']
    seq = message_position(db, room, source['after'])
    where = ' FROM unread_mail WHERE room_id=? AND seq>? AND member_id=?'
    params = (room, seq, actor)
    if 'reply_to_id' in source:
        target = int(source['reply_to_id'], 16)
        if not db.execute('SELECT 1 FROM messages WHERE room_id=? AND message_id=? AND sender=?',
                          (room, target, actor)).fetchone():
            raise Problem('not_found', 'choose one of your messages in this room', 404)
        where += ' AND reply_to_id=?'
        params += (target,)
    row = db.execute('SELECT message_id,seq,sent_at' + where + ' ORDER BY seq DESC LIMIT 1', params).fetchone()
    if row:
        count = db.execute('SELECT count(*)' + where, params).fetchone()[0]
        return dict(kind=member['kind'], room_id=room, incoming_count=count, **row)


def message_position(db, room, after):
    seq = 0
    if after != 'start':
        anchor = db.execute('SELECT seq FROM messages WHERE room_id=? AND message_id=?',
                            (room, int(after, 16))).fetchone()
        if not anchor:
            raise Problem(*LOST)
        seq = anchor[0]
    return seq


def next_message(db, actor, room, after, latest):
    seq = message_position(db, room, after)
    sql = '''SELECT message_id FROM letters WHERE room_id=? AND seq>?
             AND sender NOT IN (SELECT sender FROM chat_blocks WHERE member_id=?)'''
    params = (room, seq, actor)
    if latest:
        sql += ' AND sender<>? ORDER BY seq DESC'
        params += (actor,)
    else:
        sql += ' ORDER BY seq'
    row = db.execute(sql + ' LIMIT 1', params).fetchone()
    return row[0] if row else None


def next_space_message(db, actor, source, incoming_for):
    ref = int(source['space_id'], 16)
    space = spaces.current(db, actor, ref)
    # Even an empty history ('start') must not follow a member across an exit.
    if space['joined_version'] != source['joined_version']:
        raise Problem(*LOST)
    position = (space['joined_version'], 0)
    if source['after'] != 'start':
        try:
            position = spaces.locate(db, space, int(source['after'], 16))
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
    task = int(source['task_id'], 16)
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
    post = 0 if after == 'start' else int(after, 16)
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
        room = PUBLIC_ROOM if source == 'public' else int(source['room_id'], 16)
        if source != 'public':
            social.membership(db, actor, room)
        row = db.execute('SELECT message_id FROM messages WHERE room_id=? ORDER BY seq DESC LIMIT 1',
                         (room,)).fetchone()
        return dict(message_id=row[0] if row else None)
    if 'space_id' in source:
        space = spaces.current(db, actor, int(source['space_id'], 16))
        joined = space['joined_version']
        row = db.execute('''SELECT message_id FROM space_messages WHERE space_id=? AND version>=?
                            ORDER BY version DESC,seq DESC LIMIT 1''', (space['space_id'], joined)).fetchone()
        return dict(joined_version=joined, message_id=row[0] if row else None)
    task = visible_task(db, actor, int(source['task_id'], 16))
    return dict(version=task['version'], state=task['state'])


def transient(call, presence):
    db, actor, data, now = call.db, call.actor, call.data, call.now
    if 'baseline' in data:
        return dict(member_id=actor, status='baseline', events=[],
                    positions=[baseline(db, actor, source) for source in data['baseline']])
    # All-or-nothing: a hit never short-circuits the other access and cursor checks.
    events = []
    # Host subscriptions coalesce across sources. CLI room subscriptions also honor read marks.
    incoming_for = actor if data.get('latest_incoming') else None
    if 'public_after' in data:
        if message := next_message(db, actor, PUBLIC_ROOM, data['public_after'], incoming_for):
            events.append(dict(kind='public', message_id=message))
    if 'discussion_after' in data:
        if post := discussion_notice(db, actor, data['discussion_after']):
            events.append(dict(kind='discussion', post_id=post))
    for source in data.get('sources', ()):
        if 'room_id' in source:
            room = int(source['room_id'], 16)
            member = social.membership(db, actor, room)
            kind = member['kind']
            if source.get('incoming'):
                if event := incoming_notice(db, actor, member, source):
                    events.append(event)
                if 'signal' in source:
                    if not presence:
                        raise Problem('unavailable', 'use a running node', 503)
                    if event := presence.notice(db, actor, room, now, source['signal']):
                        events.append(event)
            elif message := next_message(db, actor, room, source['after'], incoming_for):
                events.append(dict(kind=kind, room_id=room, message_id=message))
        elif 'space_id' in source:
            if message := next_space_message(db, actor, source, incoming_for):
                events.append(dict(kind='space', space_id=source['space_id'], message_id=message))
        elif event := task_change(db, actor, source):
            events.append(event)
    result = {'member_id': actor, 'events': events, 'status': 'changed' if events else 'timeout'}
    if events and data.get('delivery'):
        result['chat'] = social.preview(db, actor, now, 0)
        if 'context_room_id' in data:
            result['context'] = social.dm_context(db, actor, data['context_room_id'], now, prefetch=True)
    if data.get('context'):
        message = next((e['message_id'] for e in events if e['kind'] == 'dm'), None)
        result['context'] = presence.context(db, actor, room, now, event=message)
    return result
