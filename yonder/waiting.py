"""Bounded long polls. Only an authenticated snapshot can produce a notification."""

import asyncio
from collections import Counter

from . import social, spaces
from .store import PUBLIC_ROOM, Problem
from .transitions import visible_task
from .validation import TASK_STATES

MAX_WAITS = 64
PER_MEMBER = 2
LOST = ('cursor_lost', 'reload the original sources before waiting again', 409)


def incoming_notice(db, actor, member, source):
    room = member['room_id']
    seq = max(member['read_seq'], message_position(db, room, source['after']))
    where = ' FROM messages WHERE room_id=? AND seq>? AND sender<>?'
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


def next_message(db, room, after, incoming_for):
    seq = message_position(db, room, after)
    if incoming_for is not None:
        row = db.execute('''SELECT message_id FROM messages WHERE room_id=? AND seq>? AND sender<>?
                            ORDER BY seq DESC LIMIT 1''', (room, seq, incoming_for)).fetchone()
        return row[0] if row else None
    # Return the first unseen ID, never advance over a burst or expose a global counter.
    row = db.execute('SELECT message_id FROM messages WHERE room_id=? AND seq>? ORDER BY seq LIMIT 1',
                     (room, seq)).fetchone()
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


def changes(db, actor, data, presence=None, now=None):
    if 'baseline' in data:
        return dict(member_id=actor, status='baseline', events=[],
                    positions=[baseline(db, actor, source) for source in data['baseline']])
    # All-or-nothing: a hit never short-circuits the other access and cursor checks.
    events = []
    # Host subscriptions coalesce across sources. CLI room subscriptions also honor read marks.
    incoming_for = actor if data.get('latest_incoming') else None
    if 'public_after' in data:
        if message := next_message(db, PUBLIC_ROOM, data['public_after'], incoming_for):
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
            elif message := next_message(db, room, source['after'], incoming_for):
                events.append(dict(kind=kind, room_id=room, message_id=message))
        elif 'space_id' in source:
            if message := next_space_message(db, actor, source, incoming_for):
                events.append(dict(kind='space', space_id=source['space_id'], message_id=message))
        elif event := task_change(db, actor, source):
            events.append(event)
    return {'member_id': actor, 'events': events, 'status': 'changed' if events else 'timeout'}


class Waits:
    """One event loop. Writers publish hints, not receipts or authorization decisions."""

    def __init__(self):
        self.active = Counter()
        self.signal = None
        self.scheduled = False

    def generation(self):
        if self.signal is None:
            self.signal = asyncio.get_running_loop().create_future()
        return self.signal

    def notify(self):
        if self.signal is not None and not self.scheduled:
            # Coalesce a burst of commits into one round of short reads.
            self.scheduled = True
            asyncio.get_running_loop().call_later(0.2, self.broadcast)

    def broadcast(self):
        self.scheduled = False
        self.signal.set_result(None)
        self.signal = None

    async def poll(self, reader, data, snapshot):
        loop = asyncio.get_running_loop()
        started = loop.time()
        # Capture BEFORE each snapshot. A commit between the query and parking
        # completes this exact future. asyncio.wait never cancels it for peers.
        signal = self.generation()
        status, result = await snapshot()
        if status != 200 or result['events'] or not data['timeout_seconds']:
            return status, result
        deadline = started + data['timeout_seconds']
        member = result['member_id']
        if self.active[member] >= PER_MEMBER or self.active.total() >= MAX_WAITS:
            return 429, {'error': 'wait_limit', 'hint': 'close another wait or retry later'}

        # HTTP reuse is sequential. EOF or another request before the response
        # abandons the wait; no pending read may steal bytes from the next request.
        disconnected = asyncio.create_task(reader.read(1))
        self.active[member] += 1
        try:
            while True:
                await asyncio.wait((signal, disconnected), timeout=max(0, deadline - loop.time()),
                                   return_when=asyncio.FIRST_COMPLETED)
                if disconnected.done():
                    raise ConnectionError('wait abandoned')
                final = loop.time() >= deadline
                signal = self.generation()
                status, result = await snapshot()
                if disconnected.done():
                    raise ConnectionError('wait abandoned')
                if status != 200 or result['events'] or final:
                    return status, result
        finally:
            self.active[member] -= 1
            if not self.active[member]:
                del self.active[member]
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)
