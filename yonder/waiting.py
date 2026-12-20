"""Bounded long polls. Only an authenticated snapshot can produce a notification."""

import asyncio
from collections import Counter

from .store import PUBLIC_ROOM, Problem

MAX_WAITS = 64
PER_MEMBER = 2


def changes(db, actor, data):
    after = data['public_after']
    seq = 0
    if after != 'start':
        anchor = db.execute('SELECT seq FROM messages WHERE room_id=? AND message_id=?',
                            (PUBLIC_ROOM, int(after, 16))).fetchone()
        if not anchor:
            raise Problem('cursor_lost', 'reload public messages before waiting again', 409)
        seq = anchor[0]
    # Return the first unseen ID, never advance over a burst or expose a global counter.
    row = db.execute('SELECT message_id FROM messages WHERE room_id=? AND seq>? ORDER BY seq LIMIT 1',
                     (PUBLIC_ROOM, seq)).fetchone()
    events = [{'kind': 'public', 'message_id': row[0]}] if row else []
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
