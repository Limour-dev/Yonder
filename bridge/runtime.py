"""Optional DM dispatcher. Independent conversations can make progress concurrently."""
import asyncio
from dataclasses import dataclass, field
import json
import sys

from .client import Client, Rejected, TransportError, original
from .effects import perform


ACK = object()  # Mark read without replying.
DEFER = object()  # Leave only this letter unread.
HOLD = object()  # Stop here when the plugin needs strict ordering.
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
        data = dict(room_id=self.room_id, message_ids=[self.message_id], body=body, **fields)
        return await self._confirm('send', data, 'reply:' + self.message_id)


async def _pending(client):
    query = {'kind': 'dm'}
    while True:
        page = await client.call('pending-mail', query)
        for room in page['items']:
            if room['kind'] == 'dm':
                yield room
        if page['next_before'] is None:
            return
        query = {'kind': 'dm', 'before': page['next_before']}


async def rooms(client):
    async for room in _pending(client):
        yield room['room_id']


async def _page(client, room_id, after, through=None):
    query = {'room_id': room_id}
    if through:
        query['through_id'] = through
    if after:
        query['after_id'] = after
    page = await client.call('unread', query)
    if 'room' in page and (page['room']['kind'] != 'dm' or page['room']['room_id'] != room_id):
        raise ValueError('Bridge only handles bilateral deliveries')
    return page


async def letters(client, room_id, *, after=None, limit=None):
    """Walk the initial unread range. Only the recipient decides what to acknowledge."""
    through = None
    while limit is None or limit > 0:
        page = await _page(client, room_id, after, through)
        through = through or page.get('room_tail_id')
        for message in page['items']:
            yield Letter(client, room_id, message, await original(client, message))
            if limit is not None:
                limit -= 1
                if not limit:
                    return
        cursor = page.get('next_after_id')
        if not cursor:
            return
        if cursor == after:
            raise ValueError('unread position did not advance')
        after = cursor


async def _deliver(letter, handle):
    try:
        response = await handle(letter)
        if letter.handled:
            return True
        if response is ACK:
            await letter.acknowledge()
        elif response is HOLD:
            return HOLD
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


async def _batch(client, handle, room_id, after=None, through=None):
    page = await _page(client, room_id, after, through)
    count = 0
    deferred = False
    for message in page['items']:
        try:
            letter = Letter(client, room_id, message, await original(client, message))
            outcome = await _deliver(letter, handle)
        except Rejected as error:
            if _recovery(error) != 'hold':
                raise
            print(f'{room_id}: {error.operation} rejected (HTTP {error.status})', file=sys.stderr)
            outcome = False
        if outcome is HOLD:
            return count, None, True
        if outcome:
            count += 1
        else:
            deferred = True
    return count, page.get('next_after_id'), deferred


def _recovery(error):
    """Recover a failed guild request at the narrowest applicable boundary."""
    if isinstance(error, TransportError) or error.reason in ('retry', 'unavailable'):
        return 'retry'
    if error.operation in ('send', 'download-message', 'read-chat', 'message'):
        if error.reason == 'refresh':
            return 'retry'  # Discard the page, never replay the stale target.
        if error.reason in ('correct_input', 'key_conflict', 'denied'):
            return 'hold'
    return 'stop'


def _backoff(error, previous):
    if _recovery(error) != 'retry':
        raise error
    delay = min(previous * 2, 60) or 1
    print(f'{type(error).__name__}; retry in {delay}s', file=sys.stderr)
    return delay


async def _watch(client):
    # Deferred handlers own their retry timer.
    after, delay = 'start', 0
    while True:
        try:
            events, after = await client.wait(after)
            changed = [event['room_id'] for event in events]
        except (Rejected, TransportError) as error:
            delay = _backoff(error, delay)
            await asyncio.sleep(delay)
            continue
        delay = 0
        yield changed
        await asyncio.sleep(SCAN_INTERVAL)


async def poll(client, handle):
    """Visit each pending DM up to its initial tail, one page per turn."""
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
    after: str | None = None
    through: str | None = None
    deferred: bool = False
    delay: int = 0
    retry_at: float = 0

    def finish(self, job, continuous, clock):
        try:
            count, self.after, deferred = job.result()
        except (Rejected, TransportError) as error:
            if not continuous:
                raise
            self.delay = _backoff(error, self.delay)
            self.retry_at = clock() + self.delay
            return 0, True
        self.delay = self.retry_at = 0
        self.deferred |= deferred
        if not continuous:
            return count, bool(self.after)
        if self.after:
            return count, True  # Continue even if every letter on this page was deferred.
        if self.deferred and not self.notified:
            self.retry_at = clock() + RECHECK_SECONDS
        again = self.deferred or self.notified
        self.deferred = False
        return count, again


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
        active[room] = asyncio.create_task(_batch(client, handle, room, turn.after, turn.through))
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
        queue = {room['room_id']: _Conversation(through=room['last_unread_id']) async for room in _pending(client)}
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
                    turn = queue.setdefault(room, _Conversation())
                    turn.notified = True
                    if not turn.delay:
                        turn.retry_at = 0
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
