"""Optional DM dispatcher. Independent conversations can make progress concurrently."""
import asyncio
from dataclasses import dataclass, field
import json
import sys

from .client import Client, Rejected, TransportError, original
from .effects import perform


ACK = object()  # Mark read without replying.
DEFER = object()  # Leave the unread prefix in place.
MAX_ACTIVE = 32
RECHECK_SECONDS = 30
SCAN_INTERVAL = 0.25


class Reply:
    """A reply with optional send fields, confirmed by the dispatcher."""

    def __init__(self, body: str | dict, **fields):
        self.body = body
        self.fields = fields


@dataclass
class Letter:
    client: Client
    room_id: str
    message: dict
    body: str
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False, compare=False)
    _handled: bool = field(default=False, init=False)

    @property
    def handled(self):
        return self._handled

    @property
    def home(self):
        return self.client.home

    @property
    def sender(self):
        return self.message['sender']

    @property
    def message_id(self):
        return self.message['message_id']

    @property
    def reply_to_id(self):
        return self.message.get('reply_to_id')

    async def perform(self, name, execute, *, reconcile=None):
        """Run a named effect at most once per original letter and replay its JSON receipt."""
        return await perform(self.home, self.message_id, name, execute, reconcile)

    async def details(self):
        return await self.client.call('message', {'message_id': self.message_id})

    async def _confirm(self, operation, data, key):
        async with self._lock:
            if self.handled:
                raise ValueError('letter already handled')
            result = await self.client.call(operation, data, key)
            self._handled = True
            return result

    async def acknowledge(self):
        data = {'room_id': self.room_id, 'message_ids': [self.message_id]}
        return await self._confirm('read-chat', data, 'ignore:' + self.message_id)

    async def reply(self, body, **fields):
        if isinstance(body, dict):
            body = json.dumps(body, separators=(',', ':'), allow_nan=False)
        if not isinstance(body, str) or not body.strip():
            raise ValueError('expected a nonempty reply')
        # Never advance the cursor separately from the send.
        data = dict(reply_to_id=self.message_id, message_ids=[self.message_id], body=body, **fields)
        return await self._confirm('send', data, 'reply:' + self.message_id)


async def _pending(client, *, continuous=False):
    query = {'kind': 'dm'}
    delay = 0
    while True:
        try:
            page = await client.call('pending-mail', query)
        except (Rejected, TransportError) as error:
            if not continuous:
                raise
            # Keep the continuation: starting from page one can starve a large queue.
            delay = _backoff(error, delay)
            await asyncio.sleep(delay)
            continue
        delay = 0
        for room in page['items']:
            if room['kind'] == 'dm':
                yield room
        if page['next_before'] is None:
            return
        query = {'kind': 'dm', 'before': page['next_before']}


async def rooms(client):
    async for room in _pending(client):
        yield room['room_id']


async def _letters(client, room_id, page):
    for message in page['items']:
        body = await original(client, 'unread', {'room_id': room_id}, message['body'])
        yield Letter(client, room_id, message, body)


async def letters(client, room_id):
    """Read one page. Only the recipient can decide how far to advance."""
    page = await client.call('unread', {'room_id': room_id})
    async for letter in _letters(client, room_id, page):
        yield letter


async def _deliver(letter, handle):
    try:
        response = await handle(letter)
        if letter.handled:
            return True
        if response is ACK:
            await letter.acknowledge()
        elif isinstance(response, Reply):
            await letter.reply(response.body, **response.fields)
        elif response is not None and response is not DEFER:
            await letter.reply(response)
    except (Rejected, TransportError):
        raise
    except Exception as error:
        # Never print plugin arguments or the provider's error text.
        print(f'{letter.message_id}: handler failed ({type(error).__name__})', file=sys.stderr)
    return letter.handled


async def _batch(client, handle, room_id):
    page = await client.call('unread', {'room_id': room_id})
    count = 0
    try:
        async for letter in _letters(client, room_id, page):
            if not await _deliver(letter, handle):
                return count, False
            count += 1
    except Rejected as error:
        if _recovery(error) != 'hold':
            raise
        print(f'{room_id}: {error.operation} rejected (HTTP {error.status})', file=sys.stderr)
        return count, False
    return count, bool(count and page.get('more'))


