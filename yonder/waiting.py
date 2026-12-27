"""One event loop owns live listeners. No speech is retained between requests."""
import asyncio
from collections import Counter
from itertools import count
from math import ceil
from secrets import token_hex
from time import monotonic

from .common import digest
from .store import Problem
from .wait_sources import interests
from .transaction import Source


class Wake(asyncio.Event):
    recheck = False

    def clear(self):
        self.recheck = False
        super().clear()


class Listening:
    def __init__(self, member, mode, deadline, wake, route=None):
        self.route = route
        self.member, self.mode, self.deadline, self.wake = member, mode, deadline, wake
        self.limit = deadline
        if mode == 'listen':
            # Leave room for a whole phrase starting just before an idle renewal.
            self.deadline = min(deadline, monotonic() + 60)
        self.rooms = set()
        self.speech = []

    def accept(self, speech, now):
        if self.mode == 'letters':
            return 'letters'
        if len(self.speech) >= 16:
            return 'busy'
        if not self.speech:
            self.limit = min(self.limit, now + 60)
        self.speech.append(speech)
        self.deadline = min(self.limit, now + (15 if self.mode == 'listen' else 0))
        self.wake.set()
        return 'wait' if self.mode == 'listen' else 'view'


class Route:
    """A turn outlives individual polls. Never buffer speech between them."""
    def __init__(self):
        self.poll = None
        self.expires = 0
        self.rooms = {}

    @property
    def ready(self):
        return self.poll is not None and not self.poll.done()


