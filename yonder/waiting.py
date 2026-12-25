"""Private long polls: a hint invalidates a snapshot; it never contains the answer."""
import asyncio
from collections import Counter
from secrets import token_hex
from threading import Lock
from time import monotonic

from .common import digest
from .store import Problem
from .wait_sources import interests
from .transaction import Source


class Notes:
    """Latest intent only. No history, last-seen log, database or delivery."""
    def __init__(self):
        self.lock = Lock()
        self.live = {}

    def sweep(self):
        with self.lock:
            now = monotonic()
            for key in list(self.live):
                if self.live[key][0] <= now:
                    del self.live[key]

    def replace(self, key, text, now, anchor):
        with self.lock:
            if text is None:
                self.live.pop(key, None)
                return {}
            if key not in self.live and len(self.live) >= 4096:
                raise Problem('busy', 'temporary notes full; try later', 503)
            note = dict(text=text, revision=token_hex(32), until=now + 300_000)
            self.live[key] = monotonic() + 300, anchor, note
            return dict(visible_until=note['until'])

    def get(self, key, now, anchor):
        with self.lock:
            entry = self.live.get(key)
            if entry and entry[0] > monotonic() and entry[1] == anchor and entry[2]['until'] > now:
                return entry[2].copy()


class Wake(asyncio.Event):
    """Ordinary traffic may race the final snapshot. Access changes must never do so."""
    recheck = False

    def clear(self):
        self.recheck = False
        super().clear()


class Waits:
    def __init__(self, connections=128):
        # Keep half the sockets for the writes and acknowledgments that end waits.
        self.limit = connections // 2
        self.active = Counter()
        self.pending = {}
        self.notes = Notes()

    def notify(self, changed):
        # Only in-flight initial reads still subscribe to entire sources.
        scopes = {kind for kind, _ in changed}
        for signal, keys in self.pending.items():
            if not keys.isdisjoint(changed) or not keys.isdisjoint(scopes):
                if scopes.intersection((Source.CREDENTIAL, Source.SPACE, Source.BLOCKS, 'session')):
                    signal.recheck = True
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

        signal = Wake()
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
                    if not final:
                        continue
                    if signal.recheck:
                        raise Problem('busy', 'access changed during final snapshot; retry from the same positions', 503)
                if result['status'] != 'timeout' or final:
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