def _recovery(error):
    """Recover a failed guild request at the narrowest applicable boundary."""
    if isinstance(error, TransportError) or error.reason == 'transient':
        return 'retry'
    if error.operation in ('send', 'download-unread', 'read-chat', 'message'):
        # An ephemeral letter may have disappeared. Re-read the queue, not the stale ID.
        if error.reason == 'missing':
            return 'retry'
        if error.reason == 'invalid':
            return 'hold'
    return 'stop'


def _backoff(error, previous):
    if _recovery(error) != 'retry':
        raise error
    delay = min(previous * 2, 60) or 1
    print(f'{type(error).__name__}; retry in {delay}s', file=sys.stderr)
    return delay


async def _watch(client):
    # dm_after reports only the newest arrival across all rooms. Compare the
    # index, not message bodies, and periodically revisit unchanged held mail.
    clock = asyncio.get_running_loop().time
    after, previous, deadline = 'start', {}, 0
    next_wait = 0
    delay = 0
    while True:
        try:
            # Let the guild coalesce bursts before obtaining the next cursor.
            if (pause := next_wait - clock()) > 0:
                await asyncio.sleep(pause)
            events = await client.wait(after)
            next_wait = clock() + SCAN_INTERVAL
            current = {r['room_id']: (r['first_message_id'], r['latest_message_id'], r['unread'])
                       async for r in _pending(client, continuous=True)}
        except (Rejected, TransportError) as error:
            delay = _backoff(error, delay)
            await asyncio.sleep(delay)
            continue
        delay = 0
        if events:
            after = events[0]['message_id']
        if not events or clock() >= deadline:
            previous = {}
            deadline = clock() + RECHECK_SECONDS
        yield [room for room in current if current[room] != previous.get(room)]
        previous = current


async def poll(client, handle):
    """One batch per DM. An unfinished conversation does not block the others."""
    return await _dispatch(client, handle, continuous=False)


async def serve(client, handle=None, *, run=None):
    """Share one client until either the listener or the inbox stops."""
    jobs = []
    if run is not None:
        jobs.append(asyncio.create_task(run(client)))
    if handle is not None:
        jobs.append(asyncio.create_task(_dispatch(client, handle, continuous=True)))
    if not jobs:
        raise ValueError('expected handle or run')
    try:
        done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        for job in done:
            job.result()
    finally:
        await _cancel(jobs)


async def _cancel(jobs):
    # Finish plugin cleanup before closing the shared HTTP client.
    for job in jobs:
        job.cancel()
    await asyncio.gather(*jobs, return_exceptions=True)


@dataclass
class _Conversation:
    notified: bool = False
    delay: int = 0
    retry_at: float = 0

    def finish(self, job, continuous, clock):
        try:
            count, more = job.result()
        except (Rejected, TransportError) as error:
            if not continuous:
                raise
            self.delay = _backoff(error, self.delay)
            self.retry_at = clock() + self.delay
            return 0, True
        self.delay = self.retry_at = 0
        return count, continuous and (more or self.notified)


def _start_ready(client, handle, queue, active, now):
    """Fill available slots in queue order. Return the next retry deadline."""
    deadline = None
    for room, turn in queue.items():
        if len(active) == MAX_ACTIVE:
            return None
        if room in active:
            continue
        if turn.retry_at > now:
            deadline = min(deadline, turn.retry_at) if deadline else turn.retry_at
            continue
        turn.notified = False
        active[room] = asyncio.create_task(_batch(client, handle, room))
    return deadline if len(active) < MAX_ACTIVE else None


async def _dispatch(client, handle, *, continuous):
    count = 0
    queue, active = {}, {}
    clock = asyncio.get_running_loop().time
    watch = None
    if continuous:
        changes = _watch(client)
        watch = asyncio.create_task(anext(changes))
    else:
        queue = {room: _Conversation() async for room in rooms(client)}
    try:
        while watch or queue:
            deadline = _start_ready(client, handle, queue, active, clock())
            timeout = max(0, deadline - clock()) if deadline else None
            jobs = list(active.values())
            if watch:
                jobs.append(watch)
            done, _ = await asyncio.wait(jobs, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if watch in done:
                for room in watch.result():
                    queue.setdefault(room, _Conversation()).notified = True
                watch = asyncio.create_task(anext(changes))
            for room, job in list(active.items()):
                if job not in done:
                    continue
                del active[room]
                turn = queue.pop(room)
                processed, again = turn.finish(job, continuous, clock)
                count += processed
                if again:
                    queue[room] = turn  # Another page, notice or retry goes to the tail.
        return count
    finally:
        await _cancel([*active.values(), watch] if watch else list(active.values()))
