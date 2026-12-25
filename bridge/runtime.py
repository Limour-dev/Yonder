"""Optional DM dispatcher. Independent conversations can make progress concurrently."""
import asyncio
from dataclasses import dataclass
from itertools import islice
import json
import sys

import httpx

from .client import Client, Rejected
from .effects import perform


ACK = object()  # Explicitly mark read without replying. None leaves the letter alone.
MAX_ACTIVE = 32  # Bound concurrent downloads and handlers, not the number of rooms scanned.


@dataclass(frozen=True)
class Letter:
    client: Client
    room_id: str
    message: dict
    body: str

    @property
    def sender(self):
        return self.message['sender']

    @property
    def message_id(self):
        return self.message['message_id']

    async def perform(self, name, execute, *, reconcile=None):
        """Run a named effect at most once per original letter and replay its JSON receipt."""
        return await perform(self.client.home, self.message_id, name, execute, reconcile)

    async def details(self):
        return await self.client.call('message', {'message_id': self.message_id})

    async def acknowledge(self):
        data = {'room_id': self.room_id, 'message_ids': [self.message_id]}
        return await self.client.call('read-chat', data, 'ignore:' + self.message_id)

    async def reply(self, body, **fields):
        # Never advance the cursor separately from the send.
        data = dict(reply_to_id=self.message_id, message_ids=[self.message_id], body=body, **fields)
        return await self.client.call('send', data, 'reply:' + self.message_id)


async def rooms(client):
    query = {}
    while True:
        page = await client.call('inbox', query)
        for room in page['items']:
            if room['kind'] == 'dm' and room['unread']:
                yield room['room_id']
        if page['next_before'] is None:
            return
        query = {'before': page['next_before']}


async def letters(client, room_id, *, drain=False):
    query = {'room_id': room_id}
    while True:
        page = await client.call('unread', query)
        for message in page['items']:
            body = message['body']
            if isinstance(body, dict):
                body = await client.call('download-unread', {'query': query, 'source': body['source']})
            yield Letter(client, room_id, message, body)
        if not drain or not page.get('more'):
            return


async def process(client, handle, room_id, *, drain=False):
    count = 0
    async for letter in letters(client, room_id, drain=drain):
        try:
            response = await handle(letter)
            if isinstance(response, dict):
                response = json.dumps(response, separators=(',', ':'), allow_nan=False)
            if response is None:
                break  # Only an unbroken prefix of the queue can be acknowledged.
            if response is not ACK and (not isinstance(response, str) or not response.strip()):
                raise ValueError('expected a letter, ACK or None')
        except Exception as error:
            # Do not log private arguments or acknowledge a failed handler.
            print(f'{letter.message_id}: handler failed ({type(error).__name__})', file=sys.stderr)
            break
        if response is ACK:
            await letter.acknowledge()
        else:
            await letter.reply(response)
        count += 1
    return count


async def retry(fn, *args, **options):
    delay = 1
    while True:
        try:
            return await fn(*args, **options)
        except (Rejected, OSError, httpx.TransportError) as error:
            if isinstance(error, Rejected) and not error.retry:
                raise
            print(f'{error}; retry in {delay}s', file=sys.stderr)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


async def changes(client, after):
    events = await client.wait(after)
    # One notice can cover many rooms. Reconcile on timeout too: a held
    # letter may expire or be read by another client without new arrivals.
    if events:
        after = events[0]['message_id']
    return after, {room: None async for room in rooms(client)}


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
    active = {}
    pending = {} if continuous else {room: None async for room in rooms(client)}
    watch = asyncio.create_task(retry(changes, client, 'start')) if continuous else None
    try:
        while watch or active or pending:
            # Notices during processing queue one fresh read behind the current
            # handler. Keep the original queue order across repeated scans.
            ready = (room for room in pending if room not in active)
            for room in list(islice(ready, MAX_ACTIVE - len(active))):
                del pending[room]
                work = (retry(process, client, handle, room, drain=True) if continuous
                        else process(client, handle, room))
                active[room] = asyncio.create_task(work)
            jobs = [*active.values(), watch] if watch else list(active.values())
            done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            if watch in done:
                after, unread = watch.result()
                pending.update(unread)
                watch = asyncio.create_task(retry(changes, client, after))
            for room, job in list(active.items()):
                if job in done:
                    count += job.result()
                    del active[room]
        return count
    finally:
        await _cancel([*active.values(), watch] if watch else list(active.values()))
