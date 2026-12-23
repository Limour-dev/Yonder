"""Private long polls: a hint invalidates a snapshot; it never contains the answer."""
import asyncio
from collections import Counter

from .common import digest, hex_id
from .store import Problem


def interests(data, token):
    keys = set()
    if token:
        keys.add(('session', digest(token)))
    if 'public_after' in data:
        keys.add('public')
    if 'discussion_after' in data:
        keys.add('discussion')
    for source in data.get('sources', ()):
        for field in ('task_id', 'space_id', 'room_id'):
            if field in source:
                keys.add((field, source[field]))
    return keys


def changes(action, receipt):
    # The existing expiry scanner commits the time-driven task transitions.
    # A rejected request can also commit an independent timeout.
    if not receipt or not isinstance(receipt, dict):
        return {'tasks'}
    keys = {(field, hex_id(receipt[field])) for field in ('task_id', 'space_id', 'room_id') if receipt.get(field)}
    if action == 'chat':
        keys.add('public')
    if 'post_id' in receipt:
        keys.add('discussion')
    if 'revoked_credential_id' in receipt:
        keys.add(('member', receipt['member_id']))
        keys.add('credentials')
    if action in ('withdraw-message', 'block', 'unblock'):
        keys.add('messages')
    return keys


class Waits:
    def __init__(self, connections=128):
        # Keep half the sockets for the writes and acknowledgments that end waits.
        self.limit = connections // 2
        self.active = Counter()
        self.pending = {}

    def notify(self, changed=None):
        for signal, keys in self.pending.items():
            if changed is None or not keys.isdisjoint(changed):
                signal.set()

    async def poll(self, reader, data, snapshot, *, token=None, lifetime=None):
        timeout = data['timeout_seconds']
        if not timeout:
            return await snapshot()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + (min(timeout, lifetime) if lifetime is not None else timeout)
        keys = interests(data, token)
        if any('task_id' in s for s in data.get('sources', ())):
            keys.add('tasks')
        if 'public_after' in data or any('room_id' in s for s in data.get('sources', ())):
            keys.add('messages')
        # Register before the first read. Until authentication reveals the member,
        # invalidate on any credential change as well.
        signal = asyncio.Event()
        keys.add('credentials')
        self.pending[signal] = keys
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
                    keys.discard('credentials')
                    keys.add(('member', member))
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
