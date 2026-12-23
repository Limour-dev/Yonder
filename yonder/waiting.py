"""Private long polls: a hint invalidates a snapshot; it never contains the answer."""
import asyncio
from collections import Counter

from .common import digest
from .store import Problem
from .wait_sources import interests


class Waits:
    def __init__(self, connections=128):
        # Keep half the sockets for the writes and acknowledgments that end waits.
        self.limit = connections // 2
        self.active = Counter()
        self.pending = {}

    def notify(self, changed):
        # Only in-flight initial reads still subscribe to entire sources.
        scopes = {kind for kind, _ in changed}
        for signal, keys in self.pending.items():
            if not keys.isdisjoint(changed) or not keys.isdisjoint(scopes):
                signal.set()

    async def poll(self, reader, data, snapshot, *, token=None, lifetime=None):
        timeout = data['timeout_seconds']
        if not timeout:
            return await snapshot()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + (min(timeout, lifetime) if lifetime is not None else timeout)

        def subscribe(member):
            keys = interests(data, member)
            if token:
                keys.add(('session', digest(token)))
            self.pending[signal] = keys

        signal = asyncio.Event()
        subscribe(None)  # Register before the first read.
        disconnected = asyncio.create_task(reader.receive())
        member = None
        try:
            while True:
                signal.clear()
                final = loop.time() >= deadline
                result = await snapshot()
                if disconnected.done():
                    raise ConnectionError('wait abandoned')
                if member is None:
                    candidate = result['member_id']
                    if self.active[candidate] >= max(1, self.limit // 8) or self.active.total() >= self.limit:
                        raise Problem('wait_limit', 'close another wait or retry later', 429)
                    member = candidate
                    self.active[member] += 1
                    subscribe(member)
                if signal.is_set():
                    continue  # A commit raced this snapshot, including a revocation.
                if result['events'] or final:
                    return result
                wake = asyncio.create_task(signal.wait())
                try:
                    await asyncio.wait((wake, disconnected), timeout=max(0, deadline - loop.time()),
                                       return_when=asyncio.FIRST_COMPLETED)
                    if disconnected.done():
                        raise ConnectionError('wait abandoned')
                finally:
                    wake.cancel()
        finally:
            del self.pending[signal]
            if member is not None:
                self.active[member] -= 1
                if not self.active[member]:
                    del self.active[member]
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)
