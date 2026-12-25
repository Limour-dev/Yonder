"""Optional DM dispatcher. Independent conversations can make progress concurrently."""
import asyncio
from dataclasses import dataclass, field
from itertools import islice
import json
import sys

import httpx

from .client import Client, Rejected
from .effects import perform


ACK = object()  # Mark read without replying.
DEFER = object()  # Leave the unread prefix in place.
MAX_ACTIVE = 32
RECHECK_SECONDS = 30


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


async def _inbox(client):
    query = {}
    while True:
        page = await client.call('inbox', query)
        for room in page['items']:
            if room['kind'] == 'dm' and room['unread']:
                yield room
        if page['next_before'] is None:
            return
        query = {'before': page['next_before']}


async def rooms(client):
    async for room in _inbox(client):
        yield room['room_id']


async def _letters(client, room_id, page):
    for message in page['items']:
        body = message['body']
        if isinstance(body, dict):
            data = {'query': {'room_id': room_id}, 'source': body['source']}
            body = await client.call('download-unread', data)
        yield Letter(client, room_id, message, body)


async def letters(client, room_id):
    """Read one page. Only the recipient can decide how far to advance."""
    page = await client.call('unread', {'room_id': room_id})
    async for letter in _letters(client, room_id, page):
        yield letter


async def _deliver(letter, handle):
    try:
        response = await handle(letter)
        if not letter.handled:
            if response is ACK:
                await letter.acknowledge()
            elif response is not None and response is not DEFER:
                await letter.reply(response)
    except (Rejected, httpx.TransportError):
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
    if not isinstance(error, Rejected):
        return 'retry'  # Transport failure.
    if error.status == 401 or error.recovery == 'authenticate':
        return 'stop'
    if error.status >= 500 or error.status in (408, 429) or error.recovery in ('retry', 'refresh', 'unavailable'):
        return 'retry'
    if error.operation in ('send', 'download-unread', 'read-chat', 'message'):
        # An ephemeral letter may have disappeared. Re-read the queue, not the stale ID.
        if error.status == 404 and error.code == 'not_found':
            return 'retry'
        if error.status in (400, 409, 413, 422) or error.recovery in ('correct_input', 'key_conflict'):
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
    delay = 0
    while True:
        try:
            events = await client.wait(after)
            current = {r['room_id']: (r['seq'], r['read_seq'], r['unread']) async for r in _inbox(client)}
        except (Rejected, OSError, httpx.TransportError) as error:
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


async def _dispatch(client, handle, *, continuous):
    count = 0
    active, pending = {}, {}
    delays, resume = {}, {}
    clock = asyncio.get_running_loop().time
    watch = None
    if continuous:
        changes = _watch(client)
        watch = asyncio.create_task(anext(changes))
    else:
        pending = {room: None async for room in rooms(client)}
    try:
        while watch or active or pending:
            # One queued turn per room, even if notices arrive during a batch.
            now = clock()
            ready = (r for r in pending if r not in active and resume.get(r, 0) <= now)
            for room in list(islice(ready, MAX_ACTIVE - len(active))):
                del pending[room]
                resume.pop(room, None)
                active[room] = asyncio.create_task(_batch(client, handle, room))
            timeout = None
            if resume and len(active) < MAX_ACTIVE:
                timeout = max(0, min(resume.values()) - clock())
            jobs = list(active.values())
            if watch:
                jobs.append(watch)
            done, _ = await asyncio.wait(jobs, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if watch in done:
                pending.update(dict.fromkeys(watch.result()))
                watch = asyncio.create_task(anext(changes))
            for room, job in list(active.items()):
                if job not in done:
                    continue
                del active[room]
                try:
                    processed, more = job.result()
                except (Rejected, OSError, httpx.TransportError) as error:
                    if not continuous:
                        raise
                    delays[room] = _backoff(error, delays.get(room, 0))
                    resume[room] = clock() + delays[room]
                    pending[room] = None
                else:
                    delays.pop(room, None)
                    count += processed
                    if continuous and more:
                        pending[room] = None  # Yield to other rooms before reading another page.
        return count
    finally:
        await _cancel([*active.values(), watch] if watch else list(active.values()))
