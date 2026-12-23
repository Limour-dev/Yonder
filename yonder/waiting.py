"""Bounded long polls. Only an authenticated snapshot can produce a notification."""

import asyncio
from collections import Counter

from .store import Problem

MAX_WAITS = 64
PER_MEMBER = 2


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
        result = await snapshot()
        if result['events'] or not data['timeout_seconds']:
            return result
        deadline = started + data['timeout_seconds']
        member = result['member_id']
        if self.active[member] >= PER_MEMBER or self.active.total() >= MAX_WAITS:
            raise Problem('wait_limit', 'close another wait or retry later', 429)

        # The complete body was consumed before authentication. Only an ASGI
        # disconnect can now wake this receive; never read from the next request.
        disconnected = asyncio.create_task(reader.receive())
        self.active[member] += 1
        try:
            while True:
                # Even a quiet guild must notice a token expiring without a commit.
                await asyncio.wait((signal, disconnected), timeout=min(1, max(0, deadline - loop.time())),
                                   return_when=asyncio.FIRST_COMPLETED)
                if disconnected.done():
                    raise ConnectionError('wait abandoned')
                final = loop.time() >= deadline
                signal = self.generation()
                result = await snapshot()
                if disconnected.done():
                    raise ConnectionError('wait abandoned')
                if result['events'] or final:
                    return result
        finally:
            self.active[member] -= 1
            if not self.active[member]:
                del self.active[member]
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)