class Waits:
    def __init__(self, connections=128):
        self.limit = connections // 2
        self.active = Counter()
        self.pending = {}
        self.listeners = {}
        self.passive = {}
        self.offers = {}
        self.quiet = {}
        self.cooldown = {}
        self.spoken = {}
        self.order = count()

    def sweep(self):
        now = monotonic()
        for actor in list(self.passive):
            self.routes(actor, now)
        for table in self.quiet, self.cooldown:
            for key in list(table):
                if table[key] <= now:
                    del table[key]

    def routes(self, actor, now):
        turns = self.passive.get(actor, {})
        for key, route in list(turns.items()):
            if route.poll is None and route.expires <= now:
                del turns[key]
        if not turns:
            self.passive.pop(actor, None)
        return turns

    def focus(self, actor, key, rooms, order):
        if not key or not rooms:
            return
        turns = self.routes(actor, monotonic())
        if key not in turns:
            return
        for room in rooms:
            # An older offer can be acknowledged after another turn takes over.
            if any(r.rooms.get(room, -1) > order for r in turns.values()):
                continue
            for route in turns.values():
                route.rooms.pop(room, None)
            turns[key].rooms[room] = order

    def notify(self, changed):
        scopes = {kind for kind, _ in changed}
        for signal, keys in self.pending.items():
            if not keys.isdisjoint(changed) or not keys.isdisjoint(scopes):
                if scopes.intersection((Source.CREDENTIAL, Source.SPACE, Source.BLOCKS, 'session')):
                    signal.recheck = True
                signal.set()

    def admit(self, member):
        if self.active[member] >= max(1, self.limit // 8) or self.active.total() >= self.limit:
            raise Problem('wait_limit', 'close another wait or retry later', 429)
        self.active[member] += 1

    def release(self, member):
        self.active[member] -= 1
        if not self.active[member]:
            del self.active[member]

    async def signal(self, reader, action, data, authorize):
        result = await authorize()
        actor = result['member_id']
        if action == 'quiet':
            seconds = data['seconds']
            self.quiet[actor] = monotonic() + seconds
            return dict(result, outcome='quiet' if seconds else 'ready', seconds=seconds)
        if action == 'heard':
            offer = self.offers.get(data['ticket'])
            if not offer or actor != offer[0] or offer[2].done():
                raise Problem('expired', 'offer already closed', 410)
            offer[2].set_result(data['outcome'])
            return dict(result, outcome='ready')
        if action == 'hear':
            return await self.hear(reader, result, authorize, data)
        peer, name = result.pop('peer'), result.pop('name')
        if not result['room_id']:
            del result['room_id']
            return dict(result, outcome='faded')
        self.focus(actor, data.get('route'), [result['room_id']], next(self.order))
        speech = dict(sender=actor, name=name, room_id=result['room_id'], text=data['text'])
        return result | await self.say(peer, speech)

    async def hear(self, reader, result, authorize, data):
        actor, rooms = result['member_id'], result.pop('rooms')
        key = data['route']
        turns = self.routes(actor, monotonic())
        route = turns.get(key)
        if data.get('mode') == 'close':
            if route:
                del turns[key]
                if route.ready:
                    route.poll.set_result(None)
            return dict(result, outcome='ready')
        if data.get('mode') == 'focus':
            self.focus(actor, key, rooms, next(self.order))
            return dict(result, outcome='ready')
        if route and route.poll:
            raise Problem('busy', 'already listening on this route', 409)
        if not route and len(turns) >= max(1, self.limit // 8):
            raise Problem('wait_limit', 'close another listener', 429)
        self.admit(actor)
        first_poll = route is None
        if first_poll:
            self.passive[actor] = turns
            route = turns[key] = Route()
        disconnected = asyncio.create_task(reader.receive())
        future = route.poll = asyncio.get_running_loop().create_future()
        if first_poll:
            # A repeated wake hint after a broken poll must not steal the DM back.
            self.focus(actor, key, rooms, next(self.order))
        try:
            await asyncio.wait((future, disconnected), timeout=10, return_when=asyncio.FIRST_COMPLETED)
            if not future.done() or disconnected.done() or future.result() is None:
                return dict(result, outcome='timeout')
            ticket, speech = future.result()
            # Recheck the credential and DM after parking, before releasing any text.
            checked = await authorize(speech['room_id'])
            permitted = (turns.get(key) is route and checked['member_id'] == actor and
                         speech['room_id'] in checked['rooms'] and not disconnected.done())
            if ticket not in self.offers:
                return dict(result, outcome='timeout')
            # A foreground wait (or a refusal) may have arrived during reauthorization.
            outcome = self.foreground(actor, speech, monotonic()) if permitted else 'faded'
            # A newer outgoing message may have moved the conversation while
            # we checked access. Do not deliver to the old turn or try twice.
            if not outcome and any(r is not route and speech['room_id'] in r.rooms for r in turns.values()):
                outcome = 'faded'
            if outcome:
                ack = self.offers[ticket][2]
                if not ack.done():
                    ack.set_result(outcome)
                return dict(result, outcome='timeout')
            return dict(result, outcome='offer', ticket=ticket, speech=speech)
        finally:
            route.poll = None
            # A broken HTTP request is not an explicit close. Keep the same
            # turn through the client's 2s reconnect delay, never the speech.
            route.expires = monotonic() + (10 if future.done() else 5)
            self.release(actor)
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)

    def foreground(self, peer, speech, now):
        targets = (s for s in reversed(self.listeners.values()) if s.member == peer and
                   speech['room_id'] in s.rooms and s.deadline > now)
        target = min(targets, key=lambda s: ('listen', 'letters', 'view').index(s.mode), default=None)
        if target:
            outcome = target.accept(speech, now)
            if outcome == 'wait':
                self.focus(peer, target.route, [speech['room_id']], next(self.order))
            return outcome
        if self.quiet.get(peer, 0) > now:
            return 'quiet'

    def permitted(self, actor, peer, now):
        # Compare speaking order, not timestamps or the order in which backends reply.
        last = self.spoken.get((peer, actor))
        if not last:
            return False
        own = self.spoken.get((actor, peer))
        return now - last[1] < 180 or not own or last[0] > own[0]

    async def say(self, peer, speech):
        actor, room = speech['sender'], speech['room_id']
        now, order = monotonic(), next(self.order)
        outcome = self.foreground(peer, speech, now)
        if not outcome:
            free = self.permitted(actor, peer, now)
            remaining = self.cooldown.get((actor, peer), 0) - now
            if not free and remaining > 0:
                return dict(outcome='cooldown', seconds=ceil(remaining))
            if any(pair == (actor, peer) for _, pair, _ in self.offers.values()):
                return dict(outcome='busy')
            turns = self.routes(peer, now)
            key = next((k for k, r in turns.items() if room in r.rooms), None)
            if key is None:
                # Registration order is stable across poll renewals.
                key = next((k for k in reversed(turns) if turns[k].ready), None)
            if key is None:
                return dict(outcome='faded')
            route = turns[key]
            if not route.ready:
                return dict(outcome='busy')
            ticket = token_hex(32)
            ack = asyncio.get_running_loop().create_future()
            self.offers[ticket] = peer, (actor, peer), ack
            route.poll.set_result((ticket, speech))
            try:
                outcome = await asyncio.wait_for(ack, 8)
            except TimeoutError:
                outcome = 'unknown'
            finally:
                del self.offers[ticket]
            if outcome == 'steer' and turns.get(key) is route:
                self.focus(peer, key, [room], order)
            if outcome in ('steer', 'unknown') and not free:
                self.cooldown[actor, peer] = monotonic() + 600
        if outcome in ('wait', 'view', 'steer'):
            self.spoken[actor, peer] = max((order, monotonic()), self.spoken.get((actor, peer), ()))
        elif outcome == 'quiet' and (remaining := self.quiet.get(peer, 0) - monotonic()) > 0:
            return dict(outcome=outcome, seconds=ceil(remaining))
        return dict(outcome=outcome)

    async def poll(self, reader, data, snapshot, *, token=None, lifetime=None):
        timeout = data['timeout_seconds']
        if not timeout:
            result = await snapshot()
            result.pop('_listening', None)
            return result
        deadline = monotonic() + (min(timeout, lifetime) if lifetime is not None else timeout)

        def subscribe(member):
            keys = interests(data, member)
            if token:
                keys.add(('session', digest(token)))
            self.pending[signal] = keys

        signal = Wake()
        subscribe(None)
        disconnected = asyncio.create_task(reader.receive())
        member = None
        try:
            while True:
                signal.clear()
                final = monotonic() >= deadline
                result = await snapshot()
                rooms = result.pop('_listening', set())
                if disconnected.done():
                    raise ConnectionError('wait abandoned')
                if member is None:
                    self.admit(result['member_id'])
                    member = result['member_id']
                    subscribe(member)
                    listener = Listening(member, data.get('hearing'), deadline, signal, data.get('route'))
                    self.listeners[signal] = listener
                    self.focus(member, listener.route, rooms, next(self.order))
                listener.rooms = rooms
                if signal.is_set():
                    if not final:
                        continue
                    if signal.recheck:
                        raise Problem('busy', 'access changed during final snapshot; retry from the same positions', 503)
                deadline = listener.deadline
                if result['status'] != 'timeout' or monotonic() >= deadline or len(listener.speech) >= 16:
                    if heard := [s for s in listener.speech if s['room_id'] in rooms]:
                        result.update(speech=heard, status='changed')
                    return result
                wake = asyncio.create_task(signal.wait())
                try:
                    await asyncio.wait((wake, disconnected), timeout=max(0, deadline - monotonic()),
                                       return_when=asyncio.FIRST_COMPLETED)
                    if disconnected.done():
                        raise ConnectionError('wait abandoned')
                finally:
                    wake.cancel()
        finally:
            del self.pending[signal]
            if member is not None:
                del self.listeners[signal]
                self.release(member)
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)
